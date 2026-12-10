from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from cap_to_talk.config import Settings
from cap_to_talk.desktop import DesktopUnavailableError, linux_wayland
from cap_to_talk.desktop.linux_wayland import (
    EV_KEY,
    EVENT,
    KEY_CAPSLOCK,
    KEY_LEFTSHIFT,
    LinuxWaylandDesktop,
)

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux input devices")

DEVICES = """\
I: Bus=0019 Vendor=0000 Product=0005 Version=0000
N: Name="Lid Switch"
H: Handlers=event0
B: EV=21

I: Bus=0011 Vendor=0001 Product=0001 Version=ab41
N: Name="AT Translated Set 2 keyboard"
H: Handlers=sysrq kbd event3 leds
B: EV=120013
B: KEY=402000000 3803078f800d001 feffffdfffefffff fffffffffffffffe

I: Bus=0019 Vendor=0000 Product=0006 Version=0000
N: Name="Video Bus"
H: Handlers=kbd event5
B: EV=3
B: KEY=3e000b00000000 0 0 0

I: Bus=0006 Vendor=0000 Product=0000 Version=0001
N: Name="Cap To Talk virtual keyboard"
H: Handlers=sysrq kbd event30 leds
B: EV=3
B: KEY=1 fffffffffffffffe
"""


def test_finds_keyboards_with_the_key_but_not_its_own(tmp_path):
    devices = tmp_path / "devices"
    devices.write_text(DEVICES)
    assert linux_wayland.find_keyboards(KEY_CAPSLOCK, devices) == {
        "/dev/input/event3": "AT Translated Set 2 keyboard"
    }
    # KEY_F11 (87) is in the keyboard's first word too.
    assert list(linux_wayland.find_keyboards(87, devices)) == ["/dev/input/event3"]


@pytest.mark.parametrize(
    ("hotkey", "ptt_keycode", "code"),
    [("auto", 66, 58), ("caps_lock", 66, 58), ("f1", 66, 59), ("f12", 66, 88)],
)
def test_hotkey_uses_kernel_keycodes(hotkey, ptt_keycode, code):
    settings = Settings(hotkey=hotkey, ptt_keycode=ptt_keycode)
    assert linux_wayland.hotkey_code(settings) == code


def test_text_becomes_us_layout_key_presses():
    keys, missing = linux_wayland.keys_for_text("Hi, café — “ok”\n5€")
    assert keys == [
        (35, True),
        (23, False),
        (51, False),
        (57, False),
        (46, False),
        (30, False),
        (33, False),
        (18, False),  # é is typed as e.
        (57, False),
        (12, False),
        (57, False),
        (40, True),
        (24, False),
        (37, False),
        (40, True),
        (57, False),  # The line break is typed as a space.
        (6, False),
    ]
    assert missing == "€"


@pytest.fixture
def gsettings(monkeypatch):
    values = {"xkb-options": "['compose:ralt', 'caps:escape']"}

    def run(action, _schema, key, value=None):
        if action == "get":
            return values[key]
        values[key] = value
        return ""

    monkeypatch.setattr(linux_wayland, "_gsettings", run)
    return values


def test_caps_lock_is_restored_after_dictation(tmp_path, gsettings):
    state_file = tmp_path / "state/xkb-options"
    with linux_wayland.caps_lock_disabled(state_file):
        assert gsettings["xkb-options"] == "['compose:ralt', 'caps:none']"
        assert state_file.read_text() == "['compose:ralt', 'caps:escape']\n"
    assert gsettings["xkb-options"] == "['compose:ralt', 'caps:escape']"
    assert not state_file.exists()


def test_caps_lock_setting_left_by_a_crash_is_restored_next_time(tmp_path, gsettings):
    state_file = tmp_path / "xkb-options"
    state_file.write_text("@as []\n")
    gsettings["xkb-options"] = "['caps:none']"
    with linux_wayland.caps_lock_disabled(state_file):
        pass
    assert gsettings["xkb-options"] == "@as []"


def test_caps_lock_failure_suggests_a_function_key(tmp_path, monkeypatch):
    monkeypatch.setattr(
        linux_wayland,
        "_gsettings",
        Mock(side_effect=subprocess.CalledProcessError(1, "gsettings")),
    )
    with (
        pytest.raises(DesktopUnavailableError, match="function key"),
        linux_wayland.caps_lock_disabled(tmp_path / "xkb-options"),
    ):
        pass


