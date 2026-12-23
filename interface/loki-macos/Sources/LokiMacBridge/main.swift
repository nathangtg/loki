import ApplicationServices
import CoreGraphics
import Foundation

private struct BridgeError: Encodable {
    let code: String
    let message: String
}

private struct ResponseEnvelope<Result: Encodable>: Encodable {
    let id: Int
    let ok: Bool
    let result: Result?
    let error: BridgeError?
}

private struct HealthResult: Encodable {
    let trusted: Bool
    let screenRecording: Bool
    let pid: Int32
    let macosVersion: String

    enum CodingKeys: String, CodingKey {
        case trusted
        case screenRecording = "screen_recording"
        case pid
        case macosVersion = "macos_version"
    }
}

private struct PIDResult: Encodable {
    let pid: Int32?
}

private struct OkResult: Encodable {
    let ok: Bool
}

private struct ReleasedResult: Encodable {
    let released: Int
}

private let encoder = JSONEncoder()

private func writeJSONLine<T: Encodable>(_ value: T) {
    guard let data = try? encoder.encode(value) else { return }
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write(Data([0x0A]))
}

private func writeResult<T: Encodable>(id: Int, _ result: T) {
    writeJSONLine(ResponseEnvelope<T>(id: id, ok: true, result: result, error: nil))
}

private func writeError(id: Int, code: String, message: String) {
    writeJSONLine(ResponseEnvelope<OkResult>(
        id: id, ok: false, result: nil, error: BridgeError(code: code, message: message)
    ))
}

private func currentMacOSVersion() -> String {
    let v = ProcessInfo.processInfo.operatingSystemVersion
    return "\(v.majorVersion).\(v.minorVersion).\(v.patchVersion)"
}

private func healthReport() -> HealthResult {
    HealthResult(
        trusted: AXIsProcessTrusted(),
        screenRecording: CGPreflightScreenCaptureAccess(),
        pid: getpid(),
        macosVersion: currentMacOSVersion()
    )
}

