import Foundation
import LokiOrbCore

struct AcceptedJobResponse: Decodable {
    let status: String
    let jobId: String
    let transcription: String?

    enum CodingKeys: String, CodingKey {
        case status
        case jobId = "job_id"
        case transcription
    }
}

struct OrchestrationServerError: LocalizedError {
    let statusCode: Int
    let message: String

    var errorDescription: String? { message }
}

private struct ServerErrorEnvelope: Decodable {
    let message: String?
}

struct ServerReadiness: Decodable {
    struct Component: Decodable {
        let state: String
        let detail: String?
    }

    let profile: String
    /// "8gb" or "standard"; older servers omit it.
    let memoryProfile: String?
    /// Active LLM backend and display name; older servers omit it.
    let activeLlm: ActiveLLMSummary?
    let components: [String: Component]
    /// Which models are resident (`llm`, `embeddings`, `tts`, `stt`); older servers omit it.
    let loadedModels: [String: Bool]?
    /// Physical footprint of the server process in MB; nil off macOS or on older servers.
    let physFootprintMb: Double?
    /// Last thermal level pushed by the runtime supervisor.
    let thermalLevel: String?

    enum CodingKeys: String, CodingKey {
        case profile
        case memoryProfile = "memory_profile"
        case activeLlm = "active_llm"
        case components
        case loadedModels = "loaded_models"
        case physFootprintMb = "phys_footprint_mb"
        case thermalLevel = "thermal_level"
    }

    private static let modelTitles = [
        ("llm", "Language model"),
        ("embeddings", "Search"),
        ("stt", "Speech recognition"),
        ("tts", "Voice"),
    ]

    /// One line for the UI, e.g. "Server memory 312 MB · Resident: Language model · Thermal: nominal".
    /// Nil when the server reports none of these fields.
    var runtimeSummary: String? {
        var parts: [String] = []
        if let mb = physFootprintMb { parts.append("Server memory \(Int(mb.rounded())) MB") }
        if let loaded = loadedModels {
            let names = Self.modelTitles.filter { loaded[$0.0] == true }.map(\.1)
            parts.append("Resident: " + (names.isEmpty ? "none" : names.joined(separator: ", ")))
        }
        if let thermal = thermalLevel { parts.append("Thermal: \(thermal)") }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }
}

struct OrchestrateResultPayload: Decodable {
    let status: String
    let message: String?
    let spokenMessage: String?

    enum CodingKeys: String, CodingKey {
        case status
        case message
        case spokenMessage = "spoken_message"
    }
}

/// One entry of the server's per-job message log (`transcription`, `plan`, `thinking`, `step`,
/// `question`, `answer`).
struct JobMessage: Decodable {
    let type: String
    let content: String

    init(type: String, content: String) {
        self.type = type
        self.content = content
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        type = (try? c.decode(String.self, forKey: .type)) ?? ""
        content = (try? c.decode(String.self, forKey: .content)) ?? ""
    }

    enum CodingKeys: String, CodingKey {
        case type
        case content
    }
}

struct JobPollResponse: Decodable {
    let status: String
    let result: OrchestrateResultPayload?
    let question: String?
    /// Full, append-only message log for the job. Older servers may omit it.
    let messages: [JobMessage]
    /// Top-level error text (e.g. "Job not found"), present on non-job error responses.
    let message: String?

    enum CodingKeys: String, CodingKey {
        case status
        case result
        case question
        case messages
        case message
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        status = try c.decode(String.self, forKey: .status)
        result = try? c.decodeIfPresent(OrchestrateResultPayload.self, forKey: .result)
        question = try? c.decodeIfPresent(String.self, forKey: .question)
        messages = (try? c.decodeIfPresent([JobMessage].self, forKey: .messages)) ?? []
        message = try? c.decodeIfPresent(String.self, forKey: .message)
    }
}

private final class LocalAPICredential: @unchecked Sendable {
    static let shared = LocalAPICredential()
    private let queue = DispatchQueue(label: "com.loki.assistant.local-api")
    private var cachedToken: String?

    func token() async throws -> String {
        try await withCheckedThrowingContinuation { continuation in
            queue.async {
                if let cached = self.cachedToken { return continuation.resume(returning: cached) }
                do {
                    let token = try self.load()
                    self.cachedToken = token
                    continuation.resume(returning: token)
                } catch {
                    continuation.resume(throwing: error)
                }
            }
        }
    }

