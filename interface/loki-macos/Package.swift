// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "LokiOrb",
    platforms: [
        .macOS(.v13)
    ],
    products: [
        .executable(name: "LokiOrb", targets: ["LokiOrb"]),
        .executable(name: "LokiAppleFM", targets: ["LokiAppleFM"]),
        .executable(name: "LokiMacBridge", targets: ["LokiMacBridge"]),
    ],
    // No external dependencies of any kind.
    targets: [
        // Pure, Foundation-only logic shared by the app and the checks.
        .target(
            name: "LokiOrbCore",
            path: "Sources/LokiOrbCore"
        ),
        .executableTarget(
            name: "LokiOrb",
            dependencies: ["LokiOrbCore"],
            path: "Sources/LokiOrb"
        ),
        // Zero-download Apple Foundation Models bridge (macOS 26+ Apple Intelligence).
        .executableTarget(
            name: "LokiAppleFM",
            path: "Sources/LokiAppleFM"
        ),
        // Persistent native macOS bridge (AX, Capture, Vision OCR, CGEvent) for orchestration/.
        .executableTarget(
            name: "LokiMacBridge",
            dependencies: ["LokiOrbCore"],
            path: "Sources/LokiMacBridge"
        ),
        // Plain executable, run with `swift run LokiOrbChecks`. No test framework.
        .executableTarget(
            name: "LokiOrbChecks",
            dependencies: ["LokiOrbCore"],
            path: "Sources/LokiOrbChecks"
        ),
    ]
)
