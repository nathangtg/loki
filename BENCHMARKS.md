# Benchmark Results

Measured results for LOKI's memory and latency work. Each entry records the machine, the commit, the exact
procedure and the numbers, so a run can be repeated and compared. Estimates and targets are not listed
here; only numbers that were measured.

The target for 8 GB Macs is a combined peak `phys_footprint` (the "Memory" column in Activity Monitor) of
**≤ 4.5 GB** for the orchestration server and LokiOrb together. Acceptance requires a real 8 GB Mac; the
results below come from a 16 GB Mac with the 8 GB profile forced.

## 2026-12-19: 8 GB memory profile

| | |
| :-- | :-- |
| Machine | Mac16,12, Apple M4, 16 GB RAM, macOS 27.3 |
| Base commit | `86a7738` plus the uncommitted `feat/8gb-memory-profile` changes |
| LLM | Gemma 4 E2B `Q4_K_M` GGUF (3.1 GB), llama.cpp via llama-cpp-python 0.3.33, `n_ctx=4096`, KV `q8_0` |
| Metric | `phys_footprint` from `proc_pid_rusage(RUSAGE_INFO_V4)` (`src/runtime_memory.py`), cross-checked against `footprint -p` and `vmmap -summary` |

### LLM process: llama-cpp prompt cache and mlock

Process footprint after loading the model, then after each of 10 short `call_llm` calls that rotate
between five system prompts (`num_predict=24`).

| Setting | After load | After 10 calls | Growth per call | Median call |
| :-- | --: | --: | --: | --: |
| Old defaults: `LOKI_MLOCK=1`, `LOKI_PROMPT_CACHE_MB=512` | 316 MB | **2,752 MB** | ~250 MB | 0.58 s |
| 8 GB profile: mlock off, prompt cache off, `n_batch=256` | 272 MB | **313 MB** | ~4 MB | 0.58 s |

- The growth comes from llama-cpp-python's `LlamaRAMCache`. After every completion, `save_state()` copies
  the logits buffer (up to 512 rows × 262,144 vocabulary × 4 bytes ≈ 512 MiB), and the cache keeps those
  copies outside its 512 MB cap. Turning the cache off gave no measurable latency cost on this workload.
- The GGUF itself shows up as 2.9 GB of resident **mapped file** in `vmmap`, which `phys_footprint` does
  not count. Without mlock those pages can be evicted, so on an 8 GB Mac also check swap and page-ins
  (`memory_budget.py` reports both).

### Dense embeddings: EmbeddingGemma-300M

Footprint added by loading each backend in the same process, and agreement between them on 56 UI labels
and 8 queries, after the 256-dimension MRL truncation the ranker uses.

| Backend | Load time | Footprint added | Cosine vs sentence-transformers (min / mean) | Top-10 overlap |
| :-- | --: | --: | :-- | --: |
| sentence-transformers (torch, fp32) | 1.73 s | **+1,511 MB** | reference | reference |
| llama.cpp GGUF, `embeddinggemma-300M-Q8_0` (`make embeddings-gguf`) | 0.34 s | **+335 MB** | 0.9999 / 0.9999 | 0.99 |

All 8 queries returned the same top result from both backends.

### Kokoro TTS (MLX)

Footprint of a process running only Kokoro after load, then after synthesising the same 70-character
sentence three times.

| Setting | After load | After synthesis | Peak |
| :-- | --: | --: | --: |
| Standard (MLX default cache) | 406 MB | 2,655–2,750 MB | 2,922 MB |
| 8 GB profile (`mx.set_cache_limit(256 MB)`, cache cleared after each synthesis) | 404 MB | 1,018–1,121 MB | 2,104 MB |

- The first synthesis loads Kokoro's text-to-phonemes pipeline (misaki → spaCy), which adds about
  330 MB. That pipeline imports torch and transformers without using them; they account for ~146 MB of
  it (see the torch entry below). An earlier draft of this file attributed the whole increase to torch,
  which was wrong.
- MLX's peak memory during one synthesis depends on segment length: 1,317 MB for the 70-character
  sentence in one segment, 912 MB for the same text as two shorter sentences.

### Not yet measured

- Moonshine STT, the Python baseline, and LokiOrb.
- The combined peak of both processes during a real session (`memory_budget.py`).
- Any run on a real 8 GB Mac.
- The MLX LLM backend (no MLX model is provisioned).

### How to reproduce

From `orchestration/`, with the model at `../models/gemma-4-E2B-it-Q4_K_M.gguf`.

LLM footprint (run once with the old settings and once with the 8 GB profile):

