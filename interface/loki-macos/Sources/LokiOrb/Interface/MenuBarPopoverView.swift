import AppKit
import SwiftUI

private final class PopoverDraft: ObservableObject {
    @Published var text: String = ""
}

/// Native menu-bar popover (left-click on the LOKI menu-bar icon):
/// Quick ask field, Background/Drive mode switch, live step timeline, and safety controls.
struct MenuBarPopoverView: View {
    @ObservedObject var controller: LokiController
    let onClose: () -> Void

    @StateObject private var draft = PopoverDraft()
    @StateObject private var runtime = ServerCheckModel()

    private var recentSteps: [ChatMessage] {
        Array(controller.messages.filter { $0.role == .activity }.suffix(4))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            // Header
            HStack(spacing: 8) {
                BubbleView(model: controller.bubble, mini: true)
                    .frame(width: 28, height: 28)
                    .onTapGesture { controller.toggleVoice() }

                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 6) {
                        Text("LOKI")
                            .font(LokiDesign.Typography.wordmark)
                            .tracking(2.0)
                            .foregroundColor(LokiDesign.Colors.textPrimary)
                        LocalStatusBadge(isOffline: controller.isOffline)
                    }
                    Text(controller.statusLine)
                        .font(LokiDesign.Typography.status)
                        .foregroundColor(LokiDesign.Colors.textSecondary)
                        .lineLimit(1)
                }

                Spacer(minLength: 0)

