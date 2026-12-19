# Architecture

LOKI is two programs on one Mac. A native SwiftUI app (`interface/loki-macos`) handles the orb, hotkeys, microphone and speech output. It talks over local HTTP to a Python server (`orchestration/`, `127.0.0.1:9820`) that plans the request and operates other applications. Language models, speech recognition and speech synthesis all run on the device.

## From request to action

```mermaid
flowchart TD
    A[Swift app] -->|POST /assist| B[server.handler]
    A -->|stream PCM to /voice/session| V[Moonshine streaming recognition]
    V -->|final transcript only| C
    B --> C[server.pipeline: one run at a time]
    C --> D{graph.runner}
    D -->|exact instant command| I[shared act node and SafetyGate, 0 LLM calls]
    D -->|known macro| M[replay macro, 0 LLM turns]
    D -->|known login playbook and credentials| L[replay login]
    D --> G
    L --> G
    subgraph G[LangGraph state machine: graph.builder]
        plan --> skill --> route
        route -->|step handled by a skill| route
        route -->|otherwise| observe --> reason --> act --> reflect
        reflect -->|next step| route
        plan -->|answered directly| finish
        skill --> finish
        route --> finish
        reason --> finish
        reflect --> finish
    end
    G --> R[record playbook or macro on success]
    A -.->|long poll voice events or text job progress| C
```

Before the graph runs, `graph/runner.py` first checks a small set of exact instant commands. These run one action through the same `act` node and SafetyGate, without a model call or learned replay. For other goals, the runner can replay a recorded accessibility-path macro or a known website login when credentials are available. Strict offline mode skips all three routes.

Inside the graph, each node does one job:

| Node | File | What it does |
|---|---|---|
| plan | `graph/nodes/plan.py` | Splits the goal into steps, or answers a chat question directly. Regex fast-tracks skip the LLM for common requests. |
| skill | `graph/nodes/skill.py` | Tries direct routes (web search, Safari status, skill matchers), then lets the LLM pick a skill and intent. |
| route | `graph/nodes/route.py` | Same idea per plan step. A step handled by a skill loops back to `route`. |
| observe | `graph/nodes/observe.py` | Reads the frontmost app: accessibility tree first, then Chromium DevTools, then `osascript`, then OCR. |
| reason | `graph/nodes/reason.py` | Asks the LLM for one JSON action, constrained by a grammar. |
| act | `graph/nodes/act.py` | Runs the action through the tools and records it in the history. |
| reflect | `graph/nodes/reflect.py` | Mostly deterministic. Calls the LLM only after repeated failures, to adjust the plan. |
| finish | `graph/nodes/finish.py` | Builds the spoken and written reply and records what the run learned. |

The routing rules between nodes are in `graph/builder.py`. A run stops after 25 turns.

## Code map

All paths are under `orchestration/src/`.

| Package | Contents |
|---|---|
| `graph/` | Everything about one run. `runner.py` orchestrates it, `builder.py` builds the graph, `nodes/` holds the eight nodes, `config.py` holds the LLM settings and the `LokiState`, `Action`, `HistoryEntry` and `Finding` types. `llm.py` wraps llama.cpp (and optionally MLX), `grammars.py` holds the GBNF grammars, `prompts.py` the system prompts, `prompt_utils.py` ranks interface elements, `telemetry.py` times stages and LLM calls, `replay.py` replays macros and logins, `answers.py` writes spoken answers, `goal_patterns.py` holds the regexes that recognise direct goals, `tool_registry.py` builds the tool sets. |
| `skills/` | One module per app or area (mail, calendar, notes, reminders, Spotify, Finder, and so on). `base.py` defines `Skill`, `registry.py` loads and matches them, `sdef_parser.py` and `sdef_skill_builder.py` generate skills from an app's AppleScript dictionary. |
| `tools/` | Hands and eyes. `macui_tools.py` clicks and types through accessibility, `mapper_tools.py` clicks by on-screen label, `browser_tools.py` and `research_tools.py` drive and read web pages. `utils/` has the accessibility tree builder (`ax_locator.py`), Chromium DevTools (`chromium_cdp.py`), OCR, window capture and Safari readers. |
| `agents/` | Small tool classes (`step_agent.py`) and agents that use the LLM with a set of tools (`base_agent.py`, `browser_agent.py`, `content_agent.py`). |
| `knowledge/` | What Loki remembers between runs: installed apps, known sites and credentials (`site_knowledge.py`, passwords in the macOS Keychain), recorded playbooks and macros (`playbook.py`), and a local Qdrant vector store with the embedding model (`vector_store.py`). |
| `audio/` | `stt/` is Moonshine speech recognition with a fast draft model and a verifier. `tts/` is Kokoro synthesis and the macOS `say` fallback. |
| `voice/` | Voice sessions: audio queue, events, the session state machine and its manager. |
| `server/` | The HTTP layer. `handler.py` routes requests, `pipeline.py` runs a job in the background, `voice.py` creates the voice manager, `config.py` holds shared server state and lazy engine getters, `warmup.py` loads models at start. |
| `memory.py` | In-process memory of the current session (recent actions, current app, logged-in sites). |

