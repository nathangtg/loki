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

struct ServerReadiness: Decodable {
    struct Component: Decodable {
        let state: String
        let detail: String?
    }

    let profile: String
    let components: [String: Component]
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
            guard LocalAPIEndpoint.validToken(override) else { throw LocalAPIError.missingCredential }
            return override
        }

        let process = Process()
        let output = Pipe()
        let finished = DispatchSemaphore(value: 0)
        let keychain = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Keychains/login.keychain-db").path
        process.executableURL = URL(fileURLWithPath: "/usr/bin/security")
        process.arguments = [
            "find-generic-password", "-s", "com.loki.assistant.local-api", "-a", "orchestration", "-w", keychain,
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
            var token = String(data: output.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8)
        else { throw LocalAPIError.missingCredential }
        if token.hasSuffix("\n") { token.removeLast() }
        guard LocalAPIEndpoint.validToken(token) else { throw LocalAPIError.missingCredential }
        return token
    }
}

final class OrchestrationClient {
    private let endpoint: LocalAPIEndpoint?
    private let session = URLSession(
        configuration: LocalAPITransport.configuration(), delegate: LocalAPITransport(), delegateQueue: nil
    )

    var baseURLString: String { endpoint?.url.absoluteString ?? "Invalid local server address" }

    init() {
        let baseStr = ProcessInfo.processInfo.environment["LOKI_ORCHESTRATION_BASE"] ?? "http://127.0.0.1:9820"
        endpoint = try? LocalAPIEndpoint(baseStr)
    }

    deinit { session.invalidateAndCancel() }

    private func request(_ path: String, method: String, query: [URLQueryItem] = []) async throws -> URLRequest {
        guard let endpoint else { throw LocalAPIError.invalidEndpoint }
        let token = try await LocalAPICredential.shared.token()
        return try endpoint.authorizedRequest(path, method: method, token: token, query: query)
    }

    private func send(_ request: URLRequest, accepting expectedStatus: Int? = nil) async throws -> Data {
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw URLError(.badServerResponse) }
        if http.statusCode == 401 || http.statusCode == 403 { throw LocalAPIError.unauthorized }
        guard (200..<300).contains(http.statusCode) || http.statusCode == expectedStatus
        else { throw URLError(.badServerResponse) }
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

    func pollResult(jobId: String, waitMs: Int = 400) async throws -> JobPollResponse {
        let query = waitMs > 0 ? [URLQueryItem(name: "wait_ms", value: String(waitMs))] : []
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

    func uploadScreenFrame(_ frame: CapturedScreenFrame) async {
        guard var req = try? await request("screen/frame", method: "POST") else { return }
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
        guard let body = try? JSONSerialization.data(withJSONObject: payload) else { return }
        req.httpBody = body
        _ = try? await send(req)
    }
}
