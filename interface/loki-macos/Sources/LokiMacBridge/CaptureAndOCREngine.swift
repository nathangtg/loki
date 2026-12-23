import AppKit
import ApplicationServices
import CoreGraphics
import Foundation
import ImageIO
import LokiOrbCore
import UniformTypeIdentifiers
import Vision

struct CaptureWindowResult: Encodable {
    let path: String?
    let windowX: Int
    let windowY: Int
    let windowW: Int
    let windowH: Int
    let isLogical: Bool
    let scaleFactor: Double
    let width: Int
    let height: Int
    let redactedCount: Int

    enum CodingKeys: String, CodingKey {
        case path
        case windowX = "window_x"
        case windowY = "window_y"
        case windowW = "window_w"
        case windowH = "window_h"
        case isLogical = "is_logical"
        case scaleFactor = "scale_factor"
        case width
        case height
        case redactedCount = "redacted_count"
    }
}

struct VisionOCRResult: Encodable {
    let lines: [String]
    let durationMs: Double

    enum CodingKeys: String, CodingKey {
        case lines
        case durationMs = "duration_ms"
    }
}

struct DisplayScaleResult: Encodable {
    let scaleFactor: Double

    enum CodingKeys: String, CodingKey {
        case scaleFactor = "scale_factor"
    }
}

final class CaptureAndOCREngine {
    private struct WindowInfo {
        let windowID: CGWindowID
        let pid: Int32
        let bounds: CGRect
    }

    func captureWindow(
        outputPath: String?,
        maxEdge: Int = 1280,
        secureRects: [CGRect] = [],
        marginPx: Int = 2
    ) -> CaptureWindowResult? {
        autoreleasepool {
            guard let win = frontmostWindow() else { return nil }
            let options: CGWindowImageOption = [.boundsIgnoreFraming, .nominalResolution]
            guard let rawImage = CGWindowListCreateImage(.null, .optionIncludingWindow, win.windowID, options) else {
                return nil
            }
            let (processed, scale, redacted) = processImage(
                rawImage,
                windowBounds: win.bounds,
                maxEdge: maxEdge,
                secureRects: secureRects,
                marginPx: marginPx
            )
            if let outputPath, !outputPath.isEmpty {
                let url = URL(fileURLWithPath: outputPath)
                let dir = url.deletingLastPathComponent()
                try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
                guard writeImage(processed, to: url) else { return nil }
            }
            return CaptureWindowResult(
                path: outputPath,
                windowX: Int(win.bounds.origin.x),
                windowY: Int(win.bounds.origin.y),
                windowW: Int(win.bounds.width),
                windowH: Int(win.bounds.height),
                isLogical: scale > 1.0,
                scaleFactor: scale,
                width: processed.width,
                height: processed.height,
                redactedCount: redacted
            )
        }
    }

    func recognizeText(imagePath: String, accurate: Bool = true) -> VisionOCRResult? {
        autoreleasepool {
            let start = DispatchTime.now().uptimeNanoseconds
            let url = URL(fileURLWithPath: imagePath)
            guard FileManager.default.fileExists(atPath: url.path) else { return nil }
            let handler = VNImageRequestHandler(url: url, options: [:])
            guard let lines = runOCR(handler: handler, accurate: accurate) else { return nil }
            let elapsedMs = Double(DispatchTime.now().uptimeNanoseconds - start) / 1_000_000.0
            return VisionOCRResult(lines: lines, durationMs: elapsedMs)
        }
    }

    func captureAndRecognizeText(maxEdge: Int = 1280, accurate: Bool = true) -> VisionOCRResult? {
        autoreleasepool {
            let start = DispatchTime.now().uptimeNanoseconds
            guard let win = frontmostWindow() else { return nil }
            let options: CGWindowImageOption = [.boundsIgnoreFraming, .nominalResolution]
            guard let rawImage = CGWindowListCreateImage(.null, .optionIncludingWindow, win.windowID, options) else {
                return nil
            }
            let (processed, _, _) = processImage(
                rawImage,
                windowBounds: win.bounds,
                maxEdge: maxEdge,
                secureRects: [],
                marginPx: 2
            )
            let handler = VNImageRequestHandler(cgImage: processed, options: [:])
            guard let lines = runOCR(handler: handler, accurate: accurate) else { return nil }
            let elapsedMs = Double(DispatchTime.now().uptimeNanoseconds - start) / 1_000_000.0
            return VisionOCRResult(lines: lines, durationMs: elapsedMs)
        }
    }

    func displayScale(imagePath: String?) -> DisplayScaleResult {
        let logicalWidth = Double(NSScreen.main?.frame.width ?? 0)
        if let imagePath, !imagePath.isEmpty {
            let url = URL(fileURLWithPath: imagePath)
            if let source = CGImageSourceCreateWithURL(url as CFURL, nil),
                let props = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
                let pixelWidth = (props[kCGImagePropertyPixelWidth] as? NSNumber)?.doubleValue,
                logicalWidth > 0
            {
                return DisplayScaleResult(scaleFactor: pixelWidth > logicalWidth * 1.5 ? 2.0 : 1.0)
            }
        }
        let backing = Double(NSScreen.main?.backingScaleFactor ?? 2.0)
        return DisplayScaleResult(scaleFactor: backing)
    }

    // MARK: - Private Helpers

