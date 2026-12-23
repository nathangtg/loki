import SwiftUI

/// Root of the floating panel. Hosts either the compact bubble or the expanded conversation card.
struct AssistantRootView: View {
    @ObservedObject var controller: LokiController

    var body: some View {
        ZStack(alignment: .bottom) {
            if controller.isExpanded {
                ExpandedCardView(controller: controller)
                    .padding(LokiDesign.Window.cardInset)
                    .transition(.opacity)
            } else {
                CompactBubbleView(controller: controller)
                    .padding(.bottom, LokiDesign.Window.compactBottomPadding)
                    .transition(.opacity)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottom)
        .animation(.easeOut(duration: 0.14), value: controller.isExpanded)
    }
}

// MARK: - Compact

/// The floating bubble with a caption describing the current activity.
struct CompactBubbleView: View {
    @ObservedObject var controller: LokiController
    @StateObject private var hover = LocalFlag()
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    var body: some View {
        let hovering = hover.isOn
        return VStack(spacing: 6) {
            if let approval = controller.pendingApproval {
                ApprovalCardView(controller: controller, approval: approval)
                    .frame(maxWidth: 290)
                    .transition(.move(edge: .bottom).combined(with: .opacity))
                HStack(spacing: 6) {
                    ModeBadge(mode: controller.executionMode)
                    StopButton { controller.emergencyStop(reason: .stopButton) }
                }
                .transition(.opacity)
            } else if case .stopped(let reason) = controller.phase {
                StatusCaption(phase: controller.phase, text: "Stopped · \(reason.title)")
                    .transition(.move(edge: .bottom).combined(with: .opacity))
            } else if controller.phase == .confirming {
                StatusCaption(phase: controller.phase, text: controller.statusLine)
                    .transition(.move(edge: .bottom).combined(with: .opacity))
                HStack(spacing: 6) {
                    GraceCancelButton(controller: controller)
                        .keyboardShortcut(.cancelAction)
                    ModeBadge(mode: controller.executionMode)
                    StopButton { controller.emergencyStop(reason: .stopButton) }
                }
                .transition(.opacity)
            } else if controller.phase != .idle {
                VStack(spacing: 5) {
                    StatusCaption(phase: controller.phase, text: controller.statusLine)
                    if controller.isWorking {
                        HStack(spacing: 6) {
                            ModeBadge(mode: controller.executionMode)
                            StopButton { controller.emergencyStop(reason: .stopButton) }
                        }
                    }
                }
                .transition(.move(edge: .bottom).combined(with: .opacity))
            }

            ZStack {
                BubbleView(model: controller.bubble)
                    .frame(
                        width: LokiDesign.Bubble.compactFrame,
                        height: LokiDesign.Bubble.compactFrame
                    )
                    .overlay(
                        WindowDragSurface { controller.toggleVoice() }
                            .clipShape(Circle().inset(by: LokiDesign.Bubble.compactFrame * 0.22))
                    )
                    .contentShape(Circle().inset(by: LokiDesign.Bubble.compactFrame * 0.22))
                    .contextMenu {
                        Button("Open Conversation") { controller.setExpanded(true) }
                        Button(
                            controller.phase == .listening ? "Stop Listening" : "Start Listening"
                        ) {
                            controller.toggleVoice()
                        }
                        Divider()
                        Button("Reset Position") { controller.resetPosition() }
                    }
                    // One VoiceOver button for the bubble. The hover button below stays a separate element.
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel(
                        controller.wakeListenerArmed && controller.phase == .idle
                            ? "Loki, wake listening is on" : "Loki"
                    )
                    .accessibilityValue(controller.statusLine)
                    .accessibilityHint(
                        "Starts or stops voice input. You can also drop text or files here to add them to your message."
                    )
                    .accessibilityAddTraits(.isButton)
                    .accessibilityAction { controller.toggleVoice() }
                    .accessibilityAction(named: "Toggle voice input") { controller.toggleVoice() }
                    .accessibilityAction(named: "Open conversation") {
                        controller.setExpanded(true)
                    }

                Button {
                    controller.setExpanded(true)
                } label: {
                    Image(systemName: "text.bubble")
                        .font(LokiDesign.Typography.symbolControl)
                        .foregroundColor(LokiDesign.Colors.textPrimary)
                        .frame(width: 28, height: 28)
                        .background(
                            LokiDesign.Colors.glassMaterial(reduceTransparency: reduceTransparency),
                            in: Circle()
                        )
                        .overlay(Circle().stroke(LokiDesign.Colors.hairline, lineWidth: 1))
                }
                .buttonStyle(.plain)
                .offset(x: 70)
                // Invisible until hover for sighted users, but always in the accessibility tree and
                // activatable, so VoiceOver and keyboard users can reach it.
                .opacity(hovering ? 1 : 0)
                .accessibilityHidden(false)
                .accessibilityLabel("Open conversation")
                .help("Open conversation (⌘⇧Space)")
            }
            .frame(width: 200, height: LokiDesign.Bubble.compactFrame)
            .lokiDropTarget(
                controller: controller,
                highlight: Circle().inset(by: LokiDesign.Bubble.compactFrame * 0.2)
            )
            .onHover { inside in
                withAnimation(LokiDesign.Motion.focus) { hover.isOn = inside }
                controller.bubble.isHovering = inside
            }
        }
        .animation(LokiDesign.Motion.message, value: controller.phase)
    }
}

/// Visible cancel control for the Grace Window. Shows the remaining seconds.
struct GraceCancelButton: View {
    @ObservedObject var controller: LokiController
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    var body: some View {
        Button {
            controller.cancelGraceWindow()
        } label: {
            HStack(spacing: 5) {
                Image(systemName: "xmark")
                    .font(LokiDesign.Typography.symbolSmall)
                Text("Cancel (\(max(1, controller.graceSecondsRemaining)))")
                    .font(LokiDesign.Typography.captionStrong)
            }
            .foregroundColor(LokiDesign.Colors.textPrimary)
            .padding(.horizontal, 11)
            .padding(.vertical, 6)
            .background(
                LokiDesign.Colors.glassMaterial(reduceTransparency: reduceTransparency),
                in: Capsule()
            )
            .overlay(Capsule().stroke(LokiDesign.Colors.hairline, lineWidth: 1))
        }
        .buttonStyle(.plain)
        .help("Cancel and don't send (Esc)")
        .accessibilityLabel("Cancel sending")
        .accessibilityHint("Stops listening and discards what was heard.")
    }
}

/// Small glass capsule under/over the bubble. Pairs a glyph and text with the color so state is
/// never conveyed by color alone.
struct StatusCaption: View {
    let phase: AssistantPhase
    let text: String
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: phase.symbol)
                .font(LokiDesign.Typography.symbolSmall)
                .foregroundColor(LokiDesign.Colors.tint(phase.tint))
            Text(text)
                .font(LokiDesign.Typography.captionStrong)
                .foregroundColor(LokiDesign.Colors.textPrimary)
                .lineLimit(1)
                .truncationMode(.tail)
        }
        .padding(.horizontal, 11)
        .padding(.vertical, 6)
        .frame(maxWidth: 290)
        .background(
            LokiDesign.Colors.glassMaterial(reduceTransparency: reduceTransparency),
            in: Capsule()
        )
        .background(
            Capsule().fill(reduceTransparency ? Color.clear : LokiDesign.Colors.captionFill)
        )
        .overlay(Capsule().stroke(LokiDesign.Colors.hairline, lineWidth: 1))
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(text)
    }
}
