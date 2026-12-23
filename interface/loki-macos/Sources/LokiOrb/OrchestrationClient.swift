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
    /// Typed approval request when paused at the safety gate. Older servers omit it.
    let approval: ApprovalRequest?
    /// Structured plan step list and per-step status (`pending`/`active`/`done`/`skipped`/`failed`).
    let plan: [String]?
    let stepStatuses: [String]?
    /// Full, append-only message log for the job. Older servers may omit it.
    let messages: [JobMessage]
    /// Top-level error text (e.g. "Job not found"), present on non-job error responses.
    let message: String?

    enum CodingKeys: String, CodingKey {
        case status
        case result
        case question
        case approval
        case plan
        case stepStatuses = "step_statuses"
        case messages
        case message
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        status = try c.decode(String.self, forKey: .status)
        result = try? c.decodeIfPresent(OrchestrateResultPayload.self, forKey: .result)
        question = try? c.decodeIfPresent(String.self, forKey: .question)
        approval = try? c.decodeIfPresent(ApprovalRequest.self, forKey: .approval)
        plan = try? c.decodeIfPresent([String].self, forKey: .plan)
        stepStatuses = try? c.decodeIfPresent([String].self, forKey: .stepStatuses)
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

    private struct OllamaPullRequest: Encodable {
        let tag: String
        let autoSelect: Bool
        let ollamaHost: String?

        enum CodingKeys: String, CodingKey {
            case tag
            case autoSelect = "auto_select"
            case ollamaHost = "ollama_host"
        }
    }

    private struct ScreenFramePayload: Encodable {
        struct Display: Encodable {
            let id: UInt32
            let x: Double
            let y: Double
            let widthPt: Double
            let heightPt: Double
            let scale: Double

            enum CodingKeys: String, CodingKey {
                case id, x, y, scale
                case widthPt = "width_pt"
                case heightPt = "height_pt"
            }
        }

        let seq: UInt32
        let ts: Double
        let width: Int
        let height: Int
        let changedRect: [Int]
        let display: Display
        let jpegB64: String

        enum CodingKeys: String, CodingKey {
            case seq, ts, width, height, display
            case changedRect = "changed_rect"
            case jpegB64 = "jpeg_b64"
        }
    }

    private let externalEndpoint: LocalAPIEndpoint?
    private let launchConnection: ManagedBackend.Connection?
    private let decoder = JSONDecoder()
    private let encoder = JSONEncoder()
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

    // MARK: - Core HTTP Helpers

    private func request(
        _ path: String,
        method: String,
        query: [URLQueryItem] = [],
        timeout: TimeInterval? = nil,
        headers: [String: String] = [:]
    ) async throws -> URLRequest {
        var req: URLRequest
        if let connection = managedConnection {
            req = try connection.endpoint.authorizedRequest(path, method: method, token: connection.token, query: query)
        } else if ManagedBackend.shared.isManaged {
            throw BackendUnavailable.starting
        } else {
            guard let endpoint else { throw LocalAPIError.invalidEndpoint }
            let token = try await LocalAPICredential.shared.token()
            req = try endpoint.authorizedRequest(path, method: method, token: token, query: query)
        }
        if let timeout { req.timeoutInterval = timeout }
        for (key, value) in headers { req.setValue(value, forHTTPHeaderField: key) }
        return req
    }

    private func serverErrorMessage(from data: Data) -> String? {
        guard let msg = (try? decoder.decode(ServerErrorEnvelope.self, from: data))?.message,
            !msg.isEmpty
        else { return nil }
        return msg
    }

    private func send(_ request: URLRequest, accepting expectedStatus: Int? = nil) async throws -> Data {
        try Task.checkCancellation()
        let (data, response) = try await session.data(for: request)
        if ManagedBackend.shared.isManaged, launchConnection == nil,
            let auth = request.value(forHTTPHeaderField: "Authorization"),
            managedConnection.map({ "Bearer \($0.token)" }) != auth
        {
            throw BackendUnavailable.starting
        }
        guard let http = response as? HTTPURLResponse else { throw URLError(.badServerResponse) }
        if http.statusCode == 401 { throw LocalAPIError.unauthorized }
        if http.statusCode == 403 {
            if let msg = serverErrorMessage(from: data), msg != "Local native clients only" {
                throw OrchestrationServerError(statusCode: 403, message: msg)
            }
            throw LocalAPIError.unauthorized
        }
        guard (200..<300).contains(http.statusCode) || http.statusCode == expectedStatus else {
            if let msg = serverErrorMessage(from: data) {
                throw OrchestrationServerError(statusCode: http.statusCode, message: msg)
            }
            throw URLError(.badServerResponse)
        }
        return data
    }

    private func get<T: Decodable>(
        _ path: String,
        query: [URLQueryItem] = [],
        timeout: TimeInterval? = nil,
        accepting expectedStatus: Int? = nil
    ) async throws -> T {
        let req = try await request(path, method: "GET", query: query, timeout: timeout)
        return try decoder.decode(T.self, from: try await send(req, accepting: expectedStatus))
    }

    private func post<T: Decodable>(_ path: String, timeout: TimeInterval? = nil) async throws -> T {
        let req = try await request(path, method: "POST", timeout: timeout)
        return try decoder.decode(T.self, from: try await send(req))
    }

    private func postJSON<Body: Encodable, T: Decodable>(
        _ path: String,
        body: Body,
        timeout: TimeInterval? = nil,
        headers: [String: String] = [:]
    ) async throws -> T {
        var allHeaders = headers
        allHeaders["Content-Type"] = "application/json"
        var req = try await request(path, method: "POST", timeout: timeout, headers: allHeaders)
        req.httpBody = try encoder.encode(body)
        return try decoder.decode(T.self, from: try await send(req))
    }

    private func postJSON<Body: Encodable>(
        _ path: String,
        body: Body,
        timeout: TimeInterval? = nil
    ) async throws {
        var req = try await request(
            path, method: "POST", timeout: timeout,
            headers: ["Content-Type": "application/json"]
        )
        req.httpBody = try encoder.encode(body)
        _ = try await send(req)
    }

    // MARK: - Commands & Status

    func sendTextCommand(_ command: String) async throws -> AcceptedJobResponse {
        try await postJSON("assist", body: ["command": command], headers: ["X-Loki-Client-TTS": "1"])
    }

    func sendVoiceAudio(_ wavData: Data) async throws -> AcceptedJobResponse {
        var req = try await request(
            "assist/audio", method: "POST",
            headers: ["Content-Type": "audio/wav", "X-Loki-Client-TTS": "1"]
        )
        req.httpBody = wavData
        return try decoder.decode(AcceptedJobResponse.self, from: try await send(req))
    }

    func pollResult(jobId: String, waitMs: Int = 400, after: Int = 0) async throws -> JobPollResponse {
        try await get(
            "result/\(jobId)",
            query: [
                URLQueryItem(name: "wait_ms", value: String(waitMs)),
                URLQueryItem(name: "after", value: String(after)),
            ],
            timeout: 5,
            accepting: 404
        )
    }

    func sendReply(jobId: String, reply: String) async throws {
        try await postJSON("reply/\(jobId)", body: ["reply": reply])
    }

    func sendApproval(jobId: String, approvalId: String, approved: Bool) async throws {
        try await postJSON(
            "reply/\(jobId)",
            body: ApprovalReplyPayload(approvalId: approvalId, approved: approved)
        )
    }

    /// Read-only reachability check against `GET /health`.
    func checkHealth() async -> Bool {
        guard let endpoint else { return false }
        return (try? await send(endpoint.healthRequest())) != nil
    }

    func checkReadiness() async throws -> ServerReadiness {
        try await get("ready", timeout: 5, accepting: 503)
    }

    func setupVoice() async throws {
        let req = try await request("voice/setup", method: "POST")
        _ = try await send(req, accepting: 409)
    }

    // MARK: - Models

    func fetchModels(ollamaHost: String? = nil) async throws -> ModelInventory {
        var query: [URLQueryItem] = []
        if let host = ollamaHost?.trimmingCharacters(in: .whitespacesAndNewlines), !host.isEmpty {
            query.append(URLQueryItem(name: "ollama_host", value: host))
        }
        return try await get("models", query: query, timeout: 8)
    }

    func selectModel(_ selection: ModelSelectRequest) async throws -> ActiveLLMConfig {
        let response: ModelSelectResponse = try await postJSON("models/select", body: selection, timeout: 10)
        return response.active
    }

    func startOllamaPull(tag: String, host: String? = nil, autoSelect: Bool = true) async throws -> OllamaPullJob {
        let trimmedHost = host?.trimmingCharacters(in: .whitespacesAndNewlines)
        let body = OllamaPullRequest(
            tag: tag,
            autoSelect: autoSelect,
            ollamaHost: trimmedHost?.isEmpty == false ? trimmedHost : nil
        )
        return try await postJSON("models/ollama/pull", body: body, timeout: 10)
    }

    func pollOllamaPull(id: String) async throws -> OllamaPullJob {
        try await get("models/ollama/pull/\(id)", timeout: 5)
    }

    func cancelOllamaPull(id: String) async throws -> OllamaPullJob {
        try await post("models/ollama/pull/\(id)/cancel", timeout: 5)
    }

    func inspectHFRepo(repoId: String, revision: String = "main") async throws -> HFRepoInspection {
        try await get(
            "models/hf/inspect",
            query: [
                URLQueryItem(name: "repo_id", value: repoId),
                URLQueryItem(name: "revision", value: revision),
            ],
            timeout: 15
        )
    }

    func startHFDownload(_ body: HFDownloadRequest) async throws -> HFDownloadJob {
        try await postJSON("models/hf/download", body: body, timeout: 15)
    }

    func pollHFDownload(id: String) async throws -> HFDownloadJob {
        try await get("models/hf/download/\(id)", timeout: 5)
    }

    func cancelHFDownload(id: String) async throws -> HFDownloadJob {
        try await post("models/hf/download/\(id)/cancel", timeout: 5)
    }

    // MARK: - Fire-and-Forget & Vision

    func stopServerSpeech() { postInBackground("tts/stop") }
    func cancelActiveJob() { postInBackground("cancel") }
    func resetContext() { postInBackground("context/reset") }

    private func postInBackground(_ path: String) {
        Task {
            guard let req = try? await request(path, method: "POST", timeout: 2) else { return }
            _ = try? await send(req)
        }
    }

    /// Returns false when the server refuses frames (strict offline or the 8 GB memory profile),
    /// so the caller can stop capturing instead of encoding frames nobody reads.
    @discardableResult
    func uploadScreenFrame(_ frame: CapturedScreenFrame) async -> Bool {
        let payload = ScreenFramePayload(
            seq: frame.seq,
            ts: frame.ts,
            width: frame.width,
            height: frame.height,
            changedRect: frame.changedRect,
            display: .init(
                id: frame.display.id,
                x: frame.display.x,
                y: frame.display.y,
                widthPt: frame.display.widthPt,
                heightPt: frame.display.heightPt,
                scale: frame.display.scale
            ),
            jpegB64: frame.jpeg.base64EncodedString()
        )
        do {
            try await postJSON("screen/frame", body: payload, timeout: 3)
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
        let created: CreatedVoiceSession = try await postJSON(
            "voice/session",
            body: ["activation_source": source.rawValue],
            timeout: 8,
            headers: ["X-Loki-Client-TTS": "1"]
        )
        _ = try voicePath(created.sessionID, "events")
        return created.sessionID
    }

    func pushVoiceAudio(sessionID: String, sequence: Int, pcm: Data, final: Bool) async throws {
        var req = try await request(
            voicePath(sessionID, "audio"),
            method: "POST",
            query: [
                URLQueryItem(name: "seq", value: String(sequence)),
                URLQueryItem(name: "final", value: final ? "1" : "0"),
            ],
            timeout: final ? 30 : 4,
            headers: ["Content-Type": "application/octet-stream"]
        )
        req.httpBody = pcm
        let ack = try decoder.decode(VoiceAudioAck.self, from: try await send(req))
        guard ack.accepted, ack.nextSequence == sequence + 1 else {
            throw VoiceStreamError.invalidResponse
        }
    }

    func pollVoiceEvents(sessionID: String, after: Int) async throws -> VoiceUpdate {
        try await get(
            voicePath(sessionID, "events"),
            query: [
                URLQueryItem(name: "after", value: String(after)),
                URLQueryItem(name: "wait_ms", value: "1000"),
            ],
            timeout: 4
        )
    }

    func sendVoiceReply(sessionID: String, reply: String) async throws {
        try await postJSON(voicePath(sessionID, "reply"), body: ["reply": reply], timeout: 5)
    }

    func sendVoiceApproval(sessionID: String, approvalId: String, approved: Bool) async throws {
        try await postJSON(
            voicePath(sessionID, "reply"),
            body: ApprovalReplyPayload(approvalId: approvalId, approved: approved),
            timeout: 5
        )
    }

    func cancelVoiceSession(sessionID: String) async {
        guard let path = try? voicePath(sessionID, "cancel"),
            let req = try? await request(path, method: "POST", timeout: 2)
        else { return }
        _ = try? await send(req)
    }

    private func voicePath(_ sessionID: String, _ action: String) throws -> String {
        guard sessionID.utf8.count == 32,
            sessionID.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) })
        else { throw VoiceStreamError.invalidResponse }
        return "voice/session/\(sessionID)/\(action)"
    }
}
