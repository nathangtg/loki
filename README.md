<div align="center">

<img src="assets/loki.svg" alt="LOKI logo" width="128" />

# LOKI

**Local Orchestration Kernel Interface**

A macOS assistant that operates your apps by voice or text — LLM, speech-to-text, and speech synthesis all running on your Mac.

<p>
  <a href="https://github.com/nathangtg/loki/actions/workflows/ci.yml"><img src="https://github.com/nathangtg/loki/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache%202.0-blue" alt="License: Apache 2.0" /></a>
  <img src="https://img.shields.io/badge/macOS-13%2B-black?logo=apple" alt="macOS 13+" />
  <img src="https://img.shields.io/badge/inference-on--device-2ea44f" alt="On-device inference" />
</p>

</div>

LOKI listens for a spoken or typed request and carries it out in your macOS apps — Mail, Calendar, Reminders, Notes, Safari, Finder, Spotify, Shortcuts, or any Accessibility-enabled interface. No account, API key, or cloud calls; works offline after setup.

> Research prototype developed as a Final Year Project at Sunway University. Read [SECURITY.md](SECURITY.md) before pointing it at accounts you care about.

## Highlights

- **100% on-device.** Gemma 4 E2B plans and acts, Moonshine transcribes speech, Kokoro or macOS speech replies, and EmbeddingGemma ranks UI elements.
- **In-app Model Selector.** Switch live in **Settings → Models** (or 1-click from the menu-bar popover) between a **Local File** (`llama.cpp` GGUF / `MLX`) and a local **Ollama** daemon — including browsing local files and pulling Ollama tags with progress.
- **Native control first.** Prefers deterministic AppleScript/Shortcuts skills and replayed macros, then the live Accessibility tree, with optional password-redacted screen capture only as a fallback.
- **Background mode by default.** Drives apps via Accessibility and per-process events without touching your cursor. **Drive mode** uses real input events and yields immediately when you move the mouse or type.
- **Built-in safety & offline lock.** A deterministic `SafetyGate` blocks dangerous actions and confirms irreversible ones; double-tap **Esc** stops everything in any mode; `LOKI_OFFLINE_STRICT=1` verifies local GGUF SHA-256 and blocks all network paths.
- **Low memory footprint.** Auto-detects ≤ 8 GB Macs (`LOKI_MEMORY_PROFILE=8gb`) and includes an optional Rust memory-pressure supervisor ([BENCHMARKS.md](BENCHMARKS.md)).

## Quick start

