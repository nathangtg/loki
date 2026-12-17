import CoreGraphics
import Foundation
import LokiOrbCore

/// Listen-only `CGEventTap` watching for Double-Esc to immediately halt LOKI.
///
/// Never modifies or blocks events. Automatically re-enables itself if macOS
/// temporarily disables the tap on timeout.
final class KillSwitchTap {
    var onKillSwitch: (() -> Void)?

    private var detector = KillSwitchDetector(window: 1.0)
    private var tap: CFMachPort?
    private var source: CFRunLoopSource?

    private static let eventMask: CGEventMask = CGEventMask(1) << CGEventType.keyDown.rawValue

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
            if type == .keyDown {
                let code = UInt16(event.getIntegerValueField(.keyboardEventKeycode))
                let tag = event.getIntegerValueField(.eventSourceUserData)
                let now = ProcessInfo.processInfo.systemUptime
                if me.detector.observeKeyDown(keyCode: code, userData: tag, at: now) {
                    DispatchQueue.main.async { [weak me] in
                        me?.onKillSwitch?()
                    }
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
        detector.reset()
    }

    deinit {
        stop()
    }
}
