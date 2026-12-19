import Foundation

/// Inference engine backends supported by the local orchestration server.
public enum LLMBackendKind: String, Codable, CaseIterable, Identifiable, Equatable {
    case ollama
    case llamacpp
    case mlx

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .ollama: return "Ollama"
        case .llamacpp: return "llama.cpp (GGUF)"
        case .mlx: return "MLX (Apple Silicon)"
        }
    }

    public var shortBadge: String {
        switch self {
        case .ollama: return "Ollama"
        case .llamacpp: return "llama.cpp"
        case .mlx: return "MLX"
        }
    }

    public var isLocalFile: Bool {
        self != .ollama
    }
}

/// Top-level two-way choice in the Models UI: Ollama daemon vs local model path.
public enum ModelSourceChoice: String, CaseIterable, Identifiable {
    case ollama
    case localFile

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .ollama: return "Ollama"
        case .localFile: return "Local File"
        }
    }
}

public struct ActiveLLMSummary: Codable, Equatable {
    public let backend: String
    public let displayName: String

    enum CodingKeys: String, CodingKey {
        case backend
        case displayName = "display_name"
    }

    public var backendKind: LLMBackendKind? {
        LLMBackendKind(rawValue: backend.lowercased())
    }
}

public struct ActiveLLMConfig: Codable, Equatable {
    public let backend: String
    public let modelPath: String
    public let mmprojPath: String
    public let mlxModelPath: String
    public let ollamaModel: String
    public let ollamaHost: String
    public let displayName: String
    public let loaded: Bool

    enum CodingKeys: String, CodingKey {
        case backend
        case modelPath = "model_path"
        case mmprojPath = "mmproj_path"
        case mlxModelPath = "mlx_model_path"
        case ollamaModel = "ollama_model"
        case ollamaHost = "ollama_host"
        case displayName = "display_name"
        case loaded
    }

    public var backendKind: LLMBackendKind {
        LLMBackendKind(rawValue: backend.lowercased()) ?? .llamacpp
    }
}

public struct OllamaModelInfo: Codable, Equatable, Identifiable {
    public let name: String
    public let sizeBytes: Int64
    public let digest: String
    public let modifiedAt: String
    public let family: String
    public let parameterSize: String
    public let quantizationLevel: String

    public var id: String { name }

    enum CodingKeys: String, CodingKey {
        case name
        case sizeBytes = "size_bytes"
        case digest
        case modifiedAt = "modified_at"
        case family
        case parameterSize = "parameter_size"
        case quantizationLevel = "quantization_level"
    }

    public var formattedSize: String {
        ModelFormatting.byteCount(sizeBytes)
    }

    public var specSummary: String {
        let parts = [parameterSize, quantizationLevel, family]
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
        return parts.joined(separator: " · ")
    }
}

public struct OllamaStatus: Codable, Equatable {
    public let running: Bool
    public let host: String
    public let version: String?
    public let error: String?
    public let models: [OllamaModelInfo]
}

public struct LocalModelFile: Codable, Equatable, Identifiable {
    public let name: String
    public let path: String
    public let sizeBytes: Int64
    public let isMmproj: Bool

    public var id: String { path }

    enum CodingKeys: String, CodingKey {
        case name
        case path
        case sizeBytes = "size_bytes"
        case isMmproj = "is_mmproj"
    }

    public var formattedSize: String {
        ModelFormatting.byteCount(sizeBytes)
    }
}

public struct ModelInventory: Codable, Equatable {
    public let status: String
    public let strictOffline: Bool
    public let memoryProfile: String
    public let active: ActiveLLMConfig
    public let ollama: OllamaStatus
    public let localFiles: [LocalModelFile]

    enum CodingKeys: String, CodingKey {
        case status
        case strictOffline = "strict_offline"
        case memoryProfile = "memory_profile"
        case active
        case ollama
        case localFiles = "local_files"
    }

    public var weightFiles: [LocalModelFile] {
        localFiles.filter { !$0.isMmproj }
    }

    public var projectorFiles: [LocalModelFile] {
        localFiles.filter(\.isMmproj)
    }
}

public struct ModelSelectRequest: Encodable, Equatable {
    public let backend: String
    public let modelPath: String?
    public let mmprojPath: String?
    public let mlxModelPath: String?
    public let ollamaModel: String?
    public let ollamaHost: String?

    public init(
        backend: LLMBackendKind,
        modelPath: String? = nil,
        mmprojPath: String? = nil,
        mlxModelPath: String? = nil,
        ollamaModel: String? = nil,
        ollamaHost: String? = nil
    ) {
        self.backend = backend.rawValue
        self.modelPath = modelPath
        self.mmprojPath = mmprojPath
        self.mlxModelPath = mlxModelPath
        self.ollamaModel = ollamaModel
        self.ollamaHost = ollamaHost
    }

    enum CodingKeys: String, CodingKey {
        case backend
        case modelPath = "model_path"
        case mmprojPath = "mmproj_path"
        case mlxModelPath = "mlx_model_path"
        case ollamaModel = "ollama_model"
        case ollamaHost = "ollama_host"
    }
}

public struct ModelSelectResponse: Codable, Equatable {
    public let status: String
    public let active: ActiveLLMConfig
}

public struct OllamaPullJob: Codable, Equatable {
    public let pullId: String
    public let tag: String
    public let host: String
    public let status: String
    public let phase: String
    public let digest: String
    public let completedBytes: Int64
    public let totalBytes: Int64
    public let percent: Double?
    public let done: Bool
    public let cancelled: Bool
    public let autoSelect: Bool
    public let selected: Bool
    public let error: String?

    enum CodingKeys: String, CodingKey {
        case pullId = "pull_id"
        case tag
        case host
        case status
        case phase
        case digest
        case completedBytes = "completed_bytes"
        case totalBytes = "total_bytes"
        case percent
        case done
        case cancelled
        case autoSelect = "auto_select"
        case selected
        case error
    }

    public var byteProgressLabel: String? {
        guard totalBytes > 0 else { return nil }
        return "\(ModelFormatting.byteCount(completedBytes)) / \(ModelFormatting.byteCount(totalBytes))"
    }
}

public enum ModelFormatting {
    private static let tagRegex = #"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$"#

    /// Validates an Ollama model tag before sending it to the server.
    public static func isValidOllamaTag(_ raw: String) -> Bool {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, !trimmed.contains(".."), !trimmed.contains("//") else {
            return false
        }
        return trimmed.range(of: tagRegex, options: .regularExpression) != nil
    }

    public static func byteCount(_ bytes: Int64) -> String {
        guard bytes > 0 else { return "—" }
        let formatter = ByteCountFormatter()
        formatter.allowedUnits = [.useMB, .useGB]
        formatter.countStyle = .file
        return formatter.string(fromByteCount: bytes)
    }

    /// Compares an Ollama tag against an installed model name (`llama3.2` matches `llama3.2:latest`).
    public static func ollamaTagMatches(_ a: String, _ b: String) -> Bool {
        let left = a.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let right = b.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !left.isEmpty, !right.isEmpty else { return false }
        if left == right { return true }
        let normLeft = left.contains(":") ? left : "\(left):latest"
        let normRight = right.contains(":") ? right : "\(right):latest"
        return normLeft == normRight
    }
}
