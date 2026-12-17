import AppKit
import ApplicationServices
import Carbon
import CoreImage
import Foundation
import ImageIO
import LokiOrbCore
import ScreenCaptureKit
import UniformTypeIdentifiers

/// Encoded, password-redacted screen frame ready to upload to the local orchestration server.
struct CapturedScreenFrame: Sendable {
    let jpeg: Data
    let seq: UInt32
    let ts: Double
    let width: Int
    let height: Int
    let display: DisplayGeometry
    let changedRect: [Int]
}

/// Fail-closed Accessibility check for password fields before any frame is encoded.
enum SecureFieldRedactor {
    private static let axTimeout: Float = 0.08

    enum Verdict {
        case mask([CGRect])
        case hold(String)
    }

    /// Checks the focused UI element (fail-closed) and returns password-field rects to black out
    /// in Quartz global points, or `.hold` if Accessibility is off / uncertain / Secure Input is active.
    static func verdict(targetPID: pid_t? = nil) -> Verdict {
        guard AXIsProcessTrusted() else {
            return .hold("Accessibility permission is required to hide password fields")
        }
        if IsSecureEventInputEnabled() {
            return .hold("Secure keyboard input is active")
        }

        let appElement: AXUIElement
        if let pid = targetPID {
            appElement = AXUIElementCreateApplication(pid)
        } else {
            var focusedApp: CFTypeRef?
            let err = AXUIElementCopyAttributeValue(
                AXUIElementCreateSystemWide(),
                kAXFocusedApplicationAttribute as CFString,
                &focusedApp
            )
            if err == .success, let ref = focusedApp, CFGetTypeID(ref) == AXUIElementGetTypeID() {
                appElement = ref as! AXUIElement
            } else if let front = NSWorkspace.shared.frontmostApplication {
                appElement = AXUIElementCreateApplication(front.processIdentifier)
            } else {
                return .mask([])
            }
        }

        AXUIElementSetMessagingTimeout(appElement, axTimeout)
        var focusedRef: CFTypeRef?
        let focusErr = AXUIElementCopyAttributeValue(
            appElement,
            kAXFocusedUIElementAttribute as CFString,
            &focusedRef
        )
        if focusErr == .noValue || focusErr == .attributeUnsupported {
            return .mask([])
        }
        guard focusErr == .success, let elRef = focusedRef, CFGetTypeID(elRef) == AXUIElementGetTypeID() else {
            return .hold("Could not inspect focused field for password masking")
        }
        let focusedEl = elRef as! AXUIElement
        AXUIElementSetMessagingTimeout(focusedEl, axTimeout)

        let role = copyString(focusedEl, kAXRoleAttribute) ?? ""
        let subrole = copyString(focusedEl, kAXSubroleAttribute) ?? ""
        if role == "AXSecureTextField" || subrole == "AXSecureTextField" {
            guard let rect = copyFrame(focusedEl), rect.width > 0, rect.height > 0 else {
                return .hold("Focused password field has no readable bounds")
            }
            return .mask([rect])
        }
        return .mask([])
    }

    /// Composites solid black rectangles (with a 2 px outward margin) over `fields` in `image`.
    static func redact(
        _ image: CIImage,
        fields: [CGRect],
        width: Int,
        height: Int,
        area: DisplayGeometry
    ) -> CIImage {
        guard !fields.isEmpty, area.widthPt > 0, area.heightPt > 0 else { return image }
        let sx = Double(width) / area.widthPt
        let sy = Double(height) / area.heightPt
        var out = image
        for f in fields where f.width > 0 && f.height > 0 && f.origin.x.isFinite && f.origin.y.isFinite {
            let top = (Double(f.minY) - area.y) * sy
            // CoreImage uses bottom-left origin; Quartz global points use top-left origin.
            let px = CGRect(
                x: (Double(f.minX) - area.x) * sx,
                y: Double(height) - top - Double(f.height) * sy,
                width: Double(f.width) * sx,
                height: Double(f.height) * sy
            )
            let clipped = px.insetBy(dx: -2, dy: -2).integral.intersection(image.extent)
            if !clipped.isNull && !clipped.isEmpty {
                out = CIImage(color: .black).cropped(to: clipped).composited(over: out)
            }
        }
        return out
    }

    private static func copyString(_ el: AXUIElement, _ attr: String) -> String? {
        var val: CFTypeRef?
        guard AXUIElementCopyAttributeValue(el, attr as CFString, &val) == .success else { return nil }
        return val as? String
    }

    private static func copyFrame(_ el: AXUIElement) -> CGRect? {
        var pRef: CFTypeRef?
        var sRef: CFTypeRef?
        guard AXUIElementCopyAttributeValue(el, kAXPositionAttribute as CFString, &pRef) == .success,
              AXUIElementCopyAttributeValue(el, kAXSizeAttribute as CFString, &sRef) == .success,
              let p = pRef, let s = sRef,
              CFGetTypeID(p) == AXValueGetTypeID(), CFGetTypeID(s) == AXValueGetTypeID()
        else { return nil }
        var pt = CGPoint.zero
        var sz = CGSize.zero
        guard AXValueGetValue(p as! AXValue, .cgPoint, &pt),
              AXValueGetValue(s as! AXValue, .cgSize, &sz)
        else { return nil }
        return CGRect(origin: pt, size: sz)
    }
}