    private func load() throws -> String {
        if let override = ProcessInfo.processInfo.environment["LOKI_API_TOKEN"] {
            guard LocalAPIEndpoint.validToken(override) else {
                throw LocalAPIError.missingCredential
            }
            return override
        }

        let process = Process()
        let output = Pipe()
        let finished = DispatchSemaphore(value: 0)
        let keychain = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Keychains/login.keychain-db").path
        process.executableURL = URL(fileURLWithPath: "/usr/bin/security")
        process.arguments = [
            "find-generic-password", "-s", "com.loki.assistant.local-api", "-a", "orchestration",
            "-w", keychain,
        ]
        process.standardInput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        process.standardOutput = output
        process.terminationHandler = { _ in finished.signal() }
        do {
            try process.run()
        } catch {
            throw LocalAPIError.missingCredential
        }
        if finished.wait(timeout: .now() + 10) == .timedOut {
            if process.isRunning { process.terminate() }
            throw LocalAPIError.missingCredential
        }
        guard process.terminationStatus == 0,
            var token = String(
                data: output.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8)
        else { throw LocalAPIError.missingCredential }
        if token.hasSuffix("\n") { token.removeLast() }
        guard LocalAPIEndpoint.validToken(token) else { throw LocalAPIError.missingCredential }
        return token
    }
}

@MainActor
final class OrchestrationClient {
    private enum BackendUnavailable: LocalizedError {
        case starting

        var errorDescription: String? { "Loki's local backend is not running. Check Permissions & Health." }
    }

    private let externalEndpoint: LocalAPIEndpoint?
    private let launchConnection: ManagedBackend.Connection?
    private let session = URLSession(
        configuration: LocalAPITransport.configuration(), delegate: LocalAPITransport(),
        delegateQueue: nil
    )

    private var managedConnection: ManagedBackend.Connection? { launchConnection ?? ManagedBackend.shared.connection }
    private var endpoint: LocalAPIEndpoint? { managedConnection?.endpoint ?? externalEndpoint }
    var baseURLString: String {
        endpoint?.url.absoluteString ?? (ManagedBackend.shared.isManaged ? "Managed by Loki" : "Invalid local server address")
    }

    init(launchConnection: ManagedBackend.Connection? = nil) {
        self.launchConnection = launchConnection
        let baseStr =
            ProcessInfo.processInfo.environment["LOKI_ORCHESTRATION_BASE"]
            ?? "http://127.0.0.1:9820"
        externalEndpoint = ManagedBackend.shared.isManaged ? nil : (try? LocalAPIEndpoint(baseStr))
    }

    deinit { session.invalidateAndCancel() }

    private func request(_ path: String, method: String, query: [URLQueryItem] = []) async throws
        -> URLRequest
    {
        if let connection = managedConnection {
            return try connection.endpoint.authorizedRequest(path, method: method, token: connection.token, query: query)
        }
        if ManagedBackend.shared.isManaged { throw BackendUnavailable.starting }
        guard let endpoint else { throw LocalAPIError.invalidEndpoint }
        let token = try await LocalAPICredential.shared.token()
        return try endpoint.authorizedRequest(path, method: method, token: token, query: query)
    }

    private func send(_ request: URLRequest, accepting expectedStatus: Int? = nil) async throws
        -> Data
    {
        try Task.checkCancellation()
        let (data, response) = try await session.data(for: request)
        if ManagedBackend.shared.isManaged, launchConnection == nil,
            let auth = request.value(forHTTPHeaderField: "Authorization"),
            managedConnection.map({ "Bearer \($0.token)" }) != auth {
            throw BackendUnavailable.starting
        }
        guard let http = response as? HTTPURLResponse else { throw URLError(.badServerResponse) }
        if http.statusCode == 401 { throw LocalAPIError.unauthorized }
        if http.statusCode == 403 {
            if let envelope = try? JSONDecoder().decode(ServerErrorEnvelope.self, from: data),
                let msg = envelope.message, !msg.isEmpty,
                msg != "Local native clients only"
            {
                throw OrchestrationServerError(statusCode: 403, message: msg)
            }
            throw LocalAPIError.unauthorized
        }
        guard (200..<300).contains(http.statusCode) || http.statusCode == expectedStatus else {
            if let envelope = try? JSONDecoder().decode(ServerErrorEnvelope.self, from: data),
                let msg = envelope.message, !msg.isEmpty
            {
                throw OrchestrationServerError(statusCode: http.statusCode, message: msg)
            }
            throw URLError(.badServerResponse)
        }
        return data
    }

    func sendTextCommand(_ command: String) async throws -> AcceptedJobResponse {
        var req = try await request("assist", method: "POST")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue("1", forHTTPHeaderField: "X-Loki-Client-TTS")
        req.httpBody = try JSONSerialization.data(withJSONObject: ["command": command])

        let data = try await send(req)
        return try JSONDecoder().decode(AcceptedJobResponse.self, from: data)
    }