class FakeKeyboard:
    def __init__(self) -> None:
        self.taps: list[tuple[int, bool]] = []
        self.closed = False

    def tap(self, code: int, *, shift: bool) -> None:
        self.taps.append((code, shift))

    def close(self) -> None:
        self.closed = True


class Keyboards:
    """Named pipes stand in for keyboard event devices."""

    def __init__(self, tmp_path: Path, monkeypatch) -> None:
        self.tmp_path = tmp_path
        self.devices: dict[str, str] = {}
        self.writers: dict[str, int] = {}
        monkeypatch.setattr(
            linux_wayland, "find_keyboards", lambda _code: dict(self.devices)
        )

    def connect(self, name: str) -> str:
        path = str(self.tmp_path / name)
        os.mkfifo(path)
        self.writers[path] = os.open(path, os.O_RDWR)
        self.devices[path] = name
        return path

    def press(self, path: str, code: int, value: int = 1) -> None:
        os.write(self.writers[path], EVENT.pack(0, 0, EV_KEY, code, value))

    def release(self, path: str, code: int) -> None:
        self.press(path, code, 0)

    def disconnect(self, path: str) -> None:
        del self.devices[path]
        os.close(self.writers.pop(path))

    def close(self) -> None:
        for fd in self.writers.values():
            os.close(fd)


@pytest.fixture
def wayland(tmp_path, monkeypatch, gsettings):
    keyboards = Keyboards(tmp_path, monkeypatch)
    virtual = FakeKeyboard()
    monkeypatch.setattr(linux_wayland, "VirtualKeyboard", lambda: virtual)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    backend = LinuxWaylandDesktop(Settings())
    monkeypatch.setattr(backend, "check", lambda: [])
    events: list = []
    threads: list[threading.Thread] = []
    changed = threading.Condition()

    def record(*item):
        with changed:
            events.append(item)
            changed.notify_all()

    def wait_for(count):
        with changed:
            assert changed.wait_for(lambda: len(events) >= count, timeout=5), events

    def run():
        try:
            backend.run_hotkey_loop(
                on_press=lambda raw: record("press", raw),
                on_release=lambda: record("release"),
                on_ready=lambda: record("ready", gsettings["xkb-options"]),
            )
        except Exception as error:
            record("error", error)
        finally:
            record("stopped")

    def start():
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        threads.append(thread)
        wait_for(1)
        return thread

    yield type(
        "Wayland",
        (),
        {
            "backend": backend,
            "keyboards": keyboards,
            "virtual": virtual,
            "events": events,
            "wait_for": staticmethod(wait_for),
            "start": staticmethod(start),
            "gsettings": gsettings,
        },
    )
    backend.stop()
    # The listener restores Caps Lock as it stops; let it finish before the fake
    # gsettings is undone, or it changes the real setting.
    for thread in threads:
        thread.join(timeout=5)
        assert not thread.is_alive()
    keyboards.close()


def test_listener_reports_each_press_once_and_restores_caps_lock(wayland):
    laptop = wayland.keyboards.connect("laptop")
    thread = wayland.start()
    keyboards = wayland.keyboards
    keyboards.press(laptop, KEY_CAPSLOCK)
    keyboards.press(laptop, KEY_CAPSLOCK, 2)  # Repeats are ignored.
    keyboards.release(laptop, KEY_CAPSLOCK)
    keyboards.press(laptop, KEY_LEFTSHIFT)
    keyboards.press(laptop, KEY_CAPSLOCK)
    keyboards.release(laptop, KEY_CAPSLOCK)
    wayland.wait_for(5)
    wayland.backend.stop()
    thread.join(timeout=5)

    assert wayland.events == [
        ("ready", "['compose:ralt', 'caps:none']"),
        ("press", False),
        ("release",),
        ("press", True),
        ("release",),
        ("stopped",),
    ]
    assert wayland.gsettings["xkb-options"] == "['compose:ralt', 'caps:escape']"
    assert wayland.virtual.closed


def test_listener_adds_new_keyboards_and_releases_on_disconnect(wayland, monkeypatch):
    monkeypatch.setattr(linux_wayland, "RESCAN_SECONDS", 0)
    laptop = wayland.keyboards.connect("laptop")
    wayland.start()
    usb = wayland.keyboards.connect("usb")
    wayland.keyboards.press(usb, KEY_CAPSLOCK)
    wayland.wait_for(2)
    wayland.keyboards.press(laptop, KEY_CAPSLOCK)  # Another keyboard's press.
    wayland.keyboards.disconnect(usb)
    wayland.wait_for(3)
    assert wayland.events[1:3] == [("press", False), ("release",)]


