import Foundation

/// Inference engine backends supported by the local orchestration server.
public enum LLMBackendKind: String, Codable, CaseIterable, Identifiable, Equatable {
    case appleFm = "apple_fm"
    case ollama
    case llamacpp
    case mlx

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .appleFm: return "Apple Foundation Model"
        case .ollama: return "Ollama"
        case .llamacpp: return "llama.cpp (GGUF)"
        case .mlx: return "MLX (Apple Silicon)"
        }
    }

    public var shortBadge: String {
        switch self {
        case .appleFm: return "Apple FM"
        case .ollama: return "Ollama"
        case .llamacpp: return "llama.cpp"
        case .mlx: return "MLX"
        }
    }

    public var isLocalFile: Bool {
        self == .llamacpp || self == .mlx
    }
}

/// Top-level three-way choice in the Models UI: Apple On-Device vs Local File vs Ollama.
public enum ModelSourceChoice: String, CaseIterable, Identifiable {
    case apple
    case localFile
    case ollama

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .apple: return "Apple"
        case .localFile: return "Local File"
        case .ollama: return "Ollama"
        }
    }
}

public struct AppleFMStatus: Codable, Equatable {
    public let available: Bool
    public let reason: String?
    public let model: String
    public let macosVersion: String
    public let helperPath: String?

    enum CodingKeys: String, CodingKey {
        case available
        case reason
        case model
        case macosVersion = "macos_version"
        case helperPath = "helper_path"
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

    public var badgeTitle: String {
        "\(backendKind?.shortBadge ?? backend) · \(displayName)"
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

public struct CuratedHFModel: Codable, Equatable, Identifiable {
    public let id: String
    public let displayName: String
    public let repoId: String
    public let revision: String
    public let filename: String
    public let sizeBytes: Int64
    public let sha256: String
    public let mmprojFilename: String?
    public let mmprojSizeBytes: Int64?
    public let mmprojSha256: String?
    public let gated: Bool
    public let note: String

    enum CodingKeys: String, CodingKey {
        case id
        case displayName = "display_name"
        case repoId = "repo_id"
        case revision
        case filename
        case sizeBytes = "size_bytes"
        case sha256
        case mmprojFilename = "mmproj_filename"
        case mmprojSizeBytes = "mmproj_size_bytes"
        case mmprojSha256 = "mmproj_sha256"
        case gated
        case note
    }

    public var formattedSize: String {
        ModelFormatting.byteCount(sizeBytes)
    }

    public var formattedMmprojSize: String? {
        guard let bytes = mmprojSizeBytes, bytes > 0 else { return nil }
        return ModelFormatting.byteCount(bytes)
    }
}

public struct HFGGUFFile: Codable, Equatable, Identifiable {
    public let filename: String
    public let sizeBytes: Int64
    public let sha256: String

    public var id: String { filename }

    enum CodingKeys: String, CodingKey {
        case filename
        case sizeBytes = "size_bytes"
        case sha256
    }

    public var formattedSize: String {
        ModelFormatting.byteCount(sizeBytes)
    }
}

public struct HFRepoInspection: Codable, Equatable {
    public let status: String
    public let repoId: String
    public let revision: String
    public let gated: Bool
    public let authRequired: Bool
    public let termsUrl: String
    public let tokenPresent: Bool
    public let weights: [HFGGUFFile]
    public let projectors: [HFGGUFFile]
    public let error: String?

    enum CodingKeys: String, CodingKey {
        case status
        case repoId = "repo_id"
        case revision
        case gated
        case authRequired = "auth_required"
        case termsUrl = "terms_url"
        case tokenPresent = "token_present"
        case weights
        case projectors
        case error
    }
}

public struct HFDownloadRequest: Encodable, Equatable {
    public let repoId: String
    public let filename: String
    public let revision: String
    public let mmprojFilename: String
    public let expectedSha256: String
    public let mmprojSha256: String
    public let autoSelect: Bool

    public init(
        repoId: String,
        filename: String,
        revision: String = "main",
        mmprojFilename: String = "",
        expectedSha256: String = "",
        mmprojSha256: String = "",
        autoSelect: Bool = true
    ) {
        self.repoId = repoId
        self.filename = filename
        self.revision = revision
        self.mmprojFilename = mmprojFilename
        self.expectedSha256 = expectedSha256
        self.mmprojSha256 = mmprojSha256
        self.autoSelect = autoSelect
    }

    enum CodingKeys: String, CodingKey {
        case repoId = "repo_id"
        case filename
        case revision
        case mmprojFilename = "mmproj_filename"
        case expectedSha256 = "expected_sha256"
        case mmprojSha256 = "mmproj_sha256"
        case autoSelect = "auto_select"
    }
}

public struct HFDownloadJob: Codable, Equatable {
    public let downloadId: String
    public let repoId: String
    public let revision: String
    public let filename: String
    public let mmprojFilename: String
    public let status: String
    public let phase: String
    public let completedBytes: Int64
    public let totalBytes: Int64
    public let percent: Double?
    public let verifiedSha256: Bool
    public let savedPath: String
    public let savedMmprojPath: String
    public let done: Bool
    public let cancelled: Bool
    public let autoSelect: Bool
    public let selected: Bool
    public let gated: Bool
    public let termsUrl: String
    public let error: String?

    enum CodingKeys: String, CodingKey {
        case downloadId = "download_id"
        case repoId = "repo_id"
        case revision
        case filename
        case mmprojFilename = "mmproj_filename"
        case status
        case phase
        case completedBytes = "completed_bytes"
        case totalBytes = "total_bytes"
        case percent
        case verifiedSha256 = "verified_sha256"
        case savedPath = "saved_path"
        case savedMmprojPath = "saved_mmproj_path"
        case done
        case cancelled
        case autoSelect = "auto_select"
        case selected
        case gated
        case termsUrl = "terms_url"
        case error
    }

    public var byteProgressLabel: String? {
        guard totalBytes > 0 else { return nil }
        return "\(ModelFormatting.byteCount(completedBytes)) / \(ModelFormatting.byteCount(totalBytes))"
    }
}

public struct ModelInventory: Codable, Equatable {
    public let status: String
    public let strictOffline: Bool
    public let memoryProfile: String
    public let hfTokenPresent: Bool?
    public let curatedHfModels: [CuratedHFModel]?
    public let appleFm: AppleFMStatus?
    public let active: ActiveLLMConfig
    public let ollama: OllamaStatus
    public let localFiles: [LocalModelFile]

    enum CodingKeys: String, CodingKey {
        case status
        case strictOffline = "strict_offline"
        case memoryProfile = "memory_profile"
        case hfTokenPresent = "hf_token_present"
        case curatedHfModels = "curated_hf_models"
        case appleFm = "apple_fm"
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
    private static let hfRepoRegex = #"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$"#

    /// Validates an Ollama model tag before sending it to the server.
    public static func isValidOllamaTag(_ raw: String) -> Bool {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, !trimmed.contains(".."), !trimmed.contains("//") else {
            return false
        }
        return trimmed.range(of: tagRegex, options: .regularExpression) != nil
    }

    /// Validates a Hugging Face `owner/model-name` repository identifier.
    public static func isValidHFRepoId(_ raw: String) -> Bool {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, !trimmed.contains("..") else { return false }
        return trimmed.range(of: hfRepoRegex, options: .regularExpression) != nil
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
