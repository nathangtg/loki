import AppKit
import LokiOrbCore
import SwiftUI

/// Drives the "Check Server" button.
@MainActor
final class ServerCheckModel: ObservableObject {
    enum State: Equatable {
        case unchecked
        case checking
        case ready(String)
        case notReady(String)
    }

    @Published private(set) var state: State = .unchecked
    @Published private(set) var readiness: ServerReadiness?
    @Published private(set) var settingUpVoice = false
    @Published private(set) var voiceSetupError: String?
    private let client = OrchestrationClient()

    func check() {
        guard state != .checking else { return }
        state = .checking
        Task {
            do {
                let result = try await client.checkReadiness()
                if let text = result.components["text"], text.state == "ready" {
                    let label = result.profile == "strict_offline" ? "Strict offline" : "Text ready"
                    state = .ready(label)
                } else {
                    state = .notReady(
                        result.components["text"]?.detail
                            ?? "The text model is starting. Check again shortly.")
                }
                readiness = result
            } catch {
                readiness = nil
                state = .notReady(
                    (error as? LocalAPIError)?.localizedDescription
                        ?? "Could not check the local server.")
            }
        }
    }

    func setupVoice() {
        guard !settingUpVoice else { return }
        voiceSetupError = nil
        settingUpVoice = true
        Task {
            defer { settingUpVoice = false }
            do {
                let backend = ManagedBackend.shared
                let connection = backend.connection?.token
                try await client.setupVoice()
                for _ in 0..<300 {
                    guard backend.connection?.token == connection, backend.state == .connected else { return }
                    let result = try await client.checkReadiness()
                    readiness = result
                    if result.components["voice_input"]?.state != "starting" { return }
                    try await Task.sleep(nanoseconds: 2_000_000_000)
                }
                voiceSetupError = "Voice setup is taking longer than expected. Check the server status again."
            } catch {
                voiceSetupError = "Could not set up voice. Check the local backend and retry."
            }
        }
    }
}

enum SettingsTab: String, Hashable {
    case general
    case models
    case shortcuts
    case accessibility
    case about
}

@MainActor
final class SettingsNavigation: ObservableObject {
    @Published var selectedTab: SettingsTab = .general
}

struct SettingsView: View {
    @ObservedObject var settings: LokiSettings
    @ObservedObject var hotkeys: HotkeyManager
    @ObservedObject var navigation: SettingsNavigation
    let serverAddress: String

    var body: some View {
        TabView(selection: $navigation.selectedTab) {
            GeneralSettingsTab(settings: settings)
                .tabItem { Label("General", systemImage: "gearshape") }
                .tag(SettingsTab.general)
            ModelsSettingsTab()
                .tabItem { Label("Models", systemImage: "cpu") }
                .tag(SettingsTab.models)
            ShortcutsSettingsTab(hotkeys: hotkeys)
                .tabItem { Label("Shortcuts", systemImage: "keyboard") }
                .tag(SettingsTab.shortcuts)
            AccessibilitySettingsTab(settings: settings)
                .tabItem { Label("Accessibility", systemImage: "accessibility") }
                .tag(SettingsTab.accessibility)
            AboutSettingsTab(serverAddress: serverAddress)
                .tabItem { Label("About", systemImage: "info.circle") }
                .tag(SettingsTab.about)
        }
        .frame(width: 540, height: 600)
    }
}

// MARK: - General

private struct GeneralSettingsTab: View {
    @ObservedObject var settings: LokiSettings
    @StateObject private var launchAtLogin = LaunchAtLogin()

    /// The System Settings privacy pane to open when a permission was denied, else nil.
    private static func privacyPaneURL(for reason: String) -> URL? {
        let pane: String
        if reason == WakeListener.microphoneDeniedReason {
            pane = "Privacy_Microphone"
        } else if reason == WakeListener.speechDeniedReason {
            pane = "Privacy_SpeechRecognition"
        } else {
            return nil
        }
        return URL(string: "x-apple.systempreferences:com.apple.preference.security?\(pane)")
    }

