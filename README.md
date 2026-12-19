<div align="center">

<img src="assets/loki.svg" alt="LOKI logo" width="140" />

# LOKI

**Local Orchestration Kernel Interface**

**A 100% local macOS voice & UI agent that runs in 4.6 GB RAM — works in Airplane Mode, $0/month, ~7 ms native Accessibility control.**

<p>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache%202.0-blue" alt="License: Apache 2.0" /></a>
  <img src="https://img.shields.io/badge/macOS-13%2B-black?logo=apple" alt="macOS 13+" />
  <img src="https://img.shields.io/badge/100%25%20Local-Works%20Offline-2ea44f" alt="100% Local" />
  <img src="https://img.shields.io/badge/RAM-~4.6%20GB-informational" alt="~4.6 GB RAM" />
</p>

</div>

<!-- Drop your 15-second "Wi-Fi OFF" demo GIF at assets/demo-offline.gif and uncomment:
<p align="center">
  <img src="assets/demo-offline.gif" alt="LOKI operating macOS apps with Wi-Fi turned off" width="640" />
</p>
-->

LOKI is a local, voice- and text-driven assistant that operates macOS applications directly on your Mac. Every piece of the stack — language model (**Gemma 4 E2B**), streaming speech recognition (**Moonshine**), speech synthesis (**Kokoro / macOS speech**), and UI element ranking (**EmbeddingGemma**) — runs **100% on-device**. No API keys, no cloud screenshots, no monthly subscription.

Instead of streaming continuous video of your screen to a remote VLM, LOKI takes a **native macOS-first architecture**: deterministic AppleScript/Shortcuts skills and recorded macros first, a **~7 ms live Accessibility tree** with **Background execution** (`AX` + `CGEventPostToPid`) second, and optional on-demand **`ScreenCaptureKit` Vision fallback** with fail-closed password redaction only when an app's Accessibility tree is sparse.

---

## Why LOKI? (Local-First vs. Cloud Screen Agents)

LOKI began as a Final Year Project at Sunway University, Malaysia — built from the start around a single thesis: **a Mac assistant should never have to stream your screen or voice to a cloud API just to click a button or schedule a meeting.**

| | **LOKI** | **Freefall** | **OpenAI Skydive** |
| :--- | :--- | :--- | :--- |
| **Open source** | **Yes (Apache 2.0)** | Yes (MIT) | No |
| **Offline after setup** | **Local inference and speech; strict offline profile** | Local planners and on-device speech can be configured | No (cloud only) |
| **Cost** | **$0 forever** | Model API usage | $100+/mo (ChatGPT Pro) |
| **Primary control layer** | **Native Skills / AppleScript + 7 ms AX Tree** (Vision fallback) | Cloud VLM screen stream + AX | Cloud VLM screen stream |
| **Memory footprint** | **~4.6 GB unified RAM** (LLM + STT + TTS + Embeddings) | Thin client + cloud APIs | Cloud |
| **Pointer & focus** | **Background mode default** (`AX` + `CGEventPostToPid`), optional Drive mode | Background / Drive / Guide | Drive |
| **Safety** | Double-Esc kill switch, human takeover, 1 µs deterministic SafetyGate, password blackout | Double-Esc, human takeover, SafetyGate, password blackout | Managed by OpenAI |

---

## Native macOS Operations & Safety

LOKI is engineered around real macOS edge cases so it stays fast, predictable, and out of your way:

