import Foundation

public enum VoiceStreamError: LocalizedError {
    case noAudio, tooLong, uploadBacklog, invalidResponse, timedOut

    public var errorDescription: String? {
        switch self {
        case .noAudio: return "No audio was captured. Try speaking after the listening cue."
        case .tooLong: return "Voice commands can be up to 30 seconds. Try a shorter request."
        case .uploadBacklog: return "Local speech recognition couldn't keep up. Try again."
        case .invalidResponse: return "The local voice session was interrupted. Try again."
        case .timedOut: return "Loki took too long to respond. Try again."
        }
    }
}

public enum VoiceActivationSource: String {
    case pushToTalk = "push_to_talk"
    case wakeWord = "wake_word"
}

public struct VoiceEvent: Decodable {
    public let sequence: Int
    public let type: String
    public let text: String?
    public let content: String?
    public let messageType: String?
    public let status: String?
    public let approval: ApprovalRequest?
    public let steps: [String]?
    public let statuses: [String]?
    public let currentStep: Int?

    enum CodingKeys: String, CodingKey {
        case sequence, type, text, content, status, approval, steps, statuses
        case messageType = "message_type"
        case currentStep = "current_step"
    }
}

public struct VoiceUpdate: Decodable {
    public enum State: String, Decodable {
        case listening, finalizing, processing, speaking, done, cancelled, error
        case awaitingReply = "awaiting_reply"

        var terminal: Bool { self == .done || self == .cancelled || self == .error }
    }

    public let state: State
    public let cursor: Int
    public let events: [VoiceEvent]
}

@MainActor
public protocol VoiceTransport: AnyObject {
    func createVoiceSession(source: VoiceActivationSource) async throws -> String
    func pushVoiceAudio(sessionID: String, sequence: Int, pcm: Data, final: Bool) async throws
    func pollVoiceEvents(sessionID: String, after: Int) async throws -> VoiceUpdate
    func cancelVoiceSession(sessionID: String) async
}

/// One recording, with independent upload and event polling. Finishing the PCM stream is the
/// only path that sends a final marker; an error or a cancelled capture never submits audio.
@MainActor
public final class VoiceStream {
    public private(set) var sessionID: String?
    private let transport: VoiceTransport
    private var stopped = false
    private var finalSentAt: TimeInterval?

    public init(transport: VoiceTransport) { self.transport = transport }

    public func cancel() {
        guard !stopped else { return }
        stopped = true
        if let id = sessionID {
            Task { await transport.cancelVoiceSession(sessionID: id) }
        }
    }

    public func run(
        audio: AsyncThrowingStream<Data, Error>,
        source: VoiceActivationSource,
        onUpdate: @escaping @MainActor (VoiceUpdate) async -> Void
    ) async throws -> VoiceUpdate.State {
        do {
            try checkActive()
            let id = try await transport.createVoiceSession(source: source)
            // Let creation finish even if the UI is cancelled, so the returned session can be closed.
            if stopped || Task.isCancelled {
                await transport.cancelVoiceSession(sessionID: id)
                throw CancellationError()
            }
            sessionID = id

            let terminal = try await withThrowingTaskGroup(of: VoiceUpdate.State?.self) { group in
                group.addTask {
                    try await self.upload(audio, id: id)
                    return nil
                }
                group.addTask { try await self.poll(id: id, onUpdate: onUpdate) }
                while let child = try await group.next() {
                    if let state = child {
                        group.cancelAll()
                        return state
                    }
                }
                throw VoiceStreamError.invalidResponse
            }
            stopped = true
            return terminal
        } catch {
            cancel()
            throw error
        }
    }

    private func upload(_ audio: AsyncThrowingStream<Data, Error>, id: String) async throws {
        var sequence = 0
        for try await pcm in audio {
            try checkActive()
            guard !pcm.isEmpty else { continue }
            try await transport.pushVoiceAudio(sessionID: id, sequence: sequence, pcm: pcm, final: false)
            sequence += 1
        }
        try checkActive()
        guard sequence > 0 else { throw VoiceStreamError.noAudio }
        finalSentAt = ProcessInfo.processInfo.systemUptime
        try await transport.pushVoiceAudio(sessionID: id, sequence: sequence, pcm: Data(), final: true)
    }

    private func poll(
        id: String, onUpdate: @MainActor (VoiceUpdate) async -> Void
    ) async throws -> VoiceUpdate.State {
        var cursor = 0
        while true {
            try checkActive()
            if let started = finalSentAt, ProcessInfo.processInfo.systemUptime - started > 300 {
                throw VoiceStreamError.timedOut
            }
            let batch = try await transport.pollVoiceEvents(sessionID: id, after: cursor)
            try checkActive()
            for event in batch.events {
                guard event.sequence > 0, event.sequence - 1 == cursor else {
                    throw VoiceStreamError.invalidResponse
                }
                cursor = event.sequence
            }
            guard cursor == batch.cursor else { throw VoiceStreamError.invalidResponse }
            await onUpdate(batch)
            if batch.state.terminal { return batch.state }
        }
    }

    private func checkActive() throws {
        if stopped { throw CancellationError() }
        try Task.checkCancellation()
    }
}