    var body: some View {
        Form {
            Section {
                Toggle(
                    "Show the Loki bubble when the app starts", isOn: $settings.showBubbleAtLaunch)
                Toggle(
                    "Play a sound when listening starts and stops",
                    isOn: $settings.playListeningSounds)
                Toggle(
                    "Open the conversation when Loki asks a question",
                    isOn: $settings.openConversationForQuestions)
                Toggle(
                    "Open on the display where the pointer is",
                    isOn: $settings.summonOnActiveDisplay)
            } footer: {
                Text(
                    "If the bubble is hidden, use the Loki icon in the menu bar or press ⌘⇧Space to bring it back. When the conversation stays closed, a question is shown on the bubble and kept in the conversation. With several displays, ⌘⇧Space and ⌘⇧V bring the bubble to the display you are working on, at the same relative position. Clicking the bubble never moves it."
                )
                .font(.callout)
                .foregroundColor(.secondary)
                .multilineTextAlignment(.leading)
            }
            Section {
                Toggle("Hey Loki", isOn: $settings.wakeWordEnabled)
                if let reason = settings.wakeWordFailureReason {
                    Text(reason)
                        .font(.callout)
                        .foregroundColor(.red)
                        .fixedSize(horizontal: false, vertical: true)
                    if let url = Self.privacyPaneURL(for: reason) {
                        Button("Open Privacy Settings") { NSWorkspace.shared.open(url) }
                    }
                }
            } header: {
                Text("Voice")
            } footer: {
                Text(
                    "Loki listens for \"Hey Loki\" on this Mac while it is idle. Audio is processed on device, never saved and never sent anywhere until you say a command."
                )
                .font(.callout)
                .foregroundColor(.secondary)
                .multilineTextAlignment(.leading)
            }
            Section {
                Picker("Execution mode", selection: $settings.executionMode) {
                    ForEach(LokiExecutionMode.allCases) { mode in
                        Text(mode.title).tag(mode)
                    }
                }
                Toggle("Confirm irreversible actions", isOn: $settings.safetyConfirmationsEnabled)
                Toggle(
                    "Share screen frames on sparse UI (Vision fallback)",
                    isOn: $settings.visionFallbackEnabled)
            } header: {
                Text("Automation & Safety")
            } footer: {
                Text(
                    "Press Escape twice within one second to stop Loki immediately in any mode. In Drive mode, moving the pointer or typing also takes over. Password fields are redacted before any screen frame is uploaded."
                )
                .font(.callout)
                .foregroundColor(.secondary)
                .multilineTextAlignment(.leading)
            }
            Section {
                Picker("Conversation appearance", selection: $settings.appearance) {
                    ForEach(LokiAppearance.allCases) { appearance in
                        Text(appearance.title).tag(appearance)
                    }
                }
            } header: {
                Text("Appearance")
            } footer: {
                Text(
                    "Match System follows Light and Dark in System Settings. The bubble itself looks the same in both."
                )
                .font(.callout)
                .foregroundColor(.secondary)
                .multilineTextAlignment(.leading)
            }
            Section {
                Toggle(
                    "Launch Loki at login",
                    isOn: Binding(
                        get: { launchAtLogin.isOn },
                        set: { launchAtLogin.setEnabled($0) }
                    )
                )
                .disabled(!launchAtLogin.isAvailable)
                if launchAtLogin.state == .requiresApproval {
                    HStack {
                        Text("Allow Loki in System Settings > General > Login Items.")
                            .font(.callout)
                            .foregroundColor(.secondary)
                        Spacer()
                        Button("Open Login Items") { launchAtLogin.openLoginItemsSettings() }
                    }
                }
                if let message = launchAtLogin.errorMessage {
                    Text(message)
                        .font(.callout)
                        .foregroundColor(.red)
                }
            } header: {
                Text("Startup")
            } footer: {
                Text(
                    launchAtLogin.isAvailable
                        ? "macOS keeps this setting. You can also change it in System Settings > General > Login Items."
                        : "Available when running Loki.app"
                )
                .font(.callout)
                .foregroundColor(.secondary)
                .multilineTextAlignment(.leading)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .formStyle(.grouped)
        .onAppear { launchAtLogin.refresh() }
        .onReceive(
            NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)
        ) { _ in
            launchAtLogin.refresh()
        }
    }
}

// MARK: - Accessibility

private struct AccessibilitySettingsTab: View {
    @ObservedObject var settings: LokiSettings