```bash
export LOKI_MODEL_PATH=$PWD/../models/gemma-4-E2B-it-Q4_K_M.gguf
cat > /tmp/llm_footprint.py <<'EOF'
import time
from src.inference import llm
from src.runtime_memory import phys_footprint
llm.call_llm("You are a test.", "hi", num_predict=1)
print("after load", phys_footprint() >> 20, "MB")
systems = ["You plan desktop tasks as JSON.", "You route goals to skills.", "You reflect on progress.",
           "You choose the next UI action.", "You answer briefly."]
for i in range(10):
    t = time.perf_counter()
    llm.call_llm(systems[i % 5] * 20, f"Goal {i}: open calculator and compute {i}+{i}.", num_predict=24)
    print(i, f"{time.perf_counter() - t:.2f}s", phys_footprint() >> 20, "MB")
EOF
LOKI_MEMORY_PROFILE=standard LOKI_MLOCK=1 LOKI_PROMPT_CACHE_MB=512 PYTHONPATH=. .venv/bin/python /tmp/llm_footprint.py
env -u LOKI_MLOCK -u LOKI_PROMPT_CACHE_MB LOKI_MEMORY_PROFILE=8gb PYTHONPATH=. .venv/bin/python /tmp/llm_footprint.py
```

Kokoro footprint (set `LOKI_MEMORY_PROFILE=standard` or `8gb`):

```bash
LOKI_MEMORY_PROFILE=8gb .venv/bin/python -c "
from src.audio.tts.adapter import KokoroStreamingAdapter
from src.runtime_memory import phys_footprint, lifetime_max_phys_footprint
a = KokoroStreamingAdapter(); a.load(); print('loaded', phys_footprint() >> 20)
for i in range(3):
    sum(1 for _ in a.synthesize('Your calendar is clear this afternoon, and you have two unread emails.', f's{i}'))
    print('synth', i, phys_footprint() >> 20)
print('peak', lifetime_max_phys_footprint() >> 20)"
```

Embedding parity needs both `make embeddings-gguf` and the gated `google/embeddinggemma-300m` in the
Hugging Face cache. Encode the same labels and queries with `embeddings._LlamaCppEmbeddingBackend` and
`SentenceTransformer("google/embeddinggemma-300m")` (`encode_query` / `encode_document`), apply
`embeddings._apply_mrl`, then compare cosine similarity and top-10 rankings.

Combined footprint of a running server and LokiOrb:

```bash
uv run --frozen python scripts/benchmarks/memory_budget.py --watch 120 --out /tmp/mem.json
uv run --frozen python scripts/benchmarks/memory_budget.py --drive --voice-wav command.wav --out /tmp/mem.json
```

## 2026-12-19: Phase C baseline (C1/C2)

Machine Mac16,12, Apple M4, 16 GB RAM, macOS 27.3. Base commit `9fffc70` (Phase A merged);
the pipeline/HTTP/ablation runs also had the shared system preamble from D5 (`perf/shared-system-preamble`)
in the working tree. Profile is `standard` (the 16 GB machine does not force the 8 GB profile).

### C1 — combined idle footprint (server + LokiOrb)

`memory_budget.py --watch 120` against a running `make dev`. Measured with explicit
`--server-pid`/`--orb-pid` because the default `_pgrep` picked the `uv run` wrapper (fixed in
`fix/benchmark-scripts`).

| Process | Peak phys_footprint |
| :-- | --: |
| orchestration server (llama.cpp, Gemma 4 E2B Q4_K_M loaded) | 446.5 MB |
| LokiOrb | 88.4 MB |
| **Combined** | **534.9 MB** at t=11.4 s (budget 4500 MB → OK) |

`vm_stat` delta over the sample: pageins 101,513, swapins 6,984, swapouts 3,024 — the 3.1 GB GGUF
shows up as mapped file (not counted in `phys_footprint`) and is being paged on the 16 GB machine.
This fills the "combined peak" gap from the 8 GB section. A `--voice-wav` active run was skipped
(no `command.wav` present).

### C2 — pipeline latency (in-process, `benchmark_pipeline.py --runs 6`)

Warm-up (one process): STT +162 MB RSS / +110 MB footprint, LLM **+3,059 MB RSS / +297 MB footprint**.
phys_footprint: 84 MB → 491 MB after warm-up, **2,195 MB peak**; RSS peak 4,798 MB.

Per goal, median / p95 over the 5 counted runs:

| Goal | Route | Total p50/p95 | Notes |
| :-- | :-- | --: | :-- |
| chat | plan only, 1 LLM call | 1.29 s / 1.33 s | prefill 483/484 ms, decode 325/336 ms, cache hit 91.2% |
| open_app | instant command, 0 LLM | 0.10 s / 0.13 s | |
| mail_unread | skill, read-only | 0.18 s / 0.29 s | 0 LLM calls |
| open_and_search | skill (web_search) | 2.62 s / 2.78 s | prefill 969/972 ms, cache hit 77.6% |
| finder_spotlight | skill, read-only | 1.80 s / 1.86 s | |
| system_volume_read | skill, read-only | 1.55 s / 1.77 s | |

### C2 — authenticated HTTP latency (`benchmark_pipeline.py --http-local --runs 31`, strict offline)

