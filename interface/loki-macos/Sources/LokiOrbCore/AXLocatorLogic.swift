import Foundation

/// Pure, Foundation-only accessibility locator formatting and classification rules.
/// Mirrors `orchestration/src/tools/utils/ax_locator.py` so Swift snapshots match
/// Python locator paths exactly.
public enum AXLocatorLogic {
    public static let interactableRoles: Set<String> = [
        "AXButton",
        "AXCheckBox",
        "AXComboBox",
        "AXDisclosureTriangle",
        "AXImage",
        "AXIncrementor",
        "AXLink",
        "AXMenuBarItem",
        "AXMenuItem",
        "AXPopUpButton",
        "AXRadioButton",
        "AXSlider",
        "AXTab",
        "AXTextField",
        "AXTextArea",
        "AXToolbarButton",
    ]

    public static let dialogSubroles: Set<String> = [
        "AXDialog",
        "AXSystemDialog",
        "AXApplicationDialog",
        "AXApplicationAlertDialog",
    ]

    public static let containerRoles: Set<String> = [
        "AXSheet",
        "AXToolbar",
        "AXTabGroup",
        "AXOutline",
        "AXTable",
        "AXGroup",
        "AXSplitGroup",
        "AXScrollArea",
    ]

    public static let lokiBundleIDs: Set<String> = [
        "com.loki.assistant",
        "com.nathangtg.loki",
    ]

    public static let lokiAppNames: Set<String> = [
        "loki",
        "lokiorb",
        "loki orb",
    ]

    public static let systemOverlayOwners: Set<String> = [
        "loki",
        "lokiorb",
        "loki orb",
        "window server",
        "control center",
        "dock",
        "notification center",
        "systemuiserver",
        "spotlight",
    ]

    public static func sanitizeSegment(_ text: String) -> String {
        text
            .replacingOccurrences(of: "/", with: "|")
            .replacingOccurrences(of: "[", with: "(")
            .replacingOccurrences(of: "]", with: ")")
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }

    public static func isSecure(role: String, subrole: String) -> Bool {
        role == "AXSecureTextField" || subrole == "AXSecureTextField"
    }

    public static func isInteractable(role: String) -> Bool {
        interactableRoles.contains(role)
    }

    public static func isLokiApp(bundleID: String?, name: String?, pid: Int32? = nil, selfPID: Int32 = getpid()) -> Bool {
        if let pid, pid == selfPID { return true }
        if let bundleID, lokiBundleIDs.contains(bundleID.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()) {
            return true
        }
        if let name, lokiAppNames.contains(name.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()) {
            return true
        }
        return false
    }

    public static func containerLabel(role: String, title: String, description: String, identifier: String) -> String? {
        guard containerRoles.contains(role) else { return nil }
        let candidate = [title, description, identifier]
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .first(where: { !$0.isEmpty }) ?? ""
        if !candidate.isEmpty && candidate.count <= 32 && !candidate.hasPrefix("_NS:") {
            return candidate
        }
        if role == "AXToolbar" || role == "AXSheet" || role == "AXTabGroup" {
            return role.hasPrefix("AX") ? String(role.dropFirst(2)) : role
        }
        return nil
    }

    public static func transientLayer(role: String, subrole: String) -> String? {
        if role == "AXMenu" { return "menu" }
        if role == "AXPopover" { return "popover" }
        if role == "AXSheet" { return "sheet" }
        if role == "AXDialog" || dialogSubroles.contains(subrole) { return "dialog" }
        return nil
    }

    public struct SegmentInput: Equatable {
        public let role: String
        public let identifier: String
        public let title: String
        public let description: String

        public init(role: String, identifier: String = "", title: String = "", description: String = "") {
            self.role = role
            self.identifier = identifier
            self.title = title
            self.description = description
        }
    }

    /// Computes locator segments for siblings with exact parity to `ax_locator._assign_locators`:
    /// unique non-empty identifiers/titles/descriptions use `Role[label]`; duplicates or empty
    /// labels append `#idx` (or `[idx]` when empty) scoped per role.
    public static func assignSegments(for children: [SegmentInput]) -> [String] {
        var result = Array(repeating: "", count: children.count)
        var roleGroups: [String: [Int]] = [:]
        for (idx, child) in children.enumerated() {
            roleGroups[child.role, default: []].append(idx)
        }

        for (role, indices) in roleGroups {
            var candidates: [String] = []
            candidates.reserveCapacity(indices.count)
            var counts: [String: Int] = [:]

            for idx in indices {
                let c = children[idx]
                let cand: String
                if !c.identifier.isEmpty {
                    cand = c.identifier
                } else if !c.title.isEmpty {
                    cand = c.title
                } else if !c.description.isEmpty {
                    cand = c.description
                } else {
                    cand = ""
                }
                candidates.append(cand)
                counts[cand, default: 0] += 1
            }

            var roleIndex = 0
            for (offset, idx) in indices.enumerated() {
                let cand = candidates[offset]
                let sanitized = sanitizeSegment(cand)
                if !cand.isEmpty && counts[cand] == 1 {
                    result[idx] = "\(role)[\(sanitized)]"
                } else {
                    if !sanitized.isEmpty {
                        result[idx] = "\(role)[\(sanitized)#\(roleIndex)]"
                    } else {
                        result[idx] = "\(role)[\(roleIndex)]"
                    }
                    roleIndex += 1
                }
            }
        }
        return result
    }
}
