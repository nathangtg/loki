import Foundation
import LokiOrbCore

@MainActor
private final class FixtureVoiceTransport: VoiceTransport {
    var uploads: [(sequence: Int, pcm: Data, final: Bool)] = []
    var cancelled = false
    var failUpload = false
    var onCreate: (() -> Void)?

    func createVoiceSession(source: VoiceActivationSource) async throws -> String {
        onCreate?()
        return "fixture"
    }

    func pushVoiceAudio(sessionID: String, sequence: Int, pcm: Data, final: Bool) async throws {
        if failUpload { throw VoiceStreamError.uploadBacklog }
        uploads.append((sequence, pcm, final))
    }

    func pollVoiceEvents(sessionID: String, after: Int) async throws -> VoiceUpdate {
        while uploads.isEmpty || (after == 1 && uploads.last?.final == false) {
            try await Task.sleep(nanoseconds: 1_000_000)
        }
        let json = after == 0
            ? #"{"state":"listening","cursor":1,"events":[{"sequence":1,"type":"transcript.partial","text":"hello"}]}"#
            : #"{"state":"done","cursor":2,"events":[{"sequence":2,"type":"transcript.final","text":"hello fixture"}]}"#
        return try JSONDecoder().decode(VoiceUpdate.self, from: Data(json.utf8))
    }

    func cancelVoiceSession(sessionID: String) async { cancelled = true }
}

@MainActor
func runVoiceStreamChecks() async {
    do {
        let mono = (0..<8_820).map { Float($0 % 17) / 17 }
        var full = VoicePCMEncoder(sourceRate: 44_100)
        let whole = try full.append(mono[...]) + [full.finish()]
        var chunked = VoicePCMEncoder(sourceRate: 44_100)
        var packets: [Data] = []
        for start in stride(from: 0, to: mono.count, by: 257) {
            packets += try chunked.append(mono[start..<min(start + 257, mono.count)])
        }
        packets.append(try chunked.finish())
        check("voice PCM resampling preserves tap boundaries at 44.1 kHz", packets == whole)
        check("voice PCM packets are 100 ms and preserve duration", packets.map(\.count) == [6_400, 6_400, 0])

        var downsample = VoicePCMEncoder(sourceRate: 48_000)
        let _ = try downsample.append([Float(0.5), 0.5, 0.5][...])
        let half = try downsample.finish()
        check("voice PCM encodes mono float32 little endian", half == Data([0, 0, 0, 0x3f]))
    } catch {
        check("voice PCM resampling", false, error.localizedDescription)
    }

    let client = FixtureVoiceTransport()
    let turn = VoiceStream(transport: client)
    let input = AsyncThrowingStream<Data, Error>.makeStream()
    input.continuation.yield(Data(repeating: 0, count: 6_400))
    do {
        let state = try await turn.run(audio: input.stream, source: .pushToTalk) { update in
            if update.state == .listening {
                check("voice partial arrives before final upload", client.uploads.count == 1 && client.uploads[0].final == false)
                input.continuation.yield(Data(repeating: 0, count: 400))
                input.continuation.finish()
            }
        }
        check("voice upload drains PCM before one empty final marker",
              state == .done && client.uploads.map(\.sequence) == [0, 1, 2]
                && client.uploads.map(\.final) == [false, false, true]
                && client.uploads.map { $0.pcm.count } == [6_400, 400, 0])
    } catch {
        check("voice stream reaches completion", false, error.localizedDescription)
    }

    let openingClient = FixtureVoiceTransport()
    let openingTurn = VoiceStream(transport: openingClient)
    openingClient.onCreate = { [weak openingTurn] in openingTurn?.cancel() }
    let empty = AsyncThrowingStream<Data, Error>.makeStream()
    empty.continuation.finish()
    do {
        _ = try await openingTurn.run(audio: empty.stream, source: .wakeWord) { _ in }
        check("voice cancel while creating never uploads", false)
    } catch {
        check("voice cancel while creating closes the returned session without uploading",
              error is CancellationError && openingClient.cancelled && openingClient.uploads.isEmpty)
    }

    let failingClient = FixtureVoiceTransport()
    failingClient.failUpload = true
    let failingTurn = VoiceStream(transport: failingClient)
    let failedInput = AsyncThrowingStream<Data, Error>.makeStream()
    failedInput.continuation.yield(Data(repeating: 0, count: 4))
    failedInput.continuation.finish()
    do {
        _ = try await failingTurn.run(audio: failedInput.stream, source: .pushToTalk) { _ in }
        check("voice upload failure never finalizes", false)
    } catch {
        check("voice upload failure never finalizes", failingClient.uploads.isEmpty)
    }
}