HTTP listener ready in 3.8 ms. Read-only `/assist` chat cases, 30/30 verified each:

| Case | Completion p50/p95 | Prefill p50/p95 | Decode p50/p95 |
| :-- | --: | --: | --: |
| apps_list (no LLM) | 2.26 / 2.84 ms | — | — |
| chat_units | 1,314.7 / 1,574.1 ms | 962 / 1,252 ms | 71.4 / 86.2 ms |
| chat_capital | 1,124.9 / 1,347.7 ms | 832 / 1,051 ms | 46.7 / 56.2 ms |
| chat_math | 1,907.0 / 2,559.3 ms | 1,328 / 1,888 ms | 23.1 / 32.2 ms |
| chat_explanation | 3,013.7 / 3,483.8 ms | 1,921 / 2,216 ms | 250 / 284 ms |

### Ablation suite (`evaluate_thesis_ablation.py --skip-embeddings`)

All checks PASS (after fixing the `_format_locator_elements` unpack in `fix/benchmark-scripts`):

- AX Mach-IPC batching speedup: Dock 1.89×, MenuBarAgent 2.59×, Devin 9.31×, Finder 17.07×.
- Multi-turn prompt prefix stability: 85.7% shared user-prompt prefix (+ 100% of `REASON_SYSTEM`).
- Deterministic locator disambiguation, `AXNode` cache resolution, `.sdef` introspection (8 apps),
  and the tier-0 skill suite (Spotlight, recent files, PDF metadata, clipboard, volume, network,
  Shortcuts, cross-step findings, enum-constrained GBNF, plan mutation, fast-gate, `@Container`
  disambiguation, shortcut extraction 7.86 ms, doc-vector cache 0.047 ms) all report PASS.

### How to reproduce

```bash
# C1 (server + LokiOrb already running via `make dev`)
cd orchestration
uv run --frozen python scripts/benchmarks/memory_budget.py --watch 120 --server-pid "$(pgrep -f 'server.py --port' | tail -1)" --orb-pid "$(pgrep -x LokiOrb)" --out /tmp/mem_c1.json
# C2
uv run --frozen python scripts/benchmarks/benchmark_pipeline.py --runs 6 --out /tmp/pipeline_c2.json
LOKI_OFFLINE_STRICT=1 uv run --frozen python scripts/benchmarks/benchmark_pipeline.py --http-local --runs 31 --out /tmp/http_c2.json
uv run --frozen python scripts/benchmarks/evaluate_thesis_ablation.py --skip-embeddings
```

## 2026-12-19: Accessibility tree walk (gate for a Swift rewrite)

Same machine and commit as above. The question: should `ax_locator.build_locator_tree` (run on every
observe and on locator-cache misses in act) move to native Swift? The rule set beforehand: rewrite only
if observe p95 stays above 300 ms after in-place fixes **and** more than 40% of the walk time is spent in
Python rather than waiting on the target app.

Apps that were already running were walked read-only. Python times are the median of 6 warm runs; Swift
times are the median of 6 warm runs after one warm-up.

| App | Nodes | Python today | Python share | Python, AXValue fix only | Native Swift walk | Python (fixed) ÷ Swift |
| :-- | --: | --: | --: | --: | --: | --: |
| Finder | 26 | 25–27 ms | 48% | 16.3 ms | 9.5 ms | 1.7× |
| Safari | 97 | 89–104 ms | 53% | 67.5 ms | 36.8 ms | 1.8× |
| Microsoft Edge | 360 | 169–252 ms | 63% | 49.5 ms | 27.2 ms | 1.8× |

- Most of today's Python time is one bug. `_parse_pos_val` and `_parse_size_val` in `ax_locator.py` try
  `pos.x`, which always raises on an `AXValueRef`, then fall back to `str()` plus a regex. That costs
  ~108 µs per value, so ~217 µs per node. `AXValueGetValue(value, kAXValueCGPointType, None)` takes
  ~0.6 µs.
- With that fixed, the whole observe step for these apps is 16–68 ms. The remaining Python-vs-Swift gap
  is 7–31 ms per walk. That is under 5% of one LLM call (0.4–0.7 s for short prompts in the table above).
- Checking a cached element before acting (`verify_ax_node_fresh`, one AX round trip) takes 0.31–0.38 ms.
- **Gate result:** observe stays far below 300 ms once the parsing fix is in, so a Swift rewrite is
  **not justified** for these apps. These trees are small. A content-heavy web page can have thousands
  of nodes, so re-run the gate on one before closing the question. At ~137 µs per node for Edge after the
  fix, 3,000 nodes would take ~0.4 s, so the planned node budget for observe matters more than the language.

### How to reproduce

- **Python:** wrap `AXUIElementCopyMultipleAttributeValues` in `ax_locator._AS_CACHE` with a timer. Run
  `build_locator_tree(pid)` once to warm up, then 6 more times per app. The Python share is total time
  minus time inside that call.
