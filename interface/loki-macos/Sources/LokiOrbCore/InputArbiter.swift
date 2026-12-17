import Foundation

/// How much pointer motion counts as the user taking over in Drive mode.
public enum PointerTolerance: String, CaseIterable, Codable, Sendable {
    case sensitive
    case standard
    case assistive

    public var moveThreshold: Int { self == .sensitive ? 2 : 3 }
    public var moveWindow: TimeInterval { self == .assistive ? 0.5 : 0.25 }
    public var minTravel: Double { self == .assistive ? 48.0 : 0.0 }
}

/// Reduced representation of a listen-only CGEvent for pure unit testing.
public struct ObservedInput: Equatable, Sendable {
    public enum Kind: String, Sendable {
        case keyDown
        case flagsChanged
        case mouseDown
        case mouseMove
        case mouseDrag
        case scroll
    }

    public var kind: Kind
    public var keyCode: UInt16?
    public var userData: Int64
    public var time: TimeInterval
    public var x: Double?
    public var y: Double?
    public var flags: UInt64?

    public init(
        kind: Kind,
        keyCode: UInt16? = nil,
        userData: Int64 = 0,
        time: TimeInterval,
        x: Double? = nil,
        y: Double? = nil,
        flags: UInt64? = nil
    ) {
        self.kind = kind
        self.keyCode = keyCode
        self.userData = userData
        self.time = time
        self.x = x
        self.y = y
        self.flags = flags
    }

    public var isLokiEvent: Bool { userData == KillSwitchDetector.lokiEventTag }
}

/// Human-priority input arbiter:
/// - Ignores LOKI-tagged events (`KillSwitchDetector.lokiEventTag`).
/// - Ignores unchanged `flagsChanged` events (remappers like Karabiner on app switch).
/// - Double-Esc within 1.0 s -> `.killAll` (always, in every mode).
/// - Deliberate user input while agent is busy & takeover enabled -> `.interrupt`.
public struct InputArbiter: Sendable {
    public enum Decision: Equatable, Sendable {
        case ignore
        case interrupt
        case killAll
    }

    public var killSwitch = KillSwitchDetector(window: 1.0)
    public var tolerance: PointerTolerance = .standard {
        didSet { moves.removeAll() }
    }
    private var moves: [(time: TimeInterval, x: Double?, y: Double?)] = []
    public private(set) var lastFlags: UInt64 = 0

    public init(tolerance: PointerTolerance = .standard) {
        self.tolerance = tolerance
    }

    public mutating func observe(
        _ input: ObservedInput,
        agentBusy: Bool,
        takeoverEnabled: Bool
    ) -> Decision {
        if input.isLokiEvent { return .ignore }

        if input.kind == .flagsChanged, let f = input.flags {
            let unchanged = (f == lastFlags)
            lastFlags = f
            if unchanged { return .ignore }
        }

        if input.kind == .keyDown, let code = input.keyCode, code == KillSwitchDetector.escapeKeyCode {
            if killSwitch.observeKeyDown(keyCode: code, userData: input.userData, at: input.time) {
                return .killAll
            }
            return (agentBusy && takeoverEnabled) ? .interrupt : .ignore
        }

        guard agentBusy && takeoverEnabled else { return .ignore }

        switch input.kind {
        case .keyDown, .mouseDown, .scroll, .mouseDrag, .flagsChanged:
            return .interrupt
        case .mouseMove:
            let window = tolerance.moveWindow
            moves = moves.filter { input.time - $0.time <= window } + [(input.time, input.x, input.y)]
            guard moves.count >= tolerance.moveThreshold else { return .ignore }
            if tolerance.minTravel > 0,
               let first = moves.first,
               let ax = first.x, let ay = first.y,
               let bx = input.x, let by = input.y
            {
                return hypot(bx - ax, by - ay) >= tolerance.minTravel ? .interrupt : .ignore
            }
            return .interrupt
        }
    }

    public mutating func reset() {
        killSwitch.reset()
        moves.removeAll()
    }
}