/// Native ScreenCaptureKit capturer that excludes LOKI's own windows, masks password fields
/// before JPEG encoding, and applies 256 x 160 luma change gating.
final class ScreenCaptureService {
    private let ciContext = CIContext(options: [.cacheIntermediates: false])
    private var gate = FrameGate()
    private var seq: UInt32 = 0
    private let maxEdge = 1280
    private let jpegQuality = 0.72

    static var hasPermission: Bool { CGPreflightScreenCaptureAccess() }

    /// Captures a single redacted JPEG frame via `ScreenCaptureKit` (macOS 14+), excluding LOKI's own PID.
    @available(macOS 14.0, *)
    func captureOnce(targetPID: pid_t? = nil, forceEmit: Bool = false) async throws -> CapturedScreenFrame? {
        guard Self.hasPermission else { return nil }
        guard case .mask(let secureFields) = SecureFieldRedactor.verdict(targetPID: targetPID) else {
            return nil
        }

        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        guard let scDisplay = content.displays.first(where: { $0.displayID == CGMainDisplayID() }) ?? content.displays.first else {
            return nil
        }

        let bounds = CGDisplayBounds(scDisplay.displayID)
        let mode = CGDisplayCopyDisplayMode(scDisplay.displayID)
        let scale = mode.map { Double($0.pixelWidth) / max(1.0, Double($0.width)) } ?? 2.0
        let geometry = DisplayGeometry(
            id: scDisplay.displayID,
            x: Double(bounds.origin.x),
            y: Double(bounds.origin.y),
            widthPt: Double(bounds.width),
            heightPt: Double(bounds.height),
            scale: max(1.0, scale)
        )

        let ownPID = ProcessInfo.processInfo.processIdentifier
        let filter: SCContentFilter
        if let pid = targetPID, let targetApp = content.applications.first(where: { $0.processID == pid }) {
            filter = SCContentFilter(display: scDisplay, including: [targetApp], exceptingWindows: [])
        } else {
            let ownApps = content.applications.filter { $0.processID == ownPID }
            filter = SCContentFilter(display: scDisplay, excludingApplications: ownApps, exceptingWindows: [])
        }

        let (w, h) = FrameMapping.frameSize(
            widthPt: geometry.widthPt,
            heightPt: geometry.heightPt,
            scale: geometry.scale,
            maxEdge: maxEdge
        )
        let cfg = SCStreamConfiguration()
        cfg.width = w
        cfg.height = h
        cfg.pixelFormat = kCVPixelFormatType_32BGRA
        cfg.showsCursor = true

        let cgImage = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: cfg)
        let changedRect = detectChange(cgImage: cgImage, width: w, height: h)
        if changedRect == nil && !forceEmit {
            return nil
        }

        let baseCI = CIImage(cgImage: cgImage)
        let redactedCI = SecureFieldRedactor.redact(
            baseCI,
            fields: secureFields,
            width: cgImage.width,
            height: cgImage.height,
            area: geometry
        )
        guard let outCG = ciContext.createCGImage(redactedCI, from: redactedCI.extent),
              let jpeg = encodeJPEG(outCG, quality: jpegQuality)
        else { return nil }

        seq &+= 1
        return CapturedScreenFrame(
            jpeg: jpeg,
            seq: seq,
            ts: ProcessInfo.processInfo.systemUptime,
            width: outCG.width,
            height: outCG.height,
            display: geometry,
            changedRect: changedRect ?? [0, 0, outCG.width, outCG.height]
        )
    }

    private func detectChange(cgImage: CGImage, width: Int, height: Int) -> [Int]? {
        guard let provider = cgImage.dataProvider,
              let cfData = provider.data,
              let ptr = CFDataGetBytePtr(cfData)
        else {
            return [0, 0, width, height]
        }
        let grid = FrameGate.sampleBGRA(
            bytes: ptr,
            width: cgImage.width,
            height: cgImage.height,
            bytesPerRow: cgImage.bytesPerRow
        )
        return gate.feed(grid, width: cgImage.width, height: cgImage.height)
    }

    private func encodeJPEG(_ cg: CGImage, quality: Double) -> Data? {
        let data = NSMutableData()
        guard let dest = CGImageDestinationCreateWithData(data, UTType.jpeg.identifier as CFString, 1, nil) else {
            return nil
        }
        CGImageDestinationAddImage(dest, cg, [kCGImageDestinationLossyCompressionQuality: quality] as CFDictionary)
        return CGImageDestinationFinalize(dest) ? (data as Data) : nil
    }
}
