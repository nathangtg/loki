import Foundation
import LokiOrbCore

func runCoreSafetyChecks() {
    // 1. KillSwitchDetector
    var ks = KillSwitchDetector(window: 1.0)
    check("killswitch: single Esc does not trigger", !ks.observeKeyDown(keyCode: 53, at: 10.0), "")
    check("killswitch: LOKI-tagged Esc is ignored", !ks.observeKeyDown(keyCode: 53, userData: KillSwitchDetector.lokiEventTag, at: 10.2), "")
    check("killswitch: second Esc within 1.0s triggers", ks.observeKeyDown(keyCode: 53, at: 10.5), "")
    check("killswitch: resets after trigger", !ks.observeKeyDown(keyCode: 53, at: 10.6), "")
    check("killswitch: Esc after window does not trigger", !ks.observeKeyDown(keyCode: 53, at: 12.0), "")

    // 2. InputArbiter
    var arbiter = InputArbiter(tolerance: .standard)
    let lokiClick = ObservedInput(kind: .mouseDown, userData: KillSwitchDetector.lokiEventTag, time: 1.0)
    check(
        "arbiter: ignores LOKI-tagged events",
        arbiter.observe(lokiClick, agentBusy: true, takeoverEnabled: true) == .ignore,
        ""
    )
    let unchangedFlags = ObservedInput(kind: .flagsChanged, time: 1.1, flags: 0)
    check(
        "arbiter: ignores unchanged Karabiner flagsChanged",
        arbiter.observe(unchangedFlags, agentBusy: true, takeoverEnabled: true) == .ignore,
        ""
    )
    let userClick = ObservedInput(kind: .mouseDown, time: 1.2)
    check(
        "arbiter: ignores takeover when takeoverEnabled is false (Background mode)",
        arbiter.observe(userClick, agentBusy: true, takeoverEnabled: false) == .ignore,
        ""
    )
    check(
        "arbiter: interrupts on user click in Drive mode",
        arbiter.observe(userClick, agentBusy: true, takeoverEnabled: true) == .interrupt,
        ""
    )
    // Assistive tolerance ignores small drift and interrupts on >= 48 pt travel
    var assistive = InputArbiter(tolerance: .assistive)
    _ = assistive.observe(ObservedInput(kind: .mouseMove, time: 1.0, x: 100, y: 100), agentBusy: true, takeoverEnabled: true)
    _ = assistive.observe(ObservedInput(kind: .mouseMove, time: 1.1, x: 105, y: 102), agentBusy: true, takeoverEnabled: true)
    check(
        "arbiter: assistive ignores small drift",
        assistive.observe(ObservedInput(kind: .mouseMove, time: 1.2, x: 110, y: 105), agentBusy: true, takeoverEnabled: true) == .ignore,
        ""
    )
    check(
        "arbiter: assistive triggers on deliberate travel >= 48pt",
        assistive.observe(ObservedInput(kind: .mouseMove, time: 1.3, x: 200, y: 100), agentBusy: true, takeoverEnabled: true) == .interrupt,
        ""
    )

    // 3. FrameMapping
    let (fw, fh) = FrameMapping.frameSize(widthPt: 1440, heightPt: 900, scale: 2.0, maxEdge: 1280)
    check("mapping: caps long edge at 1280", fw == 1280 && fh == 800, "got \(fw)x\(fh)")
    let secDisp = DisplayGeometry(id: 2, x: -1920, y: 0, widthPt: 1920, heightPt: 1080, scale: 2.0)
    let map = FrameMapping(shotW: 1280, shotH: 720, display: secDisp)
    let g = map.toGlobal(640, 360)
    let back = map.toShot(g.x, g.y)
    check("mapping: secondary display round-trip", back?.x == 640 && back?.y == 360, "got \(String(describing: back))")

    // 4. FrameGate
    var gate = FrameGate(threshold: 6)
    let zeros = [UInt8](repeating: 0, count: FrameGate.cols * FrameGate.rows)
    check("gate: first frame returns full rect", gate.feed(zeros, width: 1280, height: 800) == [0, 0, 1280, 800], "")
    check("gate: identical frame returns nil", gate.feed(zeros, width: 1280, height: 800) == nil, "")
    var edited = zeros
    edited[10 * FrameGate.cols + 20] = 50
    let rect = gate.feed(edited, width: 1280, height: 800)
    check("gate: changed cell produces non-empty changedRect", rect != nil && rect!.count == 4 && rect![2] > 0, "got \(String(describing: rect))")

    // 5. FrameHistory
    var hist = FrameHistory(staleMs: 1500)
    hist.record(seq: 1, ts: 10.0, changedRect: [0, 0, 1280, 800])
    hist.record(seq: 2, ts: 12.0, changedRect: [100, 100, 40, 40])
    check("history: fresh frame is not stale", !hist.isStale(seq: 1, now: 10.5, point: (110, 110)), "")
    check("history: old frame with nearby change is stale", hist.isStale(seq: 1, now: 12.1, point: (110, 110)), "")
    check("history: old frame with distant change is not stale", !hist.isStale(seq: 1, now: 12.1, point: (900, 600)), "")
}