                if controller.isWorking {
                    EmergencyStopPill(controller: controller)
                }
            }

            // Quick ask input + voice button
            HStack(spacing: 8) {
                TextField("Ask Loki anything… (⌘⇧Space)", text: $draft.text)
                    .textFieldStyle(.plain)
                    .font(LokiDesign.Typography.body)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 7)
                    .background(
                        LokiDesign.Colors.surfaceRaised,
                        in: RoundedRectangle(cornerRadius: 10, style: .continuous)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: 10, style: .continuous)
                            .stroke(LokiDesign.Colors.hairline, lineWidth: 1)
                    )
                    .onSubmit { sendDraft() }

                Button {
                    controller.toggleVoice()
                } label: {
                    Image(
                        systemName: controller.phase == .listening ? "stop.circle.fill" : "mic.fill"
                    )
                    .font(.system(size: 14, weight: .semibold))
                    .foregroundColor(
                        controller.phase == .listening
                            ? LokiDesign.Palette.ember.color
                            : LokiDesign.Colors.textPrimary
                    )
                    .frame(width: 30, height: 30)
                    .background(LokiDesign.Colors.surfaceRaised, in: Circle())
                    .overlay(Circle().stroke(LokiDesign.Colors.hairline, lineWidth: 1))
                }
                .buttonStyle(.plain)
                .help("Toggle voice (⌘⇧V)")
            }

            // Mode switcher
            VStack(alignment: .leading, spacing: 5) {
                Picker("Mode", selection: $controller.executionMode) {
                    Text("Background").tag(LokiExecutionMode.background)
                    Text("Drive").tag(LokiExecutionMode.drive)
                }
                .pickerStyle(.segmented)
                .labelsHidden()

                Text(
                    controller.executionMode == .background
                        ? "Background: operates apps via Accessibility without moving your cursor."
                        : "Drive: uses real mouse & keyboard. Move pointer or press Esc twice to stop."
                )
                .font(.system(size: 10.5))
                .foregroundColor(LokiDesign.Colors.textTertiary)
                .fixedSize(horizontal: false, vertical: true)
            }

            // Safety confirmation pill if waiting on a yes/no
            if let q = controller.pendingQuestion, controller.isConfirmationQuestion {
                SafetyConfirmPill(controller: controller, question: q)
            }

            // Live step timeline
            if !recentSteps.isEmpty {
                VStack(alignment: .leading, spacing: 5) {
                    Text("RECENT ACTIVITY")
                        .font(.system(size: 9.5, weight: .semibold))
                        .tracking(1.0)
                        .foregroundColor(LokiDesign.Colors.textTertiary)

                    ForEach(Array(recentSteps.enumerated()), id: \.element.id) { idx, step in
                        let isCurrent = controller.isWorking && idx == recentSteps.count - 1
                        HStack(spacing: 6) {
                            Image(systemName: isCurrent ? "circle.fill" : "checkmark.circle.fill")
                                .font(.system(size: isCurrent ? 7 : 10, weight: .semibold))
                                .foregroundColor(
                                    isCurrent
                                        ? LokiDesign.Palette.cyan.color
                                        : LokiDesign.Palette.mint.color
                                )
                                .frame(width: 12)
                            Text(step.text)
                                .font(.system(size: 11.5))
                                .foregroundColor(LokiDesign.Colors.textSecondary)
                                .lineLimit(1)
                                .truncationMode(.tail)
                        }
                    }
                }
                .padding(9)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(
                    LokiDesign.Colors.surface,
                    in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            }

            // Active model shortcut (1-click jump to Settings > Models)
            Button {
                onClose()
                controller.showModelsSettings()
            } label: {
                HStack(spacing: 8) {
                    Image(systemName: "cpu")
                        .font(.system(size: 11.5, weight: .semibold))
                        .foregroundColor(LokiDesign.Colors.textSecondary)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(activeModelTitle)
                            .font(.system(size: 11.5, weight: .medium))
                            .foregroundColor(LokiDesign.Colors.textPrimary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                        if let summary = runtime.readiness?.runtimeSummary {
                            Text(summary)
                                .font(.system(size: 10))
                                .foregroundColor(LokiDesign.Colors.textTertiary)
                                .lineLimit(1)
                                .truncationMode(.tail)
                        }
                    }
                    Spacer(minLength: 4)
                    Text("Change")
                        .font(.system(size: 10.5, weight: .medium))
                        .foregroundColor(LokiDesign.Colors.textSecondary)
                    Image(systemName: "chevron.right")
                        .font(.system(size: 9.5, weight: .semibold))
                        .foregroundColor(LokiDesign.Colors.textTertiary)
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 7)
                .background(
                    LokiDesign.Colors.surface,
                    in: RoundedRectangle(cornerRadius: 10, style: .continuous)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .stroke(LokiDesign.Colors.hairline, lineWidth: 0.8)
                )
            }
            .buttonStyle(.plain)
            .help("Choose an Ollama or local model file")

            Divider()

            // Footer actions
            HStack(spacing: 12) {
                Button("Conversation") {
                    onClose()
                    controller.setExpanded(true)
                }
                .buttonStyle(.link)
                .font(.system(size: 11.5, weight: .medium))

                Button("Permissions") {
                    onClose()
                    controller.showOnboarding()
                }
                .buttonStyle(.link)
                .font(.system(size: 11.5, weight: .medium))

                Button("Settings…") {
                    onClose()
                    controller.showSettings()
                }
                .buttonStyle(.link)
                .font(.system(size: 11.5, weight: .medium))

                Spacer(minLength: 0)

                Button("Quit") {
                    NSApp.terminate(nil)
                }
                .buttonStyle(.plain)
                .font(.system(size: 11.5, weight: .medium))
                .foregroundColor(LokiDesign.Colors.textSecondary)
            }
        }
        .padding(14)
        .frame(width: 340)
        .onAppear { runtime.check() }
    }

    private var activeModelTitle: String {
        if let active = runtime.readiness?.activeLlm {
            let prefix = active.backendKind?.shortBadge ?? active.backend
            return "\(prefix) · \(active.displayName)"
        }
        return "Choose Model…"
    }

    private func sendDraft() {
        let trimmed = draft.text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        draft.text = ""
        controller.submitCommand(trimmed)
    }
}
