# LOKI Orchestration

LangGraph-based agent orchestration for LOKI's computer-use pipeline.

## LLM Backend (llama-cpp-python)

LOKI runs its LLM in-process via `llama-cpp-python`; no separate model
server is needed. Point `LOKI_MODEL_PATH` at a local GGUF file (`make llm`
downloads one into `models/`):

Set these in `.env` at the repository root (copy `.env.example`):

```bash
LOKI_MODEL_PATH=/path/to/gemma-4-E2B-it-Q4_K_M.gguf
LOKI_DRAFT_MODEL_PATH=/path/to/gemma-2b-it-Q8_0.gguf  # optional: speculative decoding
LOKI_N_CTX=8192
LOKI_N_GPU_LAYERS=-1   # -1 = offload all layers to Metal/GPU
LOKI_CHAT_FORMAT=auto   # use the chat template embedded in the GGUF
```

On macOS, install with Metal acceleration:

```bash
CMAKE_ARGS="-DLLAMA_METAL=ON" uv pip install llama-cpp-python --force-reinstall --no-cache-dir
```

Run the server from the repository root:

```bash
make server
```

## Speech-to-Text (Moonshine STT)

LOKI uses Useful Sensors' **Moonshine Voice** for on-device streaming STT on Apple Silicon.
STT runs on the ONNX CPU runtime, keeping the GPU and ANE 100% free for the LLM.

- **Small Streaming**: 2.61% WER (production quality, ~142 MB)
- **Tiny Streaming**: 4.83% WER (fast/lightweight, ~45 MB)

`make stt` downloads the models and verifies their CRC32C checksums; `make verify` re-checks them later.

The Mac app streams 100 ms packets of 16 kHz mono float32 PCM to the authenticated loopback `/voice/session` API. The event feed carries partial and final transcripts, progress, questions, and the result. Only a final audio marker can submit a command; a cancelled recording or a failed upload is never retried as a command. The Mac client speaks replies using its existing speech service. The batched `/assist/audio` endpoint remains available.

Streaming uses the installed Moonshine models, including in strict offline mode. It does not fall back to LLM audio on a streaming error. If the recognizer is unavailable, use text or check your installation with `make verify`. To opt out of streaming, launch the Mac client with `LOKI_STREAMING_VOICE=0` to use the previous batch recording path.

## Text-to-Speech (Kokoro 82M 4-bit)

LOKI pins `mlx-audio==0.5.4`, `misaki[en]==0.9.4`, and the `en-core-web-sm==3.8.0` language model for native Apple Silicon inference. Provision the selected model and `af_heart` voice in an explicit installation step:

```bash
make setup
make tts
```

The script downloads only the files listed in `model-manifests/kokoro-82m-4bit.json` from the pinned Hugging Face revision and verifies every byte count and SHA-256 digest. The verified artifact set is 283,281,936 bytes. Set `LOKI_TTS_MODEL_PATH` to use a packaged location instead of `orchestration/weights/tts/kokoro-82m-4bit`.

Production startup obtains the resident adapter through `src.server.config.get_tts_adapter()` and calls `load()`. It rejects a missing or modified artifact before calling MLX and never passes a model-hub identifier to `mlx-audio`, so startup cannot download model or voice files implicitly.

```python
adapter = get_tts_adapter()
stream = adapter.synthesize(response_text, session_id)
for chunk in stream:
    playback.write(chunk.pcm_f32le, chunk.valid_samples)
```

Each chunk is one 20 ms frame containing 480 mono little-endian `f32` samples at 24 kHz (1,920 bytes). A final partial frame is zero-padded and reports its meaningful length through `valid_samples`. Call `adapter.cancel(stream.generation_id)` to stop a generation, or `adapter.reset()` to invalidate all outstanding streams while retaining the loaded model.

### macOS system speech fallback

`src.server.config.get_system_tts_adapter()` provides speech before Kokoro is installed or whenever its warmup fails. Configure the optional voice and rate with `LOKI_SYSTEM_TTS_VOICE` and `LOKI_SYSTEM_TTS_RATE`; the server's default rate is 185 words per minute.

The fallback launches `/usr/bin/say` directly with an argument vector and writes response text to the child's standard input. It never invokes a shell, logs the text, or creates an audio file. Cancellation terminates only the `Popen` instance owned by the active generation, waits 250 ms, and kills that same child if it does not exit.

