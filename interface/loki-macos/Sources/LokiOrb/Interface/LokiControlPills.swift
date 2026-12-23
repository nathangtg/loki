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

/// Prominent stop pill shown while LOKI is acting.
struct EmergencyStopPill: View {
    @ObservedObject var controller: LokiController

    var body: some View {
        Button(action: controller.emergencyStop) {
            StatusPill(
                symbol: "stop.fill",
                title: "Stop",
                foreground: LokiDesign.Palette.ember.color,
                fill: LokiDesign.Palette.ember.color(opacity: 0.16),
                stroke: LokiDesign.Palette.ember.color(opacity: 0.4),
                symbolSize: 8,
                symbolWeight: .bold,
                horizontalPadding: 8
            )
        }
        .buttonStyle(.plain)
        .help("Stop immediately (Esc twice)")
    }
}

/// Interactive confirmation pill for typed SafetyGate approval requests.
struct SafetyConfirmPill: View {
    @ObservedObject var controller: LokiController
    let approval: ApprovalRequest
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top, spacing: 6) {
                Image(systemName: "exclamationmark.shield.fill")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundColor(LokiDesign.Palette.ember.color)
                    .padding(.top, 1)
                Text(approval.detail)
                    .font(LokiDesign.Typography.captionStrong)
                    .foregroundColor(LokiDesign.Colors.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .lineLimit(3)
            }

            HStack(spacing: 8) {
                Spacer(minLength: 0)
                Button {
                    controller.respondToApproval(approved: false)
                } label: {
                    Text("Cancel")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundColor(LokiDesign.Colors.textPrimary)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 5)
                        .background(LokiDesign.Colors.surfaceRaised, in: Capsule())
                        .overlay(Capsule().stroke(LokiDesign.Colors.hairline, lineWidth: 0.8))
                }
                .buttonStyle(.plain)

                Button {
                    controller.respondToApproval(approved: true)
                } label: {
                    Text(approval.confirmLabel)
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundColor(LokiDesign.Colors.primaryForeground)
                        .padding(.horizontal, 14)
                        .padding(.vertical, 5)
                        .background(LokiDesign.Colors.primaryFill, in: Capsule())
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .background(
            LokiDesign.Colors.glassMaterial(reduceTransparency: reduceTransparency),
            in: RoundedRectangle(cornerRadius: 14, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .stroke(LokiDesign.Palette.ember.color(opacity: 0.45), lineWidth: 1)
        )
        .shadow(color: LokiDesign.Colors.shadow, radius: 10, x: 0, y: 4)
    }
}
