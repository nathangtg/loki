(() => {
    "use strict";

    document.documentElement.classList.add("js");

    const NS = "http://www.w3.org/2000/svg";
    const BENCH = "https://github.com/nathangtg/loki/blob/main/BENCHMARKS.md";
    const reduceMotion = window.matchMedia(
        "(prefers-reduced-motion: reduce)",
    ).matches;
    const isCoarsePointer = window.matchMedia("(pointer: coarse)").matches;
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
        const head = document.createElement("div");
        head.className = "prov-head";
        const title = document.createElement("strong");
        title.textContent = data.title;
        const closeBtn = document.createElement("button");
        closeBtn.type = "button";
        closeBtn.className = "prov-close";
        closeBtn.textContent = "\u00D7";
        closeBtn.setAttribute("aria-label", "Close source details");
        closeBtn.addEventListener("click", () => hide());
        head.append(title, closeBtn);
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
        panel.append(head, list, link);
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

    const attachPlotHover = (fig, root, items) => {
        if (!items.length) return;
        let readout = fig.querySelector(":scope > .plot-readout");
        if (!readout) {
            readout = document.createElement("p");
            readout.className = "plot-readout";
            readout.setAttribute("aria-live", "polite");
            const unitEl = fig.querySelector(":scope > p.small.unit");
            if (unitEl) unitEl.after(readout);
            else root.after(readout);
        }
        const defaultText =
            fig.dataset.readoutHint ||
            (isCoarsePointer
                ? "Tap any mark to inspect exact values."
                : "Hover or focus any mark to inspect exact values.");
        let pinnedItem = null;
        const reset = () => {
            pinnedItem = null;
            root.classList.remove("has-hover");
            items.forEach(({ el }) => el.classList.remove("is-hovered"));
            readout.dataset.active = "false";
            readout.textContent = defaultText;
        };
        const activate = (item) => {
            root.classList.add("has-hover");
            items.forEach(({ el }) =>
                el.classList.toggle("is-hovered", el === item.el),
            );
            readout.dataset.active = "true";
            readout.replaceChildren();
            const label = document.createElement("strong");
            label.textContent = item.label;
            readout.append(label, ` — ${item.detail}`);
        };
        items.forEach((item) => {
            item.el.classList.add("interactive-item");
            item.el.setAttribute("tabindex", "0");
            item.el.setAttribute("role", "img");
            item.el.setAttribute(
                "aria-label",
                `${item.label}: ${item.detail}`,
            );
            item.el.addEventListener("mouseenter", () => {
                if (!pinnedItem) activate(item);
            });
            item.el.addEventListener("focus", () => {
                if (!pinnedItem) activate(item);
            });
            item.el.addEventListener("mouseleave", () => {
                if (!pinnedItem) reset();
            });
            item.el.addEventListener("blur", () => {
                if (!pinnedItem) reset();
            });
            item.el.addEventListener("click", (event) => {
                event.stopPropagation();
                if (pinnedItem === item) {
                    reset();
                } else {
                    pinnedItem = item;
                    activate(item);
                }
            });
        });
        root.addEventListener("click", () => {
            if (pinnedItem) reset();
        });
        reset();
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
            role: "group",
            "aria-label": cellText(
                fig.querySelector("caption") || fig.querySelector("figcaption"),
            ),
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

        const midOf = (row) => {
            const cell = row.querySelector("td");
            if (cell.dataset.lo !== undefined) {
                return (num(cell.dataset.lo) + num(cell.dataset.hi)) / 2;
            }
            return num(cell.dataset.v);
        };
        const oldVal = rows[0] ? midOf(rows[0]) : null;
        const hoverItems = [];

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

            const label = cellText(row.querySelector("th"));
            const curVal = midOf(row);
            let detail = `${cellText(cell)} MB`;
            if (kind === "new" && oldVal && oldVal > curVal) {
                const pct = Math.round(((oldVal - curVal) / oldVal) * 100);
                const diff = Math.round(oldVal - curVal).toLocaleString(
                    "en-US",
                );
                detail += ` (−${diff} MB, −${pct}% vs. earlier setting)`;
            } else if (kind === "old") {
                detail += " (baseline setting)";
            }
            hoverItems.push({ el: group, label, detail });
        });

        fig.querySelector("figcaption").after(root);
        attachPlotHover(fig, root, hoverItems);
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
            axisH = 30;
        const legendItems = [];
        let lx = x0;
        let ly = 10;
        heads.forEach((name, i) => {
            const itemW = 28 + name.length * 6.5;
            if (lx > x0 && lx + itemW > x1) {
                lx = x0;
                ly += 20;
            }
            legendItems.push({ name, i, x: lx, y: ly });
            lx += itemW;
        });
        const legendH = ly + 20;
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
            role: "group",
            "aria-label": cellText(
                fig.querySelector("caption") || fig.querySelector("figcaption"),
            ),
        });

        legendItems.forEach(({ name, i, x, y }) => {
            root.append(
                svg("circle", {
                    class: `dot ${marks[i]}`,
                    cx: x + 5,
                    cy: y,
                    r: 5,
                }),
            );
            root.append(svg("text", { x: x + 16, y: y + 4 }, name));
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

        const hoverItems = [];
        rows.forEach((row, r) => {
            const top = legendH + r * rowH;
            const cells = [...row.querySelectorAll("td")];
            const values = cells.map((c) => num(c.dataset.v));
            const group = svg("g", {});
            group.append(
                svg("rect", {
                    x: x0 - 4,
                    y: top + 2,
                    width: x1 - x0 + 8,
                    height: rowH - 4,
                    fill: "transparent",
                }),
            );
            group.append(
                svg(
                    "text",
                    { class: "row-label", x: x0, y: top + 16 },
                    cellText(row.querySelector("th")),
                ),
            );
            if (!narrow)
                group.append(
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
            group.append(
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
                group.append(
                    svg("circle", {
                        class: `dot ${marks[i]}`,
                        cx: px(v),
                        cy,
                        r: 5.5,
                        style: `--i:${r}`,
                    }),
                ),
            );
            root.append(group);

            const pairs = heads
                .map((h, i) => `${h}: ${cellText(cells[i])}`)
                .join(" · ");
            hoverItems.push({
                el: group,
                label: cellText(row.querySelector("th")),
                detail: pairs,
            });
        });

        fig.querySelector("figcaption").after(root);
        if (fig.dataset.unit) {
            const note = document.createElement("p");
            note.className = "small unit";
            note.textContent =
                fig.dataset.unit + (log ? " (logarithmic scale)" : "");
            root.after(note);
        }
        attachPlotHover(fig, root, hoverItems);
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
            role: "group",
            "aria-label": cellText(
                fig.querySelector("caption") || fig.querySelector("figcaption"),
            ),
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
            const rx = px(ref);
            root.append(
                svg("line", {
                    class: "ref",
                    x1: rx,
                    x2: rx,
                    y1: top - 12,
                    y2: H - axisH,
                }),
            );
            const nearRight = narrow || rx > w - 72;
            root.append(
                svg(
                    "text",
                    {
                        class: "val",
                        x: nearRight ? Math.min(rx, w - 8) : Math.min(rx, x1),
                        y: top - 16,
                        "text-anchor": nearRight ? "end" : "middle",
                    },
                    fig.dataset.refLabel || String(ref),
                ),
            );
        }
        const hoverItems = [];
        rows.forEach((row, r) => {
            const cell = row.querySelector("td");
            const v = num(cell.dataset.v);
            const y = top + r * rowH;
            const group = svg("g", {
                class: row.dataset.kind === "muted" ? "muted" : "",
            });
            group.append(
                svg("rect", {
                    x: x0 - 4,
                    y: y,
                    width: w - x0,
                    height: rowH - 4,
                    fill: "transparent",
                }),
            );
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

            let detail = cellText(cell);
            if (ref !== null && row.dataset.kind !== "muted") {
                const pct = Math.round((v / ref) * 100);
                detail += ` MB (${pct}% of ${ref.toLocaleString("en-US")} MB budget)`;
            } else if (ref !== null) {
                detail += " MB (RSS includes mmap weights; not the budget metric)";
            }
            hoverItems.push({
                el: group,
                label: cellText(row.querySelector("th")),
                detail,
            });
        });
        fig.querySelector("figcaption").after(root);
        attachPlotHover(fig, root, hoverItems);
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
            ":scope > svg.plot, :scope > p.small.unit, :scope > p.plot-readout",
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

    // Verdict ledger filter (index.html).
    document.querySelectorAll("[data-verdict-filters]").forEach((bar) => {
        const buttons = [...bar.querySelectorAll("[data-verdict-filter]")];
        const table = bar
            .closest("section")
            ?.querySelector("table.ledger tbody");
        const status = bar
            .closest("section")
            ?.querySelector("[data-ledger-status]");
        if (!table || !buttons.length) return;
        const rows = [...table.querySelectorAll("tr")];

        const applyVerdict = (state) => {
            let shown = 0;
            rows.forEach((row) => {
                const rowState =
                    row.querySelector("td.v")?.dataset.state || "";
                const visible = state === "all" || rowState === state;
                row.hidden = !visible;
                if (visible) shown += 1;
            });
            buttons.forEach((btn) =>
                btn.setAttribute(
                    "aria-pressed",
                    String(btn.dataset.verdictFilter === state),
                ),
            );
            if (status) {
                status.textContent =
                    state === "all"
                        ? `Showing all ${rows.length} decisions.`
                        : `Showing ${shown} of ${rows.length} decisions (${state}).`;
            }
        };

        buttons.forEach((btn) =>
            btn.addEventListener("click", () =>
                applyVerdict(btn.dataset.verdictFilter || "all"),
            ),
        );
    });

    // Interactive Memory Savings Explorer (index.html).
    const memExplorer = document.querySelector("[data-mem-explorer]");
    if (memExplorer) {
        const BUDGET = 4500;
        const MAX_SCALE = 7500;
        const COMPONENTS = [
            { key: "llm", oldMb: 2752, newMb: 313, label: "LLM" },
            { key: "embed", oldMb: 1511, newMb: 335, label: "Embeddings" },
            { key: "kokoro", oldMb: 2703, newMb: 1070, label: "Kokoro TTS" },
            { key: "torch", oldMb: 333, newMb: 187, label: "Phonemes (G2P)" },
        ];
        const oldTotal = COMPONENTS.reduce((s, c) => s + c.oldMb, 0);
        const inputs = new Map(
            COMPONENTS.map((c) => [
                c.key,
                memExplorer.querySelector(`[data-fix="${c.key}"]`),
            ]),
        );
        const segs = new Map(
            COMPONENTS.map((c) => [
                c.key,
                memExplorer.querySelector(`[data-seg="${c.key}"]`),
            ]),
        );
        const legendVals = new Map(
            COMPONENTS.map((c) => [
                c.key,
                memExplorer.querySelector(`[data-legend="${c.key}"]`),
            ]),
        );
        const totalEl = memExplorer.querySelector("[data-mem-total]");
        const savedEl = memExplorer.querySelector("[data-mem-saved]");
        const statusEl = memExplorer.querySelector("[data-mem-status]");
        const budgetMark = memExplorer.querySelector(".fix-budget-mark");
        if (budgetMark) {
            budgetMark.style.setProperty(
                "--budget-pos",
                `${((BUDGET / MAX_SCALE) * 100).toFixed(2)}%`,
            );
        }

        const syncMem = () => {
            let total = 0;
            COMPONENTS.forEach((c) => {
                const checked = Boolean(inputs.get(c.key)?.checked);
                const val = checked ? c.newMb : c.oldMb;
                total += val;
                const seg = segs.get(c.key);
                if (seg) {
                    seg.style.width = `${((val / MAX_SCALE) * 100).toFixed(2)}%`;
                }
                const leg = legendVals.get(c.key);
                if (leg) leg.textContent = `${val.toLocaleString("en-US")} MB`;
            });
            const saved = oldTotal - total;
            const pct = Math.round((saved / oldTotal) * 100);
            if (totalEl) {
                totalEl.textContent = `${total.toLocaleString("en-US")} MB`;
            }
            if (savedEl) {
                savedEl.textContent =
                    saved > 0
                        ? `−${saved.toLocaleString("en-US")} MB (−${pct}%)`
                        : "0 MB (old defaults)";
            }
            if (statusEl) {
                if (total <= BUDGET) {
                    const headroom = (BUDGET - total).toLocaleString("en-US");
                    statusEl.textContent = `Under 4,500 MB ceiling (${headroom} MB headroom)`;
                } else {
                    const over = (total - BUDGET).toLocaleString("en-US");
                    statusEl.textContent = `Over 4,500 MB ceiling by ${over} MB`;
                }
            }
        };

        inputs.forEach((input) =>
            input?.addEventListener("change", syncMem),
        );
        memExplorer
            .querySelector("[data-mem-preset='all']")
            ?.addEventListener("click", () => {
                inputs.forEach((i) => i && (i.checked = true));
                syncMem();
            });
        memExplorer
            .querySelector("[data-mem-preset='none']")
            ?.addEventListener("click", () => {
                inputs.forEach((i) => i && (i.checked = false));
                syncMem();
            });
        syncMem();
    }

    // Interactive SafetyGate & Router Probe (index.html).
    const probe = document.querySelector("[data-safety-probe]");
    if (probe) {
        const CASES = {
            open_app: {
                cmd: 'loki "Open Safari"',
                verdict: "allow",
                badge: "Instant command · 0.10 s p50",
                detail: "Matches a deterministic instant command and passes through SafetyGate with no LLM call. Measured p50 0.10 s / p95 0.13 s (Table 6).",
            },
            mail_unread: {
                cmd: 'loki "Check unread mail"',
                verdict: "allow",
                badge: "Read-only skill · 0.18 s p50",
                detail: "Handled directly by the read-only mail_unread skill with zero model invocations. Measured p50 0.18 s / p95 0.29 s (Table 6).",
            },
            close_win: {
                cmd: "Cmd+W / Cmd+Q",
                verdict: "confirm",
                badge: "Confirmed first",
                detail: "App-closing shortcuts (Cmd+Q, Cmd+W) pause at SafetyGate for explicit user confirmation before key events are dispatched (Table 9).",
            },
            risky_click: {
                cmd: 'click("Delete") / click("Send")',
                verdict: "confirm",
                badge: "Confirmed first",
                detail: "Risky click targets (Send, Delete, Pay, Submit) and buttons inside destructive sheets require confirmation. Cancel and Dismiss remain allowed (Table 9).",
            },
            shell_rm: {
                cmd: "rm -rf ~/Downloads  |  sudo  |  Control+Cmd+Q",
                verdict: "deny",
                badge: "Always denied",
                detail: "Blocked unconditionally by SafetyGate: destructive shell payloads (rm -rf, sudo, curl | sh, diskutil erase, csrutil disable) and macOS session chords (Table 9).",
            },
            kill_switch: {
                cmd: "Esc × 2 within 1 second",
                verdict: "allow",
                badge: "Kill switch · every mode",
                detail: "Immediately stops speech synthesis, releases any held modifier keys or mouse buttons, and cancels the active run in every mode (Table 9).",
            },
        };
        const buttons = [...probe.querySelectorAll("[data-probe-case]")];
        const box = probe.querySelector("[data-probe-result]");
        const cmdEl = probe.querySelector("[data-probe-cmd]");
        const badgeEl = probe.querySelector("[data-probe-badge]");
        const detailEl = probe.querySelector("[data-probe-detail]");

        const selectCase = (key) => {
            const item = CASES[key];
            if (!item || !box) return;
            box.dataset.verdict = item.verdict;
            if (cmdEl) cmdEl.textContent = item.cmd;
            if (badgeEl) badgeEl.textContent = item.badge;
            if (detailEl) detailEl.textContent = item.detail;
            buttons.forEach((btn) =>
                btn.setAttribute(
                    "aria-pressed",
                    String(btn.dataset.probeCase === key),
                ),
            );
        };
        buttons.forEach((btn) =>
            btn.addEventListener("click", () =>
                selectCase(btn.dataset.probeCase),
            ),
        );
        selectCase("open_app");
    }

    // Floating Back-to-top button on long pages.
    const backTop = document.createElement("button");
    backTop.type = "button";
    backTop.className = "back-top";
    backTop.hidden = true;
    backTop.textContent = "↑ Top";
    backTop.setAttribute("aria-label", "Back to top");
    backTop.addEventListener("click", () => {
        window.scrollTo({
            top: 0,
            behavior: reduceMotion ? "auto" : "smooth",
        });
    });
    document.body.append(backTop);

    const syncBackTop = () => {
        backTop.hidden = window.scrollY < 560;
    };
    window.addEventListener("scroll", syncBackTop, { passive: true });
    syncBackTop();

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