## Inference Settings

llama.cpp reuses its live KV prefix on every call. The optional `LlamaRAMCache` snapshot cache (`LOKI_PROMPT_CACHE_MB`) is off by default: each snapshot also copies the logits buffer outside the cache's size cap, and in testing the process grew by about 250 MB per call with no latency gain (see [BENCHMARKS.md](../BENCHMARKS.md)). Only set it above `0` if a benchmark of your workload shows a gain. The MLX prefix-cache default is unchanged.

`LOKI_SPECULATIVE_MODE=prompt_lookup` enables optional n-gram self-speculation without a second model. Ordinary decoding is the default unless `LOKI_DRAFT_MODEL_PATH` is set. A separate draft model requires standard mode; it remains disallowed in strict offline mode.

If your existing `.env` still enables prompt lookup, try ordinary decoding without editing the file:

```bash
LOKI_SPECULATIVE_MODE=none make dev
```

## Model Benchmarking (SLM specialization)

LOKI's reason node is a structured classification task (pick 1 of 12
action types), not a reasoning-heavy task — small models often match
larger ones here at a fraction of the latency. Compare candidates with:

```bash
LOKI_MODEL_PATH=/path/to/gemma-4-e4b-Q4_K_M.gguf LOKI_CHAT_FORMAT=auto \
    uv run python scripts/benchmarks/benchmark_models.py --label "Gemma-4-E4B"

LOKI_MODEL_PATH=/path/to/qwen2.5-1.5b-instruct-q4.gguf LOKI_CHAT_FORMAT=chatml \
    uv run python scripts/benchmarks/benchmark_models.py --label "Qwen2.5-1.5B"
```

Each model runs in its own process (the `Llama` singleton loads once per
process from `LOKI_MODEL_PATH`).

## Strict offline runtime

Prepare dependencies and weights on a connection with `make quickstart` from the repository root. After setup, run `LOKI_OFFLINE_STRICT=1 UV_OFFLINE=1 make dev` (or `LOKI_OFFLINE_STRICT=1 UV_OFFLINE=1 make server` for a Finder-launched app). `UV_OFFLINE=1` also stops the dependency launcher from using the network. In Settings → About → Check Server, text, voice, and Accessibility are checked separately. The authenticated `GET /ready` provides the same diagnostics; public `GET /health` still only indicates liveness.

- Strict mode currently supports llama.cpp with a verified, local `.gguf`. The bundled digest allowlist covers the documented Gemma and projector artifacts from Hugging Face. For a different locally provisioned GGUF, set `LOKI_MODEL_PATH_SHA256` (and `LOKI_MMPROJ_PATH_SHA256` if using a different projector) to its trusted SHA-256. Set paths to files on the Mac's local disk, not cloud placeholders or a network share. MLX LLM, external draft models and LoRA are not enabled in this profile.
- Moonshine verifies the installed artifacts, and speech does not silently switch to another engine if local STT is unavailable. Configured Kokoro uses its existing manifest checks. EmbeddingGemma and prompt compression are skipped; ranking uses the existing lexical scorer.
- Local chat, application inventory, read-only Accessibility and the system audio volume/mute intents remain available. Browser operations, web search, other app controls, Shortcuts, saved macros and login playbooks are blocked. Restart without strict mode for those operations. Strict mode does not change macOS firewall settings or third-party application traffic.

## Instant commands

In the standard profile, `open Calculator`, `scroll up`, `scroll down`, `next tab`, and `previous tab` skip the planner and use no model calls. A spoken command can still need speech recognition first. Matching is case-insensitive and accepts a final period. Questions, compound requests, and other wording stay on the existing route.

- `open Calculator` targets the built-in macOS app. It respects the orchestration server's Background or Drive configuration.
- Scroll and tab commands require an open, focused Safari or Chrome window and Accessibility permission for the server. For example, with Safari focused, use the voice shortcut so the browser keeps focus. The server posts input only to the browser process and reports an error if it can't dispatch; it neither posts global input nor retries via the planner. Posting does not confirm that the browser scrolled or switched tabs.
- Accepted commands still pass the shared SafetyGate and cancellation checks. Strict offline mode leaves this route off. Set `LOKI_INSTANT_COMMANDS=0` on the server to return these exact requests to the existing planner in the standard profile.

