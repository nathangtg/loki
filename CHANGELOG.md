# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- (2026-12-23) Persistent native Swift macOS bridge **`LokiMacBridge`** (`interface/loki-macos/Sources/LokiMacBridge/`) with `AXEngine`, `CaptureAndOCREngine`, and `InputEngine`, wired into `Package.swift`, `bundle.sh`, `ManagedBackend.swift` (`LOKI_MAC_BRIDGE_BIN`), and `Makefile`. Paired with the Python stdio JSONL client `orchestration/src/tools/utils/mac_bridge.py` (`LOKI_MAC_BRIDGE=0` kill switch for legacy PyObjC fallback) and shared pure locator logic in `LokiOrbCore/AXLocatorLogic.swift` (with `AXLocatorChecks.swift` and `tests/tools/test_mac_bridge.py`).
- (2026-12-23) Native click-accuracy helpers in `LokiMacBridge`: `ax.hit_test_snap` (`AXUIElementCopyElementAtPosition` with 5-point cross probe and parent climb) and live `kCGWindowBounds` drift/resize checking in `input.click` (`capture_bounds`).
- (2026-12-23) `MIGRATION_PLANNING.md`, `CLICK_ACCURACY_RESEARCH.md` (verified against local macOS SDK headers and arXiv benchmarks), and 2026-12-23 Before/After `LokiMacBridge` measurements in `BENCHMARKS.md`.
- (2026-12-20) In-app **Settings → Models** selector in `LokiOrb` and live model-management endpoints (`/models`, `/models/select`, `/models/ollama/pull`, `/models/hf/inspect`, `/models/hf/download`) supporting local Ollama models (with pull progress and cancel), local `.gguf` / MLX file browsing, and resumable SHA-256-verified Hugging Face GGUF downloads with gated-repo handling and strict-offline enforcement.
- (2026-12-20) Expanded GitHub Pages static documentation site (`site/`) with dark-paper mode toggle, `install.html` (setup paths + interactive model/disk planner), `architecture.html` (interactive Apple Silicon floorplan, click-to-inspect hardware blocks, command route tracer, and Gemma 4 E2B KV/logits equations), `integrity.html` (academic integrity pledge, originality scope, and AI attribution), and `legal.html` (searchable third-party dependency ledger across Python, Swift, Rust, fonts, and models).
- (2026-12-19) `LOKI_MEMORY_PROFILE` memory profile (`8gb` / `standard` / `auto`; auto-selects `8gb` on Macs with ≤ 8 GB RAM), reported in startup logs and `/ready`. The 8 GB profile disables mlock, vision (`LOKI_MMPROJ_PATH`), prompt compression and the torch embedding backend, uses `n_batch=256`, and caps the MLX cache.
- (2026-12-19) llama.cpp `EmbeddingGemma` GGUF embedding backend with a pinned manifest and `make embeddings-gguf` (no torch; ~335 MB footprint, 0.99 top-10 agreement with sentence-transformers).
- (2026-12-19) `orchestration/scripts/benchmarks/memory_budget.py` for combined server + LokiOrb footprint sampling, `src/runtime_memory.py` `phys_footprint` helpers, footprint reporting in `benchmark_pipeline.py`, and `BENCHMARKS.md` for measured results.
- (2026-12-19) One inference lock around model calls; LokiOrb stops screen capture when the server refuses frames.
- (2026-12-17) Deterministic `SafetyGate` (`orchestration/src/graph/safety_gate.py`) blocking macOS session shortcuts (`Control+Cmd+Q`, `Cmd+Shift+Q`, `Cmd+Option+Esc`) and destructive shell payloads, and requiring user confirmation for close/quit shortcuts (`Cmd+Q`/`Cmd+W`), multi-line typing, risky click targets, and destructive `AXSheet`/`AXDialog` actions.
- (2026-12-17) Native Quartz `CGEventPoster` (`orchestration/src/tools/utils/cgevent_poster.py`) with `LOKI_EVENT_TAG` stamping, **Background** mode (`AX` + `CGEventPostToPid` with WindowServer fields 91/92, Unicode typing, and verified `AXSelectedTextRange` `Cmd+A`), **Drive** mode (HID events with front-to-back window-occlusion checking), `HeldState` release on abort, and Carbon `UCKeyTranslate` keyboard-layout-aware shortcut resolution.
- (2026-12-17) Global Double-Esc emergency kill switch and human-takeover `InputArbiter` (`KillSwitchTap`, `KillSwitchDetector`, `InputArbiter`) wired to `POST /cancel` on the orchestration server.
- (2026-12-17) macOS 14+ `ScreenCaptureKit` service (`ScreenCaptureService`, `FrameGeometry`, `FrameGate`, `FrameHistory`, `SecureFieldRedactor`) with fail-closed password-field blackout, `POST /screen/frame` in-memory `ScreenFrameBuffer`, and optional `LOKI_VISION_FALLBACK=1` observation attachment.
- (2026-12-17) Native macOS SwiftUI overhaul: Liquid Glass orb (`BubbleView`/`BubbleRenderer`), interactive menu-bar popover (`MenuBarPopoverView`), live `On-Device` / `Offline • Local` network badge (`NetworkStatusMonitor`), one-click `Background`/`Drive` mode switcher, interactive `SafetyConfirmPill` (Allow/Cancel), first-run permissions & server health onboarding (`OnboardingView`), click-through target highlight overlay (`ActionOverlayController`), and `LokiOrbChecks` core safety/geometry checks.
- (2026-12-17) Instant `set_wifi` skill intent in `system_control_skill.py` (`"Turn off Wi-Fi"` / `"Turn on Wi-Fi"` via `networksetup`), `make app-stable` persistent local code-signing identity (`local-identity.sh`), `make quickstart` one-command setup, and `scripts/make_demo_gif.sh` for generating offline demo GIFs.
- (2026-12-06) `orchestration/scripts/demo_research_notes.py` with 5 autonomous search, read, and Apple Notes demo workflows, plus `orchestration/scripts/demo_autonomous.py` and benchmarking scripts (`baseline_cloud_vlm.py`, `baseline_rpa.py`, `benchmark_models.py`, `evaluate_thesis_ablation.py`).
- (2026-12-06) `publiccode.yml` metadata descriptor for EU and public-code catalog discoverability.
- (2026-12-05) Adaptive UI-action speculative cascade from STT to GUI control.
- (2026-12-05) Lazy-loaded embeddings with Matryoshka Representation Learning (MRL) truncation and an optional ONNX backend, plus grammar-constrained decoding for LFM and MLX LFM architecture tests.
- (2026-12-03) `ARCHITECTURE.md` documenting request flow, module map, and how to add a skill.
- (2026-12-03) Per-stage and per-LLM-call timing in the server log, and `scripts/benchmarks/benchmark_pipeline.py` with `benchmark_goals.json` for measuring latency and memory per pipeline stage.
- (2026-12-03) Linux CI workflow and environment-bound test markers, mirroring `src/` structure in `tests/`.
- (2026-11-25) Wake-word UI, native macOS ASR wake-word detection, and shortcut-based activity support.

