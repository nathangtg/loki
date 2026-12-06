<div align="center">

<img src="assets/loki.svg" alt="LOKI logo" width="140" />

# LOKI

**Local Orchestration Kernel Interface**

A local, voice- and text-driven assistant that operates macOS applications through native accessibility APIs.

</div>

LOKI takes a natural-language request, plans it, and carries it out on your Mac. It prefers deterministic routes (AppleScript and Shortcuts "skills", recorded login playbooks) and falls back to reading a live app's accessibility tree and choosing the next UI action with a small local language model. Inference, speech recognition and speech synthesis all run on-device.

LOKI began as a Final Year Project at Sunway University, Malaysia. It is a research prototype: expect rough edges (see [Known limitations](#known-limitations)).

## What it can do

Speak or type a request. LOKI uses a built-in skill when one fits and otherwise operates the app's interface step by step. These phrases worked in the project's demo runs (one Mac, Gemma 4 E2B Q4_K_M). Results can vary because some are matched by fixed rules and the rest by the model.

| Area | Say this | What happens |
|:--|:--|:--|
| Screen | "What is open on my Safari right now?" | Reads the current page and other tabs. |
| Web | "Search up cats on Safari" | Opens the results in Safari. |
| Mail | "How many unread emails do I have?" | Reads the unread count. |
| Mail | "Draft an email to sam@example.com with the subject Friday and the body See you at 3pm" | Opens an unsent draft. |
| Calendar | "What's on my calendar today?" | Lists today's events. |
| Calendar | "Schedule a meeting called Project Sync tomorrow at 3pm" | Creates a one-hour event. |
| Reminders | "Remind me in Reminders to call mom tomorrow at 9am" | Adds a reminder with a due time. |
| Notes | "Create a note in Notes called Groceries with milk and eggs" | Creates the note. |
| Files | "Search Spotlight for budget" | Lists matching files. |
| Files | "Show me a plan to organize my Downloads folder, but don't move anything" | Proposes a plan without moving files. |
| Contacts | "What is Sam's email in Contacts?" | Reads the address. |
| Music | "Play Blinding Lights on Spotify" | Opens Spotify's search. You pick the result. |
| System | "Set my Mac's volume to 20 percent" | Sets the volume. Also mute, Wi-Fi name, clipboard and Settings panes. |
| Shortcuts | "Run the shortcut named Good Morning" | Runs that Shortcut. |
| Documents | "Read the PDF called resume" | Reads the PDF's text. |

There are 15 skills and 68 intents in total (see `orchestration/src/skills/`). Anything no skill matches goes through the slower interface loop.

**Phrasing matters.** A small local model chooses the skill, so wording changes routing. Name the app ("in Reminders"), use exact titles for notes, reminders and Shortcuts, say "12pm" instead of "noon", and ask for a plan first on file clean-ups.

**Mail and iMessage send as soon as the request is understood, with no confirmation step.** Use your own address or number while testing.

## How it works

The orchestration server is a LangGraph state machine:

```
plan → skill / route → observe → reason → act → reflect → finish
```

- **plan** splits the request into steps.
- **skill / route** sends a step to a built-in skill when one applies. Skills for other scriptable apps are generated from their AppleScript dictionaries (`.sdef`).
- **observe** captures the frontmost app's accessibility tree (Safari and Chromium browsers via the DevTools protocol), with OCR as a fallback.
- **reason** asks the local LLM for one JSON action (12 types, such as `click`, `type_text`, `open_app`), constrained by a grammar so the output is always valid.
- **act** runs the action and **reflect** checks the result. The loop repeats until the goal is done or fails.

Speech input uses [Moonshine](https://github.com/usefulsensors/moonshine) streaming STT. Output uses Kokoro-82M (4-bit MLX), with macOS `say` as a fallback.

| Directory | Contents |
|:--|:--|
| `orchestration/` | Python server (graph, skills, tools, audio). HTTP API on `127.0.0.1:9820`. |
| `interface/loki-macos/` | Swift/SwiftUI menu bar app: floating orb, text bar, global shortcuts. |

See [ARCHITECTURE.md](ARCHITECTURE.md) for the request flow, module map, HTTP API and how to add a skill.

## Requirements

- macOS 13 or later; Apple Silicon recommended
- [`uv`](https://github.com/astral-sh/uv) and Python 3.12
- Swift 5.9+ (Xcode Command Line Tools)
- About 5 GB of disk for the default models, plus a Hugging Face account for the embedding model

## Quick start

```bash
make setup               # install Python dependencies from uv.lock
cp .env.example .env
make models              # download the LLM, TTS and STT models
# edit .env: set LOKI_MODEL_PATH and LOKI_MMPROJ_PATH
make dev                 # start the server, wait for /health, launch the app
```

1. **Set `LOKI_MODEL_PATH` and `LOKI_MMPROJ_PATH` in `.env`** to the absolute paths of `models/gemma-4-E2B-it-Q4_K_M.gguf` and `models/mmproj-BF16.gguf`. The server will not run inference without a model path. Gemma weights are under Google's [Gemma Terms of Use](https://ai.google.dev/gemma/terms).
2. **Optional, recommended: `make embeddings`.** UI elements are ranked with EmbeddingGemma-300M, which is gated on Hugging Face. Accept its [terms](https://huggingface.co/google/embeddinggemma-300m), then run `make login`. Without it, LOKI falls back to keyword-only ranking and picks worse targets.
3. On first use, macOS asks for Accessibility, Microphone and Automation permissions. LOKI needs them to control other apps.

Press **⌘⇧V** to speak a command or **⌘⇧Space** to type one.

Other targets: `make server`, `make interface`, `make app` (builds `Loki.app`), `make verify` (checks model files against manifests). `make help` lists everything.

## Configuration

Settings are environment variables read from `.env` in the repository root. `.env.example` documents each one. The most common:

| Variable | Purpose |
|:--|:--|
| `LOKI_MODEL_PATH`, `LOKI_MMPROJ_PATH` | GGUF model and multimodal projector. |
| `LOKI_LLM_BACKEND` | `llamacpp` (default) or `mlx`. MLX needs `mlx-lm`, which is not installed by default. |
| `LOKI_LORA_PATH`, `LOKI_TERSE_SYSTEM` | Use a fine-tuned adapter with a shortened system prompt. |
| `LOKI_N_CTX`, `LOKI_N_BATCH` | Context size (default 8192) and batch size (default 512). Larger contexts use more memory. |
| `LOKI_MLOCK` | `1` (default) pins model weights in RAM. Set `0` on Macs with 8 GB or less. |
| `LOKI_SPECULATIVE_MODE` | `prompt_lookup` (default), `draft_model` or `none`. |
| `LOKI_TTS_BACKEND` | `system` or `kokoro`. |

More detail: [`orchestration/README.md`](orchestration/README.md) (LLM, STT, TTS) and [`interface/README.md`](interface/README.md) (app).

## Memory footprint

Four models stay resident in one Python process by default:

| Model | Role | Runtime |
|:--|:--|:--|
| Gemma 4 E2B (Q4_K_M, with `mmproj`) | Planning, routing, UI actions, vision | llama.cpp on Metal |
| Moonshine Tiny Streaming | Draft speech-to-text | ONNX on CPU |
| Moonshine Small Streaming | Verifier speech-to-text | ONNX on CPU |
| EmbeddingGemma-300M | UI element ranking, knowledge retrieval | sentence-transformers |

Peak memory was about **4.6 GB** in one run on an M4 Mac with 16 GB of RAM, using the `.env.example` values (macOS version not recorded). With `LOKI_MMPROJ_PATH` set, the server skips speculative decoding and the prompt cache, so those settings had no effect. Treat the figure as a rough guide. To measure your own, run `uv run python scripts/voice_demo.py --text "..."` from `orchestration/`.

Kokoro TTS (`LOKI_TTS_BACKEND=kokoro`), LLMLingua prompt compression (`LOKI_PROMPT_COMPRESSION=1`) and a draft LLM (`LOKI_SPECULATIVE_MODE=draft_model`) are off by default and add to this figure. The wake word uses Apple's on-device recognizer, outside the Python process.

## Testing

```bash
make test    # Python tests
make lint    # Ruff
make build   # compile the macOS app
```

The STT and TTS tests need the models from `make models`. The Swift interface has no automated tests.

Benchmark and probe scripts are in `orchestration/scripts/benchmarks/` and `orchestration/scripts/probes/`. Results depend on your hardware and models, so rerun them rather than relying on figures from elsewhere.

## Known limitations

- macOS only.
- A small local model chooses UI actions, so complex multi-step tasks fail more often than with a hosted model. There is no measured end-to-end success rate yet.
- Apps with a poor accessibility tree (some Electron, game and custom-drawn UIs) fall back to OCR, which is less reliable.
- Routing depends on wording. In testing, dark-mode requests toggled the setting even when asked for "on" or "off".
- LOKI acts autonomously with the permissions you grant. Try it on non-critical tasks first and read [SECURITY.md](SECURITY.md).

## Contributing and license

See [CONTRIBUTING.md](CONTRIBUTING.md). Report security issues privately as described in [SECURITY.md](SECURITY.md).

Licensed under [Apache 2.0](LICENSE). Third-party and model licenses are in [NOTICE](NOTICE). To cite LOKI, use [CITATION.cff](CITATION.cff); related work is in [REFERENCES.md](REFERENCES.md).
