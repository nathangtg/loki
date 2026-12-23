import AppKit
import ApplicationServices
import CoreGraphics
import Foundation
import LokiOrbCore

struct AXNodeDTO: Encodable {
    let locator: String
    let role: String
    let label: String
    let container: String?
    let layer: String?
    let dialogText: String?
    let identifier: String?
    let centerX: Int?
    let centerY: Int?
    let x: Int?
    let y: Int?
    let width: Int?
    let height: Int?
    let enabled: Bool
    let interactable: Bool

    enum CodingKeys: String, CodingKey {
        case locator
        case role
        case label
        case container
        case layer
        case dialogText = "dialog_text"
        case identifier
        case centerX = "center_x"
        case centerY = "center_y"
        case x
        case y
        case width
        case height
        case enabled
        case interactable
    }
}

struct AXSnapshotResult: Encodable {
    let pid: Int32
    let gen: UInt64
    let nodeCount: Int
    let nodes: [AXNodeDTO]

    enum CodingKeys: String, CodingKey {
        case pid
        case gen
        case nodeCount = "node_count"
        case nodes
    }
}

struct AXVerifyResult: Encodable {
    let fresh: Bool
    let reason: String?
}

struct AXActionResult: Encodable {
    let ok: Bool
    let action: String?
    let error: String?
}

struct AXHitTestSnapResult: Encodable {
    let snapped: Bool
    let x: Double
    let y: Double
    let role: String?
    let label: String?
    let distancePt: Double
    let pid: Int32?

    enum CodingKeys: String, CodingKey {
        case snapped
        case x
        case y
        case role
        case label
        case distancePt = "distance_pt"
        case pid
    }
}

private struct CachedElement {
    let ref: AXUIElement
    let role: String
    let enabled: Bool
    let position: CGPoint?
    let size: CGSize?
}

private final class RawNode {
    let ref: AXUIElement
    let role: String
    let title: String
    let description: String
    let value: String
    let identifier: String
    let subrole: String
    let enabled: Bool
    let focused: Bool
    let position: CGPoint?
    let size: CGSize?
    let isSecure: Bool
    var children: [RawNode] = []
    var locatorSegment = ""
    var locatorPath = ""

    var label: String {
        let val = isSecure ? "" : value
        if !title.isEmpty { return title }
        if !description.isEmpty { return description }
        return val
    }

    init(
        ref: AXUIElement,
        role: String,
        title: String,
        description: String,
        value: String,
        identifier: String,
        subrole: String,
        enabled: Bool,
        focused: Bool,
        position: CGPoint?,
        size: CGSize?,
        isSecure: Bool
    ) {
        self.ref = ref
        self.role = role
        self.title = title
        self.description = description
        self.value = value
        self.identifier = identifier
        self.subrole = subrole
        self.enabled = enabled
        self.focused = focused
        self.position = position
        self.size = size
        self.isSecure = isSecure
    }
}

final class AXEngine {
    private static let nodeAttributes: CFArray = [
        kAXRoleAttribute,
        kAXTitleAttribute,
        kAXDescriptionAttribute,
        kAXValueAttribute,
        kAXIdentifierAttribute,
        kAXRoleDescriptionAttribute,
        kAXSubroleAttribute,
        kAXEnabledAttribute,
        kAXFocusedAttribute,
        kAXPositionAttribute,
        kAXSizeAttribute,
        kAXChildrenAttribute,
    ] as CFArray

    private static let verifyAttributes: CFArray = [
        kAXRoleAttribute,
        kAXEnabledAttribute,
        kAXPositionAttribute,
        kAXSizeAttribute,
    ] as CFArray

    private var cache: [String: CachedElement] = [:]
    private var generation: UInt64 = 0
    private var manualAXPIDs: Set<Int32> = []

    func clearCache() {
        autoreleasepool {
            generation &+= 1
            cache.removeAll(keepingCapacity: false)
        }
    }

