import AppKit
import Foundation
import LokiOrbCore
import UniformTypeIdentifiers

/// Drives the Settings > Models tab: inspects local Ollama & GGUF models, switches active backends
/// without restarting the server, and streams Ollama / Hugging Face download progress.
@MainActor
final class ModelsViewModel: ObservableObject {
    enum Feedback: Equatable {
        case success(String)
        case error(String)

        var text: String {
            switch self {
            case .success(let msg), .error(let msg): return msg
            }
        }

        var isError: Bool {
            if case .error = self { return true }
            return false
        }
    }

    enum PathStatus: Equatable {
        case empty
        case validFile(sizeLabel: String)
        case validDirectory
        case remoteIdentifier
        case invalid(String)
    }

    @Published private(set) var inventory: ModelInventory?
    @Published private(set) var isLoading = false
    @Published private(set) var isSwitching = false
    @Published private(set) var switchingTarget: String?
    @Published private(set) var loadError: String?
    @Published var feedback: Feedback?

    // Top-level source choice & sub-controls
    @Published var sourceChoice: ModelSourceChoice = .apple
    @Published var localBackend: LLMBackendKind = .llamacpp

    // Ollama inputs
    @Published var showHostSettings: Bool = false
    @Published var ollamaHostInput: String = "http://127.0.0.1:11434"
    @Published var ollamaSearchQuery: String = ""
    @Published var pullTagInput: String = ""
    @Published private(set) var activePull: OllamaPullJob?
    @Published private(set) var isStartingPull = false

    // Local file inputs
    @Published var ggufPathInput: String = ""
    @Published var mmprojPathInput: String = ""
    @Published var mlxPathInput: String = ""

    // Hugging Face GGUF puller
    @Published var hfRepoInput: String = ""
    @Published var includeVisionProjector: Bool = false
    @Published private(set) var isInspectingHF = false
    @Published private(set) var hfInspection: HFRepoInspection?
    @Published private(set) var activeHFDownload: HFDownloadJob?
    @Published private(set) var isStartingHFDownload = false

    private let client = OrchestrationClient()
    private var hasSyncedInitialInputs = false
    private var pullPollTask: Task<Void, Never>?
    private var hfPollTask: Task<Void, Never>?

    deinit {
        pullPollTask?.cancel()
        hfPollTask?.cancel()
    }

    var isStrictOffline: Bool { inventory?.strictOffline == true }
    var is8GBProfile: Bool { inventory?.memoryProfile == "8gb" }
    var curatedHFModels: [CuratedHFModel] { inventory?.curatedHfModels ?? [] }
    var isAppleFMActive: Bool { inventory?.active.backendKind == .appleFm }

    var filteredOllamaModels: [OllamaModelInfo] {
        let all = inventory?.ollama.models ?? []
        let q = ollamaSearchQuery.trimmed.lowercased()
        guard !q.isEmpty else { return all }
        return all.filter {
            $0.name.lowercased().contains(q)
                || $0.family.lowercased().contains(q)
                || $0.quantizationLevel.lowercased().contains(q)
        }
    }

    var canPullTag: Bool {
        !isStrictOffline
            && inventory?.ollama.running == true
            && !isStartingPull
            && (activePull == nil || activePull?.done == true)
            && ModelFormatting.isValidOllamaTag(pullTagInput)
    }

    var isHFDownloadRunning: Bool {
        isStartingHFDownload || (activeHFDownload?.done == false)
    }

    var canInspectHFRepo: Bool {
        !isStrictOffline && !isInspectingHF && ModelFormatting.isValidHFRepoId(hfRepoInput)
    }

    var canSelectAppleFM: Bool {
        !isStrictOffline && !isSwitching && inventory?.appleFm?.available == true && !isAppleFMActive
    }

    var ggufPathStatus: PathStatus {
        Self.validateLocalPath(ggufPathInput, expectGGUF: true)
    }

    var mmprojPathStatus: PathStatus {
        let trimmed = mmprojPathInput.trimmed
        return trimmed.isEmpty ? .empty : Self.validateLocalPath(trimmed, expectGGUF: true)
    }