def test_function_key_leaves_caps_lock_alone(wayland, monkeypatch):
    wayland.backend.code = 67
    wayland.keyboards.connect("laptop")
    wayland.start()
    assert wayland.events[0] == ("ready", "['compose:ralt', 'caps:escape']")


def test_listener_without_readable_keyboards_explains_the_fix(wayland):
    wayland.start()
    wayland.wait_for(2)
    assert "installer" in str(wayland.events[0][1])


def test_typing_waits_for_a_pause_and_stops_on_modifiers(wayland, monkeypatch):
    laptop = wayland.keyboards.connect("laptop")
    wayland.start()
    backend = wayland.backend
    backend._last_key = 0.0
    backend.insert_text("Hi!", None)
    assert wayland.virtual.taps == [(35, True), (23, False), (2, True)]

    wayland.keyboards.press(laptop, 29)  # Ctrl stays held.
    with backend._state:
        assert backend._state.wait_for(lambda: backend._modifiers_held(), timeout=5)
    monkeypatch.setattr(backend, "_wait_for_pause", lambda: None)
    with pytest.raises(DesktopUnavailableError, match="modifier"):
        backend.insert_text("more", None)
    assert len(wayland.virtual.taps) == 3


def test_typing_needs_a_running_listener():
    with pytest.raises(DesktopUnavailableError, match="not running"):
        LinuxWaylandDesktop(Settings()).insert_text("hi", None)


def test_wait_for_pause_gives_up_while_a_key_stays_held(monkeypatch):
    backend = LinuxWaylandDesktop(Settings())
    backend._held = {"laptop": {30}}
    clock = iter(range(0, 100, 5))
    monkeypatch.setattr(
        linux_wayland, "time", SimpleNamespace(monotonic=lambda: next(clock))
    )
    with pytest.raises(DesktopUnavailableError, match="timed out"):
        backend._wait_for_pause()


def test_check_reports_missing_permission_and_layout(tmp_path, monkeypatch):
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setattr(
        linux_wayland, "find_keyboards", lambda _code: {str(tmp_path / "kbd"): "kbd"}
    )
    monkeypatch.setattr(linux_wayland, "UINPUT", tmp_path / "uinput")
    monkeypatch.setattr(linux_wayland, "keyboard_layouts", lambda: ["us", "de"])
    monkeypatch.setattr(linux_wayland.shutil, "which", lambda _name: "/usr/bin/x")
    checks = {item.name: item for item in LinuxWaylandDesktop(Settings()).check()}
    assert not checks["keyboard access"].ok
    assert "installer" in checks["keyboard access"].detail
    assert not checks["virtual keyboard"].ok
    assert not checks["keyboard layout"].ok
    assert "US layout" in checks["keyboard layout"].detail
    assert checks["Caps Lock"].ok


def test_check_outside_gnome_needs_a_function_key(monkeypatch):
    monkeypatch.setattr(linux_wayland, "find_keyboards", lambda _code: {})
    monkeypatch.setattr(linux_wayland, "keyboard_layouts", lambda: None)
    checks = {item.name: item for item in LinuxWaylandDesktop(Settings()).check()}
    assert not checks["Caps Lock"].ok
    assert "function key" in checks["Caps Lock"].detail
    assert not checks["keyboard layout"].required
    function_key = LinuxWaylandDesktop(Settings(hotkey="f9")).check()
    assert "Caps Lock" not in {item.name for item in function_key}


def test_virtual_keyboard_presses_shift_around_the_key(monkeypatch):
    writes = []
    monkeypatch.setattr(
        linux_wayland,
        "os",
        SimpleNamespace(write=lambda _fd, data: writes.append(data)),
    )
    monkeypatch.setattr(linux_wayland, "time", SimpleNamespace(sleep=time.sleep))
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    keyboard = object.__new__(linux_wayland.VirtualKeyboard)
    keyboard.fd = 99
    keyboard.tap(30, shift=True)
    keys = [EVENT.unpack(data)[2:] for data in writes]
    assert [key for key in keys if key[0] == EV_KEY] == [
        (EV_KEY, KEY_LEFTSHIFT, 1),
        (EV_KEY, 30, 1),
        (EV_KEY, 30, 0),
        (EV_KEY, KEY_LEFTSHIFT, 0),
    ]
    assert len(keys) == 8  # Each key change is followed by a sync report.
