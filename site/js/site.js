(() => {
    "use strict";

    document.documentElement.classList.add("js");

    const NS = "http://www.w3.org/2000/svg";
    const BENCH = "https://github.com/nathangtg/loki/blob/main/BENCHMARKS.md";
    const reduceMotion = window.matchMedia(
        "(prefers-reduced-motion: reduce)",
    ).matches;
    let uid = 0;

    const svg = (name, attrs = {}, text) => {
        const node = document.createElementNS(NS, name);
        for (const key in attrs) {
            if (attrs[key] === undefined) continue;
            if (key === "style") {
                // CSSOM calls are allowed under a strict style-src; setAttribute("style") is not.
                const [prop, value] = String(attrs[key]).split(":");
                node.style.setProperty(prop.trim(), value.trim());
            } else node.setAttribute(key, attrs[key]);
        }
        if (text != null) node.textContent = text;
        return node;
    };
    const num = (value) => Number(value);
    const cellText = (cell) => cell.textContent.replace(/\s+/g, " ").trim();

    /* Provenance panel -------------------------------------------------------- */

    const PROV = {
        llm: {
            title: "LLM process footprint",
            when: "2026-12-19, Mac16,12 (Apple M4, 16 GB), macOS 27.3",
            commit: "86a7738 plus the feat/8gb-memory-profile changes",
            how: "phys_footprint after loading Gemma 4 E2B Q4_K_M and after 10 short call_llm calls that rotate five system prompts (num_predict=24).",
            hash: "#llm-process-llama-cpp-prompt-cache-and-mlock",
        },
        embed: {
            title: "Dense embeddings",
            when: "2026-12-19, Mac16,12 (Apple M4, 16 GB), macOS 27.3",
            commit: "86a7738 plus the feat/8gb-memory-profile changes",
            how: "Footprint added by loading each backend in the same process; agreement on 56 UI labels and 8 queries after 256-dimension MRL truncation.",
            hash: "#dense-embeddings-embeddinggemma-300m",
        },
        kokoro: {
            title: "Kokoro speech synthesis (MLX)",
            when: "2026-12-19, Mac16,12 (Apple M4, 16 GB), macOS 27.3",
            commit: "86a7738 plus the feat/8gb-memory-profile changes",
            how: "A process running only Kokoro: footprint after load, then after synthesising the same 70-character sentence three times.",
            hash: "#kokoro-tts-mlx",
        },
        torch: {
            title: "torch in the Kokoro voice path",
            when: "2026-12-19, same machine",
            commit: "9fffc70 and later",
            how: "misaki.en.G2P(trf=False) in a fresh process; \u201Cabsent\u201D hides torch, transformers and curated-transformers from imports and entry points.",
            hash: "#2026-12-19-torch-in-the-kokoro-voice-path-port-or-remove",
        },
        idle: {
            title: "Combined idle footprint",
            when: "2026-12-19, Mac16,12 (Apple M4, 16 GB), macOS 27.3",
            commit: "9fffc70",
            how: "memory_budget.py --watch 120 against a running make dev, with explicit server and app pids; budget 4,500 MB.",
            hash: "#c1--combined-idle-footprint-server--lokiorb",
        },
        pipeline: {
            title: "Pipeline latency and footprint",
            when: "2026-12-19, same machine, standard profile",
            commit: "9fffc70 plus the shared system preamble (D5)",
            how: "benchmark_pipeline.py --runs 6 in one process; the first run is warm-up and 5 are counted.",
            hash: "#c2--pipeline-latency-in-process-benchmark_pipelinepy---runs-6",
        },
        http: {
            title: "Authenticated HTTP latency",
            when: "2026-12-19, same machine",
            commit: "9fffc70 plus the shared system preamble (D5)",
            how: "benchmark_pipeline.py --http-local --runs 31 with LOKI_OFFLINE_STRICT=1; read-only /assist chat cases, 30 of 30 verified each.",
            hash: "#c2--authenticated-http-latency-benchmark_pipelinepy---http-local---runs-31-strict-offline",
        },
        ax: {
            title: "Accessibility walk, same session",
            when: "2026-12-19, same machine",
            commit: "main at 4e14a52",
            how: "One process alternated the old decoder and the merged AXValueGetValue decoder; better round\u2019s median of eight warm walks. Swift ran right after on the same trees.",
            hash: "#2026-12-19-merged-fixes-re-measured-on-main-4e14a52",
        },
        axgate: {
            title: "Accessibility walk, earlier gate",
            when: "2026-12-19, same machine",
            commit: "9fffc70",
            how: "Median of 6 warm runs per app (Swift: after one warm-up). Machine load differed from the later session, so compare within a table only.",
            hash: "#2026-12-19-accessibility-tree-walk-gate-for-a-swift-rewrite",
        },
        mlx: {
            title: "MLX constrained decoding",
            when: "2026-12-19, same machine",
            commit: "9fffc70 (before), 4e14a52 (merged)",
            how: 'Replay of the reason-step output {"action":"click","target":"[07]"} through SchemaConstraintState.allowed_mask with the 262,144-token Gemma tokenizer.',
            hash: "#2026-12-19-mlx-constrained-decoding-gate-for-a-rust-or-go-rewrite",
        },
        ablation: {
            title: "Ablation suite",
            when: "2026-12-19, same machine",
            commit: "9fffc70, after the benchmark-script fix",
            how: "evaluate_thesis_ablation.py --skip-embeddings; every check reports PASS.",
            hash: "#ablation-suite-evaluate_thesis_ablationpy---skip-embeddings",
        },
        tests: {
            title: "Regression on main",
            when: "2026-12-19",
            commit: "4e14a52",
            how: "make test, make lint, swift build and swift run LokiOrbChecks.",
            hash: "#2026-12-19-merged-fixes-re-measured-on-main-4e14a52",
        },
    };

    const panel = document.getElementById("prov");
    let pinned = null;

    const fillPanel = (key) => {
        const data = PROV[key];
        if (!panel || !data) return false;
        panel.replaceChildren();
        const title = document.createElement("strong");
        title.textContent = data.title;
        const list = document.createElement("dl");
        [
            ["Measured", data.when],
            ["Commit", data.commit],
            ["Procedure", data.how],
        ].forEach(([term, text]) => {
            const dt = document.createElement("dt");
            dt.textContent = term;
            const dd = document.createElement("dd");
            dd.textContent = text;
            list.append(dt, dd);
        });
        const link = document.createElement("a");
        link.href = BENCH + data.hash;
        link.textContent = "Open this entry in BENCHMARKS.md";
        panel.append(title, list, link);
        return true;
    };

    const show = (button) => {
        if (fillPanel(button.dataset.prov)) panel.hidden = false;
    };
    const hide = () => {
        if (pinned) {
            pinned.setAttribute("aria-expanded", "false");
            pinned = null;
        }
        if (panel) panel.hidden = true;
    };

    document.querySelectorAll("button.n[data-prov]").forEach((button) => {
        button.setAttribute("aria-expanded", "false");
        button.addEventListener("mouseenter", () => !pinned && show(button));
        button.addEventListener(
            "mouseleave",
            () => !pinned && panel && (panel.hidden = true),
        );
        button.addEventListener("focus", () => !pinned && show(button));
        button.addEventListener(
            "blur",
            () => !pinned && panel && (panel.hidden = true),
        );
        button.addEventListener("click", () => {
            if (pinned === button) return hide();
            if (pinned) pinned.setAttribute("aria-expanded", "false");
            pinned = button;
            button.setAttribute("aria-expanded", "true");
            show(button);
        });
    });
    document.addEventListener("keydown", (event) => {
        if (event.key !== "Escape") return;
        hide();
        document.querySelectorAll(".rendered.show-data").forEach((fig) => {
            fig.classList.remove("show-data");
            const btn = fig.querySelector(":scope > .data-toggle");
            if (btn) {
                btn.setAttribute("aria-expanded", "false");
                btn.textContent = "Show data table";
            }
        });
    });
    document.addEventListener("click", (event) => {
        if (pinned && !event.target.closest("button.n, #prov")) hide();
    });

    /* Plot renderers ------------------------------------------------------------ */

    const ticks = (fig, fallbackMax) => {
        if (fig.dataset.ticks) return fig.dataset.ticks.split(",").map(num);
        const max = num(fig.dataset.max || fallbackMax);
        const step = num(fig.dataset.step || max / 4);
        const out = [];
        for (let t = 0; t <= max + 1e-9; t += step) out.push(t);
        return out;
    };

    const hatch = (root, id) => {
        const defs = svg("defs");
        const pattern = svg("pattern", {
            id,
            width: 5,
            height: 5,
            patternUnits: "userSpaceOnUse",
            patternTransform: "rotate(45)",
        });
        pattern.append(
            svg("rect", { class: "hatch-bg", width: 5, height: 5 }),
            svg("line", {
                class: "hatch-line",
                x1: 0,
                y1: 0,
                x2: 0,
                y2: 5,
                "stroke-width": 1.4,
            }),
        );
        defs.append(pattern);
        root.append(defs);
    };

    const columns = (fig) => {
        const max = num(fig.dataset.max);
        const rows = [...fig.querySelectorAll("tbody tr")];
        const W = 220,
            H = 196,
            left = 40,
            right = 214,
            base = 162,
            top = 22;
        const plotH = base - top;
        const y = (v) => base - (v / max) * plotH;
        const id = `hatch-${++uid}`;
        const root = svg("svg", {
            viewBox: `0 0 ${W} ${H}`,
            class: "plot plot-columns",
            "aria-hidden": "true",
            focusable: "false",
        });
        hatch(root, id);

        ticks(fig, max).forEach((t) => {
            root.append(
                svg("line", {
                    class: t === 0 ? "baseline" : "grid",
                    x1: left,
                    x2: right,
                    y1: y(t),
                    y2: y(t),
                }),
            );
            root.append(
                svg(
                    "text",
                    { x: left - 6, y: y(t) + 4, "text-anchor": "end" },
                    t.toLocaleString("en-US"),
                ),
            );
        });

        const slot = (right - left) / rows.length;
        rows.forEach((row, i) => {
            const cell = row.querySelector("td");
            const kind = row.dataset.kind || "new";
            const cx = left + slot * (i + 0.5);
            const bw = Math.min(46, slot * 0.56);
            const group = svg("g", {
                class: kind === "old" ? "old-group" : "new-group",
                style: `--i:${i}`,
            });
            const lo =
                cell.dataset.lo !== undefined ? num(cell.dataset.lo) : null;
            const hi = lo !== null ? num(cell.dataset.hi) : num(cell.dataset.v);
            const fill =
                kind === "old"
                    ? { class: "bar old", fill: `url(#${id})` }
                    : { class: "bar new" };

            if (lo !== null) {
                group.append(
                    svg("rect", {
                        ...fill,
                        x: cx - bw / 2,
                        y: y(lo),
                        width: bw,
                        height: base - y(lo),
                    }),
                );
                group.append(
                    svg("rect", {
                        class: `bar cap ${kind === "old" ? "old" : "new"}`,
                        x: cx - bw / 2,
                        y: y(hi),
                        width: bw,
                        height: Math.max(3, y(lo) - y(hi)),
                    }),
                );
            } else {
                group.append(
                    svg("rect", {
                        ...fill,
                        x: cx - bw / 2,
                        y: y(hi),
                        width: bw,
                        height: Math.max(1.5, base - y(hi)),
                    }),
                );
            }
            group.append(
                svg(
                    "text",
                    {
                        class: "val",
                        x: cx,
                        y: y(hi) - 6,
                        "text-anchor": "middle",
                    },
                    cellText(cell),
                ),
            );
            group.append(
                svg(
                    "text",
                    {
                        class: "cat",
                        x: cx,
                        y: base + 17,
                        "text-anchor": "middle",
                    },
                    cellText(row.querySelector("th")),
                ),
            );
            root.append(group);
        });

        fig.querySelector("figcaption").after(root);
        return root;
    };

    const axisLabel = (x, y, t, unit) =>
        svg(
            "text",
            { x, y, "text-anchor": "middle" },
            t.toLocaleString("en-US") + (unit || ""),
        );

    const dots = (fig) => {
        const w = Math.max(280, Math.round(fig.clientWidth || 640));
        const narrow = w < 560;
        const rows = [...fig.querySelectorAll("tbody tr")];
        const heads = [...fig.querySelectorAll("thead th")]
            .slice(1)
            .map(cellText);
        const marks = (fig.dataset.marks || "hollow,solid,accent").split(",");
        const log = fig.dataset.scale === "log";
        const min = num(fig.dataset.min || 0);
        const max = num(fig.dataset.max);
        const x0 = 10,
            x1 = w - 14,
            rowH = 46,
            legendH = 30,
            axisH = 30;
        const H = legendH + rows.length * rowH + axisH;
        const px = (v) =>
            x0 +
            (log
                ? Math.log(v / min) / Math.log(max / min)
                : (v - min) / (max - min)) *
                (x1 - x0);
        const root = svg("svg", {
            viewBox: `0 0 ${w} ${H}`,
            class: "plot plot-dots",
            "aria-hidden": "true",
            focusable: "false",
        });

        let lx = x0;
        heads.forEach((name, i) => {
            root.append(
                svg("circle", {
                    class: `dot ${marks[i]}`,
                    cx: lx + 5,
                    cy: 10,
                    r: 5,
                }),
            );
            root.append(svg("text", { x: lx + 16, y: 14 }, name));
            lx += 28 + name.length * 6.4;
        });

        ticks(fig, max).forEach((t) => {
            const x = px(Math.max(t, min));
            root.append(
                svg("line", {
                    class: "grid",
                    x1: x,
                    x2: x,
                    y1: legendH,
                    y2: H - axisH,
                }),
            );
            root.append(axisLabel(x, H - 10, t, ""));
        });
        root.append(
            svg("line", {
                class: "baseline",
                x1: x0,
                x2: x1,
                y1: H - axisH,
                y2: H - axisH,
            }),
        );

        rows.forEach((row, r) => {
            const top = legendH + r * rowH;
            const cells = [...row.querySelectorAll("td")];
            const values = cells.map((c) => num(c.dataset.v));
            root.append(
                svg(
                    "text",
                    { class: "row-label", x: x0, y: top + 16 },
                    cellText(row.querySelector("th")),
                ),
            );
            if (!narrow)
                root.append(
                    svg(
                        "text",
                        {
                            class: "row-nums",
                            x: x1,
                            y: top + 16,
                            "text-anchor": "end",
                        },
                        cells.map(cellText).join("  \u00B7  "),
                    ),
                );
            const cy = top + 32;
            root.append(
                svg("line", {
                    class: "span",
                    x1: px(Math.min(...values)),
                    x2: px(Math.max(...values)),
                    y1: cy,
                    y2: cy,
                    style: `--i:${r}`,
                }),
            );
            values.forEach((v, i) =>
                root.append(
                    svg("circle", {
                        class: `dot ${marks[i]}`,
                        cx: px(v),
                        cy,
                        r: 5.5,
                        style: `--i:${r}`,
                    }),
                ),
            );
        });

        fig.querySelector("figcaption").after(root);
        if (fig.dataset.unit) {
            const note = document.createElement("p");
            note.className = "small unit";
            note.textContent =
                fig.dataset.unit + (log ? " (logarithmic scale)" : "");
            root.after(note);
        }
        fig.classList.toggle("narrow", narrow);
        return root;
    };

    const bars = (fig) => {
        const w = Math.max(280, Math.round(fig.clientWidth || 640));
        const narrow = w < 560;
        const rows = [...fig.querySelectorAll("tbody tr")];
        const max = num(fig.dataset.max);
        const ref = fig.dataset.ref ? num(fig.dataset.ref) : null;
        const x0 = 10,
            x1 = w - 96,
            rowH = 46,
            top = 28,
            axisH = 30;
        const H = top + rows.length * rowH + axisH;
        const px = (v) => x0 + (v / max) * (x1 - x0);
        const id = `hatch-${++uid}`;
        const root = svg("svg", {
            viewBox: `0 0 ${w} ${H}`,
            class: "plot plot-bars",
            "aria-hidden": "true",
            focusable: "false",
        });
        hatch(root, id);

        ticks(fig, max).forEach((t) => {
            root.append(
                svg("line", {
                    class: t === 0 ? "baseline" : "grid",
                    x1: px(t),
                    x2: px(t),
                    y1: top - 6,
                    y2: H - axisH,
                }),
            );
            root.append(axisLabel(px(t), H - 10, t, ""));
        });
        if (ref !== null) {
            root.append(
                svg("line", {
                    class: "ref",
                    x1: px(ref),
                    x2: px(ref),
                    y1: top - 12,
                    y2: H - axisH,
                }),
            );
            root.append(
                svg(
                    "text",
                    {
                        class: "val",
                        x: Math.min(px(ref), x1),
                        y: top - 16,
                        "text-anchor": narrow ? "end" : "middle",
                    },
                    fig.dataset.refLabel || String(ref),
                ),
            );
        }
        rows.forEach((row, r) => {
            const cell = row.querySelector("td");
            const v = num(cell.dataset.v);
            const y = top + r * rowH;
            const group = svg("g", {
                class: row.dataset.kind === "muted" ? "muted" : "",
            });
            group.append(
                svg(
                    "text",
                    { class: "row-label", x: x0, y: y + 14 },
                    cellText(row.querySelector("th")),
                ),
            );
            group.append(
                svg("rect", {
                    class: `bar ${row.dataset.kind === "muted" ? "old" : "new"}`,
                    fill:
                        row.dataset.kind === "muted"
                            ? `url(#${id})`
                            : undefined,
                    x: x0,
                    y: y + 22,
                    width: Math.max(2, px(v) - x0),
                    height: 12,
                    style: `--i:${r}`,
                }),
            );
            group.append(
                svg(
                    "text",
                    { class: "val", x: px(v) + 7, y: y + 33 },
                    cellText(cell),
                ),
            );
            root.append(group);
        });
        fig.querySelector("figcaption").after(root);
        fig.classList.toggle("narrow", false);
        return root;
    };

    const RENDERERS = { columns, dots, bars };

    const observer =
        "IntersectionObserver" in window
            ? new IntersectionObserver(
                  (entries) => {
                      entries.forEach((entry) => {
                          if (!entry.isIntersecting) return;
                          entry.target.classList.add("drawn");
                          entry.target.classList.remove("pre");
                          observer.unobserve(entry.target);
                      });
                  },
                  { threshold: 0.25 },
              )
            : null;

    const render = (fig) => {
        fig.querySelectorAll(
            ":scope > svg.plot, :scope > p.small.unit",
        ).forEach((node) => node.remove());
        const root = RENDERERS[fig.dataset.plot](fig);
        fig.classList.add("rendered");
        if (observer && !reduceMotion) {
            root.classList.add("pre");
            observer.observe(root);
        }
    };

    const figures = [...document.querySelectorAll("[data-plot]")];
    figures.forEach((fig) => {
        render(fig);
        const table = fig.querySelector(":scope > .data");
        if (!table) return;
        const toggle = document.createElement("button");
        toggle.type = "button";
        toggle.className = "data-toggle";
        toggle.setAttribute("aria-expanded", "false");
        toggle.textContent = "Show data table";
        toggle.addEventListener("click", () => {
            const open = fig.classList.toggle("show-data");
            toggle.setAttribute("aria-expanded", String(open));
            toggle.textContent = open ? "Hide data table" : "Show data table";
        });
        table.before(toggle);
    });

    // Subtle section permalinks on h2 headings inside id-bearing sections.
    document.querySelectorAll("section[id] > h2").forEach((heading) => {
        const sectionId = heading.parentElement.id;
        if (!sectionId || heading.querySelector(".heading-anchor")) return;
        const link = document.createElement("a");
        link.className = "heading-anchor";
        link.href = `#${sectionId}`;
        link.setAttribute("aria-label", `Link to ${heading.textContent.trim()}`);
        link.textContent = "#";
        heading.append(link);
    });

    // One-click Copy buttons for every <pre><code> block.
    const copyText = async (text) => {
        if (navigator.clipboard && navigator.clipboard.writeText) {
            await navigator.clipboard.writeText(text);
            return;
        }
        const area = document.createElement("textarea");
        area.value = text;
        area.setAttribute("readonly", "");
        area.className = "sr-only";
        document.body.append(area);
        area.select();
        document.execCommand("copy");
        area.remove();
    };

    document.querySelectorAll("pre").forEach((pre) => {
        if (pre.parentElement?.classList.contains("code-block")) return;
        const wrap = document.createElement("div");
        wrap.className = "code-block";
        pre.before(wrap);
        wrap.append(pre);

        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "copy-btn";
        btn.textContent = "Copy";
        btn.setAttribute("aria-label", "Copy command to clipboard");
        let resetTimer;
        btn.addEventListener("click", async () => {
            const code = pre.querySelector("code");
            const text = (code ? code.textContent : pre.textContent).trim();
            try {
                await copyText(text);
                btn.textContent = "Copied";
                btn.dataset.copied = "true";
            } catch {
                btn.textContent = "Select to copy";
            }
            clearTimeout(resetTimer);
            resetTimer = setTimeout(() => {
                btn.textContent = "Copy";
                delete btn.dataset.copied;
            }, 2000);
        });
        wrap.append(btn);
    });

    // Theme toggle (warm light paper / warm dark paper).
    const themeButton = document.querySelector("[data-theme-toggle]");
    const themeLabel = themeButton?.querySelector("[data-theme-label]");
    const themeMeta = document.querySelector('meta[name="theme-color"]');
    const applyTheme = (theme, persist) => {
        const resolved = theme === "dark" ? "dark" : "light";
        document.documentElement.dataset.theme = resolved;
        if (themeMeta) {
            themeMeta.setAttribute(
                "content",
                resolved === "dark" ? "#161512" : "#f4efe3",
            );
        }
        if (themeButton) {
            const isDark = resolved === "dark";
            themeButton.setAttribute("aria-pressed", String(isDark));
            themeButton.setAttribute(
                "aria-label",
                isDark ? "Switch to light mode" : "Switch to dark mode",
            );
            if (themeLabel) themeLabel.textContent = isDark ? "Light" : "Dark";
        }
        if (persist) {
            try {
                localStorage.setItem("loki-theme", resolved);
            } catch {}
        }
    };
    applyTheme(document.documentElement.dataset.theme || "light", false);
    if (themeButton) {
        themeButton.addEventListener("click", () => {
            const current =
                document.documentElement.dataset.theme === "dark"
                    ? "dark"
                    : "light";
            applyTheme(current === "dark" ? "light" : "dark", true);
        });
    }
    window
        .matchMedia("(prefers-color-scheme: dark)")
        .addEventListener("change", (event) => {
            let saved = null;
            try {
                saved = localStorage.getItem("loki-theme");
            } catch {}
            if (saved !== "dark" && saved !== "light") {
                applyTheme(event.matches ? "dark" : "light", false);
            }
        });

    // Reading progress hairline on the sticky section index.
    const progressEl = document.querySelector(".toc-progress");
    let progressFrame = 0;
    const updateProgress = () => {
        progressFrame = 0;
        if (!progressEl) return;
        const maxScroll =
            document.documentElement.scrollHeight - window.innerHeight;
        const ratio =
            maxScroll > 0
                ? Math.min(1, Math.max(0, window.scrollY / maxScroll))
                : 0;
        progressEl.style.setProperty("--progress", ratio.toFixed(4));
    };

    // A hover panel should not trail the reader down the page.
    window.addEventListener(
        "scroll",
        () => {
            if (!pinned && panel && !panel.hidden) panel.hidden = true;
            if (progressEl && !progressFrame) {
                progressFrame = requestAnimationFrame(updateProgress);
            }
        },
        { passive: true },
    );
    updateProgress();

    // Accessible setup-path tabs (install.html).
    document.querySelectorAll("[data-tabs]").forEach((tablist) => {
        const tabs = [...tablist.querySelectorAll('[role="tab"]')];
        const activate = (target, focusTab) => {
            tabs.forEach((tab) => {
                const selected = tab === target;
                tab.setAttribute("aria-selected", String(selected));
                tab.tabIndex = selected ? 0 : -1;
                const panelId = tab.getAttribute("aria-controls");
                const panelEl = panelId && document.getElementById(panelId);
                if (panelEl) panelEl.hidden = !selected;
            });
            if (focusTab) target.focus();
        };
        tabs.forEach((tab, idx) => {
            tab.addEventListener("click", () => activate(tab, false));
            tab.addEventListener("keydown", (event) => {
                let next = -1;
                if (event.key === "ArrowRight") next = (idx + 1) % tabs.length;
                else if (event.key === "ArrowLeft")
                    next = (idx - 1 + tabs.length) % tabs.length;
                else if (event.key === "Home") next = 0;
                else if (event.key === "End") next = tabs.length - 1;
                if (next >= 0) {
                    event.preventDefault();
                    activate(tabs[next], true);
                }
            });
        });
    });

    // Interactive model & disk planner (install.html).
    const planner = document.querySelector("[data-planner]");
    if (planner) {
        const LLM_GGUF_BYTES = 3113851289; // ~2.90 GiB (gemma-4-E2B-it-Q4_K_M.gguf)
        const opt8gb = planner.querySelector("[data-planner-8gb]");
        const llmRadios = [...planner.querySelectorAll("[data-planner-llm]")];
        const optMmproj = planner.querySelector('[data-planner-item="mmproj"]');
        const optStt = planner.querySelector('[data-planner-item="stt"]');
        const optTts = planner.querySelector('[data-planner-item="tts"]');
        const optEmbed = planner.querySelector('[data-planner-item="embed"]');
        const totalEl = planner.querySelector("[data-planner-total]");
        const profileEl = planner.querySelector("[data-planner-profile]");
        const backendEl = planner.querySelector("[data-planner-backend]");
        const cmdEl = planner.querySelector("[data-planner-cmd]");

        const formatSize = (bytes) => {
            if (bytes <= 0) return "0 MB (Ollama-managed)";
            if (bytes >= 1024 ** 3)
                return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
            return `${Math.round(bytes / 1024 ** 2)} MB`;
        };

        const syncPlanner = () => {
            const is8gb = Boolean(opt8gb?.checked);
            const llm =
                llmRadios.find((r) => r.checked)?.value || "llamacpp";
            const useLocalLLM = llm === "llamacpp";

            if (optMmproj) {
                optMmproj.disabled = is8gb || !useLocalLLM;
                if (is8gb || !useLocalLLM) optMmproj.checked = false;
            }

            let bytes = useLocalLLM ? LLM_GGUF_BYTES : 0;
            [optMmproj, optStt, optTts, optEmbed].forEach((box) => {
                if (box && box.checked && !box.disabled) {
                    bytes += Number(box.dataset.bytes || 0);
                }
            });

            if (totalEl) totalEl.textContent = formatSize(bytes);
            if (profileEl) {
                profileEl.textContent = is8gb
                    ? "8 GB profile (vision & mlock off)"
                    : "Standard (auto)";
            }
            if (backendEl) {
                backendEl.textContent = useLocalLLM
                    ? "llama.cpp (GGUF)"
                    : "Ollama (127.0.0.1:11434)";
            }

            const lines = ["make setup"];
            const targets = [];
            if (useLocalLLM) {
                if (optMmproj?.checked) {
                    targets.push("llm");
                } else {
                    lines.push(
                        'make llm LLM_FILES="gemma-4-E2B-it-Q4_K_M.gguf"',
                    );
                }
            }
            if (optStt?.checked) targets.push("stt");
            if (optTts?.checked) targets.push("tts");
            if (optEmbed?.checked) targets.push("embeddings-gguf");
            if (targets.length) lines.push(`make ${targets.join(" ")}`);
            if (optStt?.checked || optTts?.checked || optEmbed?.checked) {
                lines.push("make verify");
            }
            const devPrefix = [];
            if (is8gb) devPrefix.push("LOKI_MEMORY_PROFILE=8gb");
            if (optTts?.checked) devPrefix.push("LOKI_TTS_BACKEND=kokoro");
            lines.push(
                devPrefix.length
                    ? `${devPrefix.join(" ")} make dev`
                    : "make dev",
            );
            if (!useLocalLLM) {
                lines.push(
                    "# Then press ⌘, -> Models in Loki to pick or pull an Ollama model",
                );
            }
            if (cmdEl) cmdEl.textContent = lines.join("\n");
        };

        planner
            .querySelectorAll("input")
            .forEach((input) => input.addEventListener("change", syncPlanner));
        syncPlanner();
    }

    // Live dependency search & license-class filter (legal.html).
    document.querySelectorAll("[data-dep-filter]").forEach((controls) => {
        const key = controls.dataset.depFilter;
        const table = document.querySelector(`[data-dep-table="${key}"]`);
        if (!table) return;
        const rows = [...table.querySelectorAll("tbody tr")];
        const search = controls.querySelector("[data-dep-search]");
        const buttons = [...controls.querySelectorAll("[data-dep-class]")];
        let activeClass = "all";

        const applyFilter = () => {
            const q = (search?.value || "").trim().toLowerCase();
            rows.forEach((row) => {
                const clsMatch =
                    activeClass === "all" ||
                    row.dataset.licClass === activeClass;
                const textMatch =
                    !q || row.textContent.toLowerCase().includes(q);
                row.hidden = !(clsMatch && textMatch);
            });
        };

        search?.addEventListener("input", applyFilter);
        buttons.forEach((btn) => {
            btn.addEventListener("click", () => {
                activeClass = btn.dataset.depClass || "all";
                buttons.forEach((b) =>
                    b.setAttribute("aria-pressed", String(b === btn)),
                );
                applyFilter();
            });
        });
    });

    // Section index: mark the section that currently holds the reading position.
    const tocLinks = [...document.querySelectorAll(".toc a")];
    const sections = tocLinks.map((link) =>
        document.querySelector(link.getAttribute("href")),
    );
    if ("IntersectionObserver" in window && sections.every(Boolean)) {
        const spy = new IntersectionObserver(
            (entries) => {
                entries.forEach((entry) => {
                    if (!entry.isIntersecting) return;
                    const link = tocLinks[sections.indexOf(entry.target)];
                    tocLinks.forEach((other) =>
                        other.removeAttribute("aria-current"),
                    );
                    link.setAttribute("aria-current", "true");
                    // Move only the index strip itself; scrollIntoView would also scroll the page.
                    const strip = link.closest("ul");
                    if (strip && strip.scrollWidth > strip.clientWidth) {
                        strip.scrollLeft =
                            link.offsetLeft -
                            (strip.clientWidth - link.offsetWidth) / 2;
                    }
                });
            },
            { rootMargin: "-18% 0px -72% 0px" },
        );
        sections.forEach((section) => spy.observe(section));
    }

    // Width-dependent plots (dots, bars) are redrawn when their container changes size by a visible amount.
    if ("ResizeObserver" in window) {
        figures
            .filter((fig) => fig.dataset.plot !== "columns")
            .forEach((fig) => {
                let width = fig.clientWidth;
                let timer;
                new ResizeObserver(() => {
                    clearTimeout(timer);
                    timer = setTimeout(() => {
                        if (Math.abs(fig.clientWidth - width) < 24) return;
                        width = fig.clientWidth;
                        render(fig);
                        const root = fig.querySelector(":scope > svg.plot");
                        root?.classList.remove("pre");
                        root?.classList.add("drawn");
                    }, 160);
                }).observe(fig);
            });
    }
})();