    var mlxPathStatus: PathStatus {
        let trimmed = mlxPathInput.trimmed
        guard !trimmed.isEmpty else { return .empty }
        if trimmed.hasPrefix("/") || trimmed.hasPrefix("~") || trimmed.hasPrefix(".") {
            return Self.validateLocalPath(trimmed, expectGGUF: false)
        }
        return .remoteIdentifier
    }

    var canApplyLocalSelection: Bool {
        guard !isSwitching else { return false }
        switch localBackend {
        case .llamacpp:
            guard case .validFile = ggufPathStatus else { return false }
            if case .invalid = mmprojPathStatus { return false }
            return true
        case .mlx:
            guard !isStrictOffline else { return false }
            switch mlxPathStatus {
            case .validDirectory, .validFile, .remoteIdentifier: return true
            case .empty, .invalid: return false
            }
        case .ollama, .appleFm:
            return false
        }
    }

    func isLocalFilenameInstalled(_ filename: String) -> Bool {
        let base = URL(fileURLWithPath: filename).lastPathComponent.lowercased()
        return (inventory?.localFiles ?? []).contains { $0.name.lowercased() == base }
    }

    func isOllamaModelActive(_ name: String) -> Bool {
        guard let active = inventory?.active, active.backendKind == .ollama else { return false }
        return ModelFormatting.ollamaTagMatches(active.ollamaModel, name)
    }

    func isLocalFileActive(_ path: String) -> Bool {
        guard let active = inventory?.active, active.backendKind == .llamacpp else { return false }
        return URL(fileURLWithPath: active.modelPath).standardizedFileURL.path
            == URL(fileURLWithPath: path).standardizedFileURL.path
    }

    private var nonEmptyOllamaHost: String? {
        let host = ollamaHostInput.trimmed
        return host.isEmpty ? nil : host
    }

    // MARK: - Loading & Refresh

    func backendStopped() {
        pullPollTask?.cancel()
        hfPollTask?.cancel()
        activePull = nil
        activeHFDownload = nil
        inventory = nil
        feedback = nil
        loadError = "The local backend stopped. Retry startup in Permissions & Health."
    }

    func refresh(useEnteredOllamaHost: Bool = false) {
        guard !isLoading else { return }
        isLoading = true
        loadError = nil
        let hostOverride = useEnteredOllamaHost ? ollamaHostInput : nil
        Task {
            defer { isLoading = false }
            do {
                let result = try await client.fetchModels(ollamaHost: hostOverride)
                inventory = result
                loadError = nil
                syncInputsIfNeeded(from: result)
            } catch {
                loadError = Self.describe(error)
            }
        }
    }

    private func syncInputsIfNeeded(from inv: ModelInventory) {
        guard !hasSyncedInitialInputs else { return }
        hasSyncedInitialInputs = true
        ollamaHostInput = inv.ollama.host
        ggufPathInput = inv.active.modelPath
        mmprojPathInput = inv.active.mmprojPath
        mlxPathInput = inv.active.mlxModelPath

        switch inv.active.backendKind {
        case .appleFm:
            sourceChoice = .apple
        case .ollama:
            sourceChoice = .ollama
        case .llamacpp:
            if inv.active.modelPath.isEmpty {
                sourceChoice = inv.appleFm?.available == true ? .apple : (inv.ollama.running ? .ollama : .localFile)
            } else {
                sourceChoice = .localFile
            }
            localBackend = .llamacpp
        case .mlx:
            sourceChoice = .localFile
            localBackend = .mlx
        }
    }

    // MARK: - Selection

    func selectAppleFM() {
        switchModel(
            target: LLMBackendKind.appleFm.rawValue,
            request: ModelSelectRequest(backend: .appleFm)
        ) { "Switched to \($0.displayName)" }
    }

    func selectOllamaModel(_ name: String) {
        let req = ModelSelectRequest(backend: .ollama, ollamaModel: name, ollamaHost: nonEmptyOllamaHost)
        switchModel(target: name, request: req) { "Switched to Ollama · \($0.displayName)" }
    }

