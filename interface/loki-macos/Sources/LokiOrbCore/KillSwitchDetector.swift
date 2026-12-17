import Foundation

/// Pure state machine for the Double-Esc emergency kill switch.
///
/// Pressing Esc twice within `window` seconds triggers an immediate stop.
/// Events stamped with `lokiEventTag` (agent-synthesized input) are ignored.
public struct KillSwitchDetector: Sendable {
    public static let escapeKeyCode: UInt16 = 53
    /// User-data tag stamped on CGEvents posted by LOKI so the tap ignores them.
    public static let lokiEventTag: Int64 = 0x4C4F4B49 // 'LOKI'

    public let window: TimeInterval
    public private(set) var lastEscapeTime: TimeInterval?

    public init(window: TimeInterval = 1.0) {
        self.window = window
    }

    /// Feed a key-down event. Returns `true` when Double-Esc triggers.
    public mutating func observeKeyDown(keyCode: UInt16, userData: Int64 = 0, at time: TimeInterval) -> Bool {
        guard userData != Self.lokiEventTag else { return false }
        guard keyCode == Self.escapeKeyCode else { return false }
        if let last = lastEscapeTime, time >= last, (time - last) <= window {
            lastEscapeTime = nil
            return true
        }
        lastEscapeTime = time
        return false
    }

    public mutating func reset() {
        lastEscapeTime = nil
    }
}
