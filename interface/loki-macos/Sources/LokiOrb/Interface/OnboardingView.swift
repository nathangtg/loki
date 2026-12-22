import AVFoundation
import AppKit
import ApplicationServices
import CoreGraphics
import SwiftUI

/// Live macOS permission + local server readiness checker for the onboarding window.
@MainActor
final class OnboardingModel: ObservableObject {
    @Published var accessibilityGranted = false
    @Published var serverAccessibilityDetail: String?
    @Published var microphoneGranted = false
    @Published var screenRecordingGranted = false
    @Published var serverReachable = false
    @Published var checkingServer = false
    @Published var activeModelLabel: String?
    @Published var textReady = false

    private let client = OrchestrationClient()

    func refresh() {
        let localAX = AXIsProcessTrusted()
        accessibilityGranted = localAX && serverAccessibilityDetail == nil
        microphoneGranted = AVCaptureDevice.authorizationStatus(for: .audio) == .authorized
        screenRecordingGranted = CGPreflightScreenCaptureAccess()
        checkServer()
    }

    func checkServer() {
        guard !checkingServer else { return }
        checkingServer = true
        Task {
            let backend = ManagedBackend.shared
            let ok: Bool
            if backend.isManaged {
                ok = backend.state == .connected
            } else {
                ok = await client.checkHealth()
            }
            serverReachable = ok
            textReady = false
            if ok, let ready = try? await client.checkReadiness() {
                textReady = ready.components["text"]?.state == "ready"
                if let active = ready.activeLlm {
                    let prefix = active.backendKind?.shortBadge ?? active.backend
                    activeModelLabel = "\(prefix) · \(active.displayName)"
                }
                if let ax = ready.components["accessibility"], ax.state != "ready" {
                    serverAccessibilityDetail =
                        ax.detail
                        ?? "Grant Accessibility to your Terminal app (or Loki.app) so the server can control apps."
                } else {
                    serverAccessibilityDetail = nil
                }
            } else {
                activeModelLabel = nil
                serverAccessibilityDetail = nil
            }
            accessibilityGranted = AXIsProcessTrusted() && serverAccessibilityDetail == nil
            checkingServer = false
        }
    }

    func requestAccessibility() {
        let key = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
        _ = AXIsProcessTrustedWithOptions([key: true] as CFDictionary)
        openPrivacyPane("Privacy_Accessibility")
    }

    func requestMicrophone() {
        AVCaptureDevice.requestAccess(for: .audio) { [weak self] _ in
            Task { @MainActor in self?.refresh() }
        }
    }

    func requestScreenRecording() {
        _ = CGRequestScreenCaptureAccess()
        openPrivacyPane("Privacy_ScreenCapture")
    }

    private func openPrivacyPane(_ pane: String) {
        guard let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?\(pane)") else { return }
        NSWorkspace.shared.open(url)
    }
}

struct OnboardingView: View {
    @StateObject private var model = OnboardingModel()
    @ObservedObject private var backend = ManagedBackend.shared
    let serverAddress: String
    let onChooseModel: () -> Void
    let onFinish: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            // Header
            HStack(spacing: 12) {
                Image(systemName: "desktopcomputer")
                    .font(.system(size: 20, weight: .medium))
                    .foregroundColor(LokiDesign.Colors.textPrimary)
                    .frame(width: 44, height: 44)
                    .background(LokiDesign.Colors.surfaceRaised, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: 12, style: .continuous)
                            .stroke(LokiDesign.Colors.hairline, lineWidth: 1)
                    )

