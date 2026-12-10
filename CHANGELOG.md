# Changelog

All notable changes to Cap To Talk are documented here. This project follows
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.3.0b6] - 2026-12-10

### Added

- The Linux .deb works on GNOME on Wayland. It adds the installer's udev rule,
  applies it to connected keyboards, and needs `gsettings` to turn Caps Lock off.

### Changed

- On Linux, the install command installs the newest release instead of the
  `main` branch, and reruns update to the newest release. `--version TAG`
  installs a specific release on Linux too.

## [0.3.0b5] - 2026-12-09

### Added

- Linux works on GNOME on Wayland. Cap To Talk reads the dictation key from the
  keyboard, types through a virtual keyboard with the US layout, and turns Caps
  Lock off in GNOME while it runs. The installer adds a udev rule, with sudo,
  that gives the person signed in at the computer access to both. Text goes to
  whichever window has focus.
- `--no-autostart` stops Cap To Talk from starting at login on Linux.

### Changed

- Rerunning the Linux installer keeps Cap To Talk starting at login; before,
  a rerun without `--autostart` turned it off.
- Cap To Talk never presses Enter. Typing a line break pressed Enter, which
  sends a chat message or runs a terminal command, so line breaks are now
  typed as spaces and cleanup writes one paragraph.

## [0.3.0b4] - 2026-12-05

### Changed

- The microphone turns on only after the dictation key has been held for
  `[input].min_hold_seconds`, so an accidental tap no longer switches it on.
  Start speaking when the Recording popup appears.
- The default minimum hold is 0.5 seconds, up from 0.3.
- On Linux, rerunning the installer stops a running Cap To Talk before updating
  and starts it again afterwards, so the update takes effect right away.

## [0.3.0b3] - 2026-12-05

### Changed

- A dictation-key press shorter than 0.3 seconds is ignored as accidental, with
  no popup or "Recording too short" warning. Speech during the hold is still
  recorded. Change it with `[input].min_hold_seconds`.

## [0.3.0b2] - 2026-10-26

### Added

- The desktop app shows dictation status in a bottom-right popup, like the
  Linux launcher. On macOS it never takes focus from the window you are
  dictating into, and stays visible over other apps, full-screen apps, and Spaces.
- The installer asks which setup to use: local models in three sizes, local
  speech recognition with Claude cleanup, OpenAI `gpt-audio-1.5`, or none yet.
  It downloads only what the setup needs and offers to save the API key to the
  system credential store. `--setup` and `--size` choose without asking.
- `cap-to-talk --save-key SECTION`, and the same option on the desktop app,
  save an API key read from standard input.

### Changed

- On macOS, the installer runs Ollama's command-line build as a login service
  instead of installing Ollama.app, which asks for an administrator password
  on first launch.
- Anthropic cleanup requests use low effort, keeping a short rewrite fast.
- `keyring` is a core dependency, so command-line installs can save keys.
- `--setup later` replaces `--skip-local-services`.
- One `install.sh` installs, updates, and uninstalls on both Linux and macOS,
  run with the same curl command. It replaces `install-macos.sh`, `uninstall.sh`,
  and `scripts/install-user.sh`; uninstall is now `install.sh --uninstall`.
- Run from a download on Linux, the installer keeps its copy in
  `~/.local/share/cap-to-talk`. Linux installs add an applications-menu launcher.
- The installer no longer migrates Caps Talk-era files, commands, and services.
- Simplified the README.

## [0.3.0b1] - 2026-10-26

### Added

- macOS installer command that installs the app, OpenASR with a login service,
  Ollama, the local models, and default vocabulary files. It also updates and
  uninstalls.
- Caps Lock dictation on macOS, remapped to F18 while dictation runs and
  restored afterward. Starting dictation requests Accessibility and Input
  Monitoring access when missing.
- Desktop settings and tray/menu-bar controls, microphone selection and local
  recording checks, provider setup, and explicit credential-store selection.
- API-key storage in the native OS credential store, scoped to each endpoint
  origin. Settings writes preserve comments and reject stale edits.