    var body: some View {
        Form {
            Section {
                Picker("When VoiceOver is running", selection: $settings.spokenRepliesWithVoiceOver)
                {
                    ForEach(VoiceOverSpeechPolicy.allCases) { policy in
                        Text(policy.title).tag(policy)
                    }
                }
                .pickerStyle(.radioGroup)
            } header: {
                Text("Spoken replies")
            } footer: {
                Text(
                    "By default Loki stays quiet while VoiceOver is running, so two voices never talk at once. VoiceOver announces each reply, question and error instead, and the full text stays in the conversation. Choose Use Loki voice as well to hear both. Without VoiceOver, Loki speaks replies to voice commands as usual."
                )
                .font(.callout)
                .foregroundColor(.secondary)
                .multilineTextAlignment(.leading)
            }
            Section {
                Text(
                    "Loki follows Reduce Motion, Increase Contrast, Reduce Transparency and Differentiate Without Color from System Settings > Accessibility > Display. There is nothing to configure here for those."
                )
                .font(.callout)
                .foregroundColor(.secondary)
                .multilineTextAlignment(.leading)
            } header: {
                Text("Display")
            }
        }
        .formStyle(.grouped)
    }
}

// MARK: - Shortcuts

private struct ShortcutsSettingsTab: View {
    @ObservedObject var hotkeys: HotkeyManager

    var body: some View {
        Form {
            Section("Global shortcuts") {
                ShortcutRow(
                    glyphs: "⌘⇧V", title: "Start or stop listening", status: hotkeys.voiceStatus)
                ShortcutRow(
                    glyphs: "⌘⇧Space", title: "Open or close the conversation",
                    status: hotkeys.textStatus)
            }
            Section("While the conversation is open") {
                InAppShortcutRow(glyphs: "⎋", title: "Close the conversation")
                InAppShortcutRow(glyphs: "⌘W", title: "Close the conversation")
                InAppShortcutRow(glyphs: "⌘L", title: "Focus the input field")
                InAppShortcutRow(glyphs: "⌘K", title: "Clear the conversation")
                InAppShortcutRow(glyphs: "⌘.", title: "Stop speaking")
                InAppShortcutRow(glyphs: "⌘,", title: "Open Settings")
            }
        }
        .formStyle(.grouped)
    }
}

private struct ShortcutRow: View {
    let glyphs: String
    let title: String
    let status: HotkeyStatus

    private var statusText: String {
        switch status {
        case .active: return "Active"
        case .notRegistered: return "Not registered yet"
        case .inUse: return "Unavailable: another app already uses this shortcut"
        case .failed(let code):
            return "Unavailable: the system refused this shortcut (error \(code))"
        }
    }