### Changed

- (2026-12-23) Delegated `ax_locator.py`, `window_capture.py`, `ocr.py`, `cgevent_poster.py`, `readiness.py`, and `instant.py` to `LokiMacBridge`, eliminating PyObjC and `pyautogui` imports from the default macOS hot path and reducing combined `phys_footprint` deltas: **-57.9 MB (-95.7%)** on AX/AppKit PID lookup (cold start 140.8 ms → 7.2 ms), **-280.8 MB (-78.7%)** on Vision OCR (+0.0 MB in Python, warm 81.5 ms → 64.4 ms, exact text parity), **-58.8 MB (-94.1%)** on `CGEvent` window listing (p95 4.506 ms → 1.623 ms), and **-61.0 MB (-95.3%)** on `/ready` (`readiness.py`). Legacy Python/PyObjC fallbacks remain available via `LOKI_MAC_BRIDGE=0`.
- (2026-12-23) Simplified and deduplicated `interface/loki-macos` (~300 net lines removed): consolidated `OrchestrationClient` HTTP/JSON helpers and reused a single `JSONEncoder`/`JSONDecoder`; extracted reusable components in `ModelsSettingsTab` and `ModelsViewModel` (`ModelCard`, `SelectableModelRow`, `DownloadProgressCard`, `switchModel`, `pollJob`, `choosePath`); added shared `StatusPill` and `LokiDesign.Colors.glassMaterial(reduceTransparency:)` helpers; cleaned up unused `BubbleStyle` slots, dead tokens, and `LokiController` wake-retry teardown; and removed unused `ActionOverlayController.swift`.
- (2026-12-19) Torch removed from the default install: `misaki[en]` replaced with `misaki` plus pinned `espeakng-loader`, `num2words`, `phonemizer-fork` and `spacy`, and `sentence-transformers` + `llmlingua` moved to the optional `torch-extras` group. Run `make setup-full` to install the torch embedding backend and LLMLingua; `make setup` stays torch-free (~146 MB less Kokoro footprint, ~0.5 GB less disk).
- (2026-12-19) llama-cpp prompt cache now defaults to `0` (off) instead of `512` MB; `.env.example` updated with mlock and prompt-cache guidance. This removes the ~250 MB per-call logits-copy growth measured in `BENCHMARKS.md`.
- (2026-12-17) Hardened Accessibility observation and execution (`ax_locator.py`, `observe.py`, `macui_tools.py`): per-app `AXUIElementSetMessagingTimeout` (0.12s), `AXSecureTextField` value masking, transient-layer prioritization (`AXMenu`, `AXPopover`, `AXSheet`, `AXDialog`), pre-action `verify_ax_node_fresh` staleness checks, and `AXSelectedText` insertion with 200ms settling poll.
- (2026-12-17) Refined SwiftUI design system (`LokiDesign.swift`, `ExpandedCardView.swift`, `BubbleView.swift`) to a neutral monochrome Liquid Glass aesthetic, removing purple/blue gradients.
- (2026-12-17) Overhauled `README.md` with local-first positioning, comparison table, native macOS latency benchmarks, and `make quickstart` instructions.
- (2026-12-05) Separated and modularized the inference engine (`llama.cpp` / `mlx`) and optimized inference configuration.
- (2026-12-05) Disabled OCR fallback in the observation pipeline.
- (2026-12-03) Refactored runner, knowledge modules (`src/knowledge`), skill intent matchers, agent module naming, and node/prompt helpers for readability and cycle-free imports.
- (2026-12-03) Scripts in `orchestration/scripts/` are grouped into `models/` (download and verify), `benchmarks/` and `probes/`. The `make` targets are unchanged; if you run a script by path, use the new path. `calibrate.py` and `voice_demo.py` stay where they were.
- (2026-12-03) Code defaults for `LOKI_N_CTX` (8192), `LOKI_N_BATCH` (512) and `LOKI_MLOCK` (on) now match `.env.example`. Previously they were 2048, 256 and off, so a server started without a `.env` ran a different configuration from the documented one.
- (2026-12-03) `orchestration/README.md` now shows `LOKI_CHAT_FORMAT=auto`; the loader ignores `gemma` and logs a warning, so the embedded template is used either way.
- (2026-12-03) Documented resident models, 4.6 GB peak memory measurement, and the Mac/settings used in `README.md`.

### Fixed

- (2026-12-17) Fixed `window_capture.py` `downscale_to_logical` scaling on mixed-DPI multi-display and non-fullscreen windows, and added `redact_secure_fields` password blackout.
- (2026-12-17) Fixed `make interface` and `make dev` failing with `multiple executable products available` by targeting `swift run LokiOrb` explicitly.
- (2026-12-17) Fixed expanded chat open/close transition glitches by resizing `FloatingOrbPanel` synchronously before expanding and removing `.matchedGeometryEffect` across window resizes.
- (2026-12-17) Fixed Linux CI test compatibility in `test_pipeline_components.py` and `test_reason_finish.py` after `_format_locator_elements` and `CGEventPoster` updates.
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