- PyInstaller bundles, Linux .deb and Windows installer recipes, Mac disk images,
  signing/notarization hooks, checksums, and a four-platform draft-release workflow.
- Experimental native Windows and macOS adapters with shortcut handling,
  permission diagnostics, window targeting, Unicode insertion, and shared lifecycle
  tests. Real desktop validation is still pending.
- Configurable `input.hotkey`: Caps Lock (the default) or F1–F12 on every
  platform. Shift selects raw transcription.
- Platform configuration directories and OS-specific dependencies. CI includes
  shared tests and native SDK smoke tests on macOS and Windows.
- Common desktop interface with a Linux/X11 adapter. Microphone streams and
  captured window references are released after errors and aborted recordings.
- Clear errors for unavailable desktop integrations and shortcut conflicts;
  X11 keyboard resources are released on startup and callback failures.
- Optional single-model dictation: one audio request returns cleaned text, with
  verbatim instructions for Shift + the dictation key. Supports OpenAI audio models and
  compatible endpoints, with separate configuration and active-provider checks.
- Independent transcription and cleanup provider configuration, including OpenAI,
  compatible endpoints, Anthropic cleanup, and an option to disable cleanup.
- Per-provider models, endpoints, timeouts, vocabulary controls, and API-key
  environment variables while preserving OpenASR/Ollama defaults and legacy settings.
- Provider-aware diagnostics and startup, with optional cleanup failures reported
  as warnings, and `--skip-local-services` for installations using existing services.

### Changed

- Tag builds publish unsigned installers when no signing accounts are configured.
- The macOS shortcut listener resumes after macOS disables a slow event tap
  instead of stopping dictation.
- Prepare WAV uploads in memory so quitting during a request leaves no temporary
  recording file. Stopping dictation prevents late provider results from being inserted.
- Bumped the development version to 0.3.0b1 for the desktop beta.
- Restore the Linux shortcut's previous key-repeat setting when the listener exits.
- Restored the project name, package, commands, paths, and brand assets to
  Cap To Talk while preserving automatic migration from Caps Talk installations.
- Made on-demand installation the default and added an explicit `--autostart`
  installer flag for starting Cap To Talk at desktop login.
- Expanded the example hotword and master glossary files with the complete
  technical vocabulary set.

## [0.2.0] - 2026-09-26

### Changed

- Renamed the project to Caps Talk, including the repository, package,
  commands, configuration paths, services, and brand assets.
- Added automatic configuration migration plus compatibility aliases for the
  previous command and environment-variable names.

## [0.1.0] - 2026-09-26

### Added

- Caps Lock push-to-talk recording on Linux/X11.
- Local transcription through OpenASR and optional cleanup through Ollama.
- Raw transcription mode with Shift + Caps Lock.
- Personal recognition hints and context-aware spelling glossary.
- Guided installer, desktop autostart, health checker, and safe uninstaller.
- TOML and environment-variable configuration.
- Privacy-conscious logging and immediate temporary-audio cleanup.
- Automated tests, linting, dependency auditing, and CodeQL analysis.

[Unreleased]: https://github.com/farrantch/cap-to-talk/compare/v0.3.0b6...HEAD
[0.3.0b6]: https://github.com/farrantch/cap-to-talk/compare/v0.3.0b5...v0.3.0b6
[0.3.0b5]: https://github.com/farrantch/cap-to-talk/compare/v0.3.0b4...v0.3.0b5
[0.3.0b4]: https://github.com/farrantch/cap-to-talk/compare/v0.3.0b3...v0.3.0b4
[0.3.0b3]: https://github.com/farrantch/cap-to-talk/compare/v0.3.0b2...v0.3.0b3
[0.3.0b2]: https://github.com/farrantch/cap-to-talk/compare/v0.3.0b1...v0.3.0b2
[0.3.0b1]: https://github.com/farrantch/cap-to-talk/compare/v0.2.0...v0.3.0b1
[0.2.0]: https://github.com/farrantch/cap-to-talk/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/farrantch/cap-to-talk/releases/tag/v0.1.0
