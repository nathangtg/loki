(() => {
    "use strict";

    const NS = "http://www.w3.org/2000/svg";
    const reduceMotion = window.matchMedia(
        "(prefers-reduced-motion: reduce)",
    ).matches;

    const svgEl = (name, attrs = {}) => {
        const node = document.createElementNS(NS, name);
        for (const [k, v] of Object.entries(attrs)) {
            if (v !== undefined) node.setAttribute(k, String(v));
        }
        return node;
    };

    const fmtMB = (mb) =>
        mb >= 1024
            ? `${(mb / 1024).toFixed(2)} GB (${Math.round(mb).toLocaleString()} MB)`
            : `${Math.round(mb).toLocaleString()} MB`;

    /* 1. Animated Apple Silicon Floorplan --------------------------------------- */

    const stage = document.querySelector("[data-arch-stage]");
    if (stage) {
        const MEM_MAX_MB = 8192;
        const TRACK_X = 42;
        const TRACK_Y = 418;
        const TRACK_W = 876;
        const TRACK_H = 36;
        const MMAP_GGUF_MB = 2963; // 3,106,738,272 bytes = 2,962.8 MiB

        const SCENARIOS = {
            idle: {
                modeLabel: "PROFILE: 8 GB · LOKI_INFER_MODE=inprocess",
                phases: [
                    {
                        text: "Baseline idle: LokiOrb (88 MB) and Python server (447 MB) stay quiet while Gemma 4 E2B sits in evictable mmap pages.",
                        nodes: ["orb", "orch"],
                        wires: ["cpu-mem"],
                        lock: "_infer_lock: IDLE",
                        mem: { orb: 282, llm: 253, aux: 0, cache: 0, mmap: MMAP_GGUF_MB },
                    },
                    {
                        text: "loki-runtime polls proc_pid_rusage, OS memory pressure, and thermal state every 2 seconds (535 MB << 3,800 MB Warn).",
                        nodes: ["runtime", "orch"],
                        wires: ["rt-orch", "cpu-mem"],
                        lock: "_infer_lock: IDLE",
                        mem: { orb: 282, llm: 253, aux: 0, cache: 0, mmap: MMAP_GGUF_MB },
                    },
                    {
                        text: "GPU stays dormant; zero tokens decoded and zero network sockets opened.",
                        nodes: ["orb", "runtime"],
                        wires: ["cpu-mem"],
                        lock: "_infer_lock: IDLE",
                        mem: { orb: 282, llm: 253, aux: 0, cache: 0, mmap: MMAP_GGUF_MB },
                    },
                ],
            },
            fast: {
                modeLabel: "ROUTE: INSTANT / READ-ONLY SKILL · 0 LLM CALLS",
                phases: [
                    {
                        text: "User submits command in LokiOrb → POST /assist over loopback 127.0.0.1:9820 with Keychain Bearer token.",
                        nodes: ["orb", "orch"],
                        wires: ["orb-orch"],
                        lock: "_infer_lock: UNUSED (0 LLM)",
                        mem: { orb: 282, llm: 253, aux: 0, cache: 0, mmap: MMAP_GGUF_MB },
                    },
                    {
                        text: "graph.runner matches deterministic skill / instant command and clears SafetyGate in microseconds, so the GPU never wakes.",
                        nodes: ["orch"],
                        wires: ["cpu-mem"],
                        lock: "_infer_lock: UNUSED (0 LLM)",
                        mem: { orb: 290, llm: 253, aux: 0, cache: 0, mmap: MMAP_GGUF_MB },
                    },
                    {
                        text: "Action completes via AppleScript / AX in 0.10–0.18 s median and streams reply back to LokiOrb.",
                        nodes: ["orch", "orb"],
                        wires: ["orb-orch"],
                        lock: "_infer_lock: UNUSED (0 LLM)",
                        mem: { orb: 282, llm: 253, aux: 0, cache: 0, mmap: MMAP_GGUF_MB },
                    },
                ],
            },
            agent: {
                modeLabel: "ROUTE: VOICE → LANGGRAPH → METAL GPU → ACT",
                phases: [
                    {
                        text: "16 kHz mono PCM chunks stream from LokiOrb to Moonshine Tiny (draft, 45 MB) → Small (verifier, 142 MB) on CPU.",
                        nodes: ["orb", "stt"],
                        wires: ["orb-stt", "cpu-mem"],
                        lock: "_infer_lock: IDLE",
                        mem: { orb: 310, llm: 272, aux: 0, cache: 0, mmap: MMAP_GGUF_MB },
                    },
                    {
                        text: "Final transcript enters Orchestration; LokiMacBridge (native Swift) walks AXUIElement Mach IPC (16–68 ms Python baseline, ~1.7–1.8× faster in Swift) and lazy EmbeddingGemma ranks labels (+335 MB).",
                        nodes: ["stt", "orch", "aux"],
                        wires: ["stt-orch", "orch-aux", "cpu-mem", "gpu-mem"],
                        lock: "_infer_lock: EMBEDDING RANK",
                        mem: { orb: 310, llm: 272, aux: 335, cache: 0, mmap: MMAP_GGUF_MB },
                    },
                    {
                        text: "Orchestration acquires _infer_lock → llama.cpp Metal runs Gemma 4 E2B prefill (483 ms, 91.2% prefix reuse) + GBNF JSON decode (325 ms).",
                        nodes: ["orch", "llm"],
                        wires: ["orch-llm", "gpu-mem"],
                        lock: "_infer_lock: HELD BY GPU",
                        mem: { orb: 310, llm: 313, aux: 335, cache: 0, mmap: MMAP_GGUF_MB },
                    },
                    {
                        text: "SafetyGate validates the JSON action; Background mode posts AX / CGEventPostToPid without moving the user's cursor.",
                        nodes: ["orch", "orb"],
                        wires: ["orb-orch", "cpu-mem"],
                        lock: "_infer_lock: RELEASED",
                        mem: { orb: 310, llm: 313, aux: 335, cache: 0, mmap: MMAP_GGUF_MB },
                    },
                    {
                        text: "Spoken reply synthesizes via macOS say (0 MB) or capped Kokoro MLX (256 MB cache cleared immediately after synthesis).",
                        nodes: ["orch", "aux", "orb"],
                        wires: ["orch-aux", "orb-orch", "gpu-mem"],
                        lock: "_infer_lock: IDLE",
                        mem: { orb: 310, llm: 313, aux: 740, cache: 0, mmap: MMAP_GGUF_MB },
                    },
                ],
            },
            pressure: {
                modeLabel: "SUPERVISOR: loki-runtime POLICY EVICTION & THERMAL",
                phases: [
                    {
                        text: "All four models resident under load (Embeddings + Kokoro + STT + LLM); combined footprint climbs past 3,800 MB Warn threshold.",
                        nodes: ["orch", "llm", "aux", "runtime"],
                        wires: ["orch-llm", "orch-aux", "gpu-mem", "cpu-mem"],
                        lock: "_infer_lock: BUSY",
                        mem: { orb: 490, llm: 1120, aux: 2340, cache: 0, mmap: MMAP_GGUF_MB },
                    },
                    {
                        text: "Policy::evaluate triggers Pressure::Warn → POST /runtime/evict [embeddings, tts] + Thermal::Serious (Kokoro 120 chars, STT verifier off).",
                        nodes: ["runtime", "orch", "aux"],
                        wires: ["rt-orch", "orch-aux"],
                        lock: "_infer_lock: EVICTING AUX",
                        mem: { orb: 490, llm: 1120, aux: 420, cache: 0, mmap: MMAP_GGUF_MB },
                    },
                    {
                        text: "If OS escalates to Pressure::Critical (≥ 4,300 MB), supervisor evicts [embeddings, tts, stt, llm] (bypassing 30 s cooldown on escalation).",
                        nodes: ["runtime", "orch", "llm", "stt"],
                        wires: ["rt-orch", "orch-llm"],
                        lock: "_infer_lock: EVICTED",
                        mem: { orb: 190, llm: 0, aux: 0, cache: 0, mmap: 0 },
                    },
                    {
                        text: "Pressure returns to Normal; models reload lazily on the next command while LokiOrb stays responsive.",
                        nodes: ["orb", "orch", "runtime"],
                        wires: ["cpu-mem"],
                        lock: "_infer_lock: READY (LAZY)",
                        mem: { orb: 282, llm: 253, aux: 0, cache: 0, mmap: MMAP_GGUF_MB },
                    },
                ],
            },
            bug: {
                modeLabel: "REGRESSION: OLD LOKI_PROMPT_CACHE_MB=512 + MLOCK=1",
                phases: [
                    {
                        text: "Call 1 (old defaults): LOKI_MLOCK=1 pins weights; LlamaRAMCache saves first logits copy (512 rows × 262,144 vocab × 4 B).",
                        nodes: ["orch", "llm"],
                        wires: ["orch-llm", "gpu-mem"],
                        lock: "_infer_lock: SAVE_STATE()",
                        mem: { orb: 282, llm: 316, aux: 0, cache: 250, mmap: MMAP_GGUF_MB },
                    },
                    {
                        text: "Call 5 (old defaults): Rotating 5 system prompts grows footprint +~250 MB per call outside the 512 MB cap → 1,550 MB.",
                        nodes: ["orch", "llm"],
                        wires: ["orch-llm", "gpu-mem"],
                        lock: "_infer_lock: LOGITS LEAK",
                        mem: { orb: 282, llm: 316, aux: 0, cache: 1250, mmap: MMAP_GGUF_MB },
                    },
                    {
                        text: "Call 10 (old defaults): LLM process alone hits 2,752 MB phys_footprint (+ 2.89 GiB pinned), blowing past 8 GB headroom.",
                        nodes: ["orch", "llm", "runtime"],
                        wires: ["orch-llm", "rt-orch", "gpu-mem"],
                        lock: "_infer_lock: OVER BUDGET",
                        mem: { orb: 282, llm: 316, aux: 0, cache: 2436, mmap: MMAP_GGUF_MB },
                    },
                    {
                        text: "Fix (8 GB profile): LOKI_PROMPT_CACHE_MB=0 + LOKI_MLOCK=0 holds 10 calls flat at 313 MB with the same 0.58 s median latency.",
                        nodes: ["orch", "llm"],
                        wires: ["orch-llm", "gpu-mem"],
                        lock: "_infer_lock: 313 MB FLAT",
                        mem: { orb: 282, llm: 313, aux: 0, cache: 0, mmap: MMAP_GGUF_MB },
                    },
                ],
            },
        };

        const tabButtons = [...stage.querySelectorAll("[data-scenario]")];
        const playBtn = stage.querySelector("[data-arch-play]");
        const stepBtn = stage.querySelector("[data-arch-step]");
        const phaseTag = stage.querySelector("[data-arch-phase-tag]");
        const phaseText = stage.querySelector("[data-arch-phase-text]");
        const modeLabel = stage.querySelector("[data-soc-mode-label]");
        const lockBadge = stage.querySelector("[data-lock-badge]");
        const memVerdict = stage.querySelector("[data-mem-verdict]");
        const memReadout = stage.querySelector("[data-mem-readout]");
        const memSegGroup = stage.querySelector("[data-mem-segments]");
        const nodeEls = new Map(
            [...stage.querySelectorAll("[data-node]")].map((el) => [
                el.dataset.node,
                el,
            ]),
        );
        const wireEls = new Map(
            [...stage.querySelectorAll("[data-wire]")].map((el) => [
                el.dataset.wire,
                el,
            ]),
        );

        let scenarioKey = "idle";
        let phaseIndex = 0;
        let playing = !reduceMotion;
        let timer = null;

        const drawMemSegments = (mem) => {
            if (!memSegGroup) return;
            memSegGroup.replaceChildren();
            const entries = [
                ["seg-orb", mem.orb],
                ["seg-llm", mem.llm],
                ["seg-aux", mem.aux],
                ["seg-cache", mem.cache],
                ["seg-mmap", mem.mmap],
            ];
            let cursor = TRACK_X;
            entries.forEach(([cls, mb]) => {
                if (mb <= 0) return;
                const remaining = TRACK_X + TRACK_W - cursor;
                if (remaining <= 0) return;
                const w = Math.min(remaining, (mb / MEM_MAX_MB) * TRACK_W);
                memSegGroup.append(
                    svgEl("rect", {
                        class: `mem-seg ${cls}`,
                        x: cursor.toFixed(1),
                        y: TRACK_Y,
                        width: Math.max(2, w).toFixed(1),
                        height: TRACK_H,
                    }),
                );
                cursor += w;
            });

            const phys = mem.orb + mem.llm + mem.aux + mem.cache;
            const totalRss = phys + mem.mmap;
            let verdict = "NORMAL";
            if (phys >= 4300) verdict = "CRITICAL (EVICT ALL)";
            else if (phys >= 3800) verdict = "WARN (EVICT AUX)";

            if (memVerdict) {
                memVerdict.textContent = `VERDICT: ${verdict} · ${Math.round(phys).toLocaleString()} MB / 4,500 MB BUDGET`;
                memVerdict.classList.toggle("verdict-warn", phys >= 3800 && phys < 4300);
                memVerdict.classList.toggle("verdict-crit", phys >= 4300);
            }
            if (memReadout) {
                memReadout.textContent = `phys_footprint: ${Math.round(phys).toLocaleString()} MB · mmap file pages: ${Math.round(mem.mmap).toLocaleString()} MB · Combined RSS if resident: ${Math.round(totalRss).toLocaleString()} MB`;
            }
        };

        const renderPhase = () => {
            const sc = SCENARIOS[scenarioKey];
            const phase = sc.phases[phaseIndex % sc.phases.length];
            if (modeLabel) modeLabel.textContent = sc.modeLabel;
            if (lockBadge) lockBadge.textContent = phase.lock;
            if (phaseTag) {
                phaseTag.textContent = `Phase ${phaseIndex + 1}/${sc.phases.length}`;
            }
            if (phaseText) phaseText.textContent = phase.text;

            const activeNodes = new Set(phase.nodes);
            nodeEls.forEach((el, id) =>
                el.classList.toggle("active", activeNodes.has(id)),
            );
            const activeWires = new Set(phase.wires);
            wireEls.forEach((el, id) =>
                el.classList.toggle("active", activeWires.has(id)),
            );
            drawMemSegments(phase.mem);
        };

        const syncPlayButton = () => {
            if (!playBtn) return;
            playBtn.textContent = playing ? "Pause" : "Play";
            playBtn.setAttribute("aria-pressed", String(playing));
        };

        const restartTimer = () => {
            clearInterval(timer);
            if (!playing) return;
            timer = setInterval(() => {
                const sc = SCENARIOS[scenarioKey];
                phaseIndex = (phaseIndex + 1) % sc.phases.length;
                renderPhase();
            }, 3400);
        };

        const selectScenario = (key, focusTab) => {
            if (!SCENARIOS[key]) return;
            scenarioKey = key;
            phaseIndex = 0;
            tabButtons.forEach((btn) => {
                const active = btn.dataset.scenario === key;
                btn.setAttribute("aria-selected", String(active));
                btn.tabIndex = active ? 0 : -1;
                if (active && focusTab) btn.focus();
            });
            renderPhase();
            restartTimer();
        };

        tabButtons.forEach((btn, idx) => {
            btn.addEventListener("click", () =>
                selectScenario(btn.dataset.scenario, false),
            );
            btn.addEventListener("keydown", (event) => {
                let next = -1;
                if (event.key === "ArrowRight")
                    next = (idx + 1) % tabButtons.length;
                else if (event.key === "ArrowLeft")
                    next = (idx - 1 + tabButtons.length) % tabButtons.length;
                else if (event.key === "Home") next = 0;
                else if (event.key === "End") next = tabButtons.length - 1;
                if (next >= 0) {
                    event.preventDefault();
                    selectScenario(tabButtons[next].dataset.scenario, true);
                }
            });
        });

        playBtn?.addEventListener("click", () => {
            playing = !playing;
            syncPlayButton();
            restartTimer();
        });

        stepBtn?.addEventListener("click", () => {
            playing = false;
            syncPlayButton();
            clearInterval(timer);
            const sc = SCENARIOS[scenarioKey];
            phaseIndex = (phaseIndex + 1) % sc.phases.length;
            renderPhase();
        });

        syncPlayButton();
        renderPhase();
        restartTimer();

        // Clickable & keyboard-accessible silicon block inspector.
        const NODE_SPECS = {
            orb: {
                title: "LokiOrb (SwiftUI macOS App)",
                hw: "CPU main thread + global CGEventTap (Double-Esc kill switch) + CoreAudio 16 kHz PCM tap",
                mem: "88.4 MB peak phys_footprint (idle, M4 16 GB); zero third-party Swift dependencies",
                evict: "Always resident; stops ScreenCaptureKit uploads automatically if server returns 403 (strict offline or 8 GB profile)",
                file: "interface/loki-macos/Sources/LokiOrb/LokiController.swift",
            },
            orch: {
                title: "Python Orchestration Server (127.0.0.1:9820)",
                hw: "CPU worker threads; pipeline_lock serializes one agent run; delegates AX, CGEvent, Capture, and Vision OCR to LokiMacBridge (Swift)",
                mem: "84 MB Python baseline; 2.26 ms loopback HTTP latency; SafetyGate checks run in microseconds",
                evict: "Supervised by loki-runtime; restarts with exponential backoff (0.5 s to 5 s) if /health fails 3 times",
                file: "orchestration/src/server/handler.py",
            },
            stt: {
                title: "Moonshine Streaming STT (ONNX Runtime)",
                hw: "CPU ONNX threads; two-stage speculative cascade: Tiny draft (45 MB) gated to Small verifier (142 MB)",
                mem: "+110 MB phys_footprint (+162 MB RSS) during warm-up; CRC32C verified artifacts",
                evict: "Thermal::Serious disables Small verifier; Pressure::Critical evicts STT (reloads lazily on next voice session)",
                file: "orchestration/src/audio/stt/artifacts.py",
            },
            runtime: {
                title: "loki-runtime (Optional Rust Supervisor)",
                hw: "Low-overhead background Rust process; polls proc_pid_rusage, OS memory pressure, and thermal state every 2 s",
                mem: "Single stripped release binary; optional Unix-socket llama-server router (~/.loki/run/infer.sock, 0600)",
                evict: "Drives POST /runtime/evict and POST /runtime/throttle; never evicted itself",
                file: "runtime/src/hardware/policy.rs",
            },
            llm: {
                title: "llama.cpp Metal Engine (Gemma 4 E2B Q4_K_M)",
                hw: "Apple GPU Metal compute shaders behind _infer_lock; flash-attn, GBNF JSON mask, 35 layers (28 SWA + 7 Full)",
                mem: "272 to 313 MB phys_footprint (8 GB profile, 37.2 MiB q8_0 KV) + 2.89 GiB evictable mmap GGUF; 0.58 s median short call",
                evict: "Evicted last (only on Pressure::Critical); in sidecar mode, child process exits and returns 100% of pages to macOS",
                file: "orchestration/src/inference/llm.py",
            },
            aux: {
                title: "On-Demand Workers (EmbeddingGemma GGUF & Kokoro MLX)",
                hw: "Lazy-loaded Metal / llama.cpp workers; macOS system say (0 MB) handles speech unless LOKI_TTS_BACKEND=kokoro",
                mem: "EmbeddingGemma Q8_0: +335 MB (vs. 1,511 MB torch); Kokoro 8 GB cap: 404 MB loaded / 1,018 MB post-synth (256 MB MLX cache cap)",
                evict: "First to evict on Pressure::Warn or idle TTL (180 s Embeddings, 300 s TTS); Thermal caps Kokoro segments to 120 / 80 chars",
                file: "orchestration/src/runtime_memory.py",
            },
        };

        const REPO_BLOB = "https://github.com/nathangtg/loki/blob/main/";
        const inspector = stage.querySelector("[data-node-inspector]");
        const inspTitle = stage.querySelector("[data-insp-title]");
        const inspLink = stage.querySelector("[data-insp-link]");
        const inspHw = stage.querySelector("[data-insp-hw]");
        const inspMem = stage.querySelector("[data-insp-mem]");
        const inspEvict = stage.querySelector("[data-insp-evict]");
        const inspClose = stage.querySelector("[data-insp-close]");
        let selectedNode = null;

        const closeInspector = () => {
            if (selectedNode) {
                nodeEls.get(selectedNode)?.classList.remove("inspected");
                selectedNode = null;
            }
            if (inspector) inspector.hidden = true;
        };

        const openInspector = (id) => {
            const spec = NODE_SPECS[id];
            if (!spec || !inspector) return;
            if (selectedNode === id && !inspector.hidden) {
                closeInspector();
                return;
            }
            if (selectedNode) {
                nodeEls.get(selectedNode)?.classList.remove("inspected");
            }
            selectedNode = id;
            nodeEls.get(id)?.classList.add("inspected");
            if (inspTitle) inspTitle.textContent = spec.title;
            if (inspHw) inspHw.textContent = spec.hw;
            if (inspMem) inspMem.textContent = spec.mem;
            if (inspEvict) inspEvict.textContent = spec.evict;
            if (inspLink) {
                inspLink.href = REPO_BLOB + spec.file;
                inspLink.textContent = spec.file;
            }
            inspector.hidden = false;
        };

        nodeEls.forEach((el, id) => {
            el.addEventListener("click", () => openInspector(id));
            el.addEventListener("keydown", (event) => {
                if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault();
                    openInspector(id);
                }
            });
        });
        inspClose?.addEventListener("click", closeInspector);
        document.addEventListener("keydown", (event) => {
            if (event.key === "Escape" && selectedNode) closeInspector();
        });

        // Interactive Command-to-Route Tracer (synced with die scenario).
        const tracer = stage.querySelector("[data-route-tracer]");
        if (tracer) {
            const ROUTES = {
                instant: {
                    tier: "Tier 0: Instant command (0 LLM calls)",
                    latency: "0.10 s / 0.13 s (open_app)",
                    gpu: "No (CPU + SafetyGate + native act only)",
                    path: "Path: LokiOrb → POST /assist (:9820) → graph.runner instant match → SafetyGate (µs) → act → Reply",
                    scenario: "fast",
                },
                skill: {
                    tier: "Tier 0: Read-only deterministic skill (0 LLM calls)",
                    latency: "0.18 s / 0.29 s (mail_unread)",
                    gpu: "No (AppleScript / native skill on CPU)",
                    path: "Path: LokiOrb → POST /assist (:9820) → regex skill matcher → Mail AppleScript → Reply",
                    scenario: "fast",
                },
                chat: {
                    tier: "Tier 1: Direct plan reply (1 LLM call)",
                    latency: "1.29 s / 1.33 s (prefill 483 ms, decode 325 ms)",
                    gpu: "Yes (91.2% prompt prefix cache hit on Metal)",
                    path: "Path: LokiOrb → Orchestration → _infer_lock → llama.cpp Metal (Gemma 4 E2B) → finish → Reply",
                    scenario: "agent",
                },
                web: {
                    tier: "Tier 2: Skill + LLM routing (open_and_search)",
                    latency: "2.62 s / 2.78 s (prefill 969 ms, 77.6% prefix hit)",
                    gpu: "Yes (Gemma 4 routes web_search skill, then Safari runs)",
                    path: "Path: LokiOrb → Orchestration → _infer_lock → Gemma 4 Metal → SafetyGate → Safari web_search → Reply",
                    scenario: "agent",
                },
            };

            const routeBtns = [...tracer.querySelectorAll("[data-route]")];
            const tierEl = tracer.querySelector("[data-route-tier]");
            const latEl = tracer.querySelector("[data-route-latency]");
            const gpuEl = tracer.querySelector("[data-route-gpu]");
            const pathEl = tracer.querySelector("[data-route-path]");

            const applyRoute = (key, syncDie) => {
                const r = ROUTES[key];
                if (!r) return;
                routeBtns.forEach((b) =>
                    b.setAttribute("aria-pressed", String(b.dataset.route === key)),
                );
                if (tierEl) tierEl.textContent = r.tier;
                if (latEl) latEl.textContent = r.latency;
                if (gpuEl) gpuEl.textContent = r.gpu;
                if (pathEl) pathEl.textContent = r.path;
                if (syncDie && r.scenario) selectScenario(r.scenario, false);
            };

            routeBtns.forEach((btn) =>
                btn.addEventListener("click", () =>
                    applyRoute(btn.dataset.route, true),
                ),
            );
        }
    }

    /* 2. Interactive Unified Memory Space Allocator ----------------------------- */

    const alloc = document.querySelector("[data-allocator]");
    if (alloc) {
        const get = (k) => alloc.querySelector(`[data-alloc="${k}"]`);
        const barEl = alloc.querySelector("[data-alloc-bar]");
        const headlineEl = alloc.querySelector("[data-alloc-headline]");
        const statusEl = alloc.querySelector("[data-alloc-status]");
        const kvEl = alloc.querySelector("[data-alloc-kv]");
        const physEl = alloc.querySelector("[data-alloc-phys]");
        const mmapEl = alloc.querySelector("[data-alloc-mmap]");
        const polEl = alloc.querySelector("[data-alloc-policy]");

        const compute = () => {
            const ramMB = Number(get("ram")?.value || 8192);
            const nctx = Number(get("nctx")?.value || 4096);
            const kvType = get("kv")?.value || "q8_0";
            const mlock = get("mlock")?.value === "1";
            const pcache = Number(get("pcache")?.value || 0);
            const embed = get("embed")?.value || "gguf";
            const tts = get("tts")?.value || "system";
            const backend = get("backend")?.value || "inprocess";

            const is8gb = ramMB <= 8192;
            const budgetMB = is8gb ? 4500 : Math.round(ramMB * 0.5);
            const warnMB = is8gb ? 3800 : Math.round(ramMB * 0.5);
            const critMB = is8gb ? 4300 : Math.round(ramMB * 0.6);

            // Exact Gemma 4 E2B hybrid attention KV cache from GGUF v3 header:
            // L_full=7 (d=512), L_swa=28 (d=256, w=512), head_count_kv=1
            const effectiveKvType = backend === "ollama" ? "f16" : kvType;
            const bytesPerElem = effectiveKvType === "q8_0" ? 34 / 32 : 2.0;
            const kvElems =
                2 * 1 * (7 * 512 * nctx + 28 * 256 * Math.min(nctx, 512));
            const kvMiB = (kvElems * bytesPerElem) / (1024 * 1024);

            const orbAndOrch = 88.4 + 84 + 110; // LokiOrb + Python base + Moonshine STT
            const llmScratch =
                backend === "ollama" ? 260 : backend === "sidecar" ? 215 : 235;
            const daemonOverhead = backend === "ollama" ? 55 : 0;
            const cachePenalty = pcache > 0 ? 2436 : 0; // Measured 10-call LlamaRAMCache growth
            const embedMB =
                embed === "torch" ? 1511 : embed === "gguf" ? 335 : 0;
            const ttsMB =
                tts === "kokoroStd" ? 2655 : tts === "kokoro8" ? 1018 : 0;
            const ggufMB = 2963;

            const pinnedWeights = mlock ? ggufMB : 0;
            const mmapMB = mlock ? 0 : ggufMB;
            const physMB =
                orbAndOrch +
                llmScratch +
                daemonOverhead +
                kvMiB +
                cachePenalty +
                embedMB +
                ttsMB +
                pinnedWeights;

            const segs = [
                { cls: "seg-orb", label: "LokiOrb + Orch + STT", mb: orbAndOrch + daemonOverhead },
                { cls: "seg-llm", label: "LLM KV + Scratch", mb: llmScratch + kvMiB + pinnedWeights },
                { cls: "seg-aux", label: "Embeddings + TTS", mb: embedMB + ttsMB },
                { cls: "seg-cache", label: "Prompt Cache Logits", mb: cachePenalty },
                { cls: "seg-mmap", label: "mmap GGUF", mb: mmapMB },
            ];

            if (barEl) {
                barEl.replaceChildren();
                segs.forEach((s) => {
                    if (s.mb <= 0) return;
                    const div = document.createElement("div");
                    div.className = `alloc-seg ${s.cls}`;
                    const pct = Math.min(100, (s.mb / ramMB) * 100);
                    div.style.setProperty("width", `${pct.toFixed(2)}%`);
                    div.title = `${s.label}: ${Math.round(s.mb)} MB`;
                    barEl.append(div);
                });
            }

            if (headlineEl) {
                headlineEl.replaceChildren();
                const t1 = document.createTextNode("Estimated ");
                const code = document.createElement("code");
                code.textContent = "phys_footprint";
                const t2 = document.createTextNode(": ");
                const strong = document.createElement("strong");
                strong.textContent = fmtMB(physMB);
                const t3 = document.createTextNode(
                    ` against ${budgetMB.toLocaleString()} MB budget`,
                );
                headlineEl.append(t1, code, t2, strong, t3);
            }

            let state = "ok";
            let statusText = "Within budget";
            let polText = "Normal (idle TTLs: 180 s / 300 s)";
            if (physMB >= critMB) {
                state = "crit";
                statusText = "Exceeds Critical";
                polText = "Critical → evict [embeddings, tts, stt, llm]";
            } else if (physMB >= warnMB) {
                state = "warn";
                statusText = "Trips Warn";
                polText = "Warn → evict [embeddings, tts]";
            } else if (physMB > budgetMB) {
                state = "warn";
                statusText = "Over budget";
            }

            if (statusEl) {
                statusEl.textContent = statusText;
                statusEl.dataset.state = state;
            }
            if (kvEl) {
                kvEl.textContent = `${kvMiB.toFixed(1)} MiB (${effectiveKvType})`;
            }
            if (physEl) physEl.textContent = `${Math.round(physMB).toLocaleString()} MB`;
            if (mmapEl) {
                mmapEl.textContent = mlock
                    ? "0 MB (wired in RAM)"
                    : `${mmapMB.toLocaleString()} MB`;
            }
            if (polEl) polEl.textContent = polText;
        };

        const PRESETS = {
            safe8: {
                ram: "8192",
                nctx: "4096",
                kv: "q8_0",
                mlock: "0",
                pcache: "0",
                embed: "gguf",
                tts: "system",
                backend: "inprocess",
            },
            bug: {
                ram: "8192",
                nctx: "4096",
                kv: "q8_0",
                mlock: "1",
                pcache: "512",
                embed: "gguf",
                tts: "system",
                backend: "inprocess",
            },
            full16: {
                ram: "16384",
                nctx: "8192",
                kv: "q8_0",
                mlock: "0",
                pcache: "0",
                embed: "gguf",
                tts: "kokoro8",
                backend: "sidecar",
            },
        };

        alloc.querySelectorAll("[data-alloc-preset]").forEach((btn) => {
            btn.addEventListener("click", () => {
                const preset = PRESETS[btn.dataset.allocPreset];
                if (!preset) return;
                Object.entries(preset).forEach(([k, val]) => {
                    const sel = get(k);
                    if (sel) sel.value = val;
                });
                compute();
            });
        });

        alloc
            .querySelectorAll("select")
            .forEach((sel) => sel.addEventListener("change", compute));
        compute();
    }

    /* 3. Interactive Eviction & Thermal Policy Simulator ------------------------ */

    const polSim = document.querySelector("[data-policy-sim]");
    if (polSim) {
        const slider = polSim.querySelector("[data-pol-slider]");
        const mbLabel = polSim.querySelector("[data-pol-mb-label]");
        const osSel = polSim.querySelector("[data-pol-os]");
        const thermSel = polSim.querySelector("[data-pol-thermal]");
        const effEl = polSim.querySelector("[data-pol-eff]");
        const evictEl = polSim.querySelector("[data-pol-evict]");
        const throttleEl = polSim.querySelector("[data-pol-throttle]");

        const updatePolicy = () => {
            const fp = Number(slider?.value || 535);
            const osP = Number(osSel?.value || 0);
            const thermal = thermSel?.value || "nominal";
            const fpP = fp >= 4300 ? 2 : fp >= 3800 ? 1 : 0;
            const eff = Math.max(osP, fpP);

            if (mbLabel) mbLabel.textContent = `${fp.toLocaleString()} MB`;
            if (effEl) {
                effEl.textContent =
                    eff === 2 ? "Critical" : eff === 1 ? "Warn" : "Normal";
            }
            if (evictEl) {
                evictEl.textContent =
                    eff === 2
                        ? "[embeddings, tts, stt, llm] (immediate)"
                        : eff === 1
                          ? "[embeddings, tts] (30 s cooldown)"
                          : "None (idle TTLs: 180 s / 300 s)";
            }
            if (throttleEl) {
                if (thermal === "critical") {
                    throttleEl.textContent =
                        "Kokoro cap: 80 chars · STT verifier: off";
                } else if (thermal === "serious") {
                    throttleEl.textContent =
                        "Kokoro cap: 120 chars · STT verifier: off";
                } else {
                    throttleEl.textContent =
                        "Full Kokoro segments · Speculative STT on";
                }
            }
        };

        [slider, osSel, thermSel].forEach((el) =>
            el?.addEventListener("input", updatePolicy),
        );
        updatePolicy();
    }

    /* 4. Interactive AX Tree Latency Gate Simulator ----------------------------- */

    const axSim = document.querySelector("[data-ax-sim]");
    if (axSim) {
        const slider = axSim.querySelector("[data-ax-slider]");
        const nLabel = axSim.querySelector("[data-ax-n-label]");
        const oldEl = axSim.querySelector("[data-ax-old]");
        const newEl = axSim.querySelector("[data-ax-new]");
        const shareEl = axSim.querySelector("[data-ax-share]");

        const updateAx = () => {
            const n = Number(slider?.value || 360);
            const oldMs = (n * 354) / 1000;
            const newMs = (n * 137) / 1000;
            const sharePct = (newMs / 1290) * 100;
            if (nLabel) nLabel.textContent = `${n.toLocaleString()} nodes`;
            if (oldEl) oldEl.textContent = `${Math.round(oldMs).toLocaleString()} ms`;
            if (newEl) newEl.textContent = `${Math.round(newMs).toLocaleString()} ms`;
            if (shareEl) {
                const gateNote =
                    newMs >= 300
                        ? "exceeds 300 ms gate (prune tree)"
                        : "below 300 ms gate";
                shareEl.textContent = `${sharePct.toFixed(1)}% (${gateNote})`;
            }
        };

        slider?.addEventListener("input", updateAx);
        updateAx();
    }
})();