    func selectDiscoveredGGUF(_ file: LocalModelFile) {
        localBackend = .llamacpp
        ggufPathInput = file.path
        autoPairSiblingMmproj(for: file.path)
        applyLocalSelection()
    }

    func applyLocalSelection() {
        let target = localBackend == .llamacpp ? ggufPathInput : mlxPathInput
        let req: ModelSelectRequest =
            localBackend == .llamacpp
            ? ModelSelectRequest(
                backend: .llamacpp,
                modelPath: ggufPathInput.trimmed,
                mmprojPath: mmprojPathInput.trimmed
            )
            : ModelSelectRequest(backend: .mlx, mlxModelPath: mlxPathInput.trimmed)

        switchModel(target: target, request: req) {
            "Switched to \($0.backendKind.shortBadge) · \($0.displayName)"
        }
    }

    private func switchModel(
        target: String,
        request: ModelSelectRequest,
        successMessage: @escaping (ActiveLLMConfig) -> String
    ) {
        guard !isSwitching else { return }
        isSwitching = true
        switchingTarget = target
        feedback = nil
        Task {
            defer {
                isSwitching = false
                switchingTarget = nil
            }
            do {
                let updated = try await client.selectModel(request)
                feedback = .success(successMessage(updated))
                await reloadQuietly()
            } catch {
                feedback = .error(Self.describe(error))
            }
        }
    }

    // MARK: - Ollama Pull

    func startPull(autoSelect: Bool = true) {
        let tag = pullTagInput.trimmed
        guard ModelFormatting.isValidOllamaTag(tag) else {
            feedback = .error("Enter a valid Ollama model tag (for example, gemma3:4b).")
            return
        }
        guard !isStartingPull else { return }
        isStartingPull = true
        feedback = nil
        let host = nonEmptyOllamaHost
        Task {
            defer { isStartingPull = false }
            do {
                let job = try await client.startOllamaPull(tag: tag, host: host, autoSelect: autoSelect)
                activePull = job
                pollPull(id: job.pullId)
            } catch {
                feedback = .error(Self.describe(error))
            }
        }
    }

    func cancelActivePull() {
        guard let pullId = activePull?.pullId else { return }
        Task {
            if let updated = try? await client.cancelOllamaPull(id: pullId) {
                activePull = updated
            }
        }
    }

    private func pollPull(id: String) {
        pullPollTask?.cancel()
        pullPollTask = pollJob(
            fetch: { [client] in try await client.pollOllamaPull(id: id) },
            isDone: \.done,
            onUpdate: { [weak self] in self?.activePull = $0 },
            onComplete: { [weak self] latest in
                guard let self else { return }
                if latest.cancelled {
                    self.feedback = .error("Cancelled downloading \(latest.tag).")
                } else if let err = latest.error, !err.isEmpty {
                    self.feedback = .error(err)
                } else {
                    self.pullTagInput = ""
                    self.feedback = .success(
                        latest.selected
                            ? "Downloaded and switched to Ollama · \(latest.tag)"
                            : "Downloaded \(latest.tag) into Ollama."
                    )
                }
            }
        )
    }

    // MARK: - Hugging Face GGUF Puller

    func inspectHFRepo() {
        let repo = hfRepoInput.trimmed
        guard ModelFormatting.isValidHFRepoId(repo) else {
            feedback = .error("Enter a valid Hugging Face repo ID (owner/model-name).")
            return
        }
        guard !isInspectingHF else { return }
        isInspectingHF = true
        feedback = nil
        Task {
            defer { isInspectingHF = false }
            do {
                let result = try await client.inspectHFRepo(repoId: repo)
                hfInspection = result
                if let err = result.error, !err.isEmpty {
                    feedback = .error(err)
                } else if result.weights.isEmpty {
                    feedback = .error("No .gguf files found in \(repo).")
                }
            } catch {
                hfInspection = nil
                feedback = .error(Self.describe(error))
            }
        }
    }

    func downloadCuratedHF(_ model: CuratedHFModel) {
        let mmproj = (!is8GBProfile && includeVisionProjector) ? (model.mmprojFilename ?? "") : ""
        startHFDownload(HFDownloadRequest(
            repoId: model.repoId,
            filename: model.filename,
            revision: model.revision,
            mmprojFilename: mmproj,
            expectedSha256: model.sha256,
            mmprojSha256: mmproj.isEmpty ? "" : (model.mmprojSha256 ?? ""),
            autoSelect: true
        ))
    }

