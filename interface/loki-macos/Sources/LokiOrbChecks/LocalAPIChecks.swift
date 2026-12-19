import Foundation
import LokiOrbCore

func runLocalAPIChecks() {
    for address in [
        "http://example.test:9820", "https://127.0.0.1:9820", "http://127.0.0.2:9820",
        "http://127.0.0.1:65536", "http://127.0.0.1:9820/path", "http://127.0.0.1:9820/?q=1",
        "http://127.0.0.1:9820/#fragment", "http://user@127.0.0.1:9820", "http://127.0.0.1:9820\n",
    ] {
        check("local API rejects non-loopback or malformed URL", (try? LocalAPIEndpoint(address)) == nil, address)
    }
    guard let endpoint = try? LocalAPIEndpoint("http://localhost:9820/") else {
        check("local API accepts localhost", false)
        return
    }
    let health = endpoint.healthRequest()
    check("local API normalizes localhost to literal loopback", health.url?.absoluteString == "http://127.0.0.1:9820/health")
    check("local API does not send credentials to health", health.value(forHTTPHeaderField: "Authorization") == nil)

    let testCredential = String(repeating: "1234567890abcdef", count: 4)
    let cancel = try? endpoint.authorizedRequest("cancel", method: "POST", token: testCredential)
    check("local API authenticates emergency cancel", cancel?.value(forHTTPHeaderField: "Authorization") == "Bearer \(testCredential)")
    check("local API keeps the credential out of URLs", cancel?.url?.absoluteString == "http://127.0.0.1:9820/cancel")
    check("local API refuses malformed credentials", !LocalAPIEndpoint.validToken(testCredential + "\n"))

    let destination = URL(string: "https://example.test")!
    let redirect = HTTPURLResponse(url: health.url!, statusCode: 307, httpVersion: nil, headerFields: nil)!
    let urlSession = URLSession(configuration: LocalAPITransport.configuration())
    let unusedTask = urlSession.dataTask(with: health)
    LocalAPITransport().urlSession(
        urlSession, task: unusedTask, willPerformHTTPRedirection: redirect, newRequest: URLRequest(url: destination)
    ) { request in
        check("local API refuses redirects", request == nil)
    }
    urlSession.invalidateAndCancel()
}
