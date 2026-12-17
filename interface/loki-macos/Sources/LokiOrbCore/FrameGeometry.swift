import Foundation

/// A display (or cropped app region) in Quartz global points:
/// origin at the main display's top-left, Y pointing down.
public struct DisplayGeometry: Equatable, Sendable, Codable {
    public var id: UInt32
    public var x: Double
    public var y: Double
    public var widthPt: Double
    public var heightPt: Double
    public var scale: Double

    public init(id: UInt32, x: Double, y: Double, widthPt: Double, heightPt: Double, scale: Double) {
        self.id = id
        self.x = x
        self.y = y
        self.widthPt = widthPt
        self.heightPt = heightPt
        self.scale = scale
    }
}

/// Pure Retina & multi-display coordinate math between screenshot pixels and Quartz global points.
public struct FrameMapping: Equatable, Sendable {
    public var shotW: Int
    public var shotH: Int
    public var display: DisplayGeometry

    public init(shotW: Int, shotH: Int, display: DisplayGeometry) {
        self.shotW = max(1, shotW)
        self.shotH = max(1, shotH)
        self.display = display
    }

    /// Computes frame dimensions whose long edge is capped at `maxEdge` pixels.
    public static func frameSize(widthPt: Double, heightPt: Double, scale: Double, maxEdge: Int = 1280) -> (Int, Int) {
        let pw = widthPt * scale
        let ph = heightPt * scale
        let longest = max(pw, ph)
        let k = longest > Double(maxEdge) ? Double(maxEdge) / longest : 1.0
        return (max(1, Int((pw * k).rounded())), max(1, Int((ph * k).rounded())))
    }

    /// Maps screenshot pixel (x, y) to Quartz global points.
    public func toGlobal(_ x: Double, _ y: Double) -> (x: Double, y: Double) {
        let cx = min(max(x, 0), Double(shotW - 1))
        let cy = min(max(y, 0), Double(shotH - 1))
        let gx = display.x + (cx + 0.5) * display.widthPt / Double(shotW)
        let gy = display.y + (cy + 0.5) * display.heightPt / Double(shotH)
        return ((gx * 10).rounded() / 10, (gy * 10).rounded() / 10)
    }

    /// Maps Quartz global point (gx, gy) to screenshot pixel, or nil if outside this display/region.
    public func toShot(_ gx: Double, _ gy: Double) -> (x: Int, y: Int)? {
        let lx = gx - display.x
        let ly = gy - display.y
        guard lx >= 0, lx < display.widthPt, ly >= 0, ly < display.heightPt else { return nil }
        return (Int(lx * Double(shotW) / display.widthPt), Int(ly * Double(shotH) / display.heightPt))
    }
}

/// Dense 256 x 160 luma sample grid for fast screen change detection (~1 point every 5 px on 1280 px).
/// Keeps the baseline until a change exceeds `threshold` so small incremental updates accumulate.
public struct FrameGate: Sendable {
    public static let cols = 256
    public static let rows = 160

    public var threshold: Int
    public private(set) var last: [UInt8]?

    public init(threshold: Int = 6) {
        self.threshold = threshold
    }

    /// Samples a 256 x 160 luma grid from 32-bit BGRA pixel bytes.
    public static func sampleBGRA(bytes: UnsafeRawPointer, width: Int, height: Int, bytesPerRow: Int) -> [UInt8] {
        var out = [UInt8](repeating: 0, count: cols * rows)
        guard width > 0, height > 0 else { return out }
        let p = bytes.assumingMemoryBound(to: UInt8.self)
        let xs = (0..<cols).map { min(width - 1, ($0 * width + width / 2) / cols) * 4 }
        for r in 0..<rows {
            let row = p + min(height - 1, (r * height + height / 2) / rows) * bytesPerRow
            for c in 0..<cols {
                let o = xs[c]
                out[r * cols + c] = UInt8((Int(row[o]) * 29 + Int(row[o + 1]) * 150 + Int(row[o + 2]) * 77) >> 8)
            }
        }
        return out
    }

    /// Feeds a sampled grid; returns nil when unchanged, else `[x, y, w, h]` in frame pixels.
    public mutating func feed(_ grid: [UInt8], width: Int, height: Int) -> [Int]? {
        guard let prev = last, prev.count == grid.count else {
            last = grid
            return [0, 0, width, height]
        }
        var minC = Int.max
        var minR = Int.max
        var maxC = -1
        var maxR = -1
        for i in 0..<grid.count where abs(Int(grid[i]) - Int(prev[i])) > threshold {
            let r = i / Self.cols
            let c = i % Self.cols
            minC = min(minC, c)
            maxC = max(maxC, c)
            minR = min(minR, r)
            maxR = max(maxR, r)
        }
        guard maxC >= 0 else { return nil }
        last = grid
        let cw = Double(width) / Double(Self.cols)
        let rh = Double(height) / Double(Self.rows)
        let x = Int(Double(minC) * cw)
        let y = Int(Double(minR) * rh)
        return [x, y, Int(Double(maxC + 1) * cw) - x, Int(Double(maxR + 1) * rh) - y]
    }

    public mutating func reset() {
        last = nil
    }
}

/// Spatial stale-target detector: drops pixel actions when the frame is older than `staleMs`
/// and a newer frame changed pixels within `radius` pixels of the target.
public struct FrameHistory: Sendable {
    public struct Entry: Equatable, Sendable {
        public var seq: UInt32
        public var ts: Double
        public var changedRect: [Int]?

        public init(seq: UInt32, ts: Double, changedRect: [Int]?) {
            self.seq = seq
            self.ts = ts
            self.changedRect = changedRect
        }
    }

    public var staleMs: Double
    public var capacity: Int
    public private(set) var entries: [Entry] = []

    public init(staleMs: Double = 1500, capacity: Int = 64) {
        self.staleMs = staleMs
        self.capacity = capacity
    }

    public mutating func record(seq: UInt32, ts: Double, changedRect: [Int]?) {
        entries.append(Entry(seq: seq, ts: ts, changedRect: changedRect))
        if entries.count > capacity {
            entries.removeFirst(entries.count - capacity)
        }
    }

    public func isStale(seq: UInt32?, now: Double, point: (x: Int, y: Int)? = nil, radius: Int = 48) -> Bool {
        guard let seq, let base = entries.first(where: { $0.seq == seq }) else { return false }
        guard (now - base.ts) * 1000 > staleMs else { return false }
        let later = entries.filter { $0.seq > seq }
        guard !later.isEmpty else { return false }
        guard let p = point else { return true }
        for e in later {
            guard let r = e.changedRect else { return true }
            if r.isEmpty { continue }
            guard r.count == 4 else { return true }
            let hit = p.x + radius >= r[0] && p.x - radius <= r[0] + r[2]
                && p.y + radius >= r[1] && p.y - radius <= r[1] + r[3]
            if hit { return true }
        }
        return false
    }
}
