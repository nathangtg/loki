import Combine
import Foundation
import LokiOrbCore
import Security

@MainActor
final class ManagedBackend: ObservableObject {
    struct Connection {
        let endpoint: LocalAPIEndpoint
        let token: String
    }

    enum State: Equatable {
        case idle, installing, starting, connected, failed(String)

        var detail: String {
            switch self {
            case .idle: return "Preparing the local backend."
            case .installing: return "Installing the bundled Python dependencies."
            case .starting: return "Starting the local backend."
            case .connected: return "Connected to the local backend."
            case .failed(let detail): return detail
            }
        }

        var canRetry: Bool {
            if case .failed = self { return true }
            return false
        }
    }

    private enum Failure: LocalizedError {
        case dependencies, outdatedUV, payload, setup, startup, exited

        var errorDescription: String? {
            switch self {
            case .dependencies: return "Homebrew's uv or Python 3.12 is missing. Reinstall Loki with Homebrew."
            case .outdatedUV: return "Loki needs uv 0.14.0 or later. Upgrade uv with Homebrew, then retry."
            case .payload: return "The Loki backend bundle is incomplete. Reinstall Loki with Homebrew."
            case .setup: return "Loki could not set up its Python environment. Check available disk space and retry."
            case .startup: return "Loki could not start its local backend. Retry or reinstall Loki."
            case .exited: return "The local backend stopped unexpectedly. Retry to start it again."
            }
        }
    }

    static let shared = ManagedBackend()

    let isManaged = Bundle.main.object(forInfoDictionaryKey: "LokiManagedBackend") as? Bool == true
        && ProcessInfo.processInfo.environment["LOKI_ORCHESTRATION_BASE"] == nil
    @Published private(set) var state: State = .idle
    private(set) var connection: Connection?

    private var launchTask: Task<Void, Never>?
    private var process: Process?
    private var parentPipe: Pipe?
    private var handshake: FileHandle?
    private var portMessage: Data?
    private var quitting = false

    func start() {
        guard isManaged, !quitting, launchTask == nil, process == nil else { return }
        launchTask = Task {
            defer { launchTask = nil }
            do {
                let payload = try backendPayload()
                let python = try await prepareEnvironment(payload: payload)
                try await launchServer(python: python, payload: payload)
            } catch is CancellationError {
                return
            } catch {
                stopChild()
                state = .failed((error as? Failure ?? .setup).localizedDescription)
            }
        }
    }

    func stop() {
        quitting = true
        launchTask?.cancel()
        stopChild()
    }

    private func stopChild() {
        connection = nil
        handshake?.readabilityHandler = nil
        handshake = nil
        if let parentPipe {
            try? parentPipe.fileHandleForWriting.close()
        } else if let process, process.isRunning {
            process.terminate()
        }
        parentPipe = nil
        process = nil
    }

