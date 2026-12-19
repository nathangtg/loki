<div align="center">

<img src="assets/loki.svg" alt="LOKI logo" width="140" />

# LOKI

**Local Orchestration Kernel Interface**

A macOS assistant that operates your apps by voice or text, with the language model, speech recognition and speech synthesis all running on your Mac.

<p>
  <a href="https://github.com/nathangtg/loki/actions/workflows/ci.yml"><img src="https://github.com/nathangtg/loki/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache%202.0-blue" alt="License: Apache 2.0" /></a>
  <img src="https://img.shields.io/badge/macOS-13%2B-black?logo=apple" alt="macOS 13+" />
  <img src="https://img.shields.io/badge/inference-on--device-2ea44f" alt="On-device inference" />
</p>

</div>

LOKI listens for a spoken or typed request and carries it out in the apps you already use: reading mail, scheduling events, searching the web, adjusting system settings, or clicking through an interface it has no dedicated integration for. No account, API key or subscription is involved, and after setup it works without a network connection.

It is a research prototype, developed as a Final Year Project at Sunway University. Read [SECURITY.md](SECURITY.md) before pointing it at accounts you care about.

## Highlights

- **Fully on-device.** Gemma 4 E2B plans and acts, Moonshine transcribes speech, Kokoro or macOS speech replies, and EmbeddingGemma ranks interface elements. Nothing is sent to a cloud service.
- **Native control first.** LOKI prefers deterministic AppleScript and Shortcuts skills and replayed macros, then the live Accessibility tree, and uses screen capture only as an optional fallback for apps with sparse Accessibility trees.
- **Does not take over your Mac by default.** Background mode drives apps through Accessibility and per-process events, leaving your pointer and active window alone. Drive mode uses real input events and hands control back the moment you touch the mouse or keyboard.
- **Built-in safety.** A deterministic SafetyGate blocks dangerous actions and asks before irreversible ones. Pressing **Esc** twice stops everything in every mode.
- **Strict offline profile.** A restricted mode that verifies the local model file and blocks anything that could reach the network.
- **Fits in small memory budgets.** An 8 GB profile and an optional memory-pressure supervisor keep the footprint low. Measured numbers are in [BENCHMARKS.md](BENCHMARKS.md).

## How it works

```text
LokiOrb (SwiftUI)  ── HTTP/JSON, 127.0.0.1:9820 + bearer token ──▶  Orchestration server (Python)
  voice and text input                                                LangGraph: plan → skill → route →
  Esc-Esc kill switch                                                  observe → reason → act → reflect → finish
  input-takeover detection                                            native skills + AppleScript from .sdef files
  optional screen capture                                             Gemma 4 E2B (grammar-constrained JSON)
                                                                      Moonshine STT · Kokoro / macOS TTS
                                                                      EmbeddingGemma element ranking
```

The Swift app owns the orb, hotkeys, microphone and speech output. The Python server owns planning and app control. The local API accepts only loopback connections and requires a bearer token stored in your login Keychain. See [ARCHITECTURE.md](ARCHITECTURE.md) for the module map, HTTP API and how to add a skill.

## Quick start

