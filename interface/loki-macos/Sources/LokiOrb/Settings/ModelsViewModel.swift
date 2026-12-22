import AppKit
import Foundation
import LokiOrbCore
import UniformTypeIdentifiers

/// Drives the Settings > Models tab: inspects local Ollama & GGUF models, switches active backends
/// without restarting the server, and streams Ollama pull progress.
@MainActor
final class ModelsViewModel: ObservableObject {
    enum Feedback: Equatable {
        case success(String)
        case error(String)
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

    var filteredOllamaModels: [OllamaModelInfo] {
        let all = inventory?.ollama.models ?? []
        let q = ollamaSearchQuery.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !q.isEmpty else { return all }
        return all.filter {
            $0.name.lowercased().contains(q)
                || $0.family.lowercased().contains(q)
                || $0.quantizationLevel.lowercased().contains(q)
        }
    }

    var canPullTag: Bool {
        guard !isStrictOffline,
            inventory?.ollama.running == true,
            !isStartingPull,
            activePull == nil || activePull?.done == true
        else { return false }
        return ModelFormatting.isValidOllamaTag(pullTagInput)
    }

    var isHFDownloadRunning: Bool {
        if isStartingHFDownload { return true }
        if let job = activeHFDownload, !job.done { return true }
        return false
    }

    var canInspectHFRepo: Bool {
        !isStrictOffline && !isInspectingHF && ModelFormatting.isValidHFRepoId(hfRepoInput)
    }

    var curatedHFModels: [CuratedHFModel] {
        inventory?.curatedHfModels ?? []
    }

    func isLocalFilenameInstalled(_ filename: String) -> Bool {
        let base = URL(fileURLWithPath: filename).lastPathComponent.lowercased()
        return (inventory?.localFiles ?? []).contains { $0.name.lowercased() == base }
    }

    var ggufPathStatus: PathStatus {
        Self.validateLocalPath(ggufPathInput, expectGGUF: true)
    }

    var mmprojPathStatus: PathStatus {
        let trimmed = mmprojPathInput.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return .empty }
        return Self.validateLocalPath(trimmed, expectGGUF: true)
    }

