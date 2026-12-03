# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Per-stage and per-LLM-call timing in the server log, and `scripts/benchmark_pipeline.py` with a goal list for measuring latency and memory per pipeline stage.

### Changed

- Scripts in `orchestration/scripts/` are grouped into `models/` (download and verify), `benchmarks/` and `probes/`. The `make` targets are unchanged; if you run a script by path, use the new path. `calibrate.py` and `voice_demo.py` stay where they were.
- Code defaults for `LOKI_N_CTX` (8192), `LOKI_N_BATCH` (512) and `LOKI_MLOCK` (on) now match `.env.example`. Previously they were 2048, 256 and off, so a server started without a `.env` ran a different configuration from the documented one.
- `orchestration/README.md` now shows `LOKI_CHAT_FORMAT=auto`; the loader ignores `gemma` and logs a warning, so the embedded template is used either way.

### Fixed

- `scripts/calibrate.py` and `mapper_tools.py` now share `orchestration/data/calibration.json`, so a saved calibration takes effect. A `calibration.json` left next to the script by an earlier run is not read; run the script again.

## [0.1.0] - 2026-11-09

First public release.

### Added

- LangGraph orchestration server with an HTTP API (`/assist`, `/health`, voice session endpoints).
- Agent loop: plan, skill/route, observe, reason, act, reflect, finish.
- 15 built-in skills with 68 intents (Mail, Calendar, Notes, Reminders, Finder, File Organizer, Documents, Shortcuts, Spotify, Music, Messages, Contacts, Meetings, System Control, Web Search), plus skills generated at runtime from application AppleScript dictionaries.
- Accessibility-tree observation through batched `HIServices` calls and the Chrome DevTools Protocol, with OCR fallback.
- Local LLM inference through `llama-cpp-python` (grammar-constrained JSON actions, prompt caching, prompt-lookup speculative decoding) with an optional `mlx-lm` backend.
- Embedding-based ranking of interface elements and optional prompt compression with LLMLingua.
- Streaming speech-to-text with Moonshine and text-to-speech with Kokoro-82M (4-bit MLX), with the macOS `say` command as a fallback. Model files are verified against checksums in `orchestration/model-manifests/`.
- Login playbook recording and replay, with passwords stored in the macOS Keychain.
- Native macOS SwiftUI app: floating orb, text bar, global shortcuts, Settings window, VoiceOver announcements, launch at login, and a packaged `Loki.app` (`make app`).
- Makefile targets for setup, model download and verification, and running the server and app.

### Known issues

- `scripts/calibrate.py` and `mapper_tools.py` use different `calibration.json` locations.
- The Swift interface has no automated tests.
- macOS only.
