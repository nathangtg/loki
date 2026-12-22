<div align="center">

<img src="assets/loki.svg" alt="LOKI logo" width="120" />

# LOKI

**Local Orchestration Kernel Interface**

An on-device macOS assistant that operates your native apps by voice or text using Accessibility APIs, `llama.cpp` / Ollama, and SwiftUI. No account, no API key, no cloud.

<p>
  <a href="https://nathangtg.github.io/loki/"><img src="https://img.shields.io/badge/docs-Findings%20%26%20Guide-0b6b4c" alt="Documentation site" /></a>
  <a href="https://github.com/nathangtg/loki/actions/workflows/ci.yml"><img src="https://github.com/nathangtg/loki/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache%202.0-blue" alt="License: Apache 2.0" /></a>
  <img src="https://img.shields.io/badge/macOS-13%2B-black?logo=apple" alt="macOS 13+" />
</p>

[Findings](https://nathangtg.github.io/loki/) · [Architecture & Math](https://nathangtg.github.io/loki/architecture.html) · [Install Guide](https://nathangtg.github.io/loki/install.html) · [Integrity](https://nathangtg.github.io/loki/integrity.html) · [Legal & Dependencies](https://nathangtg.github.io/loki/legal.html)

</div>

---

LOKI pairs a native SwiftUI menu-bar app (`LokiOrb`) with a local Python orchestration server (`127.0.0.1:9820`, Keychain bearer auth) and an optional Rust memory-pressure supervisor (`loki-runtime`). Everything runs on your Mac: planning, speech-to-text, speech synthesis, and Accessibility-first app control.

> LOKI operates desktop applications on your behalf. Review [SECURITY.md](SECURITY.md) before using it with sensitive accounts.

## Highlights

- **100% on-device:** Gemma 4 E2B (`llama.cpp` / `MLX` / `Ollama`), Moonshine streaming STT, Kokoro-82M or macOS `say`, and optional EmbeddingGemma GGUF.
- **Live Model Selector:** Switch in **Settings → Models** (`⌘,`) or from the menu-bar popover between a **Local File** (`.gguf` / `MLX`, lowest RAM, zero Ollama overhead) and a local **Ollama** daemon (with tag pull progress).
- **Native control first:** Prefers deterministic AppleScript / `.sdef` / Shortcuts skills and batched `HIServices` Accessibility trees over screen capture.
- **Built-in safety:** Background mode leaves your cursor untouched; Drive mode yields on mouse/keyboard input; double-tap **Esc** stops everything; `SafetyGate` blocks dangerous actions and confirms irreversible ones; `LOKI_OFFLINE_STRICT=1` verifies local GGUF SHA-256 and blocks all network paths.
- **Measured for small Macs:** 535 MB idle combined `phys_footprint` on M4 (with the 2.89 GiB GGUF `mmap`-backed), 0.10–0.18 s instant/skill actions, and a 4,500 MB 8 GB budget ([Findings](https://nathangtg.github.io/loki/)).

## Quick start

### Homebrew

Once a release is published to the tap, install it on **Apple Silicon with macOS 15 or later**:

```bash
brew install --cask nathangtg/loki/loki
```

Open **Loki** from Applications. On the first launch, it installs its bundled Python dependencies locally, then starts its own backend. Subsequent launches reuse that environment. Quit Loki from its menu bar item to stop the backend. If setup or startup fails, use **Retry Startup** in **Permissions & Health**. If you already have an older `uv` installed, upgrade to `uv` 0.14.0 or later with `brew upgrade uv`.

In **Settings → Models**, use Apple Foundation Models if Apple Intelligence is available (macOS 26+), select or download a local GGUF, or connect to an existing Ollama server. For voice input, grant microphone access and choose **Download Voice Models** in **Settings → About**. Allow Accessibility when you want Loki to operate apps. Neither text nor voice model weights are downloaded automatically on first launch.

Use `brew upgrade --cask nathangtg/loki/loki` to upgrade the app. Settings and downloaded models in `~/Library/Application Support/LOKI` stay in place when you upgrade or uninstall. See [RELEASING.md](RELEASING.md) for the maintainer workflow.

### From source

**Requirements:** macOS 13+ (14+ for optional vision fallback), Apple Silicon recommended, [`uv`](https://docs.astral.sh/uv/), Python 3.12, Xcode Command Line Tools (`xcode-select --install`), and ~5 GB disk space.

```bash
git clone https://github.com/nathangtg/loki.git && cd loki
make quickstart   # installs Python deps, downloads models, writes .env
make dev          # starts server (under loki-runtime if Rust is installed) and launches Loki
```

Already using Ollama? Run `make setup && make dev`, then open **Settings → Models** (`⌘,`) to select or pull a local Ollama model.

| Action          | Shortcut                      |
| :-------------- | :---------------------------- |
| Speak a request | `⌘⇧V`                         |
| Type a request  | `⌘⇧Space`                     |
| Stop everything | `Esc` twice within one second |
| Settings & Models | `⌘,`                        |

For strict offline mode, the interactive disk planner, macOS permissions, and troubleshooting, see the **[Install Guide](https://nathangtg.github.io/loki/install.html)** and [.env.example](.env.example).

## Repository layout & development

```text
interface/loki-macos/   SwiftUI app (LokiOrb, LokiOrbCore, LokiOrbChecks; zero external Swift deps)
orchestration/          Python server: LangGraph pipeline, skills, tools, inference backends, tests
runtime/                Optional Rust memory/thermal supervisor & Unix-socket llama-server router
site/                   Static documentation site deployed to GitHub Pages
```

```bash
make test             # Python tests (pytest)
make lint             # Ruff
make build            # Swift build
make test-runtime     # Rust supervisor tests
make verify           # Verify downloaded model checksums
```

Run `make help` for all targets (`make app`, `make app-stable`, `make server`, `make interface`, `make embeddings-gguf`).

## Documentation

| Page / File | Covers |
| :---------- | :----- |
| **[Findings](https://nathangtg.github.io/loki/)** | Measured memory, latency, decision gates, and open items |
| **[Architecture & Math](https://nathangtg.github.io/loki/architecture.html)** | Interactive Apple Silicon die floorplan, KV/logits equations, and memory allocator |
| **[Install Guide](https://nathangtg.github.io/loki/install.html)** | Setup paths (Local File / Ollama / Offline), disk planner, and permissions |
| **[Integrity](https://nathangtg.github.io/loki/integrity.html)** | Academic integrity pledge, original contributions, AI tooling attribution, and BibTeX |
| **[Legal & Dependencies](https://nathangtg.github.io/loki/legal.html)** | Complete Python, Swift, Rust, font, and model license ledger |
| [ARCHITECTURE.md](ARCHITECTURE.md) · [BENCHMARKS.md](BENCHMARKS.md) · [SECURITY.md](SECURITY.md) | Repo-local technical reference, raw benchmark procedures, and threat model |

## License & attribution

Licensed under the [Apache License 2.0](LICENSE). Third-party notices are in [NOTICE](NOTICE), academic citations in [CITATION.cff](CITATION.cff) and [REFERENCES.md](REFERENCES.md), and AI tooling disclosures in [Integrity](https://nathangtg.github.io/loki/integrity.html#ai-attribution). Contributions are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md).
