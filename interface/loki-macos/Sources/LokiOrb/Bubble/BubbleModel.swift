import Foundation
import SwiftUI

/// Why an active run was stopped. Shown in the `Stopped` summary state.
enum StopReason: Equatable {
    case stopButton
    case escape
    case userTookOver

    var title: String {
        switch self {
        case .stopButton: return "Stop button"
        case .escape: return "Esc"
        case .userTookOver: return "User took over"
        }
    }
}

/// Non-color shape cue paired with each assistant phase for accessibility.
enum BubbleShapeVariant: Equatable {
    case circle
    case dashedRing
    case hexagon
    case roundedSquare
}

/// What the assistant is doing right now. This is the single source of truth the bubble,
/// captions and header all derive from.
enum AssistantPhase: Equatable {
    case idle
    case listening
    /// Grace Window after a wake-triggered command: about to send, cancellable.
    case confirming
    case thinking
    case executing
    case responding
    case awaitingReply
    case needsApproval
    case stopped(StopReason)
    case completed
    case error

    var title: String {
        switch self {
        case .idle: return "Ready"
        case .listening: return "Listening"
        case .confirming: return "Confirm"
        case .thinking: return "Thinking"
        case .executing: return "Working"
        case .responding: return "Responding"
        case .awaitingReply: return "Waiting for your reply"
        case .needsApproval: return "Needs approval"
        case .stopped: return "Stopped"
        case .completed: return "Done"
        case .error: return "Something went wrong"
        }
    }

    /// A glyph per state so the state is never communicated by color alone.
    var symbol: String {
        switch self {
        case .idle: return "circle.dotted"
        case .listening: return "waveform"
        case .confirming: return "timer"
        case .thinking: return "ellipsis"
        case .executing: return "bolt.fill"
        case .responding: return "sparkles"
        case .awaitingReply: return "bubble.left"
        case .needsApproval: return "exclamationmark.shield.fill"
        case .stopped: return "stop.circle.fill"
        case .completed: return "checkmark"
        case .error: return "exclamationmark.triangle"
        }
    }

    /// Shape outline cue so state never relies on hue alone.
    var shapeVariant: BubbleShapeVariant {
        switch self {
        case .needsApproval: return .dashedRing
        case .stopped: return .roundedSquare
        case .error: return .hexagon
        default: return .circle
        }
    }

    /// Dominant hue, used for subtle UI tinting (card ambience, status glyphs).
    var tint: LokiRGB {
        switch self {
        case .idle: return LokiDesign.Palette.indigo
        case .listening: return LokiDesign.Palette.cyan
        case .confirming: return LokiDesign.Palette.paleBlue
        case .thinking: return LokiDesign.Palette.violet
        case .executing: return LokiDesign.Palette.cyan
        case .responding: return LokiDesign.Palette.electricBlue
        case .awaitingReply: return LokiDesign.Palette.cyan
        case .needsApproval: return LokiDesign.Palette.amber
        case .stopped: return LokiDesign.Palette.ember
        case .completed: return LokiDesign.Palette.mint
        case .error: return LokiDesign.Palette.ember
        }
    }

    /// Frame interval for the bubble's timeline. Quiet states render at a low rate.
    var renderInterval: TimeInterval {
        switch self {
        case .idle, .error, .stopped: return LokiDesign.Bubble.idleInterval
        case .awaitingReply, .needsApproval: return 1.0 / 30.0
        default: return LokiDesign.Bubble.activeInterval
        }
    }
}

/// Real-time level meter shared between audio sources and the bubble renderer.
///
/// Deliberately *not* observable: the level changes 40-60 times per second and publishing it would
/// invalidate SwiftUI views. The renderer polls `sample(at:)` once per drawn frame instead. All
/// access happens on the main thread.
final class AudioMeter {
    private var target: Double = 0
    private var shown: Double = 0
    private var lastSampleTime: TimeInterval = 0

    func push(_ level: CGFloat) {
        target = min(1, max(0, Double(level)))
    }

    func reset() {
        target = 0
    }

    /// Returns the display level, eased toward the latest pushed value (fast attack, slower release)
    /// so discrete audio buffers read as continuous motion at any frame rate.
    func sample(at time: TimeInterval) -> Double {
        let dt = lastSampleTime == 0 ? 1.0 / 60.0 : min(0.1, max(0, time - lastSampleTime))
        lastSampleTime = time
        let rate = target > shown ? 24.0 : 7.0
        shown += (target - shown) * (1 - exp(-rate * dt))
        if shown < 0.001 && target == 0 { shown = 0 }
        return shown
    }
}

/// Observable state for the bubble only. Keeping it separate from `LokiController` means streaming
/// text and conversation updates never re-render the bubble, and vice versa.
@MainActor
final class BubbleModel: ObservableObject {
    @Published var phase: AssistantPhase = .idle
    /// Transient 0...1 swell used for immediate tactile feedback (expand, tap).
    @Published private(set) var emphasis: Double = 0
    /// Start of the most recent completion burst (seconds since reference date).
    @Published private(set) var burstStart: TimeInterval?
    /// False while the panel is occluded or the display is asleep, so the timeline can stop drawing.
    @Published var isRendering: Bool = true
    /// True while the pointer is over the bubble; keeps the idle timeline alive so it responds to hover.
    @Published var isHovering: Bool = false
    /// True while the wake-word listener is armed. The bubble shows a dot when idle.
    @Published var wakeListenerArmed: Bool = false

    let meter = AudioMeter()
    private var emphasisTask: Task<Void, Never>?

    func kick() {
        emphasisTask?.cancel()
        withAnimation(.spring(response: 0.22, dampingFraction: 0.62)) { emphasis = 1 }
        emphasisTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 220_000_000)
            guard !Task.isCancelled else { return }
            withAnimation(.easeOut(duration: 0.7)) { self?.emphasis = 0 }
        }
    }

    func celebrate() {
        burstStart = Date().timeIntervalSinceReferenceDate
    }

    deinit {
        emphasisTask?.cancel()
    }
}
