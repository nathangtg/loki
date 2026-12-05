# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- (2026-12-06) `orchestration/scripts/demo_research_notes.py` with 5 autonomous search, read, and Apple Notes demo workflows, plus `orchestration/scripts/demo_autonomous.py` and benchmarking scripts (`baseline_cloud_vlm.py`, `baseline_rpa.py`, `benchmark_models.py`, `evaluate_thesis_ablation.py`).
- (2026-12-06) `publiccode.yml` metadata descriptor for EU and public-code catalog discoverability.
- (2026-12-05) Adaptive UI-action speculative cascade from STT to GUI control.
- (2026-12-05) Lazy-loaded embeddings with Matryoshka Representation Learning (MRL) truncation and an optional ONNX backend, plus grammar-constrained decoding for LFM and MLX LFM architecture tests.
- (2026-12-03) `ARCHITECTURE.md` documenting request flow, module map, and how to add a skill.
- (2026-12-03) Per-stage and per-LLM-call timing in the server log, and `scripts/benchmarks/benchmark_pipeline.py` with `benchmark_goals.json` for measuring latency and memory per pipeline stage.
- (2026-12-03) Linux CI workflow and environment-bound test markers, mirroring `src/` structure in `tests/`.
- (2026-11-25) Wake-word UI, native macOS ASR wake-word detection, and shortcut-based activity support.

### Changed

- (2026-12-05) Separated and modularized the inference engine (`llama.cpp` / `mlx`) and optimized inference configuration.
- (2026-12-05) Disabled OCR fallback in the observation pipeline.
- (2026-12-03) Refactored runner, knowledge modules (`src/knowledge`), skill intent matchers, agent module naming, and node/prompt helpers for readability and cycle-free imports.
- (2026-12-03) Scripts in `orchestration/scripts/` are grouped into `models/` (download and verify), `benchmarks/` and `probes/`. The `make` targets are unchanged; if you run a script by path, use the new path. `calibrate.py` and `voice_demo.py` stay where they were.
- (2026-12-03) Code defaults for `LOKI_N_CTX` (8192), `LOKI_N_BATCH` (512) and `LOKI_MLOCK` (on) now match `.env.example`. Previously they were 2048, 256 and off, so a server started without a `.env` ran a different configuration from the documented one.
- (2026-12-03) `orchestration/README.md` now shows `LOKI_CHAT_FORMAT=auto`; the loader ignores `gemma` and logs a warning, so the embedded template is used either way.
- (2026-12-03) Documented resident models, 4.6 GB peak memory measurement, and the Mac/settings used in `README.md`.

### Fixed

- (2026-12-05) Calendar capability handling for error `21171` from AppleScript/AXScript, plus Ruff lint and MLX constraint fixes.
- (2026-12-03) Spotify generic query handling.
- (2026-12-03) `scripts/calibrate.py` and `mapper_tools.py` now share `orchestration/data/calibration.json`, so a saved calibration takes effect. A `calibration.json` left next to the script by an earlier run is not read; run the script again.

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

### Fixed

- (2026-11-09) About panel help link updated to point at `main`.

### Known issues

- `scripts/calibrate.py` and `mapper_tools.py` use different `calibration.json` locations.
- The Swift interface has no automated tests.
- macOS only.