    func downloadInspectedHFFile(_ file: HFGGUFFile) {
        guard let inspection = hfInspection else { return }
        let projector = (!is8GBProfile && includeVisionProjector) ? inspection.projectors.first : nil
        startHFDownload(HFDownloadRequest(
            repoId: inspection.repoId,
            filename: file.filename,
            revision: inspection.revision,
            mmprojFilename: projector?.filename ?? "",
            expectedSha256: file.sha256,
            mmprojSha256: projector?.sha256 ?? "",
            autoSelect: true
        ))
    }

    private func startHFDownload(_ req: HFDownloadRequest) {
        guard !isHFDownloadRunning else { return }
        isStartingHFDownload = true
        feedback = nil
        Task {
            defer { isStartingHFDownload = false }
            do {
                let job = try await client.startHFDownload(req)
                activeHFDownload = job
                pollHFDownload(id: job.downloadId)
            } catch {
                feedback = .error(Self.describe(error))
            }
        }
    }

    func cancelActiveHFDownload() {
        guard let id = activeHFDownload?.downloadId else { return }
        Task {
            if let updated = try? await client.cancelHFDownload(id: id) {
                activeHFDownload = updated
            }
        }
    }

    private func pollHFDownload(id: String) {
        hfPollTask?.cancel()
        hfPollTask = pollJob(
            fetch: { [client] in try await client.pollHFDownload(id: id) },
            isDone: \.done,
            onUpdate: { [weak self] in self?.activeHFDownload = $0 },
            onComplete: { [weak self] latest in
                guard let self else { return }
                if latest.cancelled {
                    self.feedback = .error("Cancelled downloading \(latest.filename). Partial file kept to resume.")
                } else if let err = latest.error, !err.isEmpty {
                    self.feedback = .error(err)
                } else {
                    self.ggufPathInput = latest.savedPath
                    if latest.selected {
                        self.mmprojPathInput = latest.savedMmprojPath
                        let tag = latest.verifiedSha256 ? " (SHA-256 verified)" : ""
                        self.feedback = .success("Downloaded and switched to \(latest.filename)\(tag)")
                    } else {
                        self.feedback = .success("Downloaded \(latest.filename) to models/.")
                    }
                }
            }
        )
    }

