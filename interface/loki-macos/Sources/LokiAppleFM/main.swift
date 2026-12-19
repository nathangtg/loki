import Foundation

#if canImport(FoundationModels)
import FoundationModels
#endif

private struct AvailabilityReport: Encodable {
    let available: Bool
    let reason: String?
    let model: String
    let macosVersion: String

    enum CodingKeys: String, CodingKey {
        case available
        case reason
        case model
        case macosVersion = "macos_version"
    }
}

private struct GenerateRequest: Decodable {
    let id: Int
    let system: String?
    let prompt: String
    let temperature: Double?
    let maxTokens: Int?
    let jsonFormat: Bool?

    enum CodingKeys: String, CodingKey {
        case id
        case system
        case prompt
        case temperature
        case maxTokens = "max_tokens"
        case jsonFormat = "json_format"
    }
}

private struct UsagePayload: Encodable {
    let promptTokens: Int
    let completionTokens: Int

    enum CodingKeys: String, CodingKey {
        case promptTokens = "prompt_tokens"
        case completionTokens = "completion_tokens"
    }
}

private struct GenerateResponse: Encodable {
    let id: Int
    let ok: Bool
    let content: String?
    let error: String?
    let usage: UsagePayload?
}

private func currentMacOSVersion() -> String {
    let v = ProcessInfo.processInfo.operatingSystemVersion
    return "\(v.majorVersion).\(v.minorVersion).\(v.patchVersion)"
}

private func writeJSONLine<T: Encodable>(_ value: T) {
    let encoder = JSONEncoder()
    guard let data = try? encoder.encode(value) else { return }
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write(Data([0x0A]))
}

private func checkAvailability() -> AvailabilityReport {
    let osVer = currentMacOSVersion()
    #if canImport(FoundationModels)
    if #available(macOS 26.0, *) {
        let model = SystemLanguageModel.default
        switch model.availability {
        case .available:
            return AvailabilityReport(
                available: true,
                reason: nil,
                model: "Apple Foundation Model (On-Device)",
                macosVersion: osVer
            )
        case .unavailable(let reason):
            let message: String
            switch reason {
            case .deviceNotEligible:
                message = "This Mac does not support Apple Intelligence."
            case .appleIntelligenceNotEnabled:
                message = "Enable Apple Intelligence in System Settings > Apple Intelligence & Siri."
            case .modelNotReady:
                message = "Apple Intelligence model assets are still downloading or preparing."
            @unknown default:
                message = "Apple Foundation Model is currently unavailable."
            }
            return AvailabilityReport(
                available: false,
                reason: message,
                model: "Apple Foundation Model (On-Device)",
                macosVersion: osVer
            )
        }
    }
    #endif
    return AvailabilityReport(
        available: false,
        reason: "Requires macOS 26 or later with Apple Intelligence.",
        model: "Apple Foundation Model (On-Device)",
        macosVersion: osVer
    )
}

#if canImport(FoundationModels)
@available(macOS 26.0, *)
private func makeModel() -> SystemLanguageModel {
    let permissive = SystemLanguageModel(
        useCase: .general,
        guardrails: .permissiveContentTransformations
    )
    return permissive.isAvailable ? permissive : SystemLanguageModel.default
}

@available(macOS 26.0, *)
private func runGeneration(_ req: GenerateRequest) async -> GenerateResponse {
    let model = makeModel()
    guard model.isAvailable else {
        let report = checkAvailability()
        return GenerateResponse(
            id: req.id,
            ok: false,
            content: nil,
            error: report.reason ?? "Apple Foundation Model is unavailable.",
            usage: nil
        )
    }

    var systemText = (req.system ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    if req.jsonFormat == true {
        let jsonRule = "Return ONLY a single valid JSON object with no markdown fences or extra prose."
        systemText = systemText.isEmpty ? jsonRule : "\(systemText)\n\n\(jsonRule)"
    }

    let session = LanguageModelSession(
        model: model,
        instructions: systemText.isEmpty ? nil : systemText
    )

    let temp = req.temperature ?? 0.0
    let options = GenerationOptions(
        samplingMode: temp <= 0.0 ? .greedy : nil,
        temperature: temp <= 0.0 ? nil : temp,
        maximumResponseTokens: req.maxTokens
    )

    do {
        let response = try await session.respond(to: req.prompt, options: options)
        var usage: UsagePayload? = nil
        if #available(macOS 27.0, *) {
            usage = UsagePayload(
                promptTokens: response.usage.input.totalTokenCount,
                completionTokens: response.usage.output.totalTokenCount
            )
        }
        return GenerateResponse(
            id: req.id,
            ok: true,
            content: response.content.trimmingCharacters(in: .whitespacesAndNewlines),
            error: nil,
            usage: usage
        )
    } catch {
        return GenerateResponse(
            id: req.id,
            ok: false,
            content: nil,
            error: "Apple Foundation Model error: \(error.localizedDescription)",
            usage: nil
        )
    }
}
#endif

private func handleRequest(_ req: GenerateRequest) async -> GenerateResponse {
    #if canImport(FoundationModels)
    if #available(macOS 26.0, *) {
        return await runGeneration(req)
    }
    #endif
    return GenerateResponse(
        id: req.id,
        ok: false,
        content: nil,
        error: "Apple Foundation Model requires macOS 26 or later.",
        usage: nil
    )
}

@main
struct LokiAppleFMMain {
    static func main() async {
        let args = Set(CommandLine.arguments.dropFirst())
        if args.contains("--check") || !args.contains("--serve") {
            writeJSONLine(checkAvailability())
            return
        }

        // Line-delimited JSON-RPC loop over stdin/stdout.
        let decoder = JSONDecoder()
        while let line = readLine(strippingNewline: true) {
            let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
            if trimmed.isEmpty { continue }
            guard let data = trimmed.data(using: .utf8),
                let req = try? decoder.decode(GenerateRequest.self, from: data)
            else {
                writeJSONLine(
                    GenerateResponse(
                        id: 0,
                        ok: false,
                        content: nil,
                        error: "Malformed JSON request.",
                        usage: nil
                    )
                )
                continue
            }
            let resp = await handleRequest(req)
            writeJSONLine(resp)
        }
    }
}
