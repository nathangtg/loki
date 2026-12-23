import LokiOrbCore
import SwiftUI

/// Shared compact capsule pill used by status, execution mode, and stop controls.
private struct StatusPill: View {
    let symbol: String
    let title: String
    let foreground: Color
    let fill: Color
    let stroke: Color
    var symbolSize: CGFloat = 9
    var symbolWeight: Font.Weight = .semibold
    var horizontalPadding: CGFloat = 7

    var body: some View {
        HStack(spacing: 4) {
            Image(systemName: symbol)
                .font(.system(size: symbolSize, weight: symbolWeight))
            Text(title)
                .font(.system(size: 10, weight: .semibold))
        }
        .foregroundColor(foreground)
        .padding(.horizontal, horizontalPadding)
        .padding(.vertical, 3)
        .background(fill, in: Capsule())
        .overlay(Capsule().stroke(stroke, lineWidth: 0.8))
    }
}

/// Compact pill showing LOKI's on-device privacy state ("Offline • Local" when Wi-Fi is off,
/// or "On-Device" when online).
struct LocalStatusBadge: View {
    let isOffline: Bool

    var body: some View {
        StatusPill(
            symbol: isOffline ? "airplane" : "lock.shield.fill",
            title: isOffline ? "Offline • Local" : "On-Device",
            foreground: isOffline
                ? LokiDesign.Colors.tint(LokiDesign.Palette.mint)
                : LokiDesign.Colors.textSecondary,
            fill: isOffline
                ? LokiDesign.Palette.mint.color(opacity: 0.14)
                : LokiDesign.Colors.surfaceRaised,
            stroke: isOffline
                ? LokiDesign.Palette.mint.color(opacity: 0.32)
                : LokiDesign.Colors.hairline
        )
        .help(
            isOffline
                ? "No internet connection — LOKI is running 100% locally on your Mac."
                : "All inference, voice, and UI control stay on your Mac."
        )
    }
}

/// One-click Background / Drive mode pill for the card header and menu-bar popover.
struct ExecutionModePill: View {
    @ObservedObject var controller: LokiController

    var body: some View {
        let isDrive = controller.executionMode == .drive
        Button(action: controller.toggleExecutionMode) {
            StatusPill(
                symbol: isDrive ? "cursorarrow.motionlines" : "square.stack.3d.down.right",
                title: isDrive ? "Drive" : "BG",
                foreground: isDrive ? LokiDesign.Palette.ember.color : LokiDesign.Colors.textSecondary,
                fill: isDrive ? LokiDesign.Palette.ember.color(opacity: 0.14) : LokiDesign.Colors.surfaceRaised,
                stroke: isDrive ? LokiDesign.Palette.ember.color(opacity: 0.35) : LokiDesign.Colors.hairline
            )
        }
        .buttonStyle(.plain)
        .help(
            isDrive
                ? "Drive mode: uses real mouse & keyboard (move mouse or press Esc twice to stop). Click for Background mode."
                : "Background mode: pointer stays untouched. Click to switch to Drive mode."
        )
    }
}

/// Compact BG / Drive mode badge visible on the floating orb while working.
struct ModeBadge: View {
    let mode: LokiExecutionMode
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    var body: some View {
        let isDrive = mode == .drive
        HStack(spacing: 3) {
            Image(systemName: isDrive ? "cursorarrow.motionlines" : "square.stack.3d.down.right")
                .font(.system(size: 8.5, weight: .bold))
            Text(isDrive ? "Drive" : "BG")
                .font(.system(size: 9.5, weight: .bold))
        }
        .foregroundColor(isDrive ? LokiDesign.Colors.tint(LokiDesign.Palette.ember) : LokiDesign.Colors.textSecondary)
        .padding(.horizontal, 7)
        .padding(.vertical, 3)
        .background(
            LokiDesign.Colors.glassMaterial(reduceTransparency: reduceTransparency),
            in: Capsule()
        )
        .overlay(
            Capsule().stroke(
                isDrive ? LokiDesign.Palette.ember.color(opacity: 0.45) : LokiDesign.Colors.hairline,
                lineWidth: 0.8
            )
        )
        .accessibilityLabel(isDrive ? "Drive mode active" : "Background mode active")
    }
}

