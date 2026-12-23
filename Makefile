ORCH_DIR      := orchestration
INTERFACE_DIR := interface/loki-macos
MODELS_DIR    := models

HOST := 127.0.0.1
PORT ?= 9820

LLM_REPO   ?= unsloth/gemma-4-E2B-it-GGUF
LLM_FILES  ?= gemma-4-E2B-it-Q4_K_M.gguf mmproj-BF16.gguf

RUNTIME_DIR := runtime
RUNTIME_BIN := $(RUNTIME_DIR)/target/release/loki-runtime

UV := uv run --frozen --project $(ORCH_DIR)

.DEFAULT_GOAL := help
.PHONY: help setup setup-full quickstart login models llm tts stt embeddings embeddings-gguf verify test lint build build-runtime test-runtime runtime server interface app app-stable open-app dev

help:
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z_-]+:.*## / {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

setup: ## Install Python dependencies from uv.lock (torch-free)
	cd $(ORCH_DIR) && uv sync --frozen

setup-full: ## Install Python dependencies plus optional torch extras (torch embeddings, LLMLingua)
	cd $(ORCH_DIR) && uv sync --frozen --extra torch-extras

quickstart: setup models ## One-command setup: install deps, download models, and auto-configure .env
	@if [ ! -f .env ]; then cp .env.example .env; fi
	@MODEL_ABS="$$(pwd)/$(MODELS_DIR)/gemma-4-E2B-it-Q4_K_M.gguf"; \
	MMPROJ_ABS="$$(pwd)/$(MODELS_DIR)/mmproj-BF16.gguf"; \
	python3 -c 'import pathlib, re, sys; p = pathlib.Path(".env"); txt = p.read_text(); \
	txt = re.sub(r"^#?\s*LOKI_MODEL_PATH=.*$$", f"LOKI_MODEL_PATH={sys.argv[1]}", txt, flags=re.M); \
	txt = re.sub(r"^#?\s*LOKI_MMPROJ_PATH=.*$$", f"LOKI_MMPROJ_PATH={sys.argv[2]}", txt, flags=re.M); \
	p.write_text(txt)' "$$MODEL_ABS" "$$MMPROJ_ABS"
	@echo "Configured .env with local model paths. Run 'make dev' to launch LOKI."

login: ## Log in to Hugging Face (needed for gated models such as EmbeddingGemma)
	$(UV) hf auth login

models: llm tts stt ## Download all models (LLM, TTS, STT)

llm: ## Download the Gemma 4 GGUF and mmproj into ./models
	mkdir -p $(MODELS_DIR)
	$(UV) hf download $(LLM_REPO) $(LLM_FILES) --local-dir $(MODELS_DIR)

tts: ## Download Kokoro-82M 4-bit per model-manifests/*.json and verify SHA-256
	cd $(ORCH_DIR) && PYTHONPATH=. uv run --frozen python scripts/models/prepare_tts_model.py

stt: ## Download Moonshine tiny + small streaming and verify CRC32C
	cd $(ORCH_DIR) && PYTHONPATH=. uv run --frozen python scripts/models/prepare_stt_model.py

embeddings: ## Download EmbeddingGemma-300M (gated: accept the terms and run `hf auth login` first)
	$(UV) hf download google/embeddinggemma-300m

embeddings-gguf: ## Download the pinned EmbeddingGemma Q8_0 GGUF (llama.cpp, no torch) and verify SHA-256
	cd $(ORCH_DIR) && PYTHONPATH=. uv run --frozen python scripts/models/prepare_embedding_model.py

verify: ## Check downloaded model files against their manifests (no download)
	cd $(ORCH_DIR) && PYTHONPATH=. uv run --frozen python scripts/models/verify_models.py

test: ## Run the Python tests
	cd $(ORCH_DIR) && uv run --frozen pytest

lint: ## Lint the Python code with Ruff
	cd $(ORCH_DIR) && uv run --frozen ruff check .

build: ## Compile the macOS app (debug build, no launch)
	cd $(INTERFACE_DIR) && swift build

server: ## Run the orchestration server (PORT=9820)
	cd $(ORCH_DIR) && uv run --frozen python server.py --port $(PORT)

interface: ## Build and run the macOS app (uses PORT)
	cd $(INTERFACE_DIR) && LOKI_ORCHESTRATION_BASE=http://$(HOST):$(PORT) swift run LokiOrb

app: ## Build Loki.app into interface/loki-macos/.build/Loki.app
	$(INTERFACE_DIR)/scripts/bundle.sh

app-stable: ## Build Loki.app signed with a persistent local identity (keeps TCC permissions across rebuilds)
	@IDENTITY="$$($(INTERFACE_DIR)/scripts/local-identity.sh)"; \
	CODESIGN_IDENTITY="$$IDENTITY" CODESIGN_KEYCHAIN="$${LOKI_DEV_KEYCHAIN:-$$HOME/Library/Keychains/loki-dev.keychain-db}" $(INTERFACE_DIR)/scripts/bundle.sh

open-app: app ## Build Loki.app and open it
	open $(INTERFACE_DIR)/.build/Loki.app

build-runtime: ## Build the loki-runtime supervisor (needs Rust)
	cd $(RUNTIME_DIR) && cargo build --release

test-runtime: ## Run the loki-runtime tests (needs Rust)
	cd $(RUNTIME_DIR) && cargo test

runtime: build-runtime ## Run loki-runtime, which supervises the server (PORT=9820; LOKI_INFER_MODE=sidecar for workers)
	LOKI_PORT=$(PORT) $(RUNTIME_BIN) serve

dev: ## Start the server (under loki-runtime when Rust is installed), wait for /health, then run the macOS app
	@set -e; \
	(cd $(INTERFACE_DIR) && swift build --product LokiAppleFM && swift build --product LokiMacBridge) >/dev/null 2>&1 || true; \
	if command -v cargo >/dev/null 2>&1; then \
		$(MAKE) --no-print-directory build-runtime; \
		LOKI_PORT=$(PORT) $(RUNTIME_BIN) serve & \
		pid=$$!; supervised=1; \
	else \
		echo "cargo not found: starting the server without loki-runtime (no memory-pressure supervision)"; \
		(cd $(ORCH_DIR) && exec uv run --frozen python server.py --port $(PORT)) & \
		pid=$$!; supervised=0; \
	fi; \
	trap 'if [ "$$supervised" = 1 ]; then kill $$pid 2>/dev/null || true; wait $$pid 2>/dev/null || true; else pkill -P $$pid 2>/dev/null || true; kill $$pid 2>/dev/null || true; fi' EXIT INT TERM; \
	echo "Waiting for http://$(HOST):$(PORT)/health ..."; \
	for i in $$(seq 1 120); do \
		curl -sf http://$(HOST):$(PORT)/health >/dev/null && break; \
		kill -0 $$pid 2>/dev/null || { echo "server exited early" >&2; exit 1; }; \
		sleep 1; \
	done; \
	curl -sf http://$(HOST):$(PORT)/health >/dev/null || { echo "server not healthy after 120s" >&2; exit 1; }; \
	cd $(INTERFACE_DIR) && LOKI_ORCHESTRATION_BASE=http://$(HOST):$(PORT) swift run LokiOrb