                VStack(alignment: .leading, spacing: 3) {
                    Text("Welcome to LOKI")
                        .font(.system(size: 18, weight: .semibold))
                        .foregroundColor(LokiDesign.Colors.textPrimary)
                    Text("100% local macOS voice & UI assistant — nothing leaves your Mac.")
                        .font(.system(size: 12))
                        .foregroundColor(LokiDesign.Colors.textSecondary)
                }
            }

            // Permissions checklist
            VStack(spacing: 10) {
                PermissionRow(
                    icon: "accessibility",
                    title: "Accessibility",
                    subtitle: model.serverAccessibilityDetail
                        ?? "Required to read UI elements, press buttons, and watch for Double-Esc stop.",
                    granted: model.accessibilityGranted,
                    actionTitle: "Allow",
                    action: model.requestAccessibility
                )
                PermissionRow(
                    icon: "mic.fill",
                    title: "Microphone",
                    subtitle: "Required for on-device voice commands (⌘⇧V) and optional 'Hey Loki' wake word.",
                    granted: model.microphoneGranted,
                    actionTitle: "Allow",
                    action: model.requestMicrophone
                )
                PermissionRow(
                    icon: "rectangle.dashed.badge.record",
                    title: "Screen Recording (Optional)",
                    subtitle: "Only needed for Vision fallback on apps with sparse Accessibility trees. Password fields are redacted.",
                    granted: model.screenRecordingGranted,
                    actionTitle: "Open",
                    action: model.requestScreenRecording
                )
                PermissionRow(
                    icon: "cpu",
                    title: backend.isManaged ? "Local Backend" : "Local Brain (\(serverAddress))",
                    subtitle: backendDetail,
                    granted: backend.isManaged ? backend.state == .connected : model.serverReachable,
                    actionTitle: backend.isManaged && backend.state.canRetry
                        ? "Retry Startup" : (model.checkingServer ? "Checking…" : "Check"),
                    action: {
                        if backend.isManaged && backend.state.canRetry { backend.start() }
                        else { model.checkServer() }
                    }
                )
            }

            // Safety reminder
            HStack(spacing: 8) {
                Image(systemName: "shield.checkered")
                    .foregroundColor(LokiDesign.Palette.mint.color)
                Text("Background mode is on by default (your pointer stays untouched). Press Esc twice within 1 second to stop LOKI at any time.")
                    .font(.system(size: 11))
                    .foregroundColor(LokiDesign.Colors.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(10)
            .background(LokiDesign.Colors.surface, in: RoundedRectangle(cornerRadius: 10, style: .continuous))

            Spacer(minLength: 0)

            HStack {
                Button("Refresh Status") {
                    model.refresh()
                }
                .buttonStyle(.bordered)

                Button("Choose Model…") {
                    onChooseModel()
                }
                .disabled(backend.isManaged && backend.state != .connected)
                .buttonStyle(.bordered)

                Spacer()

                Button("Continue to LOKI") {
                    onFinish()
                }
                .buttonStyle(.borderedProminent)
                .keyboardShortcut(.defaultAction)
            }
        }
        .padding(22)
        .frame(width: 480, height: 470)
        .onAppear { model.refresh() }
        .onChange(of: backend.state) { _ in model.refresh() }
        .onReceive(
            NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)
        ) { _ in
            model.refresh()
        }
    }

    private var backendDetail: String {
        if backend.isManaged {
            guard backend.state == .connected else { return backend.state.detail }
            if model.checkingServer { return "Connected. Checking model readiness…" }
            if model.textReady, let label = model.activeModelLabel { return "Text ready · \(label)" }
            return "Connected. Choose a model if text isn't ready yet."
        }
        guard model.serverReachable else { return "Start with 'make dev' or 'make server' in the LOKI folder." }
        return model.activeModelLabel.map { "Connected · \($0)" } ?? "Connected to local orchestration server."
    }
}

private struct PermissionRow: View {
    let icon: String
    let title: String
    let subtitle: String
    let granted: Bool
    let actionTitle: String
    let action: () -> Void

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: icon)
                .font(.system(size: 15, weight: .medium))
                .foregroundColor(granted ? LokiDesign.Palette.mint.color : LokiDesign.Colors.textSecondary)
                .frame(width: 28, height: 28)
                .background(LokiDesign.Colors.surfaceRaised, in: RoundedRectangle(cornerRadius: 8, style: .continuous))

            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(.system(size: 12.5, weight: .semibold))
                    .foregroundColor(LokiDesign.Colors.textPrimary)
                Text(subtitle)
                    .font(.system(size: 11))
                    .foregroundColor(LokiDesign.Colors.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            Spacer(minLength: 8)

            if granted {
                Image(systemName: "checkmark.circle.fill")
                    .font(.system(size: 16))
                    .foregroundColor(LokiDesign.Palette.mint.color)
            } else {
                Button(actionTitle, action: action)
                    .buttonStyle(.bordered)
                    .controlSize(.small)
            }
        }
        .padding(10)
        .background(LokiDesign.Colors.surface, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .stroke(LokiDesign.Colors.hairline, lineWidth: 0.8)
        )
    }
}

@MainActor
final class OnboardingWindowController {
    private var window: NSWindow?
    private let settings: LokiSettings
    private let serverAddress: String
    private let onChooseModel: () -> Void

    init(settings: LokiSettings, serverAddress: String, onChooseModel: @escaping () -> Void = {}) {
        self.settings = settings
        self.serverAddress = serverAddress
        self.onChooseModel = onChooseModel
    }

    func show() {
        if let existing = window {
            NSApp.activate(ignoringOtherApps: true)
            existing.makeKeyAndOrderFront(nil)
            return
        }
        let view = OnboardingView(
            serverAddress: serverAddress,
            onChooseModel: onChooseModel
        ) { [weak self] in
            self?.settings.hasCompletedOnboarding = true
            self?.window?.close()
        }
        let w = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 480, height: 470),
            styleMask: [.titled, .closable],
            backing: .buffered,
            defer: false
        )
        w.title = "LOKI Setup & Permissions"
        w.isReleasedWhenClosed = false
        w.contentViewController = NSHostingController(rootView: view)
        w.center()
        window = w
        NSApp.activate(ignoringOtherApps: true)
        w.makeKeyAndOrderFront(nil)
    }
}
