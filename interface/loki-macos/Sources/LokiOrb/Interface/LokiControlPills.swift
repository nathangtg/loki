import SwiftUI

/// Compact pill showing LOKI's on-device privacy state ("Offline • Local" when Wi-Fi is off,
/// or "100% On-Device" when online).
struct LocalStatusBadge: View {
    let isOffline: Bool

    var body: some View {
        HStack(spacing: 4) {
            Image(systemName: isOffline ? "airplane" : "lock.shield.fill")
                .font(.system(size: 9, weight: .semibold))
            Text(isOffline ? "Offline • Local" : "On-Device")
                .font(.system(size: 10, weight: .semibold))
        }
        .foregroundColor(
            isOffline
                ? LokiDesign.Colors.tint(LokiDesign.Palette.mint)
                : LokiDesign.Colors.textSecondary
        )
        .padding(.horizontal, 7)
        .padding(.vertical, 3)
        .background(
            isOffline
                ? LokiDesign.Palette.mint.color(opacity: 0.14)
                : LokiDesign.Colors.surfaceRaised,
            in: Capsule()
        )
        .overlay(
            Capsule().stroke(
                isOffline
                    ? LokiDesign.Palette.mint.color(opacity: 0.32)
                    : LokiDesign.Colors.hairline,
                lineWidth: 0.8
            )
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
        Button {
            controller.toggleExecutionMode()
        } label: {
            HStack(spacing: 4) {
                Image(systemName: controller.executionMode == .background ? "square.stack.3d.down.right" : "cursorarrow.motionlines")
                    .font(.system(size: 9, weight: .semibold))
                Text(controller.executionMode == .background ? "BG" : "Drive")
                    .font(.system(size: 10, weight: .semibold))
            }
            .foregroundColor(
                controller.executionMode == .drive
                    ? LokiDesign.Palette.ember.color
                    : LokiDesign.Colors.textSecondary
            )
            .padding(.horizontal, 7)
            .padding(.vertical, 3)
            .background(
                controller.executionMode == .drive
                    ? LokiDesign.Palette.ember.color(opacity: 0.14)
                    : LokiDesign.Colors.surfaceRaised,
                in: Capsule()
            )
            .overlay(
                Capsule().stroke(
                    controller.executionMode == .drive
                        ? LokiDesign.Palette.ember.color(opacity: 0.35)
                        : LokiDesign.Colors.hairline,
                    lineWidth: 0.8
                )
            )
        }
        .buttonStyle(.plain)
        .help(
            controller.executionMode == .background
                ? "Background mode: pointer stays untouched. Click to switch to Drive mode."
                : "Drive mode: uses real mouse & keyboard (move mouse or press Esc twice to stop). Click for Background mode."
        )
    }
}

/// Prominent stop pill shown while LOKI is acting.
struct EmergencyStopPill: View {
    @ObservedObject var controller: LokiController

    var body: some View {
        Button {
            controller.emergencyStop()
        } label: {
            HStack(spacing: 4) {
                Image(systemName: "stop.fill")
                    .font(.system(size: 8, weight: .bold))
                Text("Stop")
                    .font(.system(size: 10, weight: .semibold))
            }
            .foregroundColor(LokiDesign.Palette.ember.color)
            .padding(.horizontal, 8)
            .padding(.vertical, 3)
            .background(LokiDesign.Palette.ember.color(opacity: 0.16), in: Capsule())
            .overlay(Capsule().stroke(LokiDesign.Palette.ember.color(opacity: 0.4), lineWidth: 0.8))
        }
        .buttonStyle(.plain)
        .help("Stop immediately (Esc twice)")
    }
}

/// Interactive confirmation pill for SafetyGate yes/no prompts (Allow / Cancel buttons).
struct SafetyConfirmPill: View {
    @ObservedObject var controller: LokiController
    let question: String
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top, spacing: 6) {
                Image(systemName: "exclamationmark.shield.fill")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundColor(LokiDesign.Palette.ember.color)
                    .padding(.top, 1)
                Text(question)
                    .font(LokiDesign.Typography.captionStrong)
                    .foregroundColor(LokiDesign.Colors.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .lineLimit(3)
            }

            HStack(spacing: 8) {
                Spacer(minLength: 0)
                Button {
                    controller.submitQuickReply("no")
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
                    controller.submitQuickReply("yes")
                } label: {
                    Text("Allow")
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
            reduceTransparency
                ? AnyShapeStyle(Color(nsColor: .windowBackgroundColor))
                : AnyShapeStyle(.ultraThinMaterial),
            in: RoundedRectangle(cornerRadius: 14, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .stroke(LokiDesign.Palette.ember.color(opacity: 0.45), lineWidth: 1)
        )
        .shadow(color: LokiDesign.Colors.shadow, radius: 10, x: 0, y: 4)
    }
}
