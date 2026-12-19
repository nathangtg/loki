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
}