    func sendVoiceAudio(_ wavData: Data) async throws -> AcceptedJobResponse {
        var req = try await request("assist/audio", method: "POST")
        req.setValue("audio/wav", forHTTPHeaderField: "Content-Type")
        req.setValue("1", forHTTPHeaderField: "X-Loki-Client-TTS")
        req.httpBody = wavData

        let data = try await send(req)
        return try JSONDecoder().decode(AcceptedJobResponse.self, from: data)
    }

    func pollResult(jobId: String, waitMs: Int = 400, after: Int = 0) async throws
        -> JobPollResponse
    {
        let query = [
            URLQueryItem(name: "wait_ms", value: String(waitMs)),
            URLQueryItem(name: "after", value: String(after)),
        ]
        var req = try await request("result/\(jobId)", method: "GET", query: query)
        req.timeoutInterval = 5
        let data = try await send(req, accepting: 404)
        return try JSONDecoder().decode(JobPollResponse.self, from: data)
    }

    func sendReply(jobId: String, reply: String) async throws {
        var req = try await request("reply/\(jobId)", method: "POST")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONSerialization.data(withJSONObject: ["reply": reply])
        _ = try await send(req)
    }

    /// Read-only reachability check against `GET /health`.
    func checkHealth() async -> Bool {
        guard let endpoint else { return false }
        return (try? await send(endpoint.healthRequest())) != nil
    }

    func checkReadiness() async throws -> ServerReadiness {
        var req = try await request("ready", method: "GET")
        req.timeoutInterval = 5
        let data = try await send(req, accepting: 503)
        return try JSONDecoder().decode(ServerReadiness.self, from: data)
    }

    func setupVoice() async throws {
        let req = try await request("voice/setup", method: "POST")
        _ = try await send(req, accepting: 409)
    }

    func fetchModels(ollamaHost: String? = nil) async throws -> ModelInventory {
        var query: [URLQueryItem] = []
        if let host = ollamaHost?.trimmingCharacters(in: .whitespacesAndNewlines), !host.isEmpty {
            query.append(URLQueryItem(name: "ollama_host", value: host))
        }
        var req = try await request("models", method: "GET", query: query)
        req.timeoutInterval = 8
        let data = try await send(req)
        return try JSONDecoder().decode(ModelInventory.self, from: data)
    }

    func selectModel(_ selection: ModelSelectRequest) async throws -> ActiveLLMConfig {
        var req = try await request("models/select", method: "POST")
        req.timeoutInterval = 10
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONEncoder().encode(selection)
        let data = try await send(req)
        return try JSONDecoder().decode(ModelSelectResponse.self, from: data).active
    }

    func startOllamaPull(tag: String, host: String? = nil, autoSelect: Bool = true) async throws
        -> OllamaPullJob
    {
        var req = try await request("models/ollama/pull", method: "POST")
        req.timeoutInterval = 10
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        var body: [String: Any] = ["tag": tag, "auto_select": autoSelect]
        if let host = host?.trimmingCharacters(in: .whitespacesAndNewlines), !host.isEmpty {
            body["ollama_host"] = host
        }
        req.httpBody = try JSONSerialization.data(withJSONObject: body)
        let data = try await send(req)
        return try JSONDecoder().decode(OllamaPullJob.self, from: data)
    }

    func pollOllamaPull(id: String) async throws -> OllamaPullJob {
        var req = try await request("models/ollama/pull/\(id)", method: "GET")
        req.timeoutInterval = 5
        let data = try await send(req)
        return try JSONDecoder().decode(OllamaPullJob.self, from: data)
    }

    func cancelOllamaPull(id: String) async throws -> OllamaPullJob {
        var req = try await request("models/ollama/pull/\(id)/cancel", method: "POST")
        req.timeoutInterval = 5
        let data = try await send(req)
        return try JSONDecoder().decode(OllamaPullJob.self, from: data)
    }

    func inspectHFRepo(repoId: String, revision: String = "main") async throws -> HFRepoInspection {
        let query = [
            URLQueryItem(name: "repo_id", value: repoId),
            URLQueryItem(name: "revision", value: revision),
        ]
        var req = try await request("models/hf/inspect", method: "GET", query: query)
        req.timeoutInterval = 15
        let data = try await send(req)
        return try JSONDecoder().decode(HFRepoInspection.self, from: data)
    }

    func startHFDownload(_ body: HFDownloadRequest) async throws -> HFDownloadJob {
        var req = try await request("models/hf/download", method: "POST")
        req.timeoutInterval = 15
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONEncoder().encode(body)
        let data = try await send(req)
        return try JSONDecoder().decode(HFDownloadJob.self, from: data)
    }

    func pollHFDownload(id: String) async throws -> HFDownloadJob {
        var req = try await request("models/hf/download/\(id)", method: "GET")
        req.timeoutInterval = 5
        let data = try await send(req)
        return try JSONDecoder().decode(HFDownloadJob.self, from: data)
    }

