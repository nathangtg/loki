import CoreGraphics
import Foundation
import LokiOrbCore

struct WindowEntryDTO: Encodable {
    let windowID: Int
    let ownerPID: Int32
    let ownerName: String
    let layer: Int
    let x: Double
    let y: Double
    let width: Double
    let height: Double
    let alpha: Double

    enum CodingKeys: String, CodingKey {
        case windowID = "window_id"
        case ownerPID = "owner_pid"
        case ownerName = "owner_name"
        case layer
        case x
        case y
        case width
        case height
        case alpha
    }
}

struct InputPostResult: Encodable {
    let ok: Bool
    let via: String
    let message: String
    let error: String
}

final class InputEngine {
    // WindowServer fields required so AppKit routes CGEventPostToPid mouse events without moving cursor.
    private static let fieldWindowUnderPointer = CGEventField(rawValue: 91)!
    private static let fieldWindowThatCanHandle = CGEventField(rawValue: 92)!
    private static let unicodeChunkLen = 20

    private let source: CGEventSource?
    private var heldKeys: [CGKeyCode] = []
    private var mouseDown = false
    private var pressedAt: CGPoint?
    private var heldTargetPID: pid_t?

    init() {
        let src = CGEventSource(stateID: .privateState)
        src?.userData = KillSwitchDetector.lokiEventTag
        src?.localEventsSuppressionInterval = 0.0
        self.source = src
    }

