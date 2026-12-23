import Foundation

public enum Reversibility: String, Codable, Equatable {
    case yes
    case no
    case unknown

    public init(from decoder: Decoder) throws {
        let raw = try decoder.singleValueContainer().decode(String.self)
        self = Reversibility(rawValue: raw) ?? .unknown
    }
}

public struct ApprovalRequest: Codable, Equatable, Identifiable {
    public let id: String
    public let action: String
    public let actionKind: String
    public let targetApp: String
    public let item: String
    public let reversible: Reversibility
    public let detail: String
    public let confirmLabel: String

    enum CodingKeys: String, CodingKey {
        case id
        case action
        case actionKind = "action_kind"
        case targetApp = "target_app"
        case item
        case reversible
        case detail
        case confirmLabel = "confirm_label"
    }

    public init(
        id: String,
        action: String,
        actionKind: String,
        targetApp: String,
        item: String,
        reversible: Reversibility,
        detail: String,
        confirmLabel: String
    ) {
        self.id = id
        self.action = action
        self.actionKind = actionKind
        self.targetApp = targetApp
        self.item = item
        self.reversible = reversible
        self.detail = detail
        self.confirmLabel = confirmLabel
    }
}

public struct ApprovalReplyPayload: Encodable, Equatable {
    public let approvalId: String
    public let approved: Bool

    enum CodingKeys: String, CodingKey {
        case approvalId = "approval_id"
        case approved
    }

    public init(approvalId: String, approved: Bool) {
        self.approvalId = approvalId
        self.approved = approved
    }
}

public enum LocalAPIError: LocalizedError {
    case invalidEndpoint
    case missingCredential
    case unauthorized

    public var errorDescription: String? {
        switch self {
        case .invalidEndpoint:
            return "Set the LOKI server address to http://127.0.0.1 with a local port."
        case .missingCredential:
            return "Start the LOKI server and unlock the login Keychain, then try again."
        case .unauthorized:
            return "The local server refused this client. Restart LOKI and check that both processes use the same credential."
        }
    }
}

public struct LocalAPIEndpoint {
    public let url: URL

    public init(_ address: String) throws {
        guard address.range(
            of: #"\Ahttp://(?:127\.0\.0\.1|localhost)(?::[1-9][0-9]{0,4})?/?\z"#,
            options: .regularExpression
        ) != nil, var components = URLComponents(string: address),
            (1...65535).contains(components.port ?? 80)
        else { throw LocalAPIError.invalidEndpoint }
        components.host = "127.0.0.1"
        components.path = ""
        guard let url = components.url else { throw LocalAPIError.invalidEndpoint }
        self.url = url
    }

    public static func validToken(_ value: String) -> Bool {
        value.utf8.count == 64 && value.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
    }

    public func healthRequest() -> URLRequest {
        URLRequest(url: url.appendingPathComponent("health"), timeoutInterval: 5)
    }

    public func authorizedRequest(
        _ path: String, method: String, token: String, query: [URLQueryItem] = []
    ) throws -> URLRequest {
        guard Self.validToken(token) else { throw LocalAPIError.missingCredential }
        guard var components = URLComponents(
            url: url.appendingPathComponent(path), resolvingAgainstBaseURL: false
        ) else { throw LocalAPIError.invalidEndpoint }
        if !query.isEmpty { components.queryItems = query }
        guard let requestURL = components.url else { throw LocalAPIError.invalidEndpoint }
        var request = URLRequest(url: requestURL)
        request.httpMethod = method
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        return request
    }
}

public final class LocalAPITransport: NSObject, URLSessionTaskDelegate {
    public static func configuration() -> URLSessionConfiguration {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 30
        config.httpShouldSetCookies = false
        config.connectionProxyDictionary = [
            "HTTPEnable": 0, "HTTPSEnable": 0, "SOCKSEnable": 0,
            "ProxyAutoConfigEnable": 0, "ProxyAutoDiscoveryEnable": 0,
        ]
        return config
    }

    public func urlSession(
        _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void
    ) {
        completionHandler(nil)
    }
}