    func cancelHFDownload(id: String) async throws -> HFDownloadJob {
        var req = try await request("models/hf/download/\(id)/cancel", method: "POST")
        req.timeoutInterval = 5
        let data = try await send(req)
        return try JSONDecoder().decode(HFDownloadJob.self, from: data)
    }

    func stopServerSpeech() {
        postInBackground("tts/stop")
    }

    func cancelActiveJob() {
        postInBackground("cancel")
    }

    private func postInBackground(_ path: String) {
        Task {
            guard var req = try? await request(path, method: "POST") else { return }
            req.timeoutInterval = 2
            _ = try? await send(req)
        }
    }

    /// Returns false when the server refuses frames (strict offline or the 8 GB memory profile),
    /// so the caller can stop capturing instead of encoding frames nobody reads.
    @discardableResult
    func uploadScreenFrame(_ frame: CapturedScreenFrame) async -> Bool {
        guard var req = try? await request("screen/frame", method: "POST") else { return true }
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.timeoutInterval = 3
        let payload: [String: Any] = [
            "seq": frame.seq,
            "ts": frame.ts,
            "width": frame.width,
            "height": frame.height,
            "changed_rect": frame.changedRect,
            "display": [
                "id": frame.display.id,
                "x": frame.display.x,
                "y": frame.display.y,
                "width_pt": frame.display.widthPt,
                "height_pt": frame.display.heightPt,
                "scale": frame.display.scale,
            ],
            "jpeg_b64": frame.jpeg.base64EncodedString(),
        ]
        guard let body = try? JSONSerialization.data(withJSONObject: payload) else { return true }
        req.httpBody = body
        do {
            _ = try await send(req)
        } catch LocalAPIError.unauthorized {
            return false
        } catch let err as OrchestrationServerError where err.statusCode == 403 {
            return false
        } catch {}
        return true
    }
}

extension OrchestrationClient: VoiceTransport {
    private struct CreatedVoiceSession: Decodable {
        let sessionID: String
        enum CodingKeys: String, CodingKey { case sessionID = "session_id" }
    }

    private struct VoiceAudioAck: Decodable {
        let accepted: Bool
        let nextSequence: Int
        enum CodingKeys: String, CodingKey {
            case accepted
            case nextSequence = "next_sequence"
        }
    }

    func createVoiceSession(source: VoiceActivationSource) async throws -> String {
        var req = try await request("voice/session", method: "POST")
        req.timeoutInterval = 8
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue("1", forHTTPHeaderField: "X-Loki-Client-TTS")
        req.httpBody = try JSONEncoder().encode(["activation_source": source.rawValue])
        let response = try await send(req)
        let id = try JSONDecoder().decode(CreatedVoiceSession.self, from: response).sessionID
        _ = try voicePath(id, "events")
        return id
    }

    func pushVoiceAudio(sessionID: String, sequence: Int, pcm: Data, final: Bool) async throws {
        let query = [
            URLQueryItem(name: "seq", value: String(sequence)),
            URLQueryItem(name: "final", value: final ? "1" : "0"),
        ]
        var req = try await request(voicePath(sessionID, "audio"), method: "POST", query: query)
        req.timeoutInterval = final ? 30 : 4
        req.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        req.httpBody = pcm
        let response = try await send(req)
        let ack = try JSONDecoder().decode(VoiceAudioAck.self, from: response)
        guard ack.accepted, ack.nextSequence == sequence + 1 else {
            throw VoiceStreamError.invalidResponse
        }
    }

    func pollVoiceEvents(sessionID: String, after: Int) async throws -> VoiceUpdate {
        let query = [
            URLQueryItem(name: "after", value: String(after)),
            URLQueryItem(name: "wait_ms", value: "1000"),
        ]
        var req = try await request(voicePath(sessionID, "events"), method: "GET", query: query)
        req.timeoutInterval = 4
        let response = try await send(req)
        return try JSONDecoder().decode(VoiceUpdate.self, from: response)
    }

    func sendVoiceReply(sessionID: String, reply: String) async throws {
        var req = try await request(voicePath(sessionID, "reply"), method: "POST")
        req.timeoutInterval = 5
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONEncoder().encode(["reply": reply])
        _ = try await send(req)
    }

    func cancelVoiceSession(sessionID: String) async {
        guard let path = try? voicePath(sessionID, "cancel"),
            var req = try? await request(path, method: "POST")
        else { return }
        req.timeoutInterval = 2
        _ = try? await send(req)
    }

    private func voicePath(_ sessionID: String, _ action: String) throws -> String {
        guard sessionID.utf8.count == 32,
            sessionID.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) })
        else { throw VoiceStreamError.invalidResponse }
        return "voice/session/\(sessionID)/\(action)"
    }
}