    func listOnScreenWindows() -> [WindowEntryDTO] {
        let opts: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
        guard let raw = CGWindowListCopyWindowInfo(opts, kCGNullWindowID) as? [[String: Any]] else {
            return []
        }
        return raw.map { w in
            let bounds = w[kCGWindowBounds as String] as? [String: Any] ?? [:]
            return WindowEntryDTO(
                windowID: (w[kCGWindowNumber as String] as? NSNumber)?.intValue ?? 0,
                ownerPID: (w[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value ?? 0,
                ownerName: w[kCGWindowOwnerName as String] as? String ?? "",
                layer: (w[kCGWindowLayer as String] as? NSNumber)?.intValue ?? 0,
                x: (bounds["X"] as? NSNumber)?.doubleValue ?? 0.0,
                y: (bounds["Y"] as? NSNumber)?.doubleValue ?? 0.0,
                width: (bounds["Width"] as? NSNumber)?.doubleValue ?? 0.0,
                height: (bounds["Height"] as? NSNumber)?.doubleValue ?? 0.0,
                alpha: (w[kCGWindowAlpha as String] as? NSNumber)?.doubleValue ?? 1.0
            )
        }
    }

    /// Looks up live `kCGWindowBounds` for `windowID` so clicks can compensate for window movement
    /// or abort cleanly if the window resized since capture.
    private func liveWindowBounds(for windowID: Int64) -> CGRect? {
        let opts: CGWindowListOption = [.optionIncludingWindow]
        guard let list = CGWindowListCopyWindowInfo(opts, CGWindowID(windowID)) as? [[String: Any]],
            let info = list.first,
            let bounds = info[kCGWindowBounds as String] as? [String: Any]
        else { return nil }
        return CGRect(
            x: (bounds["X"] as? NSNumber)?.doubleValue ?? 0,
            y: (bounds["Y"] as? NSNumber)?.doubleValue ?? 0,
            width: (bounds["Width"] as? NSNumber)?.doubleValue ?? 0,
            height: (bounds["Height"] as? NSNumber)?.doubleValue ?? 0
        )
    }

    func click(
        x: Double,
        y: Double,
        targetPID: pid_t?,
        windowID: Int64?,
        mode: String,
        clickCount: Int,
        captureBounds: CGRect? = nil
    ) -> InputPostResult {
        var clickX = x
        var clickY = y
        if let wid = windowID, let captured = captureBounds, let live = liveWindowBounds(for: wid) {
            if abs(live.width - captured.width) > 4.0 || abs(live.height - captured.height) > 4.0 {
                return InputPostResult(
                    ok: false,
                    via: "none",
                    message: "",
                    error: "window_resized: re-observe before clicking"
                )
            }
            clickX += Double(live.minX - captured.minX)
            clickY += Double(live.minY - captured.minY)
        }
        let point = CGPoint(x: clickX, y: clickY)
        let isBackground = (mode == "background")
        var via = "hid-events"

        mouseDown = true
        pressedAt = point
        heldTargetPID = isBackground ? targetPID : nil
        defer {
            mouseDown = false
            pressedAt = nil
        }

        for state in 1...max(1, clickCount) {
            guard let down = CGEvent(
                mouseEventSource: source,
                mouseType: .leftMouseDown,
                mouseCursorPosition: point,
                mouseButton: .left
            ),
                let up = CGEvent(
                    mouseEventSource: source,
                    mouseType: .leftMouseUp,
                    mouseCursorPosition: point,
                    mouseButton: .left
                )
            else {
                _ = releaseAll()
                return InputPostResult(ok: false, via: "none", message: "", error: "Could not create mouse CGEvent")
            }

            for ev in [down, up] {
                ev.setIntegerValueField(.mouseEventClickState, value: Int64(state))
                if let wid = windowID {
                    ev.setIntegerValueField(Self.fieldWindowUnderPointer, value: wid)
                    ev.setIntegerValueField(Self.fieldWindowThatCanHandle, value: wid)
                }
                tag(ev)
            }
            via = deliver(down, targetPID: targetPID, isBackground: isBackground)
            Thread.sleep(forTimeInterval: 0.01)
            _ = deliver(up, targetPID: targetPID, isBackground: isBackground)
        }
        return InputPostResult(ok: true, via: via, message: "Clicked (\(Int(clickX)),\(Int(clickY))) via \(via)", error: "")
    }

    func typeText(_ text: String, targetPID: pid_t?, mode: String) -> InputPostResult {
        guard !text.isEmpty else {
            return InputPostResult(ok: false, via: "none", message: "", error: "Empty text")
        }
        let isBackground = (mode == "background")
        var via = "hid-events"
        let utf16 = Array(text.utf16)

        var idx = 0
        while idx < utf16.count {
            let end = min(idx + Self.unicodeChunkLen, utf16.count)
            var chunk = Array(utf16[idx..<end])
            for isDown in [true, false] {
                guard let ev = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: isDown) else {
                    _ = releaseAll()
                    return InputPostResult(ok: false, via: "none", message: "", error: "Could not create unicode CGEvent")
                }
                chunk.withUnsafeMutableBufferPointer { buf in
                    ev.keyboardSetUnicodeString(stringLength: buf.count, unicodeString: buf.baseAddress!)
                }
                tag(ev, flags: [])
                via = deliver(ev, targetPID: targetPID, isBackground: isBackground)
            }
            Thread.sleep(forTimeInterval: 0.005)
            idx = end
        }
        return InputPostResult(ok: true, via: via, message: "Typed \(text.count) chars via \(via)", error: "")
    }

    func keyCombo(keycode: CGKeyCode, flags: UInt64, targetPID: pid_t?, mode: String, label: String) -> InputPostResult {
        let isBackground = (mode == "background")
        let cgFlags = CGEventFlags(rawValue: flags)

        heldKeys.append(keycode)
        heldTargetPID = isBackground ? targetPID : nil
        defer {
            if let pos = heldKeys.firstIndex(of: keycode) {
                heldKeys.remove(at: pos)
            }
        }

        guard let down = CGEvent(keyboardEventSource: source, virtualKey: keycode, keyDown: true),
            let up = CGEvent(keyboardEventSource: source, virtualKey: keycode, keyDown: false)
        else {
            _ = releaseAll()
            return InputPostResult(ok: false, via: "none", message: "", error: "Could not create key CGEvent for '\(label)'")
        }
        tag(down, flags: cgFlags)
        tag(up, flags: cgFlags)
        let via = deliver(down, targetPID: targetPID, isBackground: isBackground)
        Thread.sleep(forTimeInterval: 0.01)
        _ = deliver(up, targetPID: targetPID, isBackground: isBackground)
        return InputPostResult(ok: true, via: via, message: "Pressed \(label) via \(via)", error: "")
    }

    func scroll(dy: Int32, dx: Int32, x: Double?, y: Double?, targetPID: pid_t?, mode: String) -> InputPostResult {
        let isBackground = (mode == "background")
        guard let ev = CGEvent(
            scrollWheelEvent2Source: source,
            units: .line,
            wheelCount: 2,
            wheel1: dy,
            wheel2: dx,
            wheel3: 0
        ) else {
            return InputPostResult(ok: false, via: "none", message: "", error: "Could not create scroll CGEvent")
        }
        if let x, let y {
            ev.location = CGPoint(x: x, y: y)
        }
        tag(ev)
        let via = deliver(ev, targetPID: targetPID, isBackground: isBackground)
        return InputPostResult(ok: true, via: via, message: "Scrolled dy=\(dy) via \(via)", error: "")
    }

    func releaseAll() -> Int {
        var released = 0
        let pid = heldTargetPID
        let isBackground = (pid != nil)
        if mouseDown {
            let pt = pressedAt ?? .zero
            if let up = CGEvent(mouseEventSource: source, mouseType: .leftMouseUp, mouseCursorPosition: pt, mouseButton: .left) {
                tag(up)
                _ = deliver(up, targetPID: pid, isBackground: isBackground)
            }
            released += 1
        }
        for code in heldKeys {
            if let up = CGEvent(keyboardEventSource: source, virtualKey: code, keyDown: false) {
                tag(up, flags: [])
                _ = deliver(up, targetPID: pid, isBackground: isBackground)
            }
            released += 1
        }
        heldKeys.removeAll()
        mouseDown = false
        pressedAt = nil
        heldTargetPID = nil
        return released
    }

    private func tag(_ ev: CGEvent, flags: CGEventFlags? = nil) {
        ev.setIntegerValueField(.eventSourceUserData, value: KillSwitchDetector.lokiEventTag)
        if let flags {
            ev.flags = flags
        }
    }

    private func deliver(_ ev: CGEvent, targetPID: pid_t?, isBackground: Bool) -> String {
        if isBackground, let pid = targetPID, pid > 0 {
            ev.postToPid(pid)
            return "pid-events"
        }
        ev.post(tap: .cghidEventTap)
        return "hid-events"
    }
}