    private func frontmostWindow() -> WindowInfo? {
        let targetPID: Int32?
        if let front = NSWorkspace.shared.frontmostApplication,
            !AXLocatorLogic.isLokiApp(bundleID: front.bundleIdentifier, name: front.localizedName, pid: front.processIdentifier)
        {
            targetPID = front.processIdentifier
        } else {
            targetPID = nil
        }

        let opts: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
        guard let list = CGWindowListCopyWindowInfo(opts, kCGNullWindowID) as? [[String: Any]] else {
            return nil
        }
        for info in list {
            let layer = (info[kCGWindowLayer as String] as? NSNumber)?.intValue ?? 99
            guard layer == 0 else { continue }
            let pid = (info[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value ?? 0
            guard pid > 0 else { continue }
            if let targetPID, pid != targetPID { continue }
            let owner = (info[kCGWindowOwnerName as String] as? String ?? "")
                .trimmingCharacters(in: .whitespacesAndNewlines)
                .lowercased()
            if AXLocatorLogic.systemOverlayOwners.contains(owner) || pid == getpid() { continue }
            guard let wid = (info[kCGWindowNumber as String] as? NSNumber)?.uint32Value,
                let boundsDict = info[kCGWindowBounds as String] as? [String: Any]
            else { continue }
            let rect = CGRect(
                x: (boundsDict["X"] as? NSNumber)?.doubleValue ?? 0,
                y: (boundsDict["Y"] as? NSNumber)?.doubleValue ?? 0,
                width: (boundsDict["Width"] as? NSNumber)?.doubleValue ?? 0,
                height: (boundsDict["Height"] as? NSNumber)?.doubleValue ?? 0
            )
            if rect.width > 0 && rect.height > 0 {
                return WindowInfo(windowID: wid, pid: pid, bounds: rect)
            }
        }
        return nil
    }

    private func processImage(
        _ image: CGImage,
        windowBounds: CGRect,
        maxEdge: Int,
        secureRects: [CGRect],
        marginPx: Int
    ) -> (CGImage, Double, Int) {
        let physicalW = image.width
        let physicalH = image.height
        let windowW = Double(windowBounds.width)

        var scale = 1.0
        var targetW = physicalW
        var targetH = physicalH
        if windowW > 0 && Double(physicalW) > windowW * 1.1 {
            scale = Double(physicalW) / windowW
            targetW = max(1, Int((Double(physicalW) / scale).rounded()))
            targetH = max(1, Int((Double(physicalH) / scale).rounded()))
        }
        let longest = max(targetW, targetH)
        if maxEdge > 0 && longest > maxEdge {
            let k = Double(maxEdge) / Double(longest)
            targetW = max(1, Int((Double(targetW) * k).rounded()))
            targetH = max(1, Int((Double(targetH) * k).rounded()))
            scale = Double(physicalW) / Double(targetW)
        }

        let needsResize = targetW != physicalW || targetH != physicalH
        if !needsResize && secureRects.isEmpty {
            return (image, scale, 0)
        }

        let colorSpace = image.colorSpace ?? CGColorSpaceCreateDeviceRGB()
        guard let ctx = CGContext(
            data: nil,
            width: targetW,
            height: targetH,
            bitsPerComponent: 8,
            bytesPerRow: 0,
            space: colorSpace,
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else {
            return (image, scale, 0)
        }
        ctx.interpolationQuality = .high
        ctx.draw(image, in: CGRect(x: 0, y: 0, width: targetW, height: targetH))

        var redacted = 0
        if !secureRects.isEmpty && windowBounds.width > 0 && windowBounds.height > 0 {
            let sx = Double(targetW) / Double(windowBounds.width)
            let sy = Double(targetH) / Double(windowBounds.height)
            let margin = Double(marginPx)
            ctx.setFillColor(CGColor(red: 0, green: 0, blue: 0, alpha: 1))
            for r in secureRects where r.width > 0 && r.height > 0 {
                let x0 = max(0, (Double(r.minX - windowBounds.minX) * sx) - margin)
                let x1 = min(Double(targetW), (Double(r.maxX - windowBounds.minX) * sx) + margin)
                // Flip from Quartz top-left origin into CGContext bottom-left origin.
                let yTop = max(0, (Double(r.minY - windowBounds.minY) * sy) - margin)
                let yBottom = min(Double(targetH), (Double(r.maxY - windowBounds.minY) * sy) + margin)
                if x1 > x0 && yBottom > yTop {
                    ctx.fill(CGRect(x: x0, y: Double(targetH) - yBottom, width: x1 - x0, height: yBottom - yTop))
                    redacted += 1
                }
            }
        }

        return (ctx.makeImage() ?? image, scale, redacted)
    }

    private func writeImage(_ image: CGImage, to url: URL) -> Bool {
        let ext = url.pathExtension.lowercased()
        let utType: UTType = (ext == "jpg" || ext == "jpeg") ? .jpeg : .png
        guard let dest = CGImageDestinationCreateWithURL(url as CFURL, utType.identifier as CFString, 1, nil) else {
            return false
        }
        CGImageDestinationAddImage(dest, image, nil)
        return CGImageDestinationFinalize(dest)
    }

    private func runOCR(handler: VNImageRequestHandler, accurate: Bool) -> [String]? {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = accurate ? .accurate : .fast
        request.usesLanguageCorrection = true
        if !accurate {
            // CPU fallback friendly when Neural Engine / accurate assets are unavailable.
            request.usesCPUOnly = true
        }
        do {
            try handler.perform([request])
        } catch {
            return nil
        }
        var lines: [String] = []
        for obs in request.results ?? [] {
            if let text = obs.topCandidates(1).first?.string.trimmingCharacters(in: .whitespacesAndNewlines),
                !text.isEmpty
            {
                lines.append(text)
            }
        }
        return lines
    }
}
