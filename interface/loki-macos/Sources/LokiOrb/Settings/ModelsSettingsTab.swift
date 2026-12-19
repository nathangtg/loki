import AppKit
import LokiOrbCore
import SwiftUI

struct ModelsSettingsTab: View {
    @StateObject private var model = ModelsViewModel()

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                activeModelHeader

                if let loadError = model.loadError {
                    banner(text: loadError, isError: true) {
                        Button("Retry") { model.refresh() }
                            .buttonStyle(.bordered)
                            .controlSize(.small)
                    }
                } else if let feedback = model.feedback {
                    switch feedback {
                    case .success(let message):
                        banner(text: message, isError: false) {
                            Button {
                                model.feedback = nil
                            } label: {
                                Image(systemName: "xmark")
                                    .font(.system(size: 10, weight: .semibold))
                            }
                            .buttonStyle(.plain)
                            .foregroundColor(.secondary)
                        }
                    case .error(let message):
                        banner(text: message, isError: true) {
                            Button {
                                model.feedback = nil
                            } label: {
                                Image(systemName: "xmark")
                                    .font(.system(size: 10, weight: .semibold))
                            }
                            .buttonStyle(.plain)
                            .foregroundColor(.secondary)
                        }
                    }
                }

                // Primary two-way source selector: Ollama vs Local File
                Picker("Model source", selection: $model.sourceChoice) {
                    ForEach(ModelSourceChoice.allCases) { choice in
                        Text(choice.title).tag(choice)
                    }
                }
                .pickerStyle(.segmented)
                .labelsHidden()