In the standard profile, `click the first result`, `click the second result`, and `click the third result` select from the current Google results page in focused Safari. Use the voice shortcut so Safari keeps focus. LOKI needs Accessibility access and the requested regular result must be visible. Numbers are relative to the results list, not the current scroll position, AI Overview, sidebar or address-bar suggestions. LOKI does not issue another search, pick a different result or retry through the planner if the request can't be verified.

## Pipeline timing and benchmark

The authenticated HTTP benchmark has two separate lanes. The first uses a simulated desktop, a synthetic WAV, and no models; it times submission, transcript availability, first feedback at the client, a simulated action with a verified postcondition, text reply, completion, and cancellation. Its `instant_calculator` case exercises the real instant route and SafetyGate with only the macOS launch simulated, and verifies one dispatch and zero LLM calls. Use the standard profile with instant commands enabled for that case. The second lane uses the installed local model for interleaved synthetic chat questions (math, conversion, factual recall, translation, and explanation) and a read-only inventory check. It verifies the expected answers and model call counts and never posts desktop input. Both retain failed runs and keep request/response content out of the report:

```bash
cd orchestration
uv run --frozen python scripts/benchmarks/benchmark_pipeline.py --http-fixture --runs 31
uv run --frozen python scripts/benchmarks/benchmark_pipeline.py --http-fixture --only instant_calculator --runs 31
LOKI_OFFLINE_STRICT=1 uv run --offline --frozen python scripts/benchmarks/benchmark_pipeline.py --http-local --runs 31
```

To compare ordinary decoding to prompt lookup, run this once with `none` and once with `prompt_lookup`, on the same Mac with the same model and context settings:

```bash
LOKI_OFFLINE_STRICT=1 LOKI_PROMPT_CACHE_MB=512 LOKI_SPECULATIVE_MODE=none \
  uv run --offline --frozen python scripts/benchmarks/benchmark_pipeline.py --http-local --runs 7
```

The first round warms up the model and is excluded. Compare answer checks, `completion_ms` and `llm_ms`; the engine can count speculative batches under prefill, so its prefill and decode counters are not directly comparable across modes. These cases don't measure microphone or desktop latency.

On an Apple M4 with 16 GB RAM, using Gemma 4 E2B Q4 with an 8,192-token context, median HTTP reply times across the five chat cases ranged from 3.55 to 5.42 s with prompt lookup, and from 0.46 to 1.72 s with ordinary decoding. Both modes passed all 15 measured chat checks (three per case) and all 12 separate structured-action checks. The structured checks validate model output without executing it; this is not a benchmark of real desktop automation or other model configurations.

`--out` saves raw timings and p50/p95. The first run per scenario is printed in the raw report and excluded from percentiles; the first model-backed sample includes model initialization. These are headless HTTP timings, not microphone endpointing, audible speech, SwiftUI rendering, or real OS input latency.

Every request logs one `telemetry:` line per graph stage (plan, skill, route, observe, reason, act, reflect, finish), one per LLM call with its prompt and completion token counts, and a run summary that includes time spent outside any stage. The MLX backend reports time only, because it returns no token usage.

`scripts/benchmarks/benchmark_pipeline.py` runs the goals in `scripts/benchmarks/benchmark_goals.json` through the full pipeline after a normal server warmup, and prints median and p95 time per stage, LLM calls per run, tokens per call and memory use:

```bash
cd orchestration
uv run python scripts/benchmarks/benchmark_pipeline.py --out ../benchmark-baseline.json
uv run python scripts/benchmarks/benchmark_pipeline.py --only apps_list,calendar_read --runs 6
```

The first run of each goal is a warm-up and is not counted. The JSON output records the Mac model, RAM, macOS version, git commit and LLM settings next to the numbers, so results from different settings can be compared. Some goals act on your Mac (they open Calculator or Safari), so edit the goal file to suit your machine.

## Prompt Compression (optional)

Set `LOKI_PROMPT_COMPRESSION=1` to enable llmlingua-2 compression of long
`page_text` blocks before they're injected into the reason prompt.
Disabled by default — it loads an extra ~500MB transformer model on
first use, so only enable it once you've confirmed the latency tradeoff
is worth it for your workload.