    private func pollJob<Job>(
        fetch: @escaping () async throws -> Job,
        isDone: @escaping (Job) -> Bool,
        onUpdate: @escaping (Job) -> Void,
        onComplete: @escaping (Job) -> Void
    ) -> Task<Void, Never> {
        Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 400_000_000)
                guard !Task.isCancelled, let self else { break }
                do {
                    let latest = try await fetch()
                    onUpdate(latest)
                    if isDone(latest) {
                        onComplete(latest)
                        await self.reloadQuietly()
                        break
                    }
                } catch {
                    self.feedback = .error(Self.describe(error))
                    break
                }
            }
        }
    }

    // MARK: - Native macOS Helpers

    func openExternalURL(_ raw: String) {
        if let url = URL(string: raw) {
            NSWorkspace.shared.open(url)
        }
    }

    func openAppleIntelligenceSettings() {
        openExternalURL("x-apple.systempreferences:com.apple.Siri-Settings.extension")
    }

    func openOllamaDownloadPage() {
        openExternalURL("https://ollama.com/download/mac")
    }

    func browseForLocalModel() {
        let isGGUF = localBackend == .llamacpp
        let ggufTypes = isGGUF ? [UTType(filenameExtension: "gguf")].compactMap { $0 } : []
        guard let path = choosePath(
            title: isGGUF ? "Choose a GGUF Model File" : "Choose an MLX Model Folder",
            canChooseFiles: isGGUF,
            canChooseDirectories: !isGGUF,
            allowedTypes: ggufTypes,
            anchorPath: isGGUF ? ggufPathInput : mlxPathInput
        ) else { return }

        if isGGUF {
            ggufPathInput = path
            autoPairSiblingMmproj(for: path)
        } else {
            mlxPathInput = path
        }
    }

    func browseForMmprojFile() {
        let ggufTypes = [UTType(filenameExtension: "gguf")].compactMap { $0 }
        let anchor = mmprojPathInput.isEmpty ? ggufPathInput : mmprojPathInput
        if let path = choosePath(
            title: "Choose a Vision Projector (mmproj) File",
            canChooseFiles: true,
            canChooseDirectories: false,
            allowedTypes: ggufTypes,
            anchorPath: anchor
        ) {
            mmprojPathInput = path
        }
    }

    private func choosePath(
        title: String,
        canChooseFiles: Bool,
        canChooseDirectories: Bool,
        allowedTypes: [UTType],
        anchorPath: String
    ) -> String? {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = false
        panel.canChooseFiles = canChooseFiles
        panel.canChooseDirectories = canChooseDirectories
        panel.title = title
        panel.prompt = "Select"
        if !allowedTypes.isEmpty { panel.allowedContentTypes = allowedTypes }
        if !anchorPath.isEmpty {
            let expanded = (anchorPath as NSString).expandingTildeInPath
            panel.directoryURL = URL(fileURLWithPath: expanded).deletingLastPathComponent()
        }
        return panel.runModal() == .OK ? panel.url?.path : nil
    }

    func openOllamaApp() {
        let appURL = URL(fileURLWithPath: "/Applications/Ollama.app")
        if FileManager.default.fileExists(atPath: appURL.path) {
            NSWorkspace.shared.openApplication(at: appURL, configuration: NSWorkspace.OpenConfiguration()) {
                [weak self] _, _ in
                Task { @MainActor [weak self] in
                    try? await Task.sleep(nanoseconds: 1_500_000_000)
                    self?.refresh(useEnteredOllamaHost: true)
                }
            }
        } else {
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString("ollama serve", forType: .string)
            feedback = .success("Copied `ollama serve` to your clipboard. Run it in Terminal, then click Retry.")
        }
    }

    private func autoPairSiblingMmproj(for modelPath: String) {
        guard mmprojPathInput.trimmed.isEmpty, !is8GBProfile else { return }
        let dir = URL(fileURLWithPath: modelPath).deletingLastPathComponent().standardizedFileURL.path
        if let sibling = inventory?.projectorFiles.first(where: {
            URL(fileURLWithPath: $0.path).deletingLastPathComponent().standardizedFileURL.path == dir
        }) {
            mmprojPathInput = sibling.path
        }
    }

    private func reloadQuietly() async {
        if let refreshed = try? await client.fetchModels(ollamaHost: nonEmptyOllamaHost) {
            inventory = refreshed
        }
    }

    private static func validateLocalPath(_ raw: String, expectGGUF: Bool) -> PathStatus {
        let trimmed = raw.trimmed
        guard !trimmed.isEmpty else { return .empty }
        let expanded = (trimmed as NSString).expandingTildeInPath
        var isDir: ObjCBool = false
        guard FileManager.default.fileExists(atPath: expanded, isDirectory: &isDir) else {
            return .invalid("Path does not exist on this Mac.")
        }
        if isDir.boolValue {
            return expectGGUF
                ? .invalid("Choose a .gguf file rather than a folder.")
                : .validDirectory
        }
        if expectGGUF, URL(fileURLWithPath: expanded).pathExtension.lowercased() != "gguf" {
            return .invalid("File must have a .gguf extension.")
        }
        let attrs = try? FileManager.default.attributesOfItem(atPath: expanded)
        let bytes = (attrs?[.size] as? NSNumber)?.int64Value ?? 0
        return .validFile(sizeLabel: ModelFormatting.byteCount(bytes))
    }

    private static func describe(_ error: Error) -> String {
        if let server = error as? OrchestrationServerError { return server.message }
        if let api = error as? LocalAPIError, let desc = api.errorDescription { return desc }
        return error.localizedDescription
    }
}

private extension String {
    var trimmed: String { trimmingCharacters(in: .whitespacesAndNewlines) }
}