                if model.sourceChoice == .ollama {
                    ollamaSection
                } else {
                    localFileSection
                }
            }
            .padding(18)
        }
        .onAppear { model.refresh() }
    }

    // MARK: - Active Model Card

    private var activeModelHeader: some View {
        HStack(spacing: 12) {
            ZStack {
                RoundedRectangle(cornerRadius: 10, style: .continuous)
                    .fill(Color.secondary.opacity(0.12))
                    .frame(width: 38, height: 38)
                Image(systemName: activeIconName)
                    .font(.system(size: 16, weight: .semibold))
                    .foregroundColor(.primary)
            }

            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text("ACTIVE MODEL")
                        .font(.system(size: 9.5, weight: .semibold))
                        .tracking(0.8)
                        .foregroundColor(.secondary)

                    if let active = model.inventory?.active {
                        pill(active.backendKind.shortBadge, tint: .secondary)
                        if active.loaded {
                            pill("In memory", tint: LokiDesign.Palette.mint.color)
                        }
                    }
                    if model.is8GBProfile {
                        pill("8 GB profile", tint: .orange)
                    }
                }

                if let active = model.inventory?.active {
                    Text(active.displayName)
                        .font(.system(size: 13.5, weight: .semibold))
                        .lineLimit(1)
                        .truncationMode(.middle)
                } else if model.isLoading {
                    Text("Checking local server…")
                        .font(.system(size: 13))
                        .foregroundColor(.secondary)
                } else {
                    Text("Server not connected")
                        .font(.system(size: 13))
                        .foregroundColor(.secondary)
                }
            }

            Spacer(minLength: 8)

            Button {
                model.refresh(useEnteredOllamaHost: model.sourceChoice == .ollama)
            } label: {
                if model.isLoading {
                    ProgressView().controlSize(.small)
                } else {
                    Image(systemName: "arrow.clockwise")
                        .font(.system(size: 12, weight: .medium))
                }
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(model.isLoading)
            .help("Refresh installed models")
        }
        .padding(12)
        .background(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .fill(Color(nsColor: .controlBackgroundColor))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .stroke(Color.primary.opacity(0.08), lineWidth: 1)
        )
    }

    private var activeIconName: String {
        switch model.inventory?.active.backendKind {
        case .ollama: return "shippingbox.fill"
        case .mlx: return "bolt.horizontal.circle.fill"
        case .llamacpp, .none: return "cpu"
        }
    }

    // MARK: - Ollama Section

    private var ollamaSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            if model.isStrictOffline {
                strictOfflineNotice
            }

            // Connection status row
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 8) {
                    Circle()
                        .fill(
                            model.inventory?.ollama.running == true
                                ? LokiDesign.Palette.mint.color
                                : Color.orange
                        )
                        .frame(width: 8, height: 8)

                    VStack(alignment: .leading, spacing: 1) {
                        if let ollama = model.inventory?.ollama {
                            if ollama.running {
                                let ver = ollama.version.map { " v\($0)" } ?? ""
                                Text("Ollama running\(ver)")
                                    .font(.system(size: 12.5, weight: .semibold))
                                Text(ollama.host)
                                    .font(.system(size: 11, design: .monospaced))
                                    .foregroundColor(.secondary)
                            } else {
                                Text("Ollama isn't running")
                                    .font(.system(size: 12.5, weight: .semibold))
                                Text(ollama.error ?? "Start Ollama on this Mac to browse or pull models.")
                                    .font(.system(size: 11))
                                    .foregroundColor(.secondary)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                        } else {
                            Text("Waiting for local server…")
                                .font(.system(size: 12.5, weight: .medium))
                                .foregroundColor(.secondary)
                        }
                    }

                    Spacer(minLength: 8)

                    if model.inventory?.ollama.running == false {
                        Button("Open Ollama") { model.openOllamaApp() }
                            .buttonStyle(.borderedProminent)
                            .controlSize(.small)
                        Button("Get Ollama") { model.openOllamaDownloadPage() }
                            .buttonStyle(.bordered)
                            .controlSize(.small)
                    } else {
                        Button(model.showHostSettings ? "Hide Host" : "Host") {
                            withAnimation(.easeInOut(duration: 0.15)) {
                                model.showHostSettings.toggle()
                            }
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                    }
                }

                if model.showHostSettings || model.inventory?.ollama.running == false {
                    HStack(spacing: 8) {
                        TextField("http://127.0.0.1:11434", text: $model.ollamaHostInput)
                            .textFieldStyle(.roundedBorder)
                            .font(.system(size: 11.5, design: .monospaced))
                            .onSubmit { model.refresh(useEnteredOllamaHost: true) }
                        Button("Connect") {
                            model.refresh(useEnteredOllamaHost: true)
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                    }
                    .padding(.top, 2)
                }
            }
            .padding(12)
            .background(cardBackground)

            // Installed Ollama models
            if let ollama = model.inventory?.ollama, ollama.running {
                VStack(alignment: .leading, spacing: 8) {
                    HStack {
                        Text("Installed on This Mac")
                            .font(.system(size: 12, weight: .semibold))
                        Spacer()
                        Text("\(ollama.models.count) model\(ollama.models.count == 1 ? "" : "s")")
                            .font(.system(size: 11))
                            .foregroundColor(.secondary)
                    }

                    if ollama.models.count > 5 {
                        TextField("Filter installed models…", text: $model.ollamaSearchQuery)
                            .textFieldStyle(.roundedBorder)
                            .controlSize(.small)
                    }

                    if ollama.models.isEmpty {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("No models downloaded in Ollama yet.")
                                .font(.system(size: 12, weight: .medium))
                            Text("Pull a model below to download it through your local Ollama daemon.")
                                .font(.system(size: 11))
                                .foregroundColor(.secondary)
                        }
                        .padding(.vertical, 6)
                    } else if model.filteredOllamaModels.isEmpty {
                        Text("No installed models match \"\(model.ollamaSearchQuery)\".")
                            .font(.system(size: 11.5))
                            .foregroundColor(.secondary)
                            .padding(.vertical, 6)
                    } else {
                        VStack(spacing: 6) {
                            ForEach(model.filteredOllamaModels) { item in
                                ollamaModelRow(item)
                            }
                        }
                    }
                }
                .padding(12)
                .background(cardBackground)

                // Pull a new model from Ollama
                VStack(alignment: .leading, spacing: 8) {
                    Text("Download a Model from Ollama")
                        .font(.system(size: 12, weight: .semibold))

                    HStack(spacing: 8) {
                        TextField("Model tag (e.g. gemma3:4b, qwen2.5:7b)", text: $model.pullTagInput)
                            .textFieldStyle(.roundedBorder)
                            .disabled(model.isStrictOffline || (model.activePull != nil && model.activePull?.done == false))
                            .onSubmit {
                                if model.canPullTag { model.startPull(autoSelect: true) }
                            }

                        Button("Pull & Use") {
                            model.startPull(autoSelect: true)
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(!model.canPullTag)
                    }

                    if let pull = model.activePull, !pull.done {
                        pullProgressView(pull)
                    }

                    Text(
                        model.isStrictOffline
                            ? "Downloads are disabled in strict offline mode."
                            : "Ollama handles resumable downloads and layer SHA-256 verification. LOKI never pulls models automatically."
                    )
                    .font(.system(size: 11))
                    .foregroundColor(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                }
                .padding(12)
                .background(cardBackground)
            }

            Text(
                "Trade-off: Ollama makes swapping and pulling models effortless, using JSON mode instead of llama.cpp GBNF grammars. Switch to Local File for strict offline verification or the lowest 8 GB RAM footprint."
            )
            .font(.system(size: 11))
            .foregroundColor(.secondary)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 2)
        }
    }

    private func ollamaModelRow(_ item: OllamaModelInfo) -> some View {
        let isActive = model.isOllamaModelActive(item.name)
        let isThisSwitching = model.isSwitching && model.switchingTarget == item.name

        return HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Text(item.name)
                    .font(.system(size: 12.5, weight: .semibold))
                    .lineLimit(1)
                    .truncationMode(.middle)
                HStack(spacing: 6) {
                    Text(item.formattedSize)
                        .font(.system(size: 11))
                        .foregroundColor(.secondary)
                    if !item.specSummary.isEmpty {
                        Text("·")
                            .font(.system(size: 11))
                            .foregroundColor(.secondary)
                        Text(item.specSummary)
                            .font(.system(size: 11))
                            .foregroundColor(.secondary)
                            .lineLimit(1)
                    }
                }
            }

            Spacer(minLength: 8)

            if isActive {
                Label("Active", systemImage: "checkmark.circle.fill")
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundColor(LokiDesign.Palette.mint.color)
            } else if isThisSwitching {
                ProgressView().controlSize(.small)
            } else {
                Button("Use") {
                    model.selectOllamaModel(item.name)
                }
                .buttonStyle(.bordered)
                .controlSize(.small)
                .disabled(model.isStrictOffline || model.isSwitching)
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .background(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill(isActive ? LokiDesign.Palette.mint.color.opacity(0.08) : Color.primary.opacity(0.03))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .stroke(
                    isActive ? LokiDesign.Palette.mint.color.opacity(0.45) : Color.primary.opacity(0.06),
                    lineWidth: 1
                )
        )
        .contentShape(Rectangle())
        .onTapGesture {
            if !isActive && !model.isStrictOffline && !model.isSwitching {
                model.selectOllamaModel(item.name)
            }
        }
    }

    private func pullProgressView(_ pull: OllamaPullJob) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("Pulling \(pull.tag)")
                    .font(.system(size: 11.5, weight: .semibold))
                Spacer()
                if let pct = pull.percent {
                    Text("\(Int(pct.rounded()))%")
                        .font(.system(size: 11, design: .monospaced))
                        .foregroundColor(.secondary)
                }
                Button("Cancel") {
                    model.cancelActivePull()
                }
                .buttonStyle(.bordered)
                .controlSize(.mini)
            }

            if let pct = pull.percent {
                ProgressView(value: pct, total: 100)
                    .progressViewStyle(.linear)
            } else {
                ProgressView()
                    .progressViewStyle(.linear)
            }

            HStack {
                Text(pull.phase)
                    .font(.system(size: 11))
                    .foregroundColor(.secondary)
                    .lineLimit(1)
                    .truncationMode(.tail)
                Spacer()
                if let bytes = pull.byteProgressLabel {
                    Text(bytes)
                        .font(.system(size: 11, design: .monospaced))
                        .foregroundColor(.secondary)
                }
            }
        }
        .padding(10)
        .background(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill(Color.primary.opacity(0.04))
        )
    }

    // MARK: - Local File Section

    private var localFileSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            // Engine selector for local files
            HStack {
                Text("Runtime")
                    .font(.system(size: 12, weight: .semibold))
                Spacer()
                Picker("Local runtime", selection: $model.localBackend) {
                    Text("llama.cpp (GGUF)").tag(LLMBackendKind.llamacpp)
                    Text("MLX (Apple Silicon)").tag(LLMBackendKind.mlx)
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .frame(width: 260)
            }
            .padding(12)
            .background(cardBackground)

            if model.localBackend == .llamacpp {
                let discovered = model.inventory?.weightFiles ?? []
                if !discovered.isEmpty {
                    VStack(alignment: .leading, spacing: 8) {
                        HStack {
                            Text("Found on This Mac")
                                .font(.system(size: 12, weight: .semibold))
                            Spacer()
                            Text("Click to use")
                                .font(.system(size: 11))
                                .foregroundColor(.secondary)
                        }

                        VStack(spacing: 6) {
                            ForEach(discovered) { file in
                                discoveredFileRow(file)
                            }
                        }
                    }
                    .padding(12)
                    .background(cardBackground)
                }

                // Custom GGUF path + Browse
                VStack(alignment: .leading, spacing: 10) {
                    VStack(alignment: .leading, spacing: 5) {
                        Text("Model Path (.gguf)")
                            .font(.system(size: 12, weight: .semibold))
                        HStack(spacing: 8) {
                            TextField("/path/to/model.gguf", text: $model.ggufPathInput)
                                .textFieldStyle(.roundedBorder)
                                .font(.system(size: 11.5, design: .monospaced))
                            Button("Browse…") {
                                model.browseForLocalModel()
                            }
                            .buttonStyle(.bordered)
                        }
                        pathValidationLabel(model.ggufPathStatus)
                    }

                    Divider()

                    VStack(alignment: .leading, spacing: 5) {
                        HStack {
                            Text("Vision Projector (mmproj, optional)")
                                .font(.system(size: 12, weight: .semibold))
                            Spacer()
                            if !model.mmprojPathInput.isEmpty {
                                Button("Clear") { model.mmprojPathInput = "" }
                                    .buttonStyle(.link)
                                    .font(.system(size: 11))
                            }
                        }
                        if model.is8GBProfile {
                            Text("Vision projector is paused on the 8 GB memory profile to keep memory usage low.")
                                .font(.system(size: 11))
                                .foregroundColor(.secondary)
                        } else {
                            HStack(spacing: 8) {
                                TextField("Optional /path/to/mmproj.gguf", text: $model.mmprojPathInput)
                                    .textFieldStyle(.roundedBorder)
                                    .font(.system(size: 11.5, design: .monospaced))
                                Button("Browse…") {
                                    model.browseForMmprojFile()
                                }
                                .buttonStyle(.bordered)
                            }
                            pathValidationLabel(model.mmprojPathStatus)

                            let projectors = model.inventory?.projectorFiles ?? []
                            if !projectors.isEmpty {
                                HStack(spacing: 6) {
                                    Text("Detected:")
                                        .font(.system(size: 11))
                                        .foregroundColor(.secondary)
                                    ForEach(projectors) { proj in
                                        Button("\(proj.name) (\(proj.formattedSize))") {
                                            model.mmprojPathInput = proj.path
                                        }
                                        .buttonStyle(.bordered)
                                        .controlSize(.mini)
                                    }
                                }
                            }
                        }
                    }

                    HStack {
                        Spacer()
                        Button {
                            model.applyLocalSelection()
                        } label: {
                            if model.isSwitching {
                                HStack(spacing: 6) {
                                    ProgressView().controlSize(.small)
                                    Text("Applying…")
                                }
                            } else {
                                Text("Use This Model")
                            }
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(!model.canApplyLocalSelection)
                    }
                }
                .padding(12)
                .background(cardBackground)
            } else {
                // MLX path input
                VStack(alignment: .leading, spacing: 10) {
                    if model.isStrictOffline {
                        strictOfflineNotice
                    }
                    VStack(alignment: .leading, spacing: 5) {
                        Text("MLX Model Folder or Hugging Face ID")
                            .font(.system(size: 12, weight: .semibold))
                        HStack(spacing: 8) {
                            TextField("/path/to/mlx-model or mlx-community/…", text: $model.mlxPathInput)
                                .textFieldStyle(.roundedBorder)
                                .font(.system(size: 11.5, design: .monospaced))
                            Button("Browse…") {
                                model.browseForLocalModel()
                            }
                            .buttonStyle(.bordered)
                        }
                        pathValidationLabel(model.mlxPathStatus)
                    }

                    HStack {
                        Spacer()
                        Button {
                            model.applyLocalSelection()
                        } label: {
                            if model.isSwitching {
                                HStack(spacing: 6) {
                                    ProgressView().controlSize(.small)
                                    Text("Applying…")
                                }
                            } else {
                                Text("Use MLX Model")
                            }
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(!model.canApplyLocalSelection)
                    }
                }
                .padding(12)
                .background(cardBackground)
            }
        }
    }

    private func discoveredFileRow(_ file: LocalModelFile) -> some View {
        let isActive = model.isLocalFileActive(file.path)
        let isThisSwitching = model.isSwitching && model.switchingTarget == file.path

        return HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Text(file.name)
                    .font(.system(size: 12.5, weight: .semibold))
                    .lineLimit(1)
                    .truncationMode(.middle)
                Text("\(file.formattedSize) · \(file.path)")
                    .font(.system(size: 10.5))
                    .foregroundColor(.secondary)
                    .lineLimit(1)
                    .truncationMode(.middle)
            }

            Spacer(minLength: 8)

            if isActive {
                Label("Active", systemImage: "checkmark.circle.fill")
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundColor(LokiDesign.Palette.mint.color)
            } else if isThisSwitching {
                ProgressView().controlSize(.small)
            } else {
                Button("Use") {
                    model.selectDiscoveredGGUF(file)
                }
                .buttonStyle(.bordered)
                .controlSize(.small)
                .disabled(model.isSwitching)
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .background(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill(isActive ? LokiDesign.Palette.mint.color.opacity(0.08) : Color.primary.opacity(0.03))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .stroke(
                    isActive ? LokiDesign.Palette.mint.color.opacity(0.45) : Color.primary.opacity(0.06),
                    lineWidth: 1
                )
        )
        .contentShape(Rectangle())
        .onTapGesture {
            if !isActive && !model.isSwitching {
                model.selectDiscoveredGGUF(file)
            }
        }
    }

    // MARK: - Shared UI Pieces

    @ViewBuilder
    private func pathValidationLabel(_ status: ModelsViewModel.PathStatus) -> some View {
        switch status {
        case .empty:
            EmptyView()
        case .validFile(let sizeLabel):
            Label("File found (\(sizeLabel))", systemImage: "checkmark.circle.fill")
                .font(.system(size: 11))
                .foregroundColor(LokiDesign.Palette.mint.color)
        case .validDirectory:
            Label("Folder found on this Mac", systemImage: "checkmark.circle.fill")
                .font(.system(size: 11))
                .foregroundColor(LokiDesign.Palette.mint.color)
        case .remoteIdentifier:
            Label("Hugging Face model ID (requires cached weights or network)", systemImage: "info.circle")
                .font(.system(size: 11))
                .foregroundColor(.secondary)
        case .invalid(let reason):
            Label(reason, systemImage: "exclamationmark.triangle.fill")
                .font(.system(size: 11))
                .foregroundColor(.orange)
        }
    }

    private var strictOfflineNotice: some View {
        HStack(spacing: 8) {
            Image(systemName: "lock.shield.fill")
                .foregroundColor(LokiDesign.Palette.mint.color)
            Text("Strict offline mode is active. Use a verified local llama.cpp GGUF file.")
                .font(.system(size: 11.5))
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 8)
            if model.sourceChoice == .ollama {
                Button("Local File") {
                    model.sourceChoice = .localFile
                    model.localBackend = .llamacpp
                }
                .buttonStyle(.bordered)
                .controlSize(.small)
            }
        }
        .padding(10)
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(LokiDesign.Palette.mint.color.opacity(0.10))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .stroke(LokiDesign.Palette.mint.color.opacity(0.35), lineWidth: 1)
        )
    }

    private func banner<Trailing: View>(
        text: String,
        isError: Bool,
        @ViewBuilder trailing: () -> Trailing
    ) -> some View {
        let tint = isError ? LokiDesign.Palette.ember.color : LokiDesign.Palette.mint.color
        return HStack(spacing: 8) {
            Image(systemName: isError ? "exclamationmark.circle.fill" : "checkmark.circle.fill")
                .foregroundColor(tint)
            Text(text)
                .font(.system(size: 11.5))
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 6)
            trailing()
        }
        .padding(10)
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(tint.opacity(0.10))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .stroke(tint.opacity(0.35), lineWidth: 1)
        )
    }

    private func pill(_ title: String, tint: Color) -> some View {
        Text(title)
            .font(.system(size: 10, weight: .medium))
            .foregroundColor(tint)
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .background(Capsule().fill(tint.opacity(0.12)))
    }

    private var cardBackground: some View {
        RoundedRectangle(cornerRadius: 12, style: .continuous)
            .fill(Color(nsColor: .controlBackgroundColor))
            .overlay(
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .stroke(Color.primary.opacity(0.08), lineWidth: 1)
            )
    }
}