- **Background mode by default (`LOKI_EXECUTION_MODE=background`)**: Operates apps via Accessibility (`AXPress`, `AXFocused`, `AXSelectedText` with 200 ms Electron/Chromium settling, verified `Cmd+A` via `AXSelectedTextRange`) and falls back to `CGEventPostToPid` with WindowServer routing fields (`91`/`92`) and Unicode typing (`CGEventKeyboardSetUnicodeString`). Your real mouse pointer and active window stay untouched.
- **Drive mode (`LOKI_EXECUTION_MODE=drive`)**: Uses real HID events (`kCGHIDEventTap`) with front-to-back `CGWindowListCopyWindowInfo` occlusion checking (refuses clicks if another app's window covers the target) and **human-takeover detection** (`InputArbiter` with `standard`, `sensitive`, and `assistive` pointer tolerances).
- **Global Double-Esc kill switch**: A listen-only `CGEventTap` (`KillSwitchTap`) watches for Esc pressed twice within 1.0 s in every mode, immediately halting speech, releasing any held keys/mouse buttons, and aborting the active run via `POST /cancel`.
- **Deterministic SafetyGate (1 µs)**:
  - **Hard-denies** macOS session chords (`Control+Cmd+Q`, `Cmd+Shift+Q`, `Cmd+Option+Esc`) and destructive shell payloads (`rm -rf`, `sudo`, `curl | sh`, `diskutil erase`, `csrutil disable`).
  - **Confirms** before `Cmd+Q`/`Cmd+W`, multi-line typing, risky click targets (`Send`, `Delete`, `Pay`, `Submit`), and buttons inside destructive `AXSheet`/`AXDialog` sheets (while allowing `Cancel`/`Dismiss`).
- **Accessibility & Vision hardening**: Per-app `AXUIElementSetMessagingTimeout` (0.12 s), transient-layer prioritization (`AXMenu`, `AXPopover`, `AXSheet`, `AXDialog` listed first), pre-action staleness verification (`verify_ax_node_fresh`), `AXSecureTextField` value masking, keyboard-layout-aware shortcut resolution (`UCKeyTranslate`), and optional macOS 14+ `ScreenCaptureKit` Vision fallback (`LOKI_VISION_FALLBACK=1`) with fail-closed password-field blackout.
- **Stable local code signing (`make app-stable`)**: Signs `Loki.app` with a persistent self-signed local keychain identity so developer rebuilds keep macOS Accessibility, Screen Recording, Microphone, and Input Monitoring grants intact.

---

## Measured Native macOS Latency

Measured locally on Apple Silicon (M4, macOS, no network, no cloud APIs):

| Native Operation | p50 (ms) | p95 (ms) | What It Does |
| :--- | ---: | ---: | :--- |
| `SafetyGate` (click / dialog / shell / chord) | **0.001** | 0.001 | Deterministic allow / confirm / deny check |
| `ScreenFrameBuffer` (`push` / `is_stale`) | **0.001** | 0.002 | In-memory frame ring buffer & 48 px spatial staleness |
| `AX`: `_format_locator_elements` (200 nodes) | **0.114** | 0.121 | Transient-layer prioritization & snapshot indexing |
| `Live AX`: `verify_ax_node_fresh` | **0.234** | 0.244 | Pre-action role / enabled / frame drift verification |
| `Quartz`: `list_on_screen_windows` | **0.316** | 0.358 | WindowServer z-order & occlusion stack |
| `Live AX`: `build_locator_tree` | **6.839** | 6.982 | Full live Accessibility tree snapshot |

Total pre-action safety + staleness + Quartz window lookup overhead is **~0.55 ms** per action.

---

## What It Can Do

Speak (`⌘⇧V`) or type (`⌘⇧Space`) a request. LOKI routes to 15 built-in skills (68 intents) when one fits, auto-generates skills for other scriptable apps from their `.sdef` dictionaries, replays learned Accessibility-path macros in 0 LLM turns, and falls back to the native UI loop for everything else:

| Area | Say or Type | What Happens |
| :-- | :-- | :-- |
| **Screen** | "What is open on my Safari right now?" | Reads the active page and open tabs. |
| **Web** | "Search up cats on Safari" | Opens results in Safari. |
| **Mail** | "How many unread emails do I have?" | Reads the unread count. |
| **Mail** | "Draft an email to sam@example.com with the subject Friday and the body See you at 3pm" | Opens an unsent draft for review. |
| **Calendar** | "Check my Calendar for a free 30 minute slot tomorrow" | Finds the first open slot. |
| **Calendar** | "Schedule a meeting called Project Sync tomorrow at 3pm" | Creates a one-hour event. |
| **Reminders** | "Remind me in Reminders to call mom tomorrow at 9am" | Adds a reminder with a due time. |
| **Notes** | "Create a note in Notes called Groceries with milk and eggs" | Creates the note. |
| **Files** | "Show me a plan to organize my Downloads folder, but don't move anything" | Proposes a move plan without touching files. |
| **Contacts** | "What is Sam's email in Contacts?" | Reads the address. |
| **Music** | "What song is playing on Spotify?" | Reads the current track (also pause/next/previous for Spotify & Apple Music). |
| **System** | "Set my Mac's volume to 20 percent" | Sets output volume (also mute, Wi-Fi, clipboard, System Settings). |
| **Shortcuts** | "Run the shortcut named Good Morning" | Runs that Apple Shortcut. |
| **Documents** | "Read the PDF called resume" | Extracts and summarizes the PDF text. |

**Tips for small local models:** Name the app explicitly ("in Reminders", "in Notes"), use exact titles for notes/Shortcuts, and say `"12pm"` instead of `"noon"`.

---

## How It Works

```text
SwiftUI Orb (LokiOrb)  ──HTTP/JSON──▶  Python Brain (127.0.0.1:9820)
  • Voice (⌘⇧V) / Text (⌘⇧Space)        • Macro & Login Playbook Replay (0 LLM turns)
  • Double-Esc KillSwitchTap            • LangGraph: skill → plan → route → observe → reason → act → reflect → finish
  • Human-Takeover InputArbiter         • 15 Native Skills (68 intents) + .sdef AppleScript builder
  • ScreenCaptureKit + Password Mask    • Gemma 4 E2B (GBNF-constrained JSON) + EmbeddingGemma ranking
```

See [ARCHITECTURE.md](ARCHITECTURE.md) for the full module map, HTTP API, and how to add a skill.

---

## Quick Start

**Requirements:** macOS 13+ (macOS 14+ for `ScreenCaptureKit` Vision fallback), Apple Silicon recommended, [`uv`](https://docs.astral.sh/uv/), Python 3.12, Xcode Command Line Tools (`xcode-select --install`), and ~5 GB disk space.

```bash
git clone https://github.com/nathangtg/loki.git && cd loki
make quickstart   # installs deps, downloads Gemma 4 E2B + STT/TTS, auto-configures .env
make dev          # starts the local server, waits for /health, launches the macOS app
```

- **Optional, recommended (`make embeddings`):** UI element ranking uses EmbeddingGemma-300M (gated on Hugging Face: accept terms at https://huggingface.co/google/embeddinggemma-300m and run `make login`). Without it, LOKI still runs offline with keyword-based ranking.
- **Optional torch extras (`make setup-full`):** the sentence-transformers embedding fallback and LLMLingua prompt compression are not installed by default. Run `make setup-full` to add the `torch-extras` group (pulls in torch); the default `make setup`/`make quickstart` stays torch-free.
- **Persistent macOS permissions across rebuilds:** Run `make app-stable` to build `Loki.app` signed with a persistent local keychain identity so Accessibility, Screen Recording, and Microphone permissions survive rebuilds.
- **Hotkeys:** Press **⌘⇧V** to speak, **⌘⇧Space** to type, or **Esc twice** within 1 second to stop everything.

**Strict offline:** After asset setup, use `LOKI_OFFLINE_STRICT=1 UV_OFFLINE=1 make dev`. This profile verifies the local Gemma GGUF, uses local speech and lexical ranking, and allows local chat, app inventory, read-only Accessibility, and system volume/mute skills. It blocks web tools, general app automation, shortcuts, playbook replay, and image frame ingestion rather than delegating to apps that could use the network. See [strict offline setup](orchestration/README.md#strict-offline-runtime).

---

## Memory Footprint

Four models stay resident in one local Python process by default (~**4.6 GB** peak measured on an M4 Mac with 16 GB RAM):

| Model | Role | Runtime |
| :-- | :-- | :-- |
| **Gemma 4 E2B** (`Q4_K_M` + `mmproj`) | Planning, routing, UI actions, optional vision | llama.cpp on Metal |
| **Moonshine Tiny + Small Streaming** | Draft + verifier speech-to-text | ONNX on CPU |
| **EmbeddingGemma-300M** | UI element ranking & local Qdrant retrieval | llama.cpp GGUF (`make embeddings-gguf`) or sentence-transformers |

Kokoro TTS (`LOKI_TTS_BACKEND=kokoro`), LLMLingua prompt compression (`LOKI_PROMPT_COMPRESSION=1`), the sentence-transformers embedding fallback (`LOKI_EMBED_MODEL`), and a draft LLM (`LOKI_SPECULATIVE_MODE=draft_model`) are opt-in; LLMLingua and the torch embedding fallback need `make setup-full`.

---

## Configuration

All settings live in `.env` at the repository root (see `.env.example`):

| Variable | Default | Purpose |
| :-- | :-- | :-- |
| `LOKI_MODEL_PATH`, `LOKI_MMPROJ_PATH` | *(set by `make quickstart`)* | Local GGUF model and multimodal projector. |
| `LOKI_EXECUTION_MODE` | `background` | `background` (`AX` + `CGEventPostToPid`, pointer untouched) or `drive` (real HID events + occlusion check). |
| `LOKI_SAFETY_CONFIRMATIONS` | `1` | Ask before irreversible UI actions (`0` turns off confirmations except hard-denies & `Cmd+Q`/`Cmd+W`). |
| `LOKI_VISION_FALLBACK` | `0` | Set `1` to attach redacted `ScreenCaptureKit` frames when AX trees are sparse or unchanged. |
| `LOKI_LLM_BACKEND` | `llamacpp` | `llamacpp` or `mlx` (`mlx-lm` optional). |
| `LOKI_TTS_BACKEND` | `system` | `system` (macOS `say`) or `kokoro` (Kokoro-82M 4-bit MLX). |
| `LOKI_MEMORY_PROFILE` | `auto` | `auto` picks `8gb` on Macs with ≤ 8 GB RAM, else `standard`. `8gb` disables mlock, vision (`LOKI_MMPROJ_PATH`), LLMLingua and the torch embedding backend, uses `n_batch=256`, and caps the MLX cache. |
| `LOKI_MLOCK` | `1` (`0` on `8gb`) | Keeps weights pinned in RAM. |
| `LOKI_PROMPT_CACHE_MB` | `0` | llama-cpp `LlamaRAMCache`. Each cached prompt also keeps a full logits copy (up to ~512 MB with Gemma's 262k vocabulary), so it stays off unless measured to help. |
| `LOKI_EMBED_GGUF_PATH` | *(set by `make embeddings-gguf`)* | EmbeddingGemma GGUF run by llama.cpp, used for dense UI ranking without torch. |
| `LOKI_MLX_CACHE_MB` | `0` (`256` on `8gb`) | MLX buffer cache limit shared by the MLX LLM and Kokoro. |

Measure the combined footprint of the server and LokiOrb with `uv run --frozen python scripts/benchmarks/memory_budget.py --watch 120` (from `orchestration/`); the 8 GB target is a peak of 4.5 GB. Measured results are recorded in [BENCHMARKS.md](BENCHMARKS.md).

---

## Testing & Reproducibility

```bash
make test                                              # Python pytest suite
make lint                                              # Ruff
make build                                             # Build LokiOrb + LokiOrbCore + LokiOrbChecks
cd interface/loki-macos && swift run LokiOrbChecks     # Swift core safety, geometry & arbiter checks
```

Benchmark and ablation scripts live in `orchestration/scripts/benchmarks/` and `orchestration/scripts/probes/`.

---

## Known Limitations

- **macOS only:** The UI, Accessibility engine, `CGEventPoster`, and `ScreenCaptureKit` layers are Apple-specific.
- **2B local model limits:** Complex multi-step visual tasks in unfamiliar apps fail more often than with frontier cloud models — LOKI mitigates this by preferring deterministic skills, `.sdef` scripts, and recorded macros wherever possible.
- **Direct skill execution:** Some native AppleScript skills (such as sending Mail/iMessage) execute immediately once matched; test with your own address first and read [SECURITY.md](SECURITY.md).
- **Custom-drawn UIs:** Games and canvas-only apps with empty Accessibility trees require `LOKI_VISION_FALLBACK=1` or `LOKI_OCR_FALLBACK=1`.

---

## Contributing & License

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

Licensed under the [Apache License 2.0](LICENSE). Third-party components and model licenses are listed in [NOTICE](NOTICE). To cite LOKI, use [CITATION.cff](CITATION.cff); related work is in [REFERENCES.md](REFERENCES.md).