private func runLoop() {
    let ax = AXEngine()
    let captureOCR = CaptureAndOCREngine()
    let input = InputEngine()

    while let line = readLine(strippingNewline: true) {
        if line.isEmpty { continue }
        guard let data = line.data(using: .utf8),
            let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
            let id = json["id"] as? Int,
            let op = json["op"] as? String
        else {
            writeError(id: -1, code: "bad_request", message: "Invalid JSON-RPC request")
            continue
        }

        let params = json["params"] as? [String: Any] ?? [:]

        switch op {
        case "health":
            writeResult(id: id, healthReport())

        case "ax.resolve_frontmost_pid":
            writeResult(id: id, PIDResult(pid: ax.resolveFrontmostTargetPID()))

        case "ax.focused_browser_pid":
            let ids = Set(params["bundle_ids"] as? [String] ?? [])
            writeResult(id: id, PIDResult(pid: ax.focusedBrowserPID(bundleIDs: ids)))

        case "ax.find_app_pid":
            let name = params["app_name"] as? String ?? ""
            writeResult(id: id, PIDResult(pid: ax.findAppPID(name: name)))

        case "ax.activate_pid":
            let pid = Int32((params["pid"] as? NSNumber)?.intValue ?? 0)
            let timeout = (params["wait_timeout"] as? NSNumber)?.doubleValue ?? 0.5
            writeResult(id: id, OkResult(ok: ax.activatePID(pid, waitTimeout: timeout)))

        case "ax.activate_app":
            let name = params["app_name"] as? String ?? ""
            let timeout = (params["wait_timeout"] as? NSNumber)?.doubleValue ?? 0.0
            writeResult(id: id, PIDResult(pid: ax.activateApp(name: name, waitTimeout: timeout)))

        case "ax.snapshot":
            guard AXIsProcessTrusted() else {
                writeError(id: id, code: "ax_not_trusted", message: "Accessibility permission not granted")
                continue
            }
            let pid = (params["pid"] as? NSNumber).map { Int32($0.intValue) }
            let maxDepth = (params["max_depth"] as? NSNumber)?.intValue ?? 22
            let pruneMenus = (params["prune_menus"] as? Bool) ?? true
            let nodeBudget = (params["node_budget"] as? NSNumber)?.intValue ?? 1500
            if let snapshot = ax.snapshot(
                pid: pid, maxDepth: maxDepth, pruneMenus: pruneMenus, nodeBudget: nodeBudget
            ) {
                writeResult(id: id, snapshot)
            } else {
                writeError(id: id, code: "ax_snapshot_failed", message: "Could not build accessibility tree")
            }

        case "ax.verify_fresh":
            let locator = params["locator"] as? String ?? ""
            let tolerance = (params["tolerance_pt"] as? NSNumber)?.doubleValue ?? 2.0
            writeResult(id: id, ax.verifyFresh(locator: locator, tolerancePt: tolerance))

        case "ax.hit_test_snap":
            let x = (params["x"] as? NSNumber)?.doubleValue ?? 0
            let y = (params["y"] as? NSNumber)?.doubleValue ?? 0
            let pid = (params["pid"] as? NSNumber).map { Int32($0.intValue) }
            let maxSnapPt = (params["max_snap_pt"] as? NSNumber)?.doubleValue ?? 24.0
            writeResult(id: id, ax.hitTestSnap(x: x, y: y, pid: pid, maxSnapPt: maxSnapPt))

        case "ax.perform_action":
            let locator = params["locator"] as? String ?? ""
            let actions = params["actions"] as? [String] ?? ["AXPress", "AXConfirm"]
            writeResult(id: id, ax.performAction(locator: locator, actions: actions))

        case "ax.set_value":
            let locator = params["locator"] as? String ?? ""
            let value = params["value"] as? String ?? ""
            let focus = (params["focus"] as? Bool) ?? true
            writeResult(id: id, ax.setValue(locator: locator, value: value, focus: focus))

        case "ax.clear_cache":
            ax.clearCache()
            writeResult(id: id, OkResult(ok: true))

        case "capture.window":
            let outputPath = params["output_path"] as? String
            let maxEdge = (params["max_edge"] as? NSNumber)?.intValue ?? 1280
            let marginPx = (params["margin_px"] as? NSNumber)?.intValue ?? 2
            var secureRects: [CGRect] = []
            if let rawRects = params["secure_rects"] as? [[NSNumber]] {
                for r in rawRects where r.count == 4 {
                    secureRects.append(CGRect(
                        x: r[0].doubleValue, y: r[1].doubleValue,
                        width: r[2].doubleValue, height: r[3].doubleValue
                    ))
                }
            }
            if let result = captureOCR.captureWindow(
                outputPath: outputPath, maxEdge: maxEdge, secureRects: secureRects, marginPx: marginPx
            ) {
                writeResult(id: id, result)
            } else {
                writeError(id: id, code: "capture_failed", message: "Could not capture focused window")
            }

        case "vision.ocr":
            let imagePath = params["image_path"] as? String ?? ""
            let accurate = (params["accurate"] as? Bool) ?? true
            if let result = captureOCR.recognizeText(imagePath: imagePath, accurate: accurate) {
                writeResult(id: id, result)
            } else {
                writeError(id: id, code: "ocr_failed", message: "Vision OCR failed")
            }

        case "vision.capture_ocr":
            let maxEdge = (params["max_edge"] as? NSNumber)?.intValue ?? 1280
            let accurate = (params["accurate"] as? Bool) ?? true
            if let result = captureOCR.captureAndRecognizeText(maxEdge: maxEdge, accurate: accurate) {
                writeResult(id: id, result)
            } else {
                writeError(id: id, code: "capture_ocr_failed", message: "In-memory capture and OCR failed")
            }

        case "display.scale":
            let imagePath = params["image_path"] as? String
            writeResult(id: id, captureOCR.displayScale(imagePath: imagePath))

        case "input.list_windows":
            writeResult(id: id, input.listOnScreenWindows())

        case "input.click":
            let x = (params["x"] as? NSNumber)?.doubleValue ?? 0
            let y = (params["y"] as? NSNumber)?.doubleValue ?? 0
            let targetPID = (params["target_pid"] as? NSNumber).map { pid_t($0.intValue) }
            let windowID = (params["window_id"] as? NSNumber)?.int64Value
            let mode = params["mode"] as? String ?? "background"
            let clickCount = (params["click_count"] as? NSNumber)?.intValue ?? 1
            var captureBounds: CGRect?
            if let b = params["capture_bounds"] as? [NSNumber], b.count == 4 {
                captureBounds = CGRect(
                    x: b[0].doubleValue, y: b[1].doubleValue,
                    width: b[2].doubleValue, height: b[3].doubleValue
                )
            }
            ax.clearCache()
            writeResult(
                id: id,
                input.click(
                    x: x, y: y, targetPID: targetPID, windowID: windowID,
                    mode: mode, clickCount: clickCount, captureBounds: captureBounds
                )
            )

        case "input.type_text":
            let text = params["text"] as? String ?? ""
            let targetPID = (params["target_pid"] as? NSNumber).map { pid_t($0.intValue) }
            let mode = params["mode"] as? String ?? "background"
            ax.clearCache()
            writeResult(id: id, input.typeText(text, targetPID: targetPID, mode: mode))

        case "input.key_combo":
            let keycode = CGKeyCode((params["keycode"] as? NSNumber)?.uint16Value ?? 0)
            let flags = (params["flags"] as? NSNumber)?.uint64Value ?? 0
            let targetPID = (params["target_pid"] as? NSNumber).map { pid_t($0.intValue) }
            let mode = params["mode"] as? String ?? "background"
            let label = params["combo"] as? String ?? ""
            ax.clearCache()
            writeResult(id: id, input.keyCombo(keycode: keycode, flags: flags, targetPID: targetPID, mode: mode, label: label))

        case "input.scroll":
            let dy = (params["dy"] as? NSNumber)?.int32Value ?? 0
            let dx = (params["dx"] as? NSNumber)?.int32Value ?? 0
            let x = (params["x"] as? NSNumber)?.doubleValue
            let y = (params["y"] as? NSNumber)?.doubleValue
            let targetPID = (params["target_pid"] as? NSNumber).map { pid_t($0.intValue) }
            let mode = params["mode"] as? String ?? "background"
            ax.clearCache()
            writeResult(id: id, input.scroll(dy: dy, dx: dx, x: x, y: y, targetPID: targetPID, mode: mode))

        case "input.release_all":
            writeResult(id: id, ReleasedResult(released: input.releaseAll()))

        default:
            writeError(id: id, code: "unknown_op", message: "Unknown operation: \(op)")
        }
    }
}

// One-shot health check for CLI diagnostics / `bundle.sh` smoke checks.
if CommandLine.arguments.contains("--health") {
    writeJSONLine(healthReport())
    exit(0)
}

runLoop()
