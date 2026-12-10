"""Linux/Wayland hotkeys and typing through the kernel's input devices.

Wayland desktops do not let one app watch another app's keys or type into it,
so this adapter reads the dictation key from the keyboards themselves and types
through a virtual keyboard. Both need the udev rule the installer adds. Text
goes to whichever window has focus when it is typed.
"""

from __future__ import annotations

import ast
import logging
import os
import select
import shutil
import struct
import subprocess
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext, suppress
from pathlib import Path

from cap_to_talk.config import Settings
from cap_to_talk.desktop.base import DesktopCheck, DesktopUnavailableError
from cap_to_talk.text import normalize_for_typing

LOGGER = logging.getLogger(__name__)

DEVICES = Path("/proc/bus/input/devices")
UINPUT = Path("/dev/uinput")
VIRTUAL_NAME = "Cap To Talk virtual keyboard"
FIX = "Rerun the Cap To Talk installer to add its keyboard permission."
# How often to look for keyboards connected after startup.
RESCAN_SECONDS = 2.0

EV_SYN, EV_KEY, SYN_REPORT = 0, 1, 0
KEY_CAPSLOCK = 58
KEY_LEFTSHIFT, KEY_RIGHTSHIFT = 42, 54
MODIFIERS = frozenset({29, 97, KEY_LEFTSHIFT, KEY_RIGHTSHIFT, 56, 100, 125, 126})
FUNCTION_KEYS = dict(
    zip(
        (f"f{number}" for number in range(1, 13)),
        (59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 87, 88),
        strict=True,
    )
)
# X11 keycodes, which input.ptt_keycode uses, are kernel keycodes plus 8.
X11_KEYCODE_OFFSET = 8

# The US layout: each row's first kernel keycode, then its plain and shifted keys.
_ROWS = (
    (2, "1234567890-=", "!@#$%^&*()_+"),
    (16, "qwertyuiop[]", "QWERTYUIOP{}"),
    (30, "asdfghjkl;'`", 'ASDFGHJKL:"~'),
    (43, "\\zxcvbnm,./", "|ZXCVBNM<>?"),
)
US_KEYS: dict[str, tuple[int, bool]] = {" ": (57, False)}
for _first, _plain, _shifted in _ROWS:
    for _offset, (_key, _shifted_key) in enumerate(zip(_plain, _shifted, strict=True)):
        US_KEYS[_key] = (_first + _offset, False)
        US_KEYS[_shifted_key] = (_first + _offset, True)

EVENT = struct.Struct("llHHi")
# struct uinput_setup: struct input_id, a name, and ff_effects_max.
SETUP = struct.Struct("HHHH80sI")
BUS_VIRTUAL = 0x06


def _ioctl_write(number: int, size: int) -> int:
    return (1 << 30) | (size << 16) | (ord("U") << 8) | number


UI_DEV_CREATE = ord("U") << 8 | 1
UI_DEV_DESTROY = ord("U") << 8 | 2
UI_DEV_SETUP = _ioctl_write(3, SETUP.size)
UI_SET_EVBIT = _ioctl_write(100, 4)
UI_SET_KEYBIT = _ioctl_write(101, 4)


def hotkey_code(settings: Settings) -> int:
    if settings.hotkey in ("auto", "caps_lock"):
        return settings.ptt_keycode - X11_KEYCODE_OFFSET
    return FUNCTION_KEYS[settings.hotkey]


def _has_bit(mask: str, bit: int) -> bool:
    # /proc prints the key bitmap as C longs, most significant first.
    words = mask.split()
    width = struct.calcsize("l") * 8
    index = bit // width
    return index < len(words) and bool(int(words[-1 - index], 16) >> bit % width & 1)


def find_keyboards(code: int, devices: Path = DEVICES) -> dict[str, str]:
    """Map event device paths to names for each device with the dictation key."""
    found: dict[str, str] = {}
    for block in devices.read_text(errors="replace").split("\n\n"):
        name = handlers = keys = ""
        for line in block.splitlines():
            if line.startswith("N: Name="):
                name = line.removeprefix("N: Name=").strip('"')
            elif line.startswith("H: Handlers="):
                handlers = line.removeprefix("H: Handlers=")
            elif line.startswith("B: KEY="):
                keys = line.removeprefix("B: KEY=")
        event = next(
            (item for item in handlers.split() if item.startswith("event")), ""
        )
        if event and name != VIRTUAL_NAME and _has_bit(keys, code):
            found[f"/dev/input/{event}"] = name
    return found


