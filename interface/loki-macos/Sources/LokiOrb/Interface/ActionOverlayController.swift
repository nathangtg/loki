import AppKit
import SwiftUI

/// Click-through, non-activating floating overlay that pulses a subtle target ring
/// and optional label over a Quartz global point when LOKI acts in Background mode.
/// Because it belongs to LOKI's own PID, `ScreenCaptureService` excludes it automatically.
@MainActor
final class ActionOverlayController {
    private var panel: NSPanel?
    private var dismissTask: Task<Void, Never>?

    func pulse(at quartzPoint: CGPoint, label: String? = nil, duration: TimeInterval = 1.1) {
        dismissTask?.cancel()

        guard let mainHeight = NSScreen.screens.first?.frame.maxY else { return }
        // Convert Quartz global coordinates (top-left origin) to AppKit screen coordinates (bottom-left origin).
        let appKitPoint = CGPoint(x: quartzPoint.x, y: mainHeight - quartzPoint.y)
        let boxSize = CGSize(width: 220, height: 84)
        let origin = CGPoint(x: appKitPoint.x - boxSize.width / 2, y: appKitPoint.y - boxSize.height / 2)

        let p = panel ?? makePanel(frame: CGRect(origin: origin, size: boxSize))
        p.setFrame(CGRect(origin: origin, size: boxSize), display: true)
        p.contentView = NSHostingView(rootView: ActionPulseView(label: label))
        p.orderFrontRegardless()
        panel = p

        dismissTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(duration * 1_000_000_000))
            guard !Task.isCancelled else { return }
            self?.panel?.orderOut(nil)
        }
    }

    func hide() {
        dismissTask?.cancel()
        panel?.orderOut(nil)
    }

    private func makePanel(frame: CGRect) -> NSPanel {
        let p = NSPanel(
            contentRect: frame,
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        p.isOpaque = false
        p.backgroundColor = .clear
        p.hasShadow = false
        p.level = .floating
        p.ignoresMouseEvents = true
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
        return p
    }
}

private struct ActionPulseView: View {
    let label: String?
    @StateObject private var expanded = LocalFlag()

    var body: some View {
        VStack(spacing: 6) {
            ZStack {
                Circle()
                    .stroke(LokiDesign.Palette.cyan.color(opacity: expanded.isOn ? 0.0 : 0.85), lineWidth: 2.5)
                    .frame(width: expanded.isOn ? 48 : 18, height: expanded.isOn ? 48 : 18)
                Circle()
                    .fill(LokiDesign.Palette.electricBlue.color(opacity: 0.25))
                    .frame(width: 14, height: 14)
                Circle()
                    .stroke(LokiDesign.Palette.cyan.color, lineWidth: 2)
                    .frame(width: 14, height: 14)
            }

            if let label, !label.isEmpty {
                Text(label)
                    .font(.system(size: 10.5, weight: .semibold))
                    .foregroundColor(.white)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(Color.black.opacity(0.72), in: Capsule())
                    .lineLimit(1)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .onAppear {
            withAnimation(.easeOut(duration: 0.75)) {
                expanded.isOn = true
            }
        }
    }
}
