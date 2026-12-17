import CoreGraphics
import Foundation
import LokiOrbCore

/// Listen-only `CGEventTap` watching for Double-Esc (always) and deliberate human
/// takeover input (in Drive mode while LOKI is acting).
///
/// Never modifies or blocks events. Automatically re-enables itself if macOS
/// temporarily disables the tap on timeout.
final class KillSwitchTap {
    var onKillSwitch: (() -> Void)?
    var onUserTakeover: (() -> Void)?
    var agentBusy: () -> Bool = { false }
    var takeoverEnabled: () -> Bool = { false }

    private var arbiter = InputArbiter()
    private var tap: CFMachPort?
    private var source: CFRunLoopSource?

    private static let modifierMask: UInt64 = (
        CGEventFlags.maskAlphaShift.rawValue
            | CGEventFlags.maskShift.rawValue
            | CGEventFlags.maskControl.rawValue
            | CGEventFlags.maskAlternate.rawValue
            | CGEventFlags.maskCommand.rawValue
            | CGEventFlags.maskSecondaryFn.rawValue
    )

    private static let eventMask: CGEventMask = {
        let types: [CGEventType] = [
            .keyDown, .flagsChanged,
            .leftMouseDown, .rightMouseDown, .otherMouseDown,
            .mouseMoved, .leftMouseDragged, .rightMouseDragged, .scrollWheel,
        ]
        return types.reduce(CGEventMask(0)) { $0 | (CGEventMask(1) << $1.rawValue) }
    }()

    @discardableResult
    func start() -> Bool {
        guard tap == nil else { return true }
        let ref = Unmanaged.passUnretained(self).toOpaque()
        let callback: CGEventTapCallBack = { _, type, event, userInfo in
            guard let userInfo else { return Unmanaged.passUnretained(event) }
            let me = Unmanaged<KillSwitchTap>.fromOpaque(userInfo).takeUnretainedValue()
            if type == .tapDisabledByTimeout || type == .tapDisabledByUserInput {
                if let port = me.tap {
                    CGEvent.tapEnable(tap: port, enable: true)
                }
                return Unmanaged.passUnretained(event)
            }
            if let obs = KillSwitchTap.observe(type: type, event: event, time: ProcessInfo.processInfo.systemUptime) {
                let decision = me.arbiter.observe(
                    obs,
                    agentBusy: me.agentBusy(),
                    takeoverEnabled: me.takeoverEnabled()
                )
                switch decision {
                case .killAll:
                    DispatchQueue.main.async { [weak me] in me?.onKillSwitch?() }
                case .interrupt:
                    DispatchQueue.main.async { [weak me] in me?.onUserTakeover?() }
                case .ignore:
                    break
                }
            }
            return Unmanaged.passUnretained(event)
        }

        guard let port = CGEvent.tapCreate(
            tap: .cgSessionEventTap,
            place: .headInsertEventTap,
            options: .listenOnly,
            eventsOfInterest: Self.eventMask,
            callback: callback,
            userInfo: ref
        ) else {
            return false
        }

        tap = port
        source = CFMachPortCreateRunLoopSource(nil, port, 0)
        CFRunLoopAddSource(CFRunLoopGetMain(), source, .commonModes)
        CGEvent.tapEnable(tap: port, enable: true)
        return true
    }

    func stop() {
        if let port = tap {
            CGEvent.tapEnable(tap: port, enable: false)
        }
        if let src = source {
            CFRunLoopRemoveSource(CFRunLoopGetMain(), src, .commonModes)
        }
        tap = nil
        source = nil
        arbiter.reset()
    }

    private static func observe(type: CGEventType, event: CGEvent, time: TimeInterval) -> ObservedInput? {
        let kind: ObservedInput.Kind
        switch type {
        case .keyDown: kind = .keyDown
        case .flagsChanged: kind = .flagsChanged
        case .leftMouseDown, .rightMouseDown, .otherMouseDown: kind = .mouseDown
        case .mouseMoved: kind = .mouseMove
        case .leftMouseDragged, .rightMouseDragged: kind = .mouseDrag
        case .scrollWheel: kind = .scroll
        default: return nil
        }
        let code = kind == .keyDown ? UInt16(event.getIntegerValueField(.keyboardEventKeycode)) : nil
        let isMouse = (kind == .mouseDown || kind == .mouseMove || kind == .mouseDrag || kind == .scroll)
        let loc = isMouse ? event.location : nil
        let flags = kind == .flagsChanged ? (event.flags.rawValue & modifierMask) : nil
        return ObservedInput(
            kind: kind,
            keyCode: code,
            userData: event.getIntegerValueField(.eventSourceUserData),
            time: time,
            x: loc.map { Double($0.x) },
            y: loc.map { Double($0.y) },
            flags: flags
        )
    }

    deinit {
        stop()
    }
}