    private var isActive: Bool { status == .active }

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                HStack(spacing: 4) {
                    Image(
                        systemName: isActive
                            ? "checkmark.circle.fill" : "exclamationmark.triangle.fill"
                    )
                    .foregroundColor(isActive ? .green : .orange)
                    .accessibilityHidden(true)
                    Text(statusText)
                        .font(.callout)
                        .foregroundColor(.secondary)
                }
            }
            Spacer()
            Text(glyphs)
                .font(.system(.body, design: .rounded).weight(.medium))
                .padding(.horizontal, 8)
                .padding(.vertical, 3)
                .background(RoundedRectangle(cornerRadius: 6).fill(Color.secondary.opacity(0.15)))
                .accessibilityHidden(true)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(title), \(spokenShortcut)")
        .accessibilityValue(statusText)
    }

    private var spokenShortcut: String {
        glyphs.replacingOccurrences(of: "⌘", with: "Command ")
            .replacingOccurrences(of: "⇧", with: "Shift ")
    }
}

private struct InAppShortcutRow: View {
    let glyphs: String
    let title: String

    var body: some View {
        HStack {
            Text(title)
            Spacer()
            Text(glyphs)
                .font(.system(.body, design: .rounded))
                .foregroundColor(.secondary)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(title), \(spoken)")
    }

    private var spoken: String {
        switch glyphs {
        case "⎋": return "Escape"
        case "⌘.": return "Command period"
        case "⌘,": return "Command comma"
        default: return glyphs.replacingOccurrences(of: "⌘", with: "Command ")
        }
    }
}

// MARK: - About

private struct AboutSettingsTab: View {
    let serverAddress: String
    @StateObject private var check = ServerCheckModel()
    @ObservedObject private var backend = ManagedBackend.shared

    private var version: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String
            ?? AboutPanel.version
    }

    var body: some View {
        Form {
            Section {
                LabeledContent("Loki", value: "Version \(version)")
                LabeledContent("Server", value: backend.connection?.endpoint.url.absoluteString ?? serverAddress)
                HStack {
                    Button("Check Server") { check.check() }
                        .disabled(check.state == .checking)
                    Spacer()
                    statusView
                }
                if check.readiness?.memoryProfile == "8gb" {
                    Text(
                        "8 GB memory profile: screen frames (Vision fallback) are off to keep memory use low."
                    )
                    .font(.callout)
                    .foregroundColor(.secondary)
                }
                if let summary = check.readiness?.runtimeSummary {
                    Text(summary).font(.callout).foregroundColor(.secondary)
                }
                if let components = check.readiness?.components {
                    ForEach(["voice_input", "voice_output", "accessibility"], id: \.self) { key in
                        if let detail = components[key]?.detail {
                            Text(detail).font(.callout).foregroundColor(.secondary)
                        }
                    }
                }
                if backend.isManaged && backend.state == .connected
                    && check.readiness?.profile == "standard"
                    && check.readiness?.components["voice_input"]?.state != "ready" {
                    Button(check.settingUpVoice ? "Setting Up Voice…" : "Download Voice Models") {
                        check.setupVoice()
                    }.disabled(check.settingUpVoice)
                    if let error = check.voiceSetupError {
                        Text(error).font(.callout).foregroundColor(.secondary)
                    }
                }
            } footer: {
                Text(
                    backend.isManaged
                        ? "Loki starts its own local backend. Voice models download only when you ask."
                        : "Loki connects only to the local Mac. Set LOKI_ORCHESTRATION_BASE to change the loopback port."
                )
                .font(.callout)
                .foregroundColor(.secondary)
                .multilineTextAlignment(.leading)
            }
        }
        .formStyle(.grouped)
        .onAppear { if backend.isManaged { check.check() } }
        .onChange(of: backend.state) { _ in check.check() }
    }

    @ViewBuilder
    private var statusView: some View {
        switch check.state {
        case .unchecked:
            EmptyView()
        case .checking:
            HStack(spacing: 6) {
                ProgressView().controlSize(.small)
                Text("Checking…").foregroundColor(.secondary)
            }
        case .ready(let title):
            Label(title, systemImage: "checkmark.circle.fill")
                .foregroundColor(.green)
        case .notReady(let detail):
            Label(detail, systemImage: "exclamationmark.circle")
                .foregroundColor(.red)
        }
    }
}