**Requirements:** macOS 13 or later (macOS 14 for the screen-capture fallback), Apple Silicon recommended, [`uv`](https://docs.astral.sh/uv/), Python 3.12, Xcode Command Line Tools (`xcode-select --install`), and about 5 GB of disk space.

```bash
git clone https://github.com/nathangtg/loki.git && cd loki
make quickstart   # installs dependencies, downloads the models, writes .env
make dev          # starts the server, waits for /health, launches the app
```

Grant Accessibility, Microphone and (if you use the vision fallback) Screen Recording access when macOS asks.

| Action          | Shortcut                      |
| :-------------- | :---------------------------- |
| Speak a request | `⌘⇧V`                         |
| Type a request  | `⌘⇧Space`                     |
| Stop everything | `Esc` twice within one second |

Optional setup:

- **Dense UI ranking:** `make embeddings-gguf` downloads a pinned EmbeddingGemma GGUF that runs on llama.cpp. Without it LOKI falls back to keyword ranking. `make embeddings` uses the gated Hugging Face model instead; accept its terms and run `make login` first.
- **Torch extras:** `make setup-full` adds the sentence-transformers embedding backend and LLMLingua prompt compression. The default install is torch-free.
- **Stable permissions across rebuilds:** `make app-stable` signs `Loki.app` with a persistent local identity so macOS keeps your permission grants.

### Strict offline

After the assets are downloaded:

```bash
LOKI_OFFLINE_STRICT=1 UV_OFFLINE=1 make dev
```

This verifies the Gemma GGUF by SHA-256, uses local speech and lexical ranking, and allows local chat, the app inventory, read-only Accessibility and volume/mute skills. Web tools, general app automation, Shortcuts, macro replay and frame ingestion are blocked. See [strict offline setup](orchestration/README.md#strict-offline-runtime).

## What you can ask

LOKI routes a request to a built-in skill when one fits, generates skills for other scriptable apps from their `.sdef` dictionaries, replays learned macros without calling the model, and otherwise falls back to the general UI loop.

| Area      | Example                                                                   | Result                                                            |
| :-------- | :------------------------------------------------------------------------ | :---------------------------------------------------------------- |
| Screen    | "What is open on my Safari right now?"                                    | Reads the active page and open tabs.                              |
| Web       | "Search up cats on Safari"                                                | Opens the results in Safari.                                      |
| Mail      | "How many unread emails do I have?"                                       | Reads the unread count.                                           |
| Mail      | "Draft an email to sam@example.com with the subject Friday"               | Opens an unsent draft for review.                                 |
| Calendar  | "Check my Calendar for a free 30 minute slot tomorrow"                    | Finds the first open slot.                                        |
| Calendar  | "Schedule a meeting called Project Sync tomorrow at 3pm"                  | Creates a one-hour event.                                         |
| Reminders | "Remind me in Reminders to call mom tomorrow at 9am"                      | Adds a reminder with a due time.                                  |
| Notes     | "Create a note in Notes called Groceries with milk and eggs"              | Creates the note.                                                 |
| Files     | "Show me a plan to organize my Downloads folder, but don't move anything" | Proposes moves without touching files.                            |
| Contacts  | "What is Sam's email in Contacts?"                                        | Reads the address.                                                |
| Music     | "What song is playing on Spotify?"                                        | Reads the current track; also pause, next and previous.           |
| System    | "Set my Mac's volume to 20 percent"                                       | Sets the volume; also mute, Wi-Fi, clipboard and System Settings. |
| Shortcuts | "Run the shortcut named Good Morning"                                     | Runs that Shortcut.                                               |
| Documents | "Read the PDF called resume"                                              | Extracts and summarizes the text.                                 |

With a 2B-parameter model it helps to name the app ("in Reminders"), use exact titles for notes and Shortcuts, and say "12pm" rather than "noon".

## Safety and privacy

- **Background mode** (`LOKI_EXECUTION_MODE=background`, the default) uses Accessibility actions and per-process keyboard events, so your real pointer and active window are untouched.
- **Drive mode** (`LOKI_EXECUTION_MODE=drive`) uses real input events, refuses to click a target that another window covers, and stops when it detects you moving the pointer or typing.
- **Kill switch:** a listen-only event tap watches for Esc pressed twice within a second in every mode. It stops speech, releases held keys and buttons, and cancels the active run.
- **SafetyGate** is deterministic and takes microseconds. It denies session chords such as `Ctrl+Cmd+Q` and destructive shell payloads, and asks before `Cmd+Q`/`Cmd+W`, multi-line typing, risky buttons (Send, Delete, Pay, Submit) and buttons inside destructive dialogs.
- **Screen capture is opt-in** (`LOKI_VISION_FALLBACK=1`). Password fields are blacked out before a frame leaves the app, and capture fails closed if redaction is not possible.
- **Credentials** such as website logins are kept in the macOS Keychain.

Some skills, such as sending mail or messages, run as soon as they are matched. Test with your own address first. Details and the reporting process are in [SECURITY.md](SECURITY.md).

## Memory and performance

Measured on an Apple M4 Mac with 16 GB of RAM (details, commands and caveats in [BENCHMARKS.md](BENCHMARKS.md)). Acceptance on a real 8 GB Mac is still pending.

| Measurement                                                      | Result                                                    |
| :--------------------------------------------------------------- | :-------------------------------------------------------- |
| Server plus LokiOrb, idle with the LLM loaded (`phys_footprint`) | 535 MB. The 3.1 GB GGUF is memory-mapped and not counted. |
| Pipeline run: peak `phys_footprint` / peak RSS                   | 2.2 GB / 4.8 GB                                           |
| Chat request, median / p95                                       | 1.29 s / 1.33 s                                           |
| Read-only skill (Mail unread count), median                      | 0.18 s                                                    |
| Instant command, no model call, median                           | 0.10 s                                                    |

The 8 GB target is a combined peak `phys_footprint` of 4.5 GB or less. The 8 GB profile (`LOKI_MEMORY_PROFILE=8gb`, picked automatically on Macs with 8 GB or less) turns off mlock, the prompt cache, vision, LLMLingua and the torch embedding backend. On the test machine it kept the LLM process at 313 MB after ten calls (2.75 GB with the old defaults) and cut the embedding model from 1.5 GB to 335 MB.

Resident models:

| Model                                          | Role                                           | Runtime                                 |
| :--------------------------------------------- | :--------------------------------------------- | :-------------------------------------- |
| Gemma 4 E2B (`Q4_K_M`, optional `mmproj`)      | Planning, routing, UI actions, optional vision | llama.cpp on Metal                      |
| Moonshine Tiny and Small Streaming             | Draft and verifier speech-to-text              | ONNX on CPU                             |
| EmbeddingGemma-300M                            | UI element ranking and local retrieval         | llama.cpp GGUF or sentence-transformers |
| Kokoro-82M (opt-in, `LOKI_TTS_BACKEND=kokoro`) | Speech synthesis                               | MLX                                     |

### loki-runtime (optional)

`runtime/` contains a small Rust daemon that supervises the server and reacts to the Mac's state instead of relying only on the startup memory profile.

- It restarts the server with backoff if it crashes or stops answering `/health`.
- It watches macOS memory pressure, thermal state and idle time, and asks the server to unload models (`POST /runtime/evict`) or throttle (`POST /runtime/throttle`).
- With `LOKI_INFER_MODE=sidecar` it also runs the LLM and the embedding model as separate `llama-server` processes behind a Unix socket (`~/.loki/run/infer.sock`, mode `0600`). Idle workers exit and return all of their memory to the OS, and a model crash cannot take the server down. This needs llama.cpp installed (`brew install llama.cpp`) or `LOKI_LLAMA_SERVER_PATH`.

`make dev` uses it automatically when Rust is installed and otherwise falls back to running the server directly. Run `make runtime` to start it on its own, or `./runtime/target/release/loki-runtime status` to inspect it. The default inference mode stays `inprocess`.

## Configuration

Settings live in `.env` at the repository root; copy `.env.example` to start. The most useful ones:

| Variable                                   | Default                       | Purpose                                                                                                                                        |
| :----------------------------------------- | :---------------------------- | :--------------------------------------------------------------------------------------------------------------------------------------------- |
| `LOKI_MODEL_PATH`, `LOKI_MMPROJ_PATH`      | set by `make quickstart`      | Local GGUF model and multimodal projector.                                                                                                     |
| `LOKI_EXECUTION_MODE`                      | `background`                  | `background` or `drive`.                                                                                                                       |
| `LOKI_SAFETY_CONFIRMATIONS`                | `1`                           | Ask before irreversible UI actions. `0` keeps only the hard denies and `Cmd+Q`/`Cmd+W` prompts.                                                |
| `LOKI_VISION_FALLBACK`                     | `0`                           | Attach redacted screen frames when Accessibility trees are sparse.                                                                             |
| `LOKI_OFFLINE_STRICT`                      | `0`                           | Enable the strict offline profile.                                                                                                             |
| `LOKI_LLM_BACKEND`                         | `llamacpp`                    | `llamacpp` or `mlx`.                                                                                                                           |
| `LOKI_TTS_BACKEND`                         | `system`                      | `system` (macOS `say`) or `kokoro`.                                                                                                            |
| `LOKI_MEMORY_PROFILE`                      | `auto`                        | `auto`, `8gb` or `standard`.                                                                                                                   |
| `LOKI_N_CTX`                               | `4096`                        | Context window for the language model.                                                                                                         |
| `LOKI_MLOCK`                               | `1` (`0` on `8gb`)            | Pin model weights in RAM.                                                                                                                      |
| `LOKI_PROMPT_CACHE_MB`                     | `0`                           | llama-cpp prompt cache. Each cached prompt also keeps a logits copy of up to about 512 MB, so leave it off unless you have measured a benefit. |
| `LOKI_EMBED_GGUF_PATH`                     | set by `make embeddings-gguf` | EmbeddingGemma GGUF for dense ranking without torch.                                                                                           |
| `LOKI_INFER_MODE`                          | `inprocess`                   | `sidecar` runs llama.cpp in `loki-runtime` workers.                                                                                            |
| `LOKI_EMBED_IDLE_S`, `LOKI_TTS_IDLE_S`     | `180`, `300` on `8gb`         | Idle seconds before `loki-runtime` unloads a model. `0` disables.                                                                              |
| `LOKI_MEM_WARN_MB`, `LOKI_MEM_CRITICAL_MB` | `3800`, `4300` on `8gb`       | Footprint thresholds at which `loki-runtime` unloads models.                                                                                   |

If your `.env` was copied from an older `.env.example`, remove any `LOKI_MLOCK=1` and `LOKI_PROMPT_CACHE_MB=512` lines. Together they cause prompt-cache memory growth of about 250 MB per call.

## Development

```bash
make test             # Python tests (pytest)
make lint             # Ruff
make build            # Swift: LokiOrb, LokiOrbCore, LokiOrbChecks
make test-runtime     # Rust tests for loki-runtime (needs Rust)
cd interface/loki-macos && swift run LokiOrbChecks   # Swift safety, geometry and arbiter checks
```

`make help` lists every target. Other useful ones: `make server` (server only), `make interface` (app only), `make app` and `make open-app` (build `Loki.app`; `LOKI_BUNDLE_RUNTIME=1` also ships `loki-runtime` as a helper), `make verify` (check downloaded models against their manifests).

```text
orchestration/   Python server: LangGraph pipeline, skills, tools, models, tests
interface/       macOS app (SwiftUI): LokiOrb, LokiOrbCore, LokiOrbChecks
runtime/         Optional Rust supervisor and inference router
```

Benchmark and probe scripts are in `orchestration/scripts/benchmarks/` and `orchestration/scripts/probes/`.

## Known limitations

- **macOS only.** The app, Accessibility engine, event posting and screen capture are Apple-specific.
- **Small local model.** Long multi-step tasks in unfamiliar apps fail more often than with frontier cloud models. LOKI compensates by preferring deterministic skills, `.sdef` scripts and recorded macros.
- **Custom-drawn interfaces.** Games and canvas-only apps expose little or nothing to Accessibility. They need `LOKI_VISION_FALLBACK=1` or `LOKI_OCR_FALLBACK=1`.
- **Sidecar mode** does not yet support LoRA adapters, speculative decoding or multimodal requests.

## Documentation

|                                                    |                                                      |
| :------------------------------------------------- | :--------------------------------------------------- |
| [ARCHITECTURE.md](ARCHITECTURE.md)                 | Request flow, module map, HTTP API, adding a skill   |
| [DIAGRAMS.md](DIAGRAMS.md)                         | System diagrams                                      |
| [BENCHMARKS.md](BENCHMARKS.md)                     | Measured memory and latency, with reproduction steps |
| [ROADMAP.md](ROADMAP.md)                           | Planned work and the measurements that gate it       |
| [orchestration/README.md](orchestration/README.md) | Models, inference settings, strict offline setup     |
| [interface/README.md](interface/README.md)         | The macOS app                                        |
| [SECURITY.md](SECURITY.md)                         | Threat model and vulnerability reporting             |
| [CHANGELOG.md](CHANGELOG.md)                       | Release history                                      |

## Contributing and license

Contributions are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md) and the [Code of Conduct](CODE_OF_CONDUCT.md).

LOKI is licensed under the [Apache License 2.0](LICENSE). Third-party components and model licenses are listed in [NOTICE](NOTICE). To cite LOKI, use [CITATION.cff](CITATION.cff); related work is in [REFERENCES.md](REFERENCES.md).
