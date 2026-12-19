import Foundation

/// Resamples consecutive mono input buffers into bounded 100 ms, float32 little-endian packets.
public struct VoicePCMEncoder {
    public static let sampleRate = 16_000
    public static let packetSamples = 1_600
    private static let maxSamples = 30 * sampleRate

    private let sourceRate: Double
    private var remaining: Double
    private var integral = 0.0
    private var outputCount = 0
    private var packet: [UInt32] = []

    public init(sourceRate: Double) {
        precondition(sourceRate.isFinite && sourceRate > 0)
        self.sourceRate = sourceRate
        remaining = sourceRate
        packet.reserveCapacity(Self.packetSamples)
    }

    public mutating func append(_ samples: ArraySlice<Float>) throws -> [Data] {
        var packets: [Data] = []
        for sample in samples {
            // Integrate over each output frame, preserving the fractional boundary across taps.
            var available = Double(Self.sampleRate)
            let value = sample.isFinite ? Double(max(-1, min(1, sample))) : 0
            while available > 0 {
                let used = min(available, remaining)
                integral += value * used
                remaining -= used
                available -= used
                if remaining == 0 {
                    try appendOutput(Float(integral / sourceRate))
                    if packet.count == Self.packetSamples { packets.append(takePacket()) }
                    integral = 0
                    remaining = sourceRate
                }
            }
        }
        return packets
    }

    public mutating func finish() throws -> Data {
        let covered = sourceRate - remaining
        if covered > 0 {
            try appendOutput(Float(integral / covered))
            remaining = sourceRate
            integral = 0
        }
        return takePacket()
    }

    private mutating func appendOutput(_ value: Float) throws {
        guard outputCount < Self.maxSamples else { throw VoiceStreamError.tooLong }
        outputCount += 1
        packet.append(value.bitPattern.littleEndian)
    }

    private mutating func takePacket() -> Data {
        let data = packet.withUnsafeBytes { Data($0) }
        packet.removeAll(keepingCapacity: true)
        return data
    }
}