Two rules keep imports simple. `graph/__init__.py` is empty on purpose: importing it must not pull in the whole graph, or low-level modules such as `graph/llm.py` would become circular. Import `src.graph.runner` or `src.graph.builder` directly. The speech engines in `server/config.py` are also imported lazily on purpose, so a missing engine fails at first use instead of at import.

## HTTP API

| Endpoint | Purpose |
|---|---|
| `POST /assist` | Start a job from text. Returns a job id. |
| `POST /assist/audio` | Start a job from a recorded audio file (transcribed on the server). |
| `GET /result/<id>` | Poll a job: status, steps, messages, any question for the user. |
| `POST /reply/<id>` | Answer a question the agent asked. |
| `POST /tts/stop` | Stop spoken output. |
| `GET /health` | Unauthenticated liveness check; does not check model readiness. |
| `GET /ready` | Authenticated text-model readiness and separate voice, app inventory, and Accessibility status. |
| `/voice/session/...` | Streaming voice sessions: create, push audio, poll events, pull audio, reply, cancel. |

All other routes require the local API bearer credential in the `Authorization` header. Use the native app or an authorized local client, not browser JavaScript. Only one pipeline runs at a time (`pipeline_lock` in `server/config.py`).

## Models and memory

Four models stay loaded with the default settings: Gemma 4 E2B (planning, routing, UI actions), Moonshine Tiny and Small (speech recognition), and EmbeddingGemma-300M (ranking interface elements). The README has the memory figure and the settings behind it. Kokoro speech synthesis, prompt compression and a draft LLM are opt-in.

With `LOKI_OFFLINE_STRICT=1`, the runtime verifies installed GGUF and speech artifacts, avoids Hub resolution and optional embedding/compression loaders, and uses an allowlist for skills and graph actions. Read-only AX observation does not open or script apps; web tools, arbitrary apps, and saved automation are not used in this profile.

## Where state lives

| What | Where |
|---|---|
| Settings | `.env` at the repository root, read through `graph/config.py` and `server/config.py` |
| Runtime data | `orchestration/data/` (git-ignored): `playbooks.json`, `known_sites.json`, `known_apps.json`, `calibration.json`, `screen_map.json`, screenshots, `qdrant_data/` |
| Model files | The LLM in `models/`, Kokoro in `orchestration/weights/tts/`, Moonshine in the platform Moonshine cache, EmbeddingGemma in the Hugging Face cache. `make verify` checks the Kokoro and Moonshine files. |
| Site passwords | macOS Keychain, service prefix `loki.credentials.` |

## Adding a skill

1. Create `orchestration/src/skills/<name>_skill.py`.
2. Build a `Skill` with a `name`, a `description` and the `app_names` that should select it. Add intents with `skill.add_intent(SkillIntent(name, description, params, handler))`. A handler takes the params dict and returns a result string.
3. Optional: pass `matcher=` to recognise a goal without the LLM. It takes the goal text and returns `(intent, params)` or `None`. `match_order` sets the priority among matchers and `match_reason` is the text recorded when a goal fast-tracks to the skill.
4. Call `register_skill(skill)` at the bottom of the module.
5. Add the module name to `_BUILTIN_SKILL_MODULES` in `skills/registry.py`.
6. Add tests under `orchestration/tests/skills/`. `mail_skill.py` and `tests/skills/test_goal_matching.py` are a good model.

## Tests and tooling

`make test` runs the Python tests, `make lint` runs Ruff, and `make build` compiles the app. CI runs Ruff and the tests on Linux, with the small dependency set in `orchestration/requirements-ci.txt`. Tests that need macOS, model files or heavy packages skip themselves. `orchestration/scripts/` holds model setup (`models/`), benchmarks (`benchmarks/`) and probes (`probes/`). See [CONTRIBUTING.md](CONTRIBUTING.md).