- **Fix:** for the "AXValue fix" column, swap in `_parse_pos_val`/`_parse_size_val` versions that call
  `AXValueGetValue`.
- **Swift baseline:** a standalone `swiftc -O` program that walks the same 12 attributes to depth 22,
  prunes unfocused menus, and decodes position and size with `AXValueGetValue`.

## 2026-12-19: MLX constrained decoding (gate for a Rust or Go rewrite)

Same machine and commit as above. `src/inference/mlx_grammar.py` computes an allowed-token mask on every
generated token when the MLX backend uses a grammar (the llama.cpp backend does this in C++ instead). This
was the one CPU-bound pure-Python hot path found in the audit, so it was the only plausible Rust target.

The test replays the reason-step output `{"action":"click","target":"[07]"}` (9 tokens after the forced
prefix) through `SchemaConstraintState.allowed_mask`. It uses the 262,144-token Gemma tokenizer from the
local `google/embeddinggemma-300m` cache and the action grammar constrained to 25 element indices.

| Implementation | Constrained overhead for one action | Slowest token |
| :-- | --: | --: |
| Current: Python loop over all 262,144 token strings per token | **964 ms** | 262 ms |
| Prototype: token-string → id index, look up only prefixes of the expected literal or enum value | **0.5 ms** | 0.22 ms |

- Both produced identical masks for all 10 steps.
- The one-off vocabulary table build (`_build_vocab_table`) takes 0.4 s.
- **Gate result:** an algorithm change in Python removes ~99.95% of the cost, so a Rust or Go rewrite has
  nothing left to win here.

### How to reproduce

Load the tokenizer with `AutoTokenizer.from_pretrained("google/embeddinggemma-300m")` (offline), build
`mlx_grammar._build_vocab_table`, and create the grammar with
`grammars._constrain_index_grammar(grammars.ACTION_GRAMMAR, ("[00]", …, "[24]"))`. Then time
`SchemaConstraintState(grammar, initial_prefix='{"action":"').allowed_mask(text, vocab)` for each decoded
prefix of the target action.

## 2026-12-19: torch in the Kokoro voice path (port or remove?)

Same machine and commit as above. Question: is it worth porting the part of the voice pipeline that pulls
in torch?

Where torch comes from (import traces):
- `thinc/compat.py` runs `try: import torch` only to check whether torch is available. spaCy's small
  English model (`en_core_web_sm`) runs on thinc's NumPy ops and never calls torch.