    var mlxPathStatus: PathStatus {
        let trimmed = mlxPathInput.trimmingCharacters(in: .whitespacesAndNewlines)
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

    var isAppleFMActive: Bool {
        inventory?.active.backendKind == .appleFm
    }

    var canSelectAppleFM: Bool {
        !isStrictOffline && !isSwitching && inventory?.appleFm?.available == true && !isAppleFMActive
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
            do {
                let result = try await client.fetchModels(ollamaHost: hostOverride)
                inventory = result
                loadError = nil
                syncInputsIfNeeded(from: result)
            } catch {
                loadError = Self.describe(error)
            }
            isLoading = false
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
        guard !isSwitching else { return }
        isSwitching = true
        switchingTarget = LLMBackendKind.appleFm.rawValue
        feedback = nil
        Task {
            do {
                let updated = try await client.selectModel(ModelSelectRequest(backend: .appleFm))
                feedback = .success("Switched to \(updated.displayName)")
                await reloadQuietly()
            } catch {
                feedback = .error(Self.describe(error))
            }
            isSwitching = false
            switchingTarget = nil
        }
    }

    func openAppleIntelligenceSettings() {
        if let url = URL(string: "x-apple.systempreferences:com.apple.Siri-Settings.extension") {
            NSWorkspace.shared.open(url)
        }
    }

    func selectOllamaModel(_ name: String) {
        guard !isSwitching else { return }
        isSwitching = true
        switchingTarget = name
        feedback = nil
        let host = ollamaHostInput.trimmingCharacters(in: .whitespacesAndNewlines)
        Task {
            do {
                let req = ModelSelectRequest(
                    backend: .ollama,
                    ollamaModel: name,
                    ollamaHost: host.isEmpty ? nil : host
                )
                let updated = try await client.selectModel(req)
                feedback = .success("Switched to Ollama · \(updated.displayName)")
                await reloadQuietly()
            } catch {
                feedback = .error(Self.describe(error))
            }
            isSwitching = false
            switchingTarget = nil
        }
    }

    func selectDiscoveredGGUF(_ file: LocalModelFile) {
        localBackend = .llamacpp
        ggufPathInput = file.path
        // Auto-pair a sibling mmproj file if none is filled yet and memory profile allows vision.
        if mmprojPathInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
            !is8GBProfile,
            let sibling = siblingMmproj(for: file.path)
        {
            mmprojPathInput = sibling.path
        }
        applyLocalSelection()
    }

    func applyLocalSelection() {
        guard !isSwitching else { return }
        isSwitching = true
        switchingTarget = localBackend == .llamacpp ? ggufPathInput : mlxPathInput
        feedback = nil
        let req: ModelSelectRequest
        if localBackend == .llamacpp {
            let trimmedMmproj = mmprojPathInput.trimmingCharacters(in: .whitespacesAndNewlines)
            req = ModelSelectRequest(
                backend: .llamacpp,
                modelPath: ggufPathInput.trimmingCharacters(in: .whitespacesAndNewlines),
                mmprojPath: trimmedMmproj
            )
        } else {
            req = ModelSelectRequest(
                backend: .mlx,
                mlxModelPath: mlxPathInput.trimmingCharacters(in: .whitespacesAndNewlines)
            )
        }
        Task {
            do {
                let updated = try await client.selectModel(req)
                feedback = .success("Switched to \(updated.backendKind.shortBadge) · \(updated.displayName)")
                await reloadQuietly()
            } catch {
                feedback = .error(Self.describe(error))
            }
            isSwitching = false
            switchingTarget = nil
        }
    }

    // MARK: - Ollama Pull

    func startPull(autoSelect: Bool = true) {
        let tag = pullTagInput.trimmingCharacters(in: .whitespacesAndNewlines)
        guard ModelFormatting.isValidOllamaTag(tag) else {
            feedback = .error("Enter a valid Ollama model tag (for example, gemma3:4b).")
            return
        }
        guard !isStartingPull else { return }
        isStartingPull = true
        feedback = nil
        let host = ollamaHostInput.trimmingCharacters(in: .whitespacesAndNewlines)
        Task {
            do {
                let job = try await client.startOllamaPull(
                    tag: tag,
                    host: host.isEmpty ? nil : host,
                    autoSelect: autoSelect
                )
                activePull = job
                beginPollingPull(id: job.pullId)
            } catch {
                feedback = .error(Self.describe(error))
            }
            isStartingPull = false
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

    private func beginPollingPull(id: String) {
        pullPollTask?.cancel()
        pullPollTask = Task { [weak self] in
            guard let self else { return }
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 400_000_000)
                guard !Task.isCancelled else { break }
                do {
                    let latest = try await self.client.pollOllamaPull(id: id)
                    self.activePull = latest
                    if latest.done {
                        if latest.cancelled {
                            self.feedback = .error("Cancelled downloading \(latest.tag).")
                        } else if let err = latest.error, !err.isEmpty {
                            self.feedback = .error(err)
                        } else if latest.selected {
                            self.pullTagInput = ""
                            self.feedback = .success("Downloaded and switched to Ollama · \(latest.tag)")
                        } else {
                            self.pullTagInput = ""
                            self.feedback = .success("Downloaded \(latest.tag) into Ollama.")
                        }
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

    // MARK: - Hugging Face GGUF Puller

    func inspectHFRepo() {
        let repo = hfRepoInput.trimmingCharacters(in: .whitespacesAndNewlines)
        guard ModelFormatting.isValidHFRepoId(repo) else {
            feedback = .error("Enter a valid Hugging Face repo ID (owner/model-name).")
            return
        }
        guard !isInspectingHF else { return }
        isInspectingHF = true
        feedback = nil
        Task {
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
            isInspectingHF = false
        }
    }

    func downloadCuratedHF(_ model: CuratedHFModel) {
        let mmproj = (!is8GBProfile && includeVisionProjector) ? (model.mmprojFilename ?? "") : ""
        let mmprojSha = mmproj.isEmpty ? "" : (model.mmprojSha256 ?? "")
        let req = HFDownloadRequest(
            repoId: model.repoId,
            filename: model.filename,
            revision: model.revision,
            mmprojFilename: mmproj,
            expectedSha256: model.sha256,
            mmprojSha256: mmprojSha,
            autoSelect: true
        )
        startHFDownload(req)
    }

    func downloadInspectedHFFile(_ file: HFGGUFFile) {
        guard let inspection = hfInspection else { return }
        let mmproj = (!is8GBProfile && includeVisionProjector)
            ? (inspection.projectors.first?.filename ?? "")
            : ""
        let mmprojSha = (!mmproj.isEmpty) ? (inspection.projectors.first?.sha256 ?? "") : ""
        let req = HFDownloadRequest(
            repoId: inspection.repoId,
            filename: file.filename,
            revision: inspection.revision,
            mmprojFilename: mmproj,
            expectedSha256: file.sha256,
            mmprojSha256: mmprojSha,
            autoSelect: true
        )
        startHFDownload(req)
    }

    private func startHFDownload(_ req: HFDownloadRequest) {
        guard !isHFDownloadRunning else { return }
        isStartingHFDownload = true
        feedback = nil
        Task {
            do {
                let job = try await client.startHFDownload(req)
                activeHFDownload = job
                beginPollingHFDownload(id: job.downloadId)
            } catch {
                feedback = .error(Self.describe(error))
            }
            isStartingHFDownload = false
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

    private func beginPollingHFDownload(id: String) {
        hfPollTask?.cancel()
        hfPollTask = Task { [weak self] in
            guard let self else { return }
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 400_000_000)
                guard !Task.isCancelled else { break }
                do {
                    let latest = try await self.client.pollHFDownload(id: id)
                    self.activeHFDownload = latest
                    if latest.done {
                        if latest.cancelled {
                            self.feedback = .error("Cancelled downloading \(latest.filename). Partial file kept to resume.")
                        } else if let err = latest.error, !err.isEmpty {
                            self.feedback = .error(err)
                        } else if latest.selected {
                            self.ggufPathInput = latest.savedPath
                            self.mmprojPathInput = latest.savedMmprojPath
                            let tag = latest.verifiedSha256 ? " (SHA-256 verified)" : ""
                            self.feedback = .success("Downloaded and switched to \(latest.filename)\(tag)")
                        } else {
                            self.ggufPathInput = latest.savedPath
                            self.feedback = .success("Downloaded \(latest.filename) to models/.")
                        }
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

    func openExternalURL(_ raw: String) {
        if let url = URL(string: raw) {
            NSWorkspace.shared.open(url)
        }
    }

    // MARK: - Native macOS Helpers

    func browseForLocalModel() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = false
        panel.canChooseFiles = localBackend == .llamacpp
        panel.canChooseDirectories = localBackend == .mlx
        panel.title = localBackend == .llamacpp ? "Choose a GGUF Model File" : "Choose an MLX Model Folder"
        panel.prompt = "Select"
        if localBackend == .llamacpp, let ggufType = UTType(filenameExtension: "gguf") {
            panel.allowedContentTypes = [ggufType]
        }
        let current = localBackend == .llamacpp ? ggufPathInput : mlxPathInput
        if !current.isEmpty {
            let expanded = (current as NSString).expandingTildeInPath
            panel.directoryURL = URL(fileURLWithPath: expanded).deletingLastPathComponent()
        }
        guard panel.runModal() == .OK, let url = panel.url else { return }
        if localBackend == .llamacpp {
            ggufPathInput = url.path
            if mmprojPathInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                !is8GBProfile,
                let sibling = siblingMmproj(for: url.path)
            {
                mmprojPathInput = sibling.path
            }
        } else {
            mlxPathInput = url.path
        }
    }

    func browseForMmprojFile() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = false
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.title = "Choose a Vision Projector (mmproj) File"
        panel.prompt = "Select"
        if let ggufType = UTType(filenameExtension: "gguf") {
            panel.allowedContentTypes = [ggufType]
        }
        let anchor = !mmprojPathInput.isEmpty ? mmprojPathInput : ggufPathInput
        if !anchor.isEmpty {
            let expanded = (anchor as NSString).expandingTildeInPath
            panel.directoryURL = URL(fileURLWithPath: expanded).deletingLastPathComponent()
        }
        guard panel.runModal() == .OK, let url = panel.url else { return }
        mmprojPathInput = url.path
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

    func openOllamaDownloadPage() {
        if let url = URL(string: "https://ollama.com/download/mac") {
            NSWorkspace.shared.open(url)
        }
    }

    private func siblingMmproj(for modelPath: String) -> LocalModelFile? {
        let dir = URL(fileURLWithPath: modelPath).deletingLastPathComponent().standardizedFileURL.path
        return inventory?.projectorFiles.first {
            URL(fileURLWithPath: $0.path).deletingLastPathComponent().standardizedFileURL.path == dir
        }
    }

    private func reloadQuietly() async {
        let host = ollamaHostInput.trimmingCharacters(in: .whitespacesAndNewlines)
        if let refreshed = try? await client.fetchModels(ollamaHost: host.isEmpty ? nil : host) {
            inventory = refreshed
        }
    }

    private static func validateLocalPath(_ raw: String, expectGGUF: Bool) -> PathStatus {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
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
        if let server = error as? OrchestrationServerError {
            return server.message
        }
        if let api = error as? LocalAPIError, let desc = api.errorDescription {
            return desc
        }
        return error.localizedDescription
    }
}