def _gsettings(*args: str) -> str:
    return subprocess.run(
        ["gsettings", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _gvariant_strings(value: str) -> list[str]:
    return list(ast.literal_eval(value.removeprefix("@as ")))


def keyboard_layouts() -> list[str] | None:
    """Return GNOME's input sources, or None outside GNOME."""
    try:
        value = _gsettings("get", "org.gnome.desktop.input-sources", "sources")
        return [
            layout for _kind, layout in ast.literal_eval(value.removeprefix("@a(ss) "))
        ]
    except (OSError, ValueError, SyntaxError, subprocess.CalledProcessError):
        return None


@contextmanager
def caps_lock_disabled(state_file: Path) -> Iterator[None]:
    """Turn Caps Lock off in GNOME while dictation runs, then restore it.

    GNOME saves this setting, so the original is kept in state_file until it
    is restored; a later start or the uninstaller restores it after a crash.
    """
    key = ("org.gnome.desktop.input-sources", "xkb-options")
    try:
        if state_file.exists():
            original = state_file.read_text().strip()
        else:
            original = _gsettings("get", *key)
            state_file.parent.mkdir(parents=True, exist_ok=True)
            state_file.write_text(original + "\n")
        options = [
            option
            for option in _gvariant_strings(original)
            if not option.startswith("caps:")
        ]
        _gsettings("set", *key, str([*options, "caps:none"]))
    except (OSError, ValueError, SyntaxError, subprocess.CalledProcessError):
        raise DesktopUnavailableError(
            "Could not turn off Caps Lock in GNOME. Select a function key instead."
        ) from None
    try:
        yield
    finally:
        try:
            _gsettings("set", *key, original)
            state_file.unlink(missing_ok=True)
        except (OSError, subprocess.CalledProcessError):
            raise DesktopUnavailableError(
                "Could not turn Caps Lock back on. "
                "Run: gsettings reset org.gnome.desktop.input-sources xkb-options"
            ) from None


class VirtualKeyboard:
    """A uinput keyboard that types US-layout characters."""

    def __init__(self, path: Path = UINPUT) -> None:
        # Unix only; imported here so this module loads on every platform.
        import fcntl

        self.fd = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
        try:
            fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
            for code, _shift in set(US_KEYS.values()):
                fcntl.ioctl(self.fd, UI_SET_KEYBIT, code)
            fcntl.ioctl(self.fd, UI_SET_KEYBIT, KEY_LEFTSHIFT)
            name = VIRTUAL_NAME.encode()
            fcntl.ioctl(
                self.fd, UI_DEV_SETUP, SETUP.pack(BUS_VIRTUAL, 0, 0, 1, name, 0)
            )
            fcntl.ioctl(self.fd, UI_DEV_CREATE)
        except OSError:
            os.close(self.fd)
            raise
        # The desktop adds new keyboards asynchronously; early keys would be lost.
        time.sleep(0.5)

    def _emit(self, code: int, value: int) -> None:
        os.write(self.fd, EVENT.pack(0, 0, EV_KEY, code, value))
        os.write(self.fd, EVENT.pack(0, 0, EV_SYN, SYN_REPORT, 0))

    def tap(self, code: int, *, shift: bool) -> None:
        if shift:
            self._emit(KEY_LEFTSHIFT, 1)
        try:
            self._emit(code, 1)
            self._emit(code, 0)
        finally:
            if shift:
                self._emit(KEY_LEFTSHIFT, 0)
        # Applications read the key stream in order, but a short gap keeps
        # slower ones from merging or dropping repeated characters.
        time.sleep(0.002)

    def close(self) -> None:
        import fcntl

        with suppress(OSError):
            fcntl.ioctl(self.fd, UI_DEV_DESTROY)
        os.close(self.fd)


def keys_for_text(text: str) -> tuple[list[tuple[int, bool]], str]:
    """Return the key presses for text and any characters the layout lacks."""
    keys: list[tuple[int, bool]] = []
    missing = ""
    for char in normalize_for_typing(text):
        if char in US_KEYS:
            keys.append(US_KEYS[char])
            continue
        # Type accented letters without their accents, such as é as e.
        base = [
            US_KEYS[part]
            for part in unicodedata.normalize("NFKD", char)
            if part in US_KEYS
        ]
        if base:
            keys.extend(base)
        else:
            missing += char
    return keys, missing


class LinuxWaylandDesktop:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.code = hotkey_code(settings)
        self._stopped = threading.Event()
        self._keyboard: VirtualKeyboard | None = None
        self._state = threading.Condition()
        self._held: dict[str, set[int]] = {}
        self._last_key = 0.0

    @property
    def caps_state_file(self) -> Path:
        state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
        return state / "cap-to-talk/xkb-options"

    def check(self) -> list[DesktopCheck]:
        keyboards = find_keyboards(self.code)
        readable = [path for path in keyboards if os.access(path, os.R_OK)]
        if readable:
            keyboard_detail = f"{len(readable)} of {len(keyboards)} keyboards"
        elif keyboards:
            keyboard_detail = f"no permission. {FIX}"
        else:
            keyboard_detail = "no keyboard has the dictation key"
        can_type = os.access(UINPUT, os.W_OK)
        layouts = keyboard_layouts()
        if layouts is None:
            layout_ok, layout_detail = False, "unknown outside GNOME; typing needs US"
        else:
            layout_ok = all(layout == "us" for layout in layouts)
            layout_detail = ", ".join(layouts) or "system default"
            if not layout_ok:
                layout_detail += "; Wayland typing needs the US layout"
        checks = [
            DesktopCheck(
                "Wayland session",
                bool(os.environ.get("WAYLAND_DISPLAY")),
                os.environ.get("WAYLAND_DISPLAY", "WAYLAND_DISPLAY is unset"),
            ),
            DesktopCheck("keyboard access", bool(readable), keyboard_detail),
            DesktopCheck(
                "virtual keyboard",
                can_type,
                "available" if can_type else f"no permission. {FIX}",
            ),
            DesktopCheck(
                "keyboard layout",
                layout_ok,
                layout_detail,
                required=layouts is not None,
            ),
            DesktopCheck(
                "desktop commands",
                shutil.which("notify-send") is not None,
                "available" if shutil.which("notify-send") else "missing: notify-send",
            ),
        ]
        if self.code == KEY_CAPSLOCK:
            checks.append(
                DesktopCheck(
                    "Caps Lock",
                    layouts is not None,
                    "turned off while dictation runs"
                    if layouts is not None
                    else "needs GNOME on Wayland; select a function key",
                )
            )
        return checks

    def capture_target(self) -> str | None:
        return None

    def release_target(self, target: str | None) -> None:
        pass

    def _modifiers_held(self) -> bool:
        return any(keys & MODIFIERS for keys in self._held.values())

    def _wait_for_pause(self) -> None:
        # Typing starts once no key is held and the keyboard has been idle for a
        # second, so dictated text does not mix with the person's own typing.
        deadline = time.monotonic() + 15
        with self._state:
            while not self._stopped.is_set():
                held = any(self._held.values())
                idle = time.monotonic() - self._last_key
                if not held and idle >= 1:
                    return
                if time.monotonic() >= deadline:
                    raise DesktopUnavailableError(
                        "Text insertion timed out waiting for typing to pause."
                    )
                self._state.wait(0.05 if held else 1 - idle)
        raise DesktopUnavailableError(
            "Dictation stopped before text could be inserted."
        )

    def insert_text(self, text: str, target: str | None, *, delay_ms: int = 0) -> None:
        keyboard = self._keyboard
        if keyboard is None:
            raise DesktopUnavailableError("Dictation is not running.")
        keys, missing = keys_for_text(text)
        if missing:
            LOGGER.warning("Skipped characters the US layout cannot type: %s", missing)
        self._wait_for_pause()
        for code, shift in keys:
            if self._stopped.is_set():
                raise DesktopUnavailableError(
                    "Dictation stopped during text insertion."
                )
            with self._state:
                if self._modifiers_held():
                    raise DesktopUnavailableError(
                        "A modifier key was pressed during text insertion."
                    )
            keyboard.tap(code, shift=shift)
            if delay_ms:
                self._stopped.wait(delay_ms / 1000)

    def notify(self, message: str, timeout: int = 1_500) -> None:
        with suppress(OSError):
            subprocess.Popen(
                [
                    "notify-send",
                    "-r",
                    self.settings.notify_id,
                    "-t",
                    str(timeout),
                    "Cap To Talk",
                    message,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

    def stop(self) -> None:
        self._stopped.set()
        with self._state:
            self._state.notify_all()

    def _open_new(self, devices: dict[int, str]) -> None:
        open_paths = set(devices.values())
        for path, name in find_keyboards(self.code).items():
            if path in open_paths:
                continue
            try:
                devices[os.open(path, os.O_RDONLY | os.O_NONBLOCK)] = path
                LOGGER.info("Listening to %s", name)
            except PermissionError:
                LOGGER.warning("No permission to read %s. %s", name, FIX)
            except OSError:
                LOGGER.warning("Could not open %s", name)

    def run_hotkey_loop(
        self,
        *,
        on_press: Callable[[bool], None],
        on_release: Callable[[], None],
        on_ready: Callable[[], None],
    ) -> None:
        failures = [
            f"{check.name}: {check.detail}"
            for check in self.check()
            if check.required and not check.ok
        ]
        if failures:
            raise DesktopUnavailableError("; ".join(failures))

        devices: dict[int, str] = {}
        pressed_on: str | None = None
        try:
            self._open_new(devices)
            if not devices:
                raise DesktopUnavailableError(f"Could not read the keyboard. {FIX}")
            try:
                self._keyboard = VirtualKeyboard()
            except OSError:
                raise DesktopUnavailableError(
                    f"Could not create the virtual keyboard. {FIX}"
                ) from None
            with (
                caps_lock_disabled(self.caps_state_file)
                if self.code == KEY_CAPSLOCK
                else nullcontext()
            ):
                on_ready()
                rescan = time.monotonic() + RESCAN_SECONDS
                while not self._stopped.is_set():
                    if time.monotonic() >= rescan:
                        self._open_new(devices)
                        rescan = time.monotonic() + RESCAN_SECONDS
                    ready, _, _ = select.select(list(devices), [], [], 0.1)
                    for fd in ready:
                        path = devices[fd]
                        try:
                            data = os.read(fd, EVENT.size * 64)
                        except BlockingIOError:
                            continue
                        except OSError:
                            data = b""
                        if not data:
                            # The keyboard was disconnected.
                            os.close(fd)
                            del devices[fd]
                            with self._state:
                                self._held.pop(path, None)
                            if pressed_on == path:
                                pressed_on = None
                                on_release()
                            continue
                        for offset in range(0, len(data) - EVENT.size + 1, EVENT.size):
                            _sec, _usec, kind, code, value = EVENT.unpack_from(
                                data, offset
                            )
                            if kind != EV_KEY or value == 2:  # 2 is key repeat.
                                continue
                            with self._state:
                                held = self._held.setdefault(path, set())
                                if value:
                                    held.add(code)
                                else:
                                    held.discard(code)
                                self._last_key = time.monotonic()
                                shift = any(
                                    keys & {KEY_LEFTSHIFT, KEY_RIGHTSHIFT}
                                    for keys in self._held.values()
                                )
                                self._state.notify_all()
                            if code != self.code:
                                continue
                            if value and pressed_on is None:
                                pressed_on = path
                                on_press(shift)
                            elif not value and pressed_on == path:
                                pressed_on = None
                                on_release()
        finally:
            for fd in devices:
                with suppress(OSError):
                    os.close(fd)
            keyboard, self._keyboard = self._keyboard, None
            if keyboard is not None:
                keyboard.close()