- `spacy-curated-transformers` is installed only because `misaki[en]` lists it in its `en` extra. spaCy
  loads it as a plugin and it imports `transformers`. Nothing in LOKI uses its transformer models
  (Kokoro's pipeline runs misaki with `trf=False`).

Text-to-phonemes step on its own (`misaki.en.G2P(trf=False)`), measured in a fresh process. "Absent"
simulates an install without torch, transformers and the curated-transformers packages (imports fail and
the plugin entry points are hidden):

| | Footprint added | of which `import misaki` | of which spaCy model load | Time per sentence | Phonemes |
| :-- | --: | --: | --: | --: | :-- |
| torch installed | 333 MB | 193 MB | 139 MB | 1.1 ms | reference |
| torch absent | 187 MB | 68 MB | 118 MB | 1.1 ms | identical |

Full Kokoro with the 8 GB profile (70-character sentence, three syntheses):

| | After synthesis | Peak | Synthesis works |
| :-- | --: | --: | :-- |
| torch installed | 980–1,050 MB | 2,093 MB | yes |
| torch absent | 851–884 MB | 1,956 MB | yes |

- Removing torch saves **~146 MB** of footprint and ~0.5 GB on disk (torch alone is 486 MB in
  `site-packages`). Phonemes are identical. Kokoro's audio isn't bit-reproducible between runs even with
  torch, so output was checked by successful synthesis and identical phonemes.
- After that, the whole text-to-phonemes step costs 187 MB and 1.1 ms per sentence. Porting it to Swift,
  Rust or Go would save at most that 187 MB, with phoneme-drift risk and a lexicon and POS-tagger rewrite.
  Removing the unused packages captures the torch cost with no code changes.
- Packages that require torch (from `uv.lock`): `sentence-transformers`, `llmlingua` (plus its
  `accelerate`), and `misaki[en]` → `spacy-curated-transformers` → `curated-transformers`. `transformers`
  itself stays, because `mlx-lm` and `mlx-audio` require it.

### How to reproduce

In a fresh process, install a `sys.meta_path` finder that raises `ModuleNotFoundError` for `torch`,
`transformers`, `curated_transformers` and `spacy_curated_transformers`. Also wrap
`importlib.metadata.entry_points` to drop entry points whose value starts with
`spacy_curated_transformers`. Then construct `misaki.en.G2P(trf=False, british=False, fallback=None)` (or
`KokoroStreamingAdapter`) and read `src.runtime_memory.phys_footprint()` before and after.

## 2026-12-19: Merged fixes re-measured on `main` (`4e14a52`)

Same machine. These values are cited in CP2 §4.2.6 (Table 4.3, Figure 4.5).

**Accessibility walk, same-session comparison.** One process alternated the pre-fix position/size decoder
(exception + regex) with the merged `AXValueGetValue` decoder, two rounds each. Values are the better
round's median of eight warm walks. The Swift walker ran immediately after, on the same trees.

| App (elements) | Before fix | `main` | Native Swift | `main` ÷ Swift |
| :-- | --: | --: | --: | --: |
| Finder (26) | 18.0 ms | 6.4 ms | 6.2 ms | 1.0× |
| Safari (98) | 59.2 ms | 20.0 ms | 12.0 ms | 1.7× |
| Microsoft Edge (157) | 59.7 ms | 21.9 ms | 12.8 ms | 1.7× |

- Python's share of the walk on `main` is 38–48%, measured as time outside
  `AXUIElementCopyMultipleAttributeValues`.
- `verify_ax_node_fresh` takes 0.04–0.08 ms.
- Absolute times are lower than in the earlier gate entry for every configuration, Swift included, so
  machine load differed between sessions. Compare values within one table only.

**MLX constraint mask on `main`.** Same replay as the earlier MLX entry: 0.11 ms total for the 10 steps,
slowest step 0.03 ms. The vocabulary table takes 0.53 s to build once. The pre-fix value (964 ms) comes from
the earlier session.

**Regression on `main`.** 623 Python tests pass, Ruff is clean, `swift build` passes, and `LokiOrbChecks`
reports 44 passing checks.

## 2026-12-23: PyObjC, Pillow, and Vision OCR baseline (pre-`LokiMacBridge`)

Same machine (Mac16,12, Apple M4, 16 GB RAM). Base commit `b65a250` on `chore/code-optim`.
Measured to establish the before-migration baseline for [MIGRATION_PLANNING.md](MIGRATION_PLANNING.md).

### Isolated per-framework `phys_footprint` and import time (fresh Python 3.12 process)

| Import | `phys_footprint` before → after | Delta | Import time |
| :-- | --: | --: | --: |
| `ApplicationServices` only | 10.1 → 94.4 MB | **+84.3 MB** | 204 ms |
| `Cocoa` only | 10.1 → 91.8 MB | **+81.8 MB** | 145 ms |
| `Quartz` only | 10.1 → 94.2 MB | **+84.1 MB** | 187 ms |
| `Vision` (`objc.loadBundle`) only | 10.1 → 116.3 MB | **+106.2 MB** | 238 ms |
| `PIL.Image` + `ImageDraw` only | 10.1 → 21.8 MB | **+11.7 MB** | 28 ms |
| `pyautogui` only | 10.0 → 99.4 MB | **+89.5 MB** | 295 ms |

### Cumulative in one Python process (all macOS UI modules loaded)

| Step | `phys_footprint` | Delta | Peak RSS (`ru_maxrss`) | Import time |
| :-- | --: | --: | --: | --: |
| Baseline Python | 11.4 MB | — | 18.1 MB | — |
| + `ApplicationServices` | 94.6 MB | +83.2 MB | 127.1 MB | 342.7 ms |
| + `Cocoa` | 94.6 MB | +0.0 MB | 127.1 MB | 0.0 ms |
| + `Quartz` | 94.6 MB | +0.0 MB | 127.1 MB | 0.0 ms |
| + `Vision` (`objc.loadBundle`) | **305.6 MB** | **+211.0 MB** | 369.3 MB | 885.0 ms |
| + `PIL.Image` | 307.5 MB | +1.8 MB | 370.0 MB | 102.6 ms |
| + `pyautogui` | **311.5 MB** | +4.0 MB | **374.9 MB** | 147.4 ms |

### Runtime latency (warm, headless shell)

| Operation | Result |
| :-- | --: |
| `cgevent_poster.list_on_screen_windows()` (5 windows, 20 runs) | p50 **0.47 ms**, p95 6.92 ms |
| `window_capture.downscale_to_logical()` (synthetic 2940×1912 PNG → 1280 px, 6 runs) | p50 **39.5 ms**, max 42.0 ms |
| `window_capture.redact_secure_fields()` (1 rect, 6 runs) | p50 **5.5 ms**, max 5.6 ms |
| `ocr._run_apple_vision_ocr()` cold (incl. `Vision` bundle load) | **340.9 ms** (+130.2 MB footprint) |
| `ocr._run_apple_vision_ocr()` warm (5 runs) | p50 **42.3 ms** |

- **Key finding:** The largest resource win from `LokiMacBridge` is **memory footprint**, not just CPU latency. Loading `ApplicationServices`/`Cocoa`/`Quartz` adds **~83 MB** to the Python server, and loading `Vision` via PyObjC adds **another +211 MB** (total **~300 MB `phys_footprint` / ~357 MB peak RSS** in Python).
- Live AX tree walks could not be re-run in this shell (`AXIsProcessTrusted: False`); see the 2026-12-19 AX walk tables above (Finder 6.4 ms vs 6.2 ms Swift, Safari 20.0 ms vs 12.0 ms Swift, Edge 21.9 ms vs 12.8 ms Swift) for the existing latency baseline.
- Warm `ocr._run_apple_vision_ocr()` returned `lines=[]` on the synthetic low-contrast Pillow bitmap; re-run with a real screenshot when verifying Phase 2 OCR parity.

### Phase 1 Before/After: `LokiMacBridge` (AX / AppKit helper vs. PyObjC)

Same machine, same session. Measured `ax_locator.resolve_frontmost_target_pid()` (cold) followed by
30 warm `ax_locator.find_app_pid("Finder")` calls, comparing `LOKI_MAC_BRIDGE=0` (legacy PyObjC) against
`LOKI_MAC_BRIDGE=1` (persistent Swift helper, debug build).

| Metric | Before (`LOKI_MAC_BRIDGE=0`) | After (`LokiMacBridge`) | Change |
| :-- | --: | --: | --: |
| Python `phys_footprint` delta | +60.5 MB (71.9 → 132.4 MB) | **+0.0 MB** (72.0 → 72.0 MB) | **-60.5 MB** |
| `LokiMacBridge` `phys_footprint` | — | **2.6 MB** | +2.6 MB |
| **Combined `phys_footprint` delta** | **+60.5 MB** | **+2.6 MB** | **-57.9 MB (-95.7%)** |
| PyObjC modules loaded | `true` | **`false`** | eliminated |
| Cold `resolve_frontmost_target_pid()` | 140.8 ms | **7.2 ms** | **19.6× faster** |
| Warm `find_app_pid("Finder")` p50 / p95 | 0.070 / 0.104 ms | 0.099 / 0.171 ms | +0.029 ms IPC RTT |

- Live `ax.snapshot` parity & timing could not be run in this shell (`AXIsProcessTrusted: False`); run from a Terminal with Accessibility permission granted to compare live Finder/Safari/Edge trees.

### Phase 2 Before/After: `LokiMacBridge` (Apple Vision OCR + `display.scale` vs. PyObjC + `pyautogui`)

Same machine, same session (run outside the sandbox so Vision's text-recognition model could load).
Measured `ocr.get_scale_factor()` + cold `ocr._run_apple_vision_ocr()` + 5 warm OCR calls on a rendered
1280×720 high-contrast PNG with 3 lines of text.

| Metric | Before (`LOKI_MAC_BRIDGE=0`, PyObjC + `pyautogui`) | After (`LokiMacBridge`, Swift) | Change |
| :-- | --: | --: | --: |
| Python `phys_footprint` delta | +356.9 MB (72.0 → 428.9 MB) | **+0.0 MB** (71.9 → 71.9 MB) | **-356.9 MB** |
| `LokiMacBridge` `phys_footprint` | — | **76.1 MB** | +76.1 MB |
| **Combined `phys_footprint` delta** | **+356.9 MB** | **+76.1 MB** | **-280.8 MB (-78.7%)** |
| PyObjC modules loaded | `true` | **`false`** | eliminated |
| `pyautogui` loaded | `true` | **`false`** | eliminated |
| Warm Vision OCR p50 | 81.5 ms | **64.4 ms** | **1.27× faster** |
| Cold Vision OCR (post-ANE compile) | — *(28.1 s first-ever compile)* | **168.3 ms** | — |
| Extracted text parity | 3/3 lines exact | **3/3 lines exact** | identical |

- First-ever cold compile of Vision's accurate model took ~15–28 s; `ocr.py` uses `timeout=45.0` so the initial compile does not trigger a fallback into PyObjC.

### Phase 3 Before/After: `LokiMacBridge` (`CGEvent` / window listing vs. PyObjC `Quartz`)

Same machine, same session. Measured `cgevent_poster.list_on_screen_windows()` (cold + 30 warm runs)
and `get_poster().release_all()`, comparing `LOKI_MAC_BRIDGE=0` (PyObjC `Quartz`) against
`LOKI_MAC_BRIDGE=1` (persistent Swift helper, debug build).

| Metric | Before (`LOKI_MAC_BRIDGE=0`, PyObjC `Quartz`) | After (`LokiMacBridge`, Swift) | Change |
| :-- | --: | --: | --: |
| Python `phys_footprint` delta | +62.5 MB (71.8 → 134.4 MB) | **+0.0 MB** (72.0 → 72.0 MB) | **-62.5 MB** |
| `LokiMacBridge` `phys_footprint` | — | **3.7 MB** | +3.7 MB |
| **Combined `phys_footprint` delta** | **+62.5 MB** | **+3.7 MB** | **-58.8 MB (-94.1%)** |
| PyObjC modules loaded | `true` | **`false`** | eliminated |
| Warm `list_on_screen_windows()` p50 | 0.508 ms | **0.469 ms** | **1.08× faster** |
| Warm `list_on_screen_windows()` p95 | 4.506 ms | **1.623 ms** | **2.78× faster** |
| Window count / `release_all` parity | 5 / 0 | **5 / 0** | identical |

### Phase 4 Before/After: `readiness.py` + `instant.py` (PyObjC-free server startup)

Same machine, same session. Measured `readiness.readiness()` (cold + 30 warm runs) comparing
`LOKI_MAC_BRIDGE=0` (PyObjC `ApplicationServices`) against `LOKI_MAC_BRIDGE=1` (persistent Swift helper).

| Metric | Before (`LOKI_MAC_BRIDGE=0`, PyObjC) | After (`LokiMacBridge`, Swift) | Change |
| :-- | --: | --: | --: |
| Python `phys_footprint` delta | +64.0 MB (83.5 → 147.5 MB) | **+0.0 MB** (83.0 → 83.0 MB) | **-64.0 MB** |
| `LokiMacBridge` `phys_footprint` | — | **3.0 MB** | +3.0 MB |
| **Combined `phys_footprint` delta** | **+64.0 MB** | **+3.0 MB** | **-61.0 MB (-95.3%)** |
| PyObjC modules loaded | `true` | **`false`** | eliminated |
| Warm `/ready` p50 | 0.007 ms | 0.360 ms | +0.353 ms IPC RTT |

## 2026-12-25: Strict-offline structured inference baseline

Apple M4 with 16 GiB, macOS 27.4, Python 3.12.11, base `1487b6c` plus the benchmark harness
in this change. Both runs used the verified local Gemma 4 E2B Q4_K_M GGUF,
llama-cpp-python 0.3.33 with Metal offload, in process, `n_ctx=4096`, KV `q8_0`, and greedy
decoding. The harness generated action JSON without executing any action. Each profile ran in
a fresh process with one interleaved warm-up round excluded and 30 measured rounds per case.

All timings are p50 / p95 in milliseconds. Prefill and decode are llama.cpp context timings;
call spans `call_llm` and also includes work outside those two counters.

| Profile | Case | Call | Prefill | Decode | Verified |
| :-- | :-- | --: | --: | --: | --: |
| Standard (512, mlock on) | Type text | 1,037.4 / 1,111.3 | 164.3 / 181.5 | 427.1 / 470.8 | 30/30 |
| | Click | 691.3 / 761.8 | 214.3 / 240.0 | 224.9 / 251.8 | 30/30 |
| | Open app | 560.7 / 617.0 | 113.6 / 124.7 | 223.9 / 253.0 | 30/30 |
| | Done | 464.5 / 518.3 | 168.3 / 186.1 | 143.8 / 164.4 | 30/30 |
| Forced 8 GB (256, mlock off) | Type text | 1,412.9 / 1,583.7 | 230.0 / 262.1 | 513.3 / 555.4 | 30/30 |
| | Click | 922.6 / 1,016.8 | 263.5 / 288.1 | 278.0 / 296.3 | 30/30 |
| | Open app | 781.0 / 827.1 | 149.8 / 161.7 | 267.8 / 281.7 | 30/30 |
| | Done | 625.6 / 706.2 | 218.3 / 245.7 | 179.8 / 196.1 | 30/30 |

Both profiles had the same median token counts per case:

| Case | Prompt | Engine evaluated prompt | Engine reused | Completion |
| :-- | --: | --: | --: | --: |
| Type text | 628 | 74 | 20 | 21 |
| Click | 663 | 109 | 10 | 11 |
| Open app | 605 | 51 | 10 | 11 |
| Done | 642 | 88 | 6 | 7 |

| Profile | Cold first result (from runner entry) | `phys_footprint` after warm-up / at end / lifetime peak | Measured-round page-ins / swap-ins / swap-outs |
| :-- | --: | --: | --: |
| Standard | 3,985.8 ms | 507.0 / 569.0 / 569.0 MiB | 39,127 / 0 / 0 |
| Forced 8 GB | 3,731.2 ms | 480.6 / 533.6 / 533.6 MiB | 9,026 / 0 / 0 |

Cold first result includes GGUF verification, loading and the first complete response; the
OS page cache was not flushed. The VM counters are system-wide, not attributable to the
benchmark process. `phys_footprint` is for the inference process and does not account for all
resident mapped model pages. The forced profile on this host does not qualify the 8 GB budget.

**Decision:** No batch sweep or setting change. On the standard profile, prefill exceeded
decode in only 30 of 120 calls, and no warm call reported more than 109 evaluated prompt
tokens. The two profiles also differed in mlock, so their latency difference does not establish
a batch-size effect. No candidate advanced to the HTTP check. In standard-profile calls,
the median time outside prefill and decode was 152.3–443.8 ms depending on the case (calculated
per call before taking the median). Profile that gap and decode on the current backend before
deciding whether to tune inference further. These runs neither measure MLX grammar performance
nor establish a reason to change Metal eviction policy.

### How to reproduce

From `orchestration/`, with the existing GGUF in `../models/`, run the two profiles sequentially:

```bash
export LOKI_IGNORE_SAVED_MODEL=1 LOKI_LLM_BACKEND=llamacpp LOKI_INFER_MODE=inprocess LOKI_OFFLINE_STRICT=1
export LOKI_MODEL_PATH="$PWD/../models/gemma-4-E2B-it-Q4_K_M.gguf" LOKI_MODEL_PATH_SHA256=
export LOKI_N_CTX=4096 LOKI_N_GPU_LAYERS=-1 LOKI_KV_TYPE=8 LOKI_CHAT_FORMAT=auto
export LOKI_PROMPT_CACHE_MB=0 LOKI_SPECULATIVE_MODE=none LOKI_LORA_PATH= LOKI_DRAFT_MODEL_PATH= LOKI_MMPROJ_PATH=
out=$(mktemp -d "${TMPDIR:-/tmp}/loki-inference.XXXXXX")
LOKI_MEMORY_PROFILE=standard LOKI_N_BATCH=512 LOKI_MLOCK=1 \
  uv run --frozen python scripts/benchmarks/benchmark_models.py --label standard-512 --runs 30 --out "$out/standard-512.json"
LOKI_MEMORY_PROFILE=8gb LOKI_N_BATCH=256 LOKI_MLOCK=0 \
  uv run --frozen python scripts/benchmarks/benchmark_models.py --label forced-8gb-256 --runs 30 --out "$out/forced-8gb-256.json"
```

## 2026-12-25: Native llama-server versus the Python binding

Same M4 with 16 GiB and macOS 27.4; base `1421820` plus the comparison harness. Python used
llama-cpp-python 0.3.33; the installed native server was build 9850 (`4f31eedb0`).
The runner sent the native server the exact token IDs captured from Loki's Python chat
formatter, plus the same verified GGUF, GBNF action grammar, stop strings, penalties, and
greedy temperature. Both had one request in flight, context 4096, batch and microbatch 512,
full Metal offload and SWA, `q8_0` KV, mlock, and 5 decode / 10 batch threads. Both reused
live prompt KV, with no separate prompt RAM cache. The Python model was closed before
starting the private Unix-socket worker. No actions were executed.

**Warm call latency** (p50 / p95, milliseconds; 30 measured interleaved rounds after one
warm-up round):

| Case | Python | Native | Native speedup (p50) | Matched parsed decisions |
| :-- | --: | --: | --: | --: |
| Type text | 1,095.6 / 1,131.1 | 794.4 / 856.7 | 1.38x | 30/30 |
| Click | 735.3 / 774.9 | 613.6 / 658.2 | 1.20x | 30/30 |
| Open app | 592.3 / 623.8 | 454.5 / 488.6 | 1.30x | 30/30 |
| Done | 488.7 / 509.1 | 445.8 / 468.9 | 1.10x | 30/30 |

- Each backend passed 120/120 fixture checks. Both evaluated the same number of prompt
  tokens per case (74, 109, 51, and 88 respectively). Native reported one more completion
  token per case; parsed output parity does not imply token or stop-count parity.
- The Python runner's lifetime physical footprint was 593.7 MiB; the native worker's
  was 221.8 MiB. This is not a system-memory comparison: the processes include different
  software and the figures do not fully account for mapped model pages.
- A separate five-round diagnostic inserted a GPU synchronization before each Python
  `sample` call. For click, median time per request was 570.2 ms in the inserted wait and
  415.9 ms inside `sample` after the wait. All 20 decisions matched in that run. The
  diagnostic changes the schedule and is not part of the headline comparison. Native
  `/completion` does not expose a separate sampler clock; its `predicted_ms` is a server
  generation interval, not the same counter as Python's `t_eval_ms`.
- The installed native source
  [checks the sampled candidate against the grammar first](https://github.com/ggml-org/llama.cpp/blob/4f31eedb0/common/sampling.cpp#L577-L623)
  and applies the grammar to all candidates only when it needs to resample. The Python
  binding puts the grammar in the sampling chain before greedy selection. That's a concrete
  difference to isolate next, not proof that it accounts for the entire gain. The two
  builds use different engine revisions, and direct native `/completion` bypasses both
  chat formatting and Loki's Rust router. No production backend was switched.

From `orchestration/` with the same already installed `llama-server` and verified local GGUF:

```bash
out=$(mktemp -d "${TMPDIR:-/tmp}/loki-native-results.XXXXXX")
uv run --frozen python scripts/benchmarks/benchmark_llama_native.py --out "$out/native.json"
uv run --frozen python scripts/benchmarks/benchmark_llama_native.py \
  --runs 5 --split-sample-wait --out "$out/sampling-diagnostic.json"
```