**Requirements:** macOS 13+ (macOS 14+ for vision fallback), Apple Silicon recommended, [`uv`](https://docs.astral.sh/uv/), Python 3.12, Xcode Command Line Tools (`xcode-select --install`), and ~5 GB disk space.

```bash
git clone https://github.com/nathangtg/loki.git && cd loki
make quickstart   # installs deps, downloads Gemma 4 + Moonshine + Kokoro, writes .env
make dev          # starts the local server, waits for /health, launches Loki
```

Grant **Accessibility**, **Microphone**, and (optional) **Screen Recording** when macOS prompts.

| Action          | Shortcut                      |
| :-------------- | :---------------------------- |
| Speak a request | `⌘⇧V`                         |
| Type a request  | `⌘⇧Space`                     |
| Stop everything | `Esc` twice within one second |

### Choosing a model (Local File vs. Ollama)

Open **Settings → Models** (`⌘,`) or click the active model chip in the menu-bar popover to switch at any time without restarting the server:

- **Local File (`llama.cpp` / `MLX`) — lowest RAM & default:** Auto-discovers `.gguf` weights and `mmproj` projectors in `models/` and `~/.loki/models`, or lets you paste/browse to any file. Zero Ollama overhead when using local files.
- **Ollama (local daemon at `127.0.0.1:11434`):** Lists your installed Ollama models for 1-click switching, or pulls a new tag with live progress and cancellation (`Pull & Use`). Already using Ollama? You can skip `make models` and run `make setup && make dev`, then pick an Ollama model in the app.

Choices made in **Settings → Models** are persisted automatically to `~/.config/loki/model_selection.json`.

<details>
<summary><strong>Optional setup &amp; strict offline mode</strong></summary>

- **Dense UI ranking (no torch):** `make embeddings-gguf` downloads the pinned EmbeddingGemma Q8_0 GGUF (~335 MB). Without it, LOKI falls back to keyword ranking. (`make embeddings` uses the gated HF repo after `make login`.)
- **Torch extras:** `make setup-full` adds sentence-transformers and LLMLingua prompt compression.
- **Stable permissions across rebuilds:** `make app-stable` signs `Loki.app` with a persistent local identity so macOS keeps TCC grants.
- **Strict offline mode:**
  ```bash
  LOKI_OFFLINE_STRICT=1 UV_OFFLINE=1 make dev
  ```
  Verifies the local GGUF by SHA-256, blocks Ollama pulls/network tools/web automation, and restricts execution to local chat, app inventory, read-only Accessibility, and volume/mute skills. See [orchestration/README.md](orchestration/README.md#strict-offline-runtime).

</details>

## What you can ask

| Area       | Example                                                                   |
| :--------- | :------------------------------------------------------------------------ |
| Screen/Web | *"What is open on my Safari right now?"* · *"Search up cats on Safari"*   |
| Mail       | *"How many unread emails do I have?"* · *"Draft an email to sam@example.com about Friday"* |
| Calendar   | *"Check my Calendar for a free 30 minute slot tomorrow"* · *"Schedule Project Sync tomorrow at 3pm"* |
| Notes & Tasks | *"Remind me in Reminders to call mom tomorrow at 9am"* · *"Create a note in Notes called Groceries"* |
| Files & PDFs | *"Show me a plan to organize my Downloads folder, don't move anything"* · *"Read the PDF called resume"* |
| Music & System | *"What song is playing on Spotify?"* · *"Set volume to 20%"* · *"Turn off Wi-Fi"* |
| Shortcuts  | *"Run the shortcut named Good Morning"*                                   |

*Tip:* With a 2B model, naming the app (*"in Reminders"*) and using exact titles/times (*"12pm"*) improves reliability.

## Architecture & safety

```text
LokiOrb (SwiftUI)  ── 127.0.0.1:9820 + Keychain Bearer ──▶  Orchestration Server (Python)
  orb, hotkeys, mic, TTS                                      LangGraph: plan → skill → route →
  Settings > Models (Local File / Ollama)                      observe → reason → act → reflect
  Double-Esc kill switch & input takeover                     llama.cpp / MLX / Ollama (loopback)
  optional redacted ScreenCaptureKit                          Moonshine STT · Kokoro / macOS TTS
```

- **Local-only API:** Rejects non-loopback hosts and browser `Origin` headers; requires a bearer token stored in your login Keychain.
- **SafetyGate:** Deterministically blocks session-ending chords (`Ctrl+Cmd+Q`) and destructive shell payloads, and confirms `Cmd+Q`/`Cmd+W`, multi-line typing, and risky actions (Send, Delete, Pay, Submit).
- **Vision fallback (`LOKI_VISION_FALLBACK=1`):** Opt-in; password fields are blacked out before frames leave the app, failing closed if redaction isn't possible.

See [ARCHITECTURE.md](ARCHITECTURE.md) and [SECURITY.md](SECURITY.md) for full details.

## Memory and performance

Measured on an Apple M4 Mac (16 GB RAM, `8gb` profile forced — see [BENCHMARKS.md](BENCHMARKS.md) for reproduction steps; real 8 GB Mac acceptance pending):

| Metric                                                           | Measured                  |
| :--------------------------------------------------------------- | :------------------------ |
| Server + LokiOrb idle with LLM loaded (`phys_footprint`)         | **535 MB** (+ 3.1 GB mmap GGUF) |
| Pipeline run peak (`phys_footprint` / RSS)                       | **2.2 GB** / **4.8 GB**   |
| Chat request (median / p95)                                      | **1.29 s** / **1.33 s**   |
| Read-only skill / instant command (median)                       | **0.18 s** / **0.10 s**   |

| Model                                     | Role                         | Runtime                                 |
| :---------------------------------------- | :--------------------------- | :-------------------------------------- |
| Gemma 4 E2B (`Q4_K_M`, optional `mmproj`) | Planning, routing, UI, vision | `llama.cpp` (default), `MLX`, or `Ollama` |
| Moonshine Tiny & Small Streaming          | Speech-to-text               | ONNX on CPU                             |
| EmbeddingGemma-300M (optional)            | UI ranking & local retrieval | `llama.cpp` GGUF or sentence-transformers |
| Kokoro-82M (opt-in) / macOS `say`         | Speech synthesis             | MLX / native macOS                      |

**Optional `loki-runtime` (`runtime/`):** When Rust is installed, `make dev` automatically runs a lightweight supervisor that restarts the server on crash, evicts idle/pressured models (`POST /runtime/evict`), and supports isolated `llama-server` sidecar workers (`LOKI_INFER_MODE=sidecar`).

## Configuration

Copy `.env.example` to `.env` (written automatically by `make quickstart`). Most model settings can also be changed live in **Settings → Models**.

| Variable                                         | Default          | Purpose                                                               |
| :----------------------------------------------- | :--------------- | :-------------------------------------------------------------------- |
| `LOKI_LLM_BACKEND`                               | `llamacpp`       | `llamacpp`, `mlx`, or `ollama`.                                       |
| `LOKI_MODEL_PATH`, `LOKI_MMPROJ_PATH`            | set by quickstart | Local GGUF model and optional vision projector.                       |
| `LOKI_OLLAMA_HOST`, `LOKI_OLLAMA_MODEL`          | `127.0.0.1:11434` | Local Ollama endpoint and model tag (when using `ollama` backend).    |
| `LOKI_OLLAMA_KEEP_ALIVE`                         | `5m`             | How long Ollama keeps weights in RAM (`0` unloads right after reply). |
| `LOKI_EXECUTION_MODE`                            | `background`     | `background` (cursor untouched) or `drive` (real HID + takeover).     |
| `LOKI_MEMORY_PROFILE`                            | `auto`           | `auto`, `8gb`, or `standard`.                                         |
| `LOKI_TTS_BACKEND`                               | `system`         | `system` (macOS `say`) or `kokoro` (MLX).                             |
| `LOKI_OFFLINE_STRICT`                            | `0`              | `1` enforces SHA-256 verified GGUF and blocks all network paths.      |
| `LOKI_VISION_FALLBACK`, `LOKI_SAFETY_CONFIRMATIONS` | `0`, `1`      | Toggle redacted screen capture and irreversible-action prompts.       |

See [.env.example](.env.example) for advanced tuning (`LOKI_N_CTX`, `LOKI_MLOCK`, `LOKI_PROMPT_CACHE_MB`, `LOKI_INFER_MODE`, and `loki-runtime` thresholds).

## Development

```bash
make test             # Python tests (pytest)
make lint             # Ruff
make build            # Swift: LokiOrb, LokiOrbCore, LokiOrbChecks
make test-runtime     # Rust supervisor tests
cd interface/loki-macos && swift run LokiOrbChecks
```

Run `make help` for all targets (`make server`, `make interface`, `make app`, `make open-app`, `make verify`).

```text
orchestration/   Python server: LangGraph pipeline, skills, models, HTTP API, tests
interface/       macOS SwiftUI app: LokiOrb, LokiOrbCore, LokiOrbChecks
runtime/         Optional Rust memory-pressure supervisor & sidecar router
```

## Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md) — Request flow, module map, HTTP API, adding a skill
- [BENCHMARKS.md](BENCHMARKS.md) — Measured memory and latency with reproduction steps
- [orchestration/README.md](orchestration/README.md) — Models, inference backends, strict offline setup
- [interface/README.md](interface/README.md) — macOS SwiftUI app
- [SECURITY.md](SECURITY.md) — Threat model and vulnerability reporting
- [CHANGELOG.md](CHANGELOG.md) — Release history

## Academic integrity, novelty & AI attribution

LOKI is an original Final Year Project at Sunway University by **Nathan Aldyth Prananta Ginting**. Original engineering contributions cover the local-first macOS orchestration loop (native `.sdef`/AppleScript skill generation, batched Accessibility tree observation, deterministic `SafetyGate` + Double-Esc kill switch + Background/Drive `InputArbiter`, the 8 GB Unified Memory profile and Rust `loki-runtime` supervisor, and the dual local-file / Ollama model selector). All published benchmarks are locally measured and reproducible ([BENCHMARKS.md](BENCHMARKS.md)), with upstream models and libraries credited in [NOTICE](NOTICE) and [REFERENCES.md](REFERENCES.md).

**AI tooling disclosure:** Coding assistants were used under the author's direction: **Devin (DeepSeek V4 Pro)** assisted with GitHub Actions CI/CD integration, and **Antigravity (Gemini 3.8 and Neon)** assisted with feature development, architectural reasoning, and ablation study workflows. All design decisions, hardware measurements, and final reviews were performed and verified by the author.

## Contributing and license

Contributions are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md). Licensed under [Apache 2.0](LICENSE) — third-party notices in [NOTICE](NOTICE), citation in [CITATION.cff](CITATION.cff), references in [REFERENCES.md](REFERENCES.md).
