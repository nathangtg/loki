import AppKit
import SwiftUI

/// Native AppKit mouse handler that cleanly separates a click from a window drag.
///
/// SwiftUI `.onTapGesture` inside `NSHostingView` consumes `mouseDown`, which prevents
/// `NSWindow.isMovableByWindowBackground` from dragging a borderless `NSPanel`.
/// This view tracks a 4 pt threshold: releasing before the threshold runs `onClick`,
/// while dragging past it invokes `window.performDrag(with:)` so position memory
/// (`NSWindow.didMoveNotification`) works reliably.
struct WindowDragSurface: NSViewRepresentable {
    var onClick: (() -> Void)? = nil

    func makeNSView(context: Context) -> DragSurfaceView {
        let view = DragSurfaceView()
        view.onClick = onClick
        return view
    }

    func updateNSView(_ nsView: DragSurfaceView, context: Context) {
        nsView.onClick = onClick
    }
}

final class DragSurfaceView: NSView {
    var onClick: (() -> Void)?
    private static let dragThreshold: CGFloat = 4.0

    override var mouseDownCanMoveWindow: Bool { true }

    override func mouseDown(with event: NSEvent) {
        guard let window else {
            super.mouseDown(with: event)
            return
        }
        let startLocation = event.locationInWindow
        var didDrag = false

        while let next = window.nextEvent(matching: [.leftMouseDragged, .leftMouseUp]) {
            switch next.type {
            case .leftMouseDragged:
                let dx = next.locationInWindow.x - startLocation.x
                let dy = next.locationInWindow.y - startLocation.y
                if hypot(dx, dy) >= Self.dragThreshold {
                    didDrag = true
                    window.performDrag(with: event)
                    return
                }
            case .leftMouseUp:
                if !didDrag {
                    onClick?()
                }
                return
            default:
                break
            }
        }
    }
}