/// Prominent stop control anchored across every working state with a 28 pt minimum height.
struct StopButton: View {
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 5) {
                Image(systemName: "stop.fill")
                    .font(.system(size: 9, weight: .bold))
                Text("Stop")
                    .font(.system(size: 11, weight: .semibold))
            }
            .foregroundColor(LokiDesign.Colors.tint(LokiDesign.Palette.ember))
            .padding(.horizontal, 12)
            .frame(minHeight: 28)
            .background(LokiDesign.Palette.ember.color(opacity: 0.16), in: Capsule())
            .overlay(Capsule().stroke(LokiDesign.Palette.ember.color(opacity: 0.45), lineWidth: 1))
        }
        .buttonStyle(.plain)
        .contentShape(Capsule())
        .help("Stop immediately (Esc twice)")
        .accessibilityLabel("Stop")
        .accessibilityHint("Stops the active command immediately.")
    }
}

/// Prominent stop pill shown while LOKI is acting (backed by the 28 pt `StopButton`).
struct EmergencyStopPill: View {
    @ObservedObject var controller: LokiController

    var body: some View {
        StopButton { controller.emergencyStop(reason: .stopButton) }
    }
}

/// Full, non-truncating approval card with amber accent, target app, exact item,
/// reversibility badge, action-named confirm button, and Cancel as the default action.
/// Return never approves.
struct ApprovalCardView: View {
    @ObservedObject var controller: LokiController
    let approval: ApprovalRequest
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    private var reversibilityInfo: (label: String, symbol: String, color: Color) {
        switch approval.reversible {
        case .yes:
            return ("Reversible", "arrow.uturn.backward.circle", LokiDesign.Colors.tint(LokiDesign.Palette.mint))
        case .no:
            return ("Irreversible", "exclamationmark.triangle.fill", LokiDesign.Colors.tint(LokiDesign.Palette.ember))
        case .unknown:
            return ("Unknown", "questionmark.circle.fill", LokiDesign.Colors.tint(LokiDesign.Palette.amber))
        }
    }

    var body: some View {
        let rev = reversibilityInfo
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .center, spacing: 6) {
                Image(systemName: "exclamationmark.shield.fill")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundColor(LokiDesign.Colors.tint(LokiDesign.Palette.amber))
                Text("Approval needed")
                    .font(.system(size: 11, weight: .bold))
                    .foregroundColor(LokiDesign.Colors.tint(LokiDesign.Palette.amber))
                Spacer(minLength: 4)
                HStack(spacing: 3) {
                    Image(systemName: rev.symbol)
                        .font(.system(size: 9.5, weight: .semibold))
                    Text(rev.label)
                        .font(.system(size: 9.5, weight: .semibold))
                }
                .foregroundColor(rev.color)
                .padding(.horizontal, 6)
                .padding(.vertical, 2)
                .background(rev.color.opacity(0.14), in: Capsule())
            }