    func resolveFrontmostTargetPID() -> Int32? {
        if let front = NSWorkspace.shared.frontmostApplication {
            let pid = front.processIdentifier
            if !AXLocatorLogic.isLokiApp(bundleID: front.bundleIdentifier, name: front.localizedName, pid: pid) {
                return pid
            }
        }

        let opts: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
        if let rawList = CGWindowListCopyWindowInfo(opts, kCGNullWindowID) as? [[String: Any]] {
            for info in rawList {
                let layer = (info[kCGWindowLayer as String] as? NSNumber)?.intValue ?? 99
                let alpha = (info[kCGWindowAlpha as String] as? NSNumber)?.doubleValue ?? 1.0
                let bounds = info[kCGWindowBounds as String] as? [String: Any] ?? [:]
                let width = (bounds["Width"] as? NSNumber)?.doubleValue ?? 0
                let height = (bounds["Height"] as? NSNumber)?.doubleValue ?? 0
                guard layer == 0, alpha > 0, width > 0, height > 0 else { continue }
                let owner = (info[kCGWindowOwnerName as String] as? String ?? "")
                    .trimmingCharacters(in: .whitespacesAndNewlines)
                    .lowercased()
                let pid = (info[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value ?? 0
                if AXLocatorLogic.systemOverlayOwners.contains(owner) || pid == getpid() {
                    continue
                }
                if pid > 0 { return pid }
            }
        }

        return NSWorkspace.shared.frontmostApplication?.processIdentifier
    }

    func focusedBrowserPID(bundleIDs: Set<String>) -> Int32? {
        guard AXIsProcessTrusted(),
            let app = NSWorkspace.shared.frontmostApplication,
            let bundleID = app.bundleIdentifier,
            bundleIDs.contains(bundleID)
        else { return nil }
        let pid = app.processIdentifier
        guard pid > 0 else { return nil }
        let element = AXUIElementCreateApplication(pid)
        guard AXUIElementSetMessagingTimeout(element, 0.2) == .success else { return nil }
        var windowRef: CFTypeRef?
        let err = AXUIElementCopyAttributeValue(element, kAXFocusedWindowAttribute as CFString, &windowRef)
        return (err == .success && windowRef != nil && app.isActive) ? pid : nil
    }

    func findAppPID(name: String) -> Int32? {
        let target = name.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !target.isEmpty else { return nil }
        let stripped = target.hasSuffix(".app") ? String(target.dropLast(4)) : target
        let ws = NSWorkspace.shared
        if let front = ws.frontmostApplication,
            (front.localizedName ?? "").lowercased() == stripped
        {
            return front.processIdentifier
        }
        let apps = ws.runningApplications
        if let exact = apps.first(where: { ($0.localizedName ?? "").lowercased() == stripped }) {
            return exact.processIdentifier
        }
        if let fuzzy = apps.first(where: {
            let n = ($0.localizedName ?? "").lowercased()
            let b = ($0.bundleIdentifier ?? "").lowercased()
            return n.contains(stripped) || b.hasSuffix(".\(stripped)")
        }) {
            return fuzzy.processIdentifier
        }
        return nil
    }

    func activatePID(_ pid: Int32, waitTimeout: Double = 0.5) -> Bool {
        guard pid > 0, let app = NSRunningApplication(processIdentifier: pid) else { return false }
        if !app.isActive {
            app.activate(options: [.activateIgnoringOtherApps])
        }
        let axApp = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(axApp, 0.12)
        if let win = copyWindowToRaise(from: axApp) {
            AXUIElementPerformAction(win, kAXRaiseAction as CFString)
        }
        guard waitTimeout > 0 else { return true }
        let deadline = ProcessInfo.processInfo.systemUptime + waitTimeout
        while ProcessInfo.processInfo.systemUptime < deadline {
            if app.isActive { return true }
            Thread.sleep(forTimeInterval: 0.03)
        }
        return app.isActive
    }

    func activateApp(name: String, waitTimeout: Double = 0.0) -> Int32? {
        let target = name.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let stripped = target.hasSuffix(".app") ? String(target.dropLast(4)) : target
        if let front = NSWorkspace.shared.frontmostApplication,
            (front.localizedName ?? "").lowercased() == stripped
        {
            return front.processIdentifier
        }
        if let existing = findAppPID(name: name) {
            _ = activatePID(existing, waitTimeout: max(waitTimeout, 0.25))
            return existing
        }
        // Native launch without spawning `osascript`.
        let ws = NSWorkspace.shared
        let candidates = [
            URL(fileURLWithPath: "/Applications/\(name).app"),
            URL(fileURLWithPath: "/System/Applications/\(name).app"),
            URL(fileURLWithPath: "/System/Applications/Utilities/\(name).app"),
        ]
        if let url = candidates.first(where: { FileManager.default.fileExists(atPath: $0.path) }) {
            let sem = DispatchSemaphore(value: 0)
            var launchedPID: Int32?
            let config = NSWorkspace.OpenConfiguration()
            config.activates = true
            ws.openApplication(at: url, configuration: config) { app, _ in
                launchedPID = app?.processIdentifier
                sem.signal()
            }
            _ = sem.wait(timeout: .now() + max(waitTimeout, 1.5))
            if let launchedPID { return launchedPID }
        }
        return findAppPID(name: name)
    }

    func snapshot(
        pid requestedPID: Int32?,
        maxDepth: Int = 22,
        pruneMenus: Bool = true,
        nodeBudget: Int = 1500
    ) -> AXSnapshotResult? {
        guard AXIsProcessTrusted() else { return nil }
        return autoreleasepool {
            guard let pid = requestedPID ?? resolveFrontmostTargetPID() else { return nil }
            let axApp = AXUIElementCreateApplication(pid)
            AXUIElementSetMessagingTimeout(axApp, 0.12)

            if !manualAXPIDs.contains(pid) {
                let rc = AXUIElementSetAttributeValue(axApp, "AXManualAccessibility" as CFString, kCFBooleanTrue)
                _ = AXUIElementSetAttributeValue(axApp, "AXEnhancedUserInterface" as CFString, kCFBooleanTrue)
                manualAXPIDs.insert(pid)
                if rc == .success {
                    Thread.sleep(forTimeInterval: 0.06)
                }
            }

            var remaining = max(0, nodeBudget)
            var visited = 0
            guard let root = buildNode(
                axApp,
                depth: 0,
                maxDepth: maxDepth,
                pruneMenus: pruneMenus,
                remaining: &remaining,
                visited: &visited
            ) else {
                return nil
            }

            let rootLabel = AXLocatorLogic.sanitizeSegment(
                !root.title.isEmpty ? root.title : (!root.description.isEmpty ? root.description : "root")
            )
            root.locatorSegment = "\(root.role)[\(rootLabel)]"
            root.locatorPath = root.locatorSegment

            var newCache: [String: CachedElement] = [:]
            newCache.reserveCapacity(visited)
            var dtos: [AXNodeDTO] = []
            dtos.reserveCapacity(visited)

            // Single top-down pass assigns locators, fills cache, and computes container + layer.
            assignAndCollect(
                node: root,
                parentContainers: [],
                activeLayer: nil,
                activeDialogText: nil,
                cache: &newCache,
                dtos: &dtos
            )

            generation &+= 1
            cache = newCache
            return AXSnapshotResult(pid: pid, gen: generation, nodeCount: visited, nodes: dtos)
        }
    }

    /// Native z-order hit-test using `AXUIElementCopyElementAtPosition`.
    /// Snaps a predicted Quartz global point `(x, y)` to the exact center of an interactable
    /// element under (or just adjacent to) that coordinate, falling back to `(x, y)` if none matches.
    func hitTestSnap(
        x: Double,
        y: Double,
        pid: Int32? = nil,
        maxSnapPt: Double = 24.0
    ) -> AXHitTestSnapResult {
        guard AXIsProcessTrusted() else {
            return AXHitTestSnapResult(snapped: false, x: x, y: y, role: nil, label: nil, distancePt: 0, pid: pid)
        }
        return autoreleasepool {
            let root: AXUIElement = pid.map { AXUIElementCreateApplication($0) } ?? AXUIElementCreateSystemWide()
            AXUIElementSetMessagingTimeout(root, 0.12)

            let offset = min(6.0, max(2.0, maxSnapPt * 0.25))
            let probes: [(Double, Double)] = [
                (x, y),
                (x - offset, y),
                (x + offset, y),
                (x, y - offset),
                (x, y + offset),
            ]

            for (px, py) in probes {
                var hitRef: AXUIElement?
                let err = AXUIElementCopyElementAtPosition(root, Float(px), Float(py), &hitRef)
                guard err == .success, let hit = hitRef else { continue }
                if let snapped = findInteractableSnap(startingAt: hit, originX: x, originY: y, maxSnapPt: maxSnapPt) {
                    return snapped
                }
            }
            return AXHitTestSnapResult(snapped: false, x: x, y: y, role: nil, label: nil, distancePt: 0, pid: pid)
        }
    }

    private func findInteractableSnap(
        startingAt start: AXUIElement,
        originX: Double,
        originY: Double,
        maxSnapPt: Double
    ) -> AXHitTestSnapResult? {
        var current: AXUIElement? = start
        for _ in 0..<4 {
            guard let el = current else { break }
            var valuesRef: CFArray?
            let err = AXUIElementCopyMultipleAttributeValues(el, Self.verifyAttributes, [], &valuesRef)
            if err == .success, let values = valuesRef as? [AnyObject], values.count == 4,
                let role = nonErrorString(values[0]),
                AXLocatorLogic.isInteractable(role: role),
                (nonErrorBool(values[1]) ?? true),
                let pos = extractPoint(values[2]),
                let size = extractSize(values[3])
            {
                let cx = Double(pos.x + size.width / 2.0)
                let cy = Double(pos.y + size.height / 2.0)
                let dist = hypot(cx - originX, cy - originY)
                if dist <= maxSnapPt {
                    var titleRef: CFTypeRef?
                    var descRef: CFTypeRef?
                    _ = AXUIElementCopyAttributeValue(el, kAXTitleAttribute as CFString, &titleRef)
                    _ = AXUIElementCopyAttributeValue(el, kAXDescriptionAttribute as CFString, &descRef)
                    let label = (titleRef as? String).flatMap { $0.isEmpty ? nil : $0 }
                        ?? (descRef as? String).flatMap { $0.isEmpty ? nil : $0 }
                    var ownerPID: pid_t = 0
                    AXUIElementGetPid(el, &ownerPID)
                    return AXHitTestSnapResult(
                        snapped: true,
                        x: (cx * 10.0).rounded() / 10.0,
                        y: (cy * 10.0).rounded() / 10.0,
                        role: role,
                        label: label,
                        distancePt: (dist * 10.0).rounded() / 10.0,
                        pid: ownerPID > 0 ? ownerPID : nil
                    )
                }
            }
            var parentRef: CFTypeRef?
            if AXUIElementCopyAttributeValue(el, kAXParentAttribute as CFString, &parentRef) == .success,
                let parent = parentRef
            {
                current = (parent as! AXUIElement)
            } else {
                break
            }
        }
        return nil
    }

    func verifyFresh(locator: String, tolerancePt: Double = 2.0) -> AXVerifyResult {
        guard let cached = cache[locator] else {
            return AXVerifyResult(fresh: false, reason: "element not in cache")
        }
        return autoreleasepool {
            var valuesRef: CFArray?
            let err = AXUIElementCopyMultipleAttributeValues(
                cached.ref, Self.verifyAttributes, [], &valuesRef
            )
            guard err == .success, let values = valuesRef as? [AnyObject], values.count == 4 else {
                return AXVerifyResult(fresh: false, reason: "element gone")
            }
            guard let liveRole = nonErrorString(values[0]), !liveRole.isEmpty else {
                return AXVerifyResult(fresh: false, reason: "element gone")
            }
            if liveRole != cached.role {
                return AXVerifyResult(fresh: false, reason: "role changed (\(cached.role) -> \(liveRole))")
            }
            if let liveEnabled = nonErrorBool(values[1]), !liveEnabled {
                return AXVerifyResult(fresh: false, reason: "element disabled")
            }
            if let cachedPos = cached.position, let livePos = extractPoint(values[2]) {
                if abs(livePos.x - cachedPos.x) > tolerancePt || abs(livePos.y - cachedPos.y) > tolerancePt {
                    return AXVerifyResult(fresh: false, reason: "position moved")
                }
            }
            if let cachedSize = cached.size, let liveSize = extractSize(values[3]) {
                if abs(liveSize.width - cachedSize.width) > tolerancePt
                    || abs(liveSize.height - cachedSize.height) > tolerancePt
                {
                    return AXVerifyResult(fresh: false, reason: "size changed")
                }
            }
            return AXVerifyResult(fresh: true, reason: nil)
        }
    }

    func performAction(locator: String, actions: [String]) -> AXActionResult {
        guard let cached = cache[locator] else {
            return AXActionResult(ok: false, action: nil, error: "element not in cache")
        }
        return autoreleasepool {
            for action in actions {
                let err = AXUIElementPerformAction(cached.ref, action as CFString)
                if err == .success {
                    clearCache()
                    return AXActionResult(ok: true, action: action, error: nil)
                }
            }
            return AXActionResult(ok: false, action: nil, error: "no AX action succeeded")
        }
    }

    func setValue(locator: String, value: String, focus: Bool) -> AXActionResult {
        guard let cached = cache[locator] else {
            return AXActionResult(ok: false, action: nil, error: "element not in cache")
        }
        return autoreleasepool {
            if focus {
                _ = AXUIElementSetAttributeValue(cached.ref, kAXFocusedAttribute as CFString, kCFBooleanTrue)
            }
            let err = AXUIElementSetAttributeValue(cached.ref, kAXValueAttribute as CFString, value as CFString)
            if err == .success {
                clearCache()
                return AXActionResult(ok: true, action: "AXSetValue", error: nil)
            }
            return AXActionResult(ok: false, action: nil, error: "AXSetValue failed (\(err.rawValue))")
        }
    }

    // MARK: - Private Tree Helpers

    private func buildNode(
        _ element: AXUIElement,
        depth: Int,
        maxDepth: Int,
        pruneMenus: Bool,
        remaining: inout Int,
        visited: inout Int
    ) -> RawNode? {
        guard depth <= maxDepth, remaining > 0 else { return nil }

        var valuesRef: CFArray?
        let batchErr = AXUIElementCopyMultipleAttributeValues(element, Self.nodeAttributes, [], &valuesRef)
        guard batchErr == .success, let values = valuesRef as? [AnyObject], values.count == 12 else {
            return nil
        }

        guard let role = nonErrorString(values[0]), !role.isEmpty else { return nil }
        let title = nonErrorString(values[1]) ?? ""
        let desc = nonErrorString(values[2]) ?? ""
        let rawValue = nonErrorString(values[3]) ?? ""
        let identifier = nonErrorString(values[4]) ?? ""
        let subrole = nonErrorString(values[6]) ?? ""
        let enabled = nonErrorBool(values[7]) ?? true
        let focused = nonErrorBool(values[8]) ?? false
        let position = extractPoint(values[9])
        let size = extractSize(values[10])
        let isSecure = AXLocatorLogic.isSecure(role: role, subrole: subrole)

        let node = RawNode(
            ref: element,
            role: role,
            title: title,
            description: desc,
            value: isSecure ? "" : rawValue,
            identifier: identifier,
            subrole: subrole,
            enabled: enabled,
            focused: focused,
            position: position,
            size: size,
            isSecure: isSecure
        )

        remaining -= 1
        visited += 1

        if pruneMenus && (role == "AXMenuBarItem" || role == "AXMenu") && !focused {
            return node
        }

        if remaining > 0, let rawChildren = values[11] as? [AXUIElement] {
            node.children.reserveCapacity(rawChildren.count)
            for childRef in rawChildren {
                guard remaining > 0 else { break }
                if let childNode = buildNode(
                    childRef,
                    depth: depth + 1,
                    maxDepth: maxDepth,
                    pruneMenus: pruneMenus,
                    remaining: &remaining,
                    visited: &visited
                ) {
                    node.children.append(childNode)
                }
            }
        }

        return node
    }

    private func assignAndCollect(
        node: RawNode,
        parentContainers: [String],
        activeLayer: String?,
        activeDialogText: String?,
        cache: inout [String: CachedElement],
        dtos: inout [AXNodeDTO]
    ) {
        if !node.locatorPath.isEmpty {
            cache[node.locatorPath] = CachedElement(
                ref: node.ref,
                role: node.role,
                enabled: node.enabled,
                position: node.position,
                size: node.size
            )
        }

        // Compute effective transient layer and dialog text for this node and descendants.
        var layer = activeLayer
        var dialogText = activeDialogText
        if node.role == "AXWindow" || node.role == "AXApplication" {
            layer = nil
            dialogText = nil
        }
        if let ownLayer = AXLocatorLogic.transientLayer(role: node.role, subrole: node.subrole) {
            if layer == nil { layer = ownLayer }
            if dialogText == nil && (ownLayer == "sheet" || ownLayer == "dialog") {
                dialogText = collectDialogText(from: node)
            }
        }

        if let pos = node.position, let sz = node.size {
            let x = Int(pos.x)
            let y = Int(pos.y)
            let w = Int(sz.width)
            let h = Int(sz.height)
            dtos.append(AXNodeDTO(
                locator: node.locatorPath,
                role: node.role,
                label: node.label,
                container: parentContainers.last,
                layer: layer,
                dialogText: dialogText,
                identifier: node.identifier.isEmpty ? nil : node.identifier,
                centerX: x + w / 2,
                centerY: y + h / 2,
                x: x,
                y: y,
                width: w,
                height: h,
                enabled: node.enabled,
                interactable: AXLocatorLogic.isInteractable(role: node.role)
            ))
        }

        guard !node.children.isEmpty else { return }

        var nextContainers = parentContainers
        if let ownContainer = AXLocatorLogic.containerLabel(
            role: node.role, title: node.title, description: node.description, identifier: node.identifier
        ) {
            nextContainers.append(ownContainer)
            if nextContainers.count > 4 { nextContainers.removeFirst() }
        }

        let inputs = node.children.map {
            AXLocatorLogic.SegmentInput(
                role: $0.role, identifier: $0.identifier, title: $0.title, description: $0.description
            )
        }
        let segments = AXLocatorLogic.assignSegments(for: inputs)
        for (idx, child) in node.children.enumerated() {
            child.locatorSegment = segments[idx]
            child.locatorPath = "\(node.locatorPath)/\(segments[idx])"
            assignAndCollect(
                node: child,
                parentContainers: nextContainers,
                activeLayer: layer,
                activeDialogText: dialogText,
                cache: &cache,
                dtos: &dtos
            )
        }
    }

    private func collectDialogText(from root: RawNode, maxNodes: Int = 80, limit: Int = 200) -> String? {
        var parts: [String] = []
        var seen: Set<String> = []
        let head = (!root.title.isEmpty ? root.title : root.description)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if !head.isEmpty {
            parts.append(head)
            seen.insert(head)
        }
        var stack = Array(root.children.reversed())
        var visited = 0
        while let node = stack.popLast(), visited < maxNodes {
            visited += 1
            if node.isSecure { continue }
            if node.role == "AXStaticText" && !node.value.isEmpty {
                let clean = node.value.split(whereSeparator: \.isWhitespace).joined(separator: " ")
                if !clean.isEmpty && seen.insert(clean).inserted {
                    parts.append(clean)
                }
            }
            for child in node.children.reversed() {
                stack.append(child)
            }
        }
        let joined = parts.joined(separator: " ")
        return joined.isEmpty ? nil : String(joined.prefix(limit))
    }

    private func copyWindowToRaise(from axApp: AXUIElement) -> AXUIElement? {
        var ref: CFTypeRef?
        if AXUIElementCopyAttributeValue(axApp, kAXMainWindowAttribute as CFString, &ref) == .success,
            let win = ref
        {
            return (win as! AXUIElement)
        }
        if AXUIElementCopyAttributeValue(axApp, kAXFocusedWindowAttribute as CFString, &ref) == .success,
            let win = ref
        {
            return (win as! AXUIElement)
        }
        if AXUIElementCopyAttributeValue(axApp, kAXWindowsAttribute as CFString, &ref) == .success,
            let wins = ref as? [AXUIElement], let first = wins.first
        {
            return first
        }
        return nil
    }

    // MARK: - CF / AXValue Decoding

    private func isAXError(_ obj: AnyObject) -> Bool {
        CFGetTypeID(obj) == AXValueGetTypeID()
            && AXValueGetType(obj as! AXValue) == .axError
    }

    private func nonErrorString(_ obj: AnyObject) -> String? {
        if isAXError(obj) { return nil }
        return obj as? String
    }

    private func nonErrorBool(_ obj: AnyObject) -> Bool? {
        if isAXError(obj) { return nil }
        if CFGetTypeID(obj) == CFBooleanGetTypeID() {
            return CFBooleanGetValue((obj as! CFBoolean))
        }
        return (obj as? NSNumber)?.boolValue
    }

    private func extractPoint(_ obj: AnyObject) -> CGPoint? {
        guard CFGetTypeID(obj) == AXValueGetTypeID() else { return nil }
        let val = obj as! AXValue
        guard AXValueGetType(val) == .cgPoint else { return nil }
        var pt = CGPoint.zero
        return AXValueGetValue(val, .cgPoint, &pt) ? pt : nil
    }

    private func extractSize(_ obj: AnyObject) -> CGSize? {
        guard CFGetTypeID(obj) == AXValueGetTypeID() else { return nil }
        let val = obj as! AXValue
        guard AXValueGetType(val) == .cgSize else { return nil }
        var sz = CGSize.zero
        guard AXValueGetValue(val, .cgSize, &sz), sz.width > 0, sz.height > 0 else { return nil }
        return sz
    }
}
