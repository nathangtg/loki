import Foundation
import LokiOrbCore

func runApprovalChecks() {
    let json = """
    {
      "id": "0123456789abcdef0123456789abcdef",
      "action": "Send email",
      "action_kind": "click",
      "target_app": "Mail",
      "item": "Re: Q4 Report -> alice@example.com",
      "reversible": "no",
      "detail": "Clicking \\"Envoyer\\" in Mail.",
      "confirm_label": "Send email"
    }
    """
    let decoder = JSONDecoder()
    if let req = try? decoder.decode(ApprovalRequest.self, from: Data(json.utf8)) {
        check("approval decodes id", req.id == "0123456789abcdef0123456789abcdef")
        check("approval decodes action_kind", req.actionKind == "click")
        check("approval decodes target_app", req.targetApp == "Mail")
        check("approval decodes reversible", req.reversible == .no)
        check("approval decodes confirm_label", req.confirmLabel == "Send email")
    } else {
        check("approval decodes typed payload", false)
    }

    let unknownReversibleJSON = """
    {
      "id": "fedcba9876543210fedcba9876543210",
      "action": "Close window",
      "action_kind": "key_combo",
      "target_app": "TextEdit",
      "item": "cmd+w",
      "reversible": "maybe",
      "detail": "Pressing cmd+w in TextEdit.",
      "confirm_label": "Close window"
    }
    """
    if let req = try? decoder.decode(ApprovalRequest.self, from: Data(unknownReversibleJSON.utf8)) {
        check("approval unknown reversibility fails safe", req.reversible == .unknown)
    } else {
        check("approval decodes unknown reversibility", false)
    }

    let eventJSON = """
    {
      "sequence": 1,
      "type": "approval",
      "text": "Clicking \\"Envoyer\\" in Mail.",
      "approval": \(json)
    }
    """
    if let event = try? decoder.decode(VoiceEvent.self, from: Data(eventJSON.utf8)) {
        check("voice event decodes approval payload", event.approval?.id == "0123456789abcdef0123456789abcdef")
        check("voice event decodes approval action", event.approval?.action == "Send email")
    } else {
        check("voice event decodes approval", false)
    }

    let reply = ApprovalReplyPayload(approvalId: "0123456789abcdef0123456789abcdef", approved: false)
    if let encoded = try? JSONEncoder().encode(reply),
       let obj = try? JSONSerialization.jsonObject(with: encoded) as? [String: Any] {
        check("approval reply encodes approval_id", obj["approval_id"] as? String == "0123456789abcdef0123456789abcdef")
        check("approval reply encodes boolean approved", obj["approved"] as? Bool == false)
    } else {
        check("approval reply encodes payload", false)
    }
}