    private var stateDirectory: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/LOKI", isDirectory: true)
    }

    private func backendPayload() throws -> URL {
        guard let resources = Bundle.main.resourceURL else { throw Failure.payload }
        let payload = resources.appendingPathComponent("Backend", isDirectory: true)
        guard FileManager.default.isReadableFile(atPath: payload.appendingPathComponent("server.py").path),
            FileManager.default.isReadableFile(atPath: payload.appendingPathComponent("requirements.txt").path)
        else { throw Failure.payload }
        return payload
    }

    private var environment: [String: String] {
        [
            "HOME": FileManager.default.homeDirectoryForCurrentUser.path,
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin",
            "TMPDIR": FileManager.default.temporaryDirectory.path,
            "LANG": "en_US.UTF-8",
        ]
    }

    private func prepareEnvironment(payload: URL) async throws -> URL {
        let fm = FileManager.default
        let homebrewPython = "/opt/homebrew/opt/python@3.12/bin/python3.12"
        let uv = URL(fileURLWithPath: "/opt/homebrew/bin/uv")
        guard fm.isExecutableFile(atPath: uv.path), fm.isExecutableFile(atPath: homebrewPython) else {
            throw Failure.dependencies
        }
        let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? ""
        guard version.range(of: #"\A[0-9]+\.[0-9]+\.[0-9]+\z"#, options: .regularExpression) != nil else {
            throw Failure.payload
        }
        try fm.createDirectory(at: stateDirectory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let root = stateDirectory.appendingPathComponent("runtimes/\(version)", isDirectory: true)
        try fm.createDirectory(at: root, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let marker = root.appendingPathComponent("ready")
        if let name = try? String(contentsOf: marker, encoding: .ascii), let id = UUID(uuidString: name) {
            let python = root.appendingPathComponent("\(id.uuidString)/bin/python")
            if fm.isExecutableFile(atPath: python.path) { return python }
        }

        state = .installing
        let versionOutput = Pipe()
        try await runSetup(uv, ["--version"], stdout: versionOutput)
        let data = versionOutput.fileHandleForReading.readDataToEndOfFile()
        let components = String(data: data, encoding: .utf8)?.split(separator: " ").dropFirst().first?
            .trimmingCharacters(in: .whitespacesAndNewlines).split(separator: ".").compactMap { Int($0) }
        guard let components, components.count == 3, !components.lexicographicallyPrecedes([0, 14, 0]) else {
            throw Failure.outdatedUV
        }
        // A venv cannot be moved after installation; publish its name only after sync succeeds.
        let id = UUID().uuidString
        let venv = root.appendingPathComponent(id, isDirectory: true)
        let python = venv.appendingPathComponent("bin/python")
        var ready = false
        defer { if !ready { try? fm.removeItem(at: venv) } }
        try await runSetup(uv, ["venv", "--no-project", "--no-config", "--offline", "--no-python-downloads",
            "--python", homebrewPython, venv.path])
        try await runSetup(uv, ["pip", "sync", "--no-config", "--offline", "--no-index",
            "--only-binary", ":all:", "--require-hashes", "--link-mode", "copy", "--python", python.path,
            "--find-links", payload.appendingPathComponent("wheels").path,
            payload.appendingPathComponent("requirements.txt").path])
        try await runSetup(uv, ["pip", "check", "--no-config", "--offline", "--python", python.path])
        try Task.checkCancellation()
        try id.write(to: marker, atomically: true, encoding: .ascii)
        ready = true
        return python
    }

    private func runSetup(_ executable: URL, _ arguments: [String], stdout: Pipe? = nil) async throws {
        let child = Process()
        child.executableURL = executable
        child.arguments = arguments
        child.currentDirectoryURL = stateDirectory
        child.environment = environment
        child.standardInput = FileHandle.nullDevice
        if let stdout {
            child.standardOutput = stdout
        } else {
            child.standardOutput = FileHandle.nullDevice
        }
        child.standardError = FileHandle.nullDevice
        try child.run()
        process = child
        defer {
            if child.isRunning { child.terminate() }
            if process === child { process = nil }
        }
        let deadline = ProcessInfo.processInfo.systemUptime + 300
        while child.isRunning {
            guard ProcessInfo.processInfo.systemUptime < deadline else { throw Failure.setup }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        try Task.checkCancellation()
        guard child.terminationStatus == 0 else { throw Failure.setup }
    }

    private func launchServer(python: URL, payload: URL) async throws {
        state = .starting
        var bytes = [UInt8](repeating: 0, count: 32)
        guard SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes) == errSecSuccess else {
            throw Failure.startup
        }
        let token = bytes.map { String(format: "%02x", Int($0)) }.joined()
        let child = Process()
        child.executableURL = python
        child.arguments = ["-B", "-s", payload.appendingPathComponent("server.py").path, "--managed"]
        child.currentDirectoryURL = stateDirectory
        var env = environment
        env["LOKI_API_TOKEN"] = token
        env["LOKI_APPLE_FM_BIN"] = Bundle.main.bundleURL
            .appendingPathComponent("Contents/Helpers/LokiAppleFM").path
        env["LOKI_MAC_BRIDGE_BIN"] = Bundle.main.bundleURL
            .appendingPathComponent("Contents/Helpers/LokiMacBridge").path
        child.environment = env

        let input = Pipe()
        let output = Pipe()
        child.standardInput = input
        child.standardOutput = output
        child.standardError = FileHandle.nullDevice
        portMessage = nil
        let reader = output.fileHandleForReading
        reader.readabilityHandler = { [weak self, weak child] handle in
            handle.readabilityHandler = nil
            let data = handle.readDataToEndOfFile()
            Task { @MainActor in
                guard let self, let child, self.process === child else { return }
                self.portMessage = data
            }
        }
        child.terminationHandler = { [weak self] child in
            Task { @MainActor in
                guard let self, self.process === child, self.launchTask == nil else { return }
                self.stopChild()
                self.state = .failed(Failure.exited.localizedDescription)
            }
        }
        do {
            try child.run()
        } catch {
            reader.readabilityHandler = nil
            throw Failure.startup
        }
        process = child
        parentPipe = input
        handshake = reader

        let deadline = ProcessInfo.processInfo.systemUptime + 45
        while portMessage == nil && child.isRunning {
            guard ProcessInfo.processInfo.systemUptime < deadline else { throw Failure.startup }
            try await Task.sleep(nanoseconds: 50_000_000)
        }
        guard let portMessage, portMessage.count <= 6,
            let value = String(data: portMessage, encoding: .ascii)?.trimmingCharacters(in: .newlines),
            let port = UInt16(value), port > 0, String(port) == value,
            let endpoint = try? LocalAPIEndpoint("http://127.0.0.1:\(port)")
        else { throw Failure.startup }
        let candidate = Connection(endpoint: endpoint, token: token)
        do {
            _ = try await OrchestrationClient(launchConnection: candidate).checkReadiness()
        } catch {
            try Task.checkCancellation()
            throw Failure.startup
        }
        try Task.checkCancellation()
        guard child.isRunning else { throw Failure.exited }
        connection = candidate
        state = .connected
    }
}