            ScrollView(.vertical, showsIndicators: true) {
                VStack(alignment: .leading, spacing: 6) {
                    Text(approval.action)
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundColor(LokiDesign.Colors.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)

                    if !approval.targetApp.isEmpty {
                        HStack(spacing: 4) {
                            Image(systemName: "app.badge")
                                .font(.system(size: 10))
                                .foregroundColor(LokiDesign.Colors.textTertiary)
                            Text("App: \(approval.targetApp)")
                                .font(LokiDesign.Typography.captionStrong)
                                .foregroundColor(LokiDesign.Colors.textSecondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }

                    if !approval.item.isEmpty {
                        Text(approval.item)
                            .font(.system(size: 11.5, weight: .medium, design: .monospaced))
                            .foregroundColor(LokiDesign.Colors.textPrimary)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 5)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(LokiDesign.Colors.surfaceRaised, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
                            .fixedSize(horizontal: false, vertical: true)
                    }

                    Text(approval.detail)
                        .font(LokiDesign.Typography.caption)
                        .foregroundColor(LokiDesign.Colors.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(maxHeight: 200)

            HStack(spacing: 8) {
                Spacer(minLength: 0)
                Button {
                    controller.respondToApproval(approved: false)
                } label: {
                    Text("Cancel")
                        .font(.system(size: 11.5, weight: .semibold))
                        .foregroundColor(LokiDesign.Colors.textPrimary)
                        .padding(.horizontal, 14)
                        .frame(minHeight: 28)
                        .background(LokiDesign.Colors.surfaceRaised, in: Capsule())
                        .overlay(Capsule().stroke(LokiDesign.Colors.hairline, lineWidth: 1))
                }
                .buttonStyle(.plain)
                .keyboardShortcut(.cancelAction)

                Button {
                    controller.respondToApproval(approved: true)
                } label: {
                    Text(approval.confirmLabel)
                        .font(.system(size: 11.5, weight: .semibold))
                        .foregroundColor(LokiDesign.Colors.primaryForeground)
                        .padding(.horizontal, 14)
                        .frame(minHeight: 28)
                        .background(LokiDesign.Colors.primaryFill, in: Capsule())
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .background(
            LokiDesign.Colors.glassMaterial(reduceTransparency: reduceTransparency),
            in: RoundedRectangle(cornerRadius: 16, style: .continuous)
        )
        .background(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .fill(LokiDesign.Colors.amberTint)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(LokiDesign.Colors.amberStroke, lineWidth: 1.4)
        )
        .shadow(color: LokiDesign.Colors.shadow, radius: 10, x: 0, y: 4)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Approval needed: \(approval.action)")
    }
}

/// Summary shown after a run is stopped, listing reason and completed vs. skipped steps.
struct StoppedSummaryView: View {
    let reason: StopReason
    let completedSteps: [String]
    let skippedSteps: [String]

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                Image(systemName: "stop.circle.fill")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundColor(LokiDesign.Colors.tint(LokiDesign.Palette.ember))
                Text("Stopped · \(reason.title)")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundColor(LokiDesign.Colors.textPrimary)
            }

            if !completedSteps.isEmpty {
                VStack(alignment: .leading, spacing: 3) {
                    Text("COMPLETED")
                        .font(.system(size: 9.5, weight: .semibold))
                        .tracking(0.8)
                        .foregroundColor(LokiDesign.Colors.textTertiary)
                    ForEach(Array(completedSteps.suffix(5).enumerated()), id: \.offset) { _, step in
                        HStack(spacing: 5) {
                            Image(systemName: "checkmark.circle.fill")
                                .font(.system(size: 10))
                                .foregroundColor(LokiDesign.Colors.tint(LokiDesign.Palette.mint))
                            Text(step)
                                .font(LokiDesign.Typography.caption)
                                .foregroundColor(LokiDesign.Colors.textSecondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
            }

            if !skippedSteps.isEmpty {
                VStack(alignment: .leading, spacing: 3) {
                    Text("NOT RUN")
                        .font(.system(size: 9.5, weight: .semibold))
                        .tracking(0.8)
                        .foregroundColor(LokiDesign.Colors.textTertiary)
                    ForEach(Array(skippedSteps.prefix(5).enumerated()), id: \.offset) { _, step in
                        HStack(spacing: 5) {
                            Image(systemName: "minus.circle")
                                .font(.system(size: 10))
                                .foregroundColor(LokiDesign.Colors.textTertiary)
                            Text(step)
                                .font(LokiDesign.Typography.caption)
                                .foregroundColor(LokiDesign.Colors.textTertiary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(LokiDesign.Colors.errorTint, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .stroke(LokiDesign.Colors.errorStroke, lineWidth: 1)
        )
        .accessibilityElement(children: .combine)
    }
}

/// Interactive confirmation pill alias retained for call-site compatibility.
typealias SafetyConfirmPill = ApprovalCardView
