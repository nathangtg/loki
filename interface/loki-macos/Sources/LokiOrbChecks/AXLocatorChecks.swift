import Foundation
import LokiOrbCore

func runAXLocatorChecks() {
    check(
        "AXLocatorLogic sanitizes special segment characters",
        AXLocatorLogic.sanitizeSegment("Save / Export [v2] ") == "Save | Export (v2)"
    )

    let inputs = [
        AXLocatorLogic.SegmentInput(role: "AXButton", title: "Cancel"),
        AXLocatorLogic.SegmentInput(role: "AXButton", title: "Delete"),
        AXLocatorLogic.SegmentInput(role: "AXButton", title: "Delete"),
        AXLocatorLogic.SegmentInput(role: "AXButton"),
        AXLocatorLogic.SegmentInput(role: "AXButton"),
        AXLocatorLogic.SegmentInput(role: "AXTextField", identifier: "search_box", title: "Search"),
    ]
    let segments = AXLocatorLogic.assignSegments(for: inputs)
    check(
        "AXLocatorLogic assigns unique, duplicate, and empty sibling segments",
        segments == [
            "AXButton[Cancel]",
            "AXButton[Delete#0]",
            "AXButton[Delete#1]",
            "AXButton[2]",
            "AXButton[3]",
            "AXTextField[search_box]",
        ],
        "unexpected segments: \(segments)"
    )

    check(
        "AXLocatorLogic classifies AXToolbar fallback label",
        AXLocatorLogic.containerLabel(role: "AXToolbar", title: "", description: "", identifier: "_NS:123") == "Toolbar"
    )
    check(
        "AXLocatorLogic classifies AXGroup title label",
        AXLocatorLogic.containerLabel(role: "AXGroup", title: "Sidebar", description: "", identifier: "") == "Sidebar"
    )
    check(
        "AXLocatorLogic skips internal _NS identifiers on AXGroup",
        AXLocatorLogic.containerLabel(role: "AXGroup", title: "", description: "", identifier: "_NS:999") == nil
    )

    check(
        "AXLocatorLogic classifies transient layers",
        AXLocatorLogic.transientLayer(role: "AXSheet", subrole: "") == "sheet"
            && AXLocatorLogic.transientLayer(role: "AXWindow", subrole: "AXSystemDialog") == "dialog"
            && AXLocatorLogic.transientLayer(role: "AXPopover", subrole: "") == "popover"
    )
    check(
        "AXLocatorLogic classifies secure fields",
        AXLocatorLogic.isSecure(role: "AXSecureTextField", subrole: "")
            && AXLocatorLogic.isSecure(role: "AXTextField", subrole: "AXSecureTextField")
    )
}
