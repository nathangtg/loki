import Foundation
import LokiOrbCore

func runModelSelectionChecks() {
    for good in ["gemma3:4b", "llama3.2", "qwen2.5:7b-instruct-q4_K_M", "hf.co/unsloth/gemma-4:Q4_K_M"] {
        check("valid Ollama tag accepted", ModelFormatting.isValidOllamaTag(good), good)
    }
    for bad in ["", "   ", "../secret", "bad tag", "a//b", "-bad"] {
        check("invalid Ollama tag rejected", !ModelFormatting.isValidOllamaTag(bad), bad)
    }

    check("bare Ollama tag matches :latest", ModelFormatting.ollamaTagMatches("llama3.2", "llama3.2:latest"))
    check("explicit Ollama tags match case-insensitively", ModelFormatting.ollamaTagMatches("Gemma3:4B", "gemma3:4b"))
    check("different Ollama tags do not match", !ModelFormatting.ollamaTagMatches("gemma3:4b", "gemma3:12b"))

    let inventoryJSON = """
    {
      "status": "ok",
      "strict_offline": false,
      "memory_profile": "standard",
      "active": {
        "backend": "ollama",
        "model_path": "",
        "mmproj_path": "",
        "mlx_model_path": "",
        "ollama_model": "gemma3:4b",
        "ollama_host": "http://127.0.0.1:11434",
        "display_name": "gemma3:4b",
        "loaded": true
      },
      "ollama": {
        "running": true,
        "host": "http://127.0.0.1:11434",
        "version": "0.6.0",
        "error": null,
        "models": [
          {
            "name": "gemma3:4b",
            "size_bytes": 3100000000,
            "digest": "sha256:abc",
            "modified_at": "2026-12-19T00:00:00Z",
            "family": "gemma3",
            "parameter_size": "4B",
            "quantization_level": "Q4_K_M"
          }
        ]
      },
      "local_files": [
        {
          "name": "gemma-4-E2B-it-Q4_K_M.gguf",
          "path": "/models/gemma-4-E2B-it-Q4_K_M.gguf",
          "size_bytes": 3100000000,
          "is_mmproj": false
        },
        {
          "name": "mmproj-BF16.gguf",
          "path": "/models/mmproj-BF16.gguf",
          "size_bytes": 980000000,
          "is_mmproj": true
        }
      ]
    }
    """

    let inventory = try? JSONDecoder().decode(ModelInventory.self, from: Data(inventoryJSON.utf8))
    check("ModelInventory decodes cleanly", inventory != nil)
    if let inventory {
        check("active backend parses as ollama", inventory.active.backendKind == .ollama)
        check("ollama model spec summary formats cleanly", inventory.ollama.models.first?.specSummary == "4B · Q4_K_M · gemma3")
        check("weightFiles excludes mmproj", inventory.weightFiles.count == 1)
        check("projectorFiles isolates mmproj", inventory.projectorFiles.count == 1)
    }

    let pullJSON = """
    {
      "pull_id": "abc123",
      "tag": "gemma3:4b",
      "host": "http://127.0.0.1:11434",
      "status": "pulling",
      "phase": "pulling layer",
      "digest": "sha256:123",
      "completed_bytes": 1000000000,
      "total_bytes": 2000000000,
      "percent": 50.0,
      "done": false,
      "cancelled": false,
      "auto_select": true,
      "selected": false,
      "error": null
    }
    """
    let pull = try? JSONDecoder().decode(OllamaPullJob.self, from: Data(pullJSON.utf8))
    check("OllamaPullJob decodes cleanly", pull != nil)
    check("OllamaPullJob formats byte progress", pull?.byteProgressLabel != nil)

    check("valid HF repo ID accepted", ModelFormatting.isValidHFRepoId("unsloth/gemma-4-E2B-it-GGUF"))
    check("invalid HF repo ID rejected", !ModelFormatting.isValidHFRepoId("not-a-repo"))
    check("traversal HF repo ID rejected", !ModelFormatting.isValidHFRepoId("../secret"))

    let hfInspectJSON = """
    {
      "status": "ok",
      "repo_id": "unsloth/gemma-4-E2B-it-GGUF",
      "revision": "0314792d7f1f7e229411f620751375812bb9faf2",
      "gated": false,
      "auth_required": false,
      "terms_url": "https://huggingface.co/unsloth/gemma-4-E2B-it-GGUF",
      "token_present": false,
      "weights": [
        {
          "filename": "gemma-4-E2B-it-Q4_K_M.gguf",
          "size_bytes": 3106738272,
          "sha256": "740185b21d22ceb83a11c3aa62ad5842ef32c70f6096d756bbee85a1e4ec34b8"
        }
      ],
      "projectors": [],
      "error": null
    }
    """
    let hfInspect = try? JSONDecoder().decode(HFRepoInspection.self, from: Data(hfInspectJSON.utf8))
    check("HFRepoInspection decodes cleanly", hfInspect != nil)
    check("HFRepoInspection exposes weight count", hfInspect?.weights.count == 1)

    let hfJobJSON = """
    {
      "download_id": "dl123",
      "repo_id": "unsloth/gemma-4-E2B-it-GGUF",
      "revision": "main",
      "filename": "gemma-4-E2B-it-Q4_K_M.gguf",
      "mmproj_filename": "",
      "status": "downloading",
      "phase": "Downloading gemma-4-E2B-it-Q4_K_M.gguf…",
      "completed_bytes": 1500000000,
      "total_bytes": 3106738272,
      "percent": 48.3,
      "verified_sha256": false,
      "saved_path": "",
      "saved_mmproj_path": "",
      "done": false,
      "cancelled": false,
      "auto_select": true,
      "selected": false,
      "gated": false,
      "terms_url": "https://huggingface.co/unsloth/gemma-4-E2B-it-GGUF",
      "error": null
    }
    """
    let hfJob = try? JSONDecoder().decode(HFDownloadJob.self, from: Data(hfJobJSON.utf8))
    check("HFDownloadJob decodes cleanly", hfJob != nil)
    check("HFDownloadJob formats byte progress", hfJob?.byteProgressLabel != nil)

    let fmJSON = """
    {
      "available": true,
      "reason": null,
      "model": "Apple Foundation Model (On-Device)",
      "macos_version": "27.3.0",
      "helper_path": "/Applications/Loki.app/Contents/Helpers/LokiAppleFM"
    }
    """
    let fm = try? JSONDecoder().decode(AppleFMStatus.self, from: Data(fmJSON.utf8))
    check("AppleFMStatus decodes cleanly", fm?.available == true)
    check("LLMBackendKind parses apple_fm", LLMBackendKind(rawValue: "apple_fm") == .appleFm)
}
