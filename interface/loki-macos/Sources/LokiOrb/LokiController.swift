import AppKit
import Combine
import Foundation
import LokiOrbCore
import SwiftUI

struct ChatMessage: Identifiable, Equatable {
    enum Role: Equatable {
        case user
        case assistant
        /// A real backend progress entry (plan or executed step).
        case activity
        case error
    }

    let id = UUID()
    var role: Role
    var text: String
    /// True while text is still being revealed.
    var isStreaming = false
    /// Underlying error text, preserved for display.
    var detail: String? = nil
}

@MainActor
final class LokiController: ObservableObject {
    @Published private(set) var phase: AssistantPhase = .idle {
        didSet {
            guard phase != oldValue else { return }
            bubble.phase = phase
            settleTask?.cancel()
            settleTask = nil
            if phase == .idle {
                captureOrigin = .manual
                commandTimer = nil
                graceSecondsRemaining = 0
                stopScreenCaptureLoop()
                startWakeListenerIfNeeded()
            } else {
                if wakeListener.state != .stopped {
                    // Not idle (capturing, working or speaking): the microphone must stay free.
                    wakeListener.stop()
                }
                if phase == .thinking || phase == .executing {
                    startScreenCaptureLoopIfEnabled()
                } else {
                    stopScreenCaptureLoop()
                }
            }
        }
    }

    /// How the current voice capture was started.
    enum CaptureOrigin: Equatable {
        case manual
        case wake
    }
    private(set) var captureOrigin: CaptureOrigin = .manual
    /// Drives the Grace Window for a wake-triggered capture. Nil for manual captures.
    private var commandTimer: CommandCaptureTimer?
    private var graceStartedAt: TimeInterval?
    private let captureConfig = CommandCaptureConfig()
    /// Level (0...1, as produced by `AudioCaptureService`) at or above which a buffer counts as speech.
    private static let speechLevelThreshold: CGFloat = 0.12
    /// Whole seconds left in the Grace Window, shown in the status line and the cancel control.
    @Published private(set) var graceSecondsRemaining: Int = 0
    /// True while the wake listener is armed (mirrors `bubble.wakeListenerArmed`).
    @Published private(set) var wakeListenerArmed: Bool = false
    @Published private(set) var isExpanded: Bool = false
    @Published private(set) var messages: [ChatMessage] = []
    /// The action LOKI is performing right now, straight from the backend's step log.
    @Published private(set) var activityLabel: String? = nil
    @Published private(set) var partialTranscript: String? = nil
    @Published var inputText: String = ""
    @Published var pendingQuestion: String? = nil
    @Published var pendingApproval: ApprovalRequest? = nil
    /// Target app of the current step or approval request, shown while working.
    @Published private(set) var activeTargetApp: String? = nil
    /// Reason for the most recent stop, used by the `Stopped` summary state.
    @Published private(set) var lastStopReason: StopReason? = nil
    /// Steps finished vs. not run during the current or most recently stopped job.
    @Published private(set) var completedSteps: [String] = []
    @Published private(set) var skippedSteps: [String] = []
    /// True when macOS reports no active network path (e.g. Wi-Fi off / Airplane mode).
    @Published private(set) var isOffline: Bool = false
    /// Mirrors `LokiSettings.shared.executionMode` for quick header/popover switching.
    @Published var executionMode: LokiExecutionMode = .background {
        didSet {
            if settings.executionMode != executionMode {
                settings.executionMode = executionMode
            }
        }
    }
    /// Incremented to ask the input field to take keyboard focus (menu: Focus Input).
    @Published private(set) var inputFocusToken = 0

    /// Drives the bubble; observed only by bubble views.
    let bubble = BubbleModel()
    let serverAddress: String

    private let audioCapture = AudioCaptureService()
    private let speechOutput = SpeechOutputService()
    private let screenCapture = ScreenCaptureService()
    private let networkMonitor = NetworkStatusMonitor()
    private let client = OrchestrationClient()
    private let settings = LokiSettings.shared
    private let announcer = AccessibilityAnnouncer()
    private let wakeListener = WakeListener()
    private var settingsCancellables = Set<AnyCancellable>()
    /// Cue sounds are kept so they are not released while playing.
    private var cueSounds: [NSSound] = []
    private var activeJobId: String? = nil
    private var voiceStream: VoiceStream?
    private let streamingVoiceEnabled = ProcessInfo.processInfo.environment["LOKI_STREAMING_VOICE"] != "0"
    private var pollTask: Task<Void, Never>? = nil
    private var captureLoopTask: Task<Void, Never>? = nil
    /// Set once the server refuses screen frames (strict offline or 8 GB memory profile).
    private var screenFramesRefused = false
    private var settleTask: Task<Void, Never>? = nil
    /// Pending single restart of the wake listener after an unexpected microphone stop.
    private var wakeRetryTask: Task<Void, Never>? = nil
    private var wakeRetryUsed = false
    private static let wakeRetryDelayNanoseconds: UInt64 = 5_000_000_000

    private static let maxMessages = 300

    var onWillExpand: ((Bool) -> Void)?
    var onFocusRequest: ((Bool) -> Void)?
    var onResetPosition: (() -> Void)?
    /// Opens the Settings window. Unset until a settings window exists; menus disable Settings then.
    var onShowSettings: (() -> Void)?
    /// Opens Settings directly on the Models tab.
    var onShowModelsSettings: (() -> Void)?
    /// Opens the Permissions & Health onboarding window.
    var onShowOnboarding: (() -> Void)?

    var canShowSettings: Bool { onShowSettings != nil }

    /// True while Loki is speaking a reply aloud.
    var isSpeaking: Bool { speechOutput.isSpeaking }

    /// True while a command is in flight (not while merely listening).
    var isWorking: Bool {
        phase == .thinking || phase == .executing || phase == .responding || phase == .awaitingReply || phase == .needsApproval
    }

    var canSubmitText: Bool {
        pendingApproval == nil && (pendingQuestion != nil || (voiceStream == nil && phase != .listening && phase != .confirming))
    }

    /// One-line description of what is happening, shared by the header and the compact caption.
    var statusLine: String {
        switch phase {
        case .listening:
            if let partialTranscript { return Self.firstLine("Listening: \(partialTranscript)") }
            return phase.title
        case .executing, .thinking:
            let base = (activityLabel?.isEmpty == false) ? activityLabel! : phase.title
            if let app = activeTargetApp, !app.isEmpty {
                return "\(base) · \(app)"
            }
            return base
        case .needsApproval:
            return pendingApproval?.action ?? phase.title
        case .stopped(let reason):
            return "Stopped · \(reason.title)"
        case .error:
            return messages.last(where: { $0.role == .error })?.text ?? phase.title
        case .awaitingReply where !isExpanded:
            return "Loki has a question. Open the conversation (⌘⇧Space) to answer."
        case .confirming:
            return "Sending in \(max(1, graceSecondsRemaining))s. Cancel to stop."
        default:
            return phase.title
        }
    }

    init() {
        serverAddress = client.baseURLString

        audioCapture.onAmplitudeUpdate = { [weak self] level in
            guard let self, self.phase == .listening || self.phase == .confirming else { return }
            self.bubble.meter.push(level)
            self.feedCaptureTimer(level: level)
        }
        speechOutput.onAmplitudeUpdate = { [weak self] level in
            guard let self, self.phase == .responding else { return }
            self.bubble.meter.push(level)
        }
        speechOutput.onSpeakingStateChanged = { [weak self] speaking in
            guard let self else { return }
            if !speaking && self.phase == .responding {
                self.bubble.meter.reset()
                self.phase = self.pendingQuestion != nil ? .awaitingReply : .idle
            }
        }

        wakeListener.onWakePhraseDetected = { [weak self] in
            self?.handleWakeDetection()
        }
        wakeListener.onStateChanged = { [weak self] state in
            self?.handleWakeListenerState(state)
        }
        settings.$wakeWordEnabled
            .removeDuplicates()
            .sink { [weak self] enabled in
                self?.wakeWordSettingChanged(enabled)
            }
            .store(in: &settingsCancellables)
        executionMode = settings.executionMode
        settings.$executionMode
            .removeDuplicates()
            .sink { [weak self] mode in
                guard let self, self.executionMode != mode else { return }
                self.executionMode = mode
            }
            .store(in: &settingsCancellables)
        networkMonitor.$isOffline
            .removeDuplicates()
            .sink { [weak self] offline in
                self?.isOffline = offline
            }
            .store(in: &settingsCancellables)
    }

    // MARK: - Wake word

    private func resetWakeRetry() {
        wakeRetryTask?.cancel()
        wakeRetryTask = nil
        wakeRetryUsed = false
    }

    private func wakeWordSettingChanged(_ enabled: Bool) {
        if enabled {
            settings.wakeWordFailureReason = nil
            wakeRetryUsed = false
            startWakeListenerIfNeeded()
        } else {
            resetWakeRetry()
            wakeListener.stop()
        }
    }

    private func startWakeListenerIfNeeded() {
        guard settings.wakeWordEnabled, phase == .idle else { return }
        wakeListener.start()
    }

    /// Acts on a detected wake phrase only while idle. The listener is stopped first so the
    /// microphone is released before `AudioCaptureService` starts.
    private func handleWakeDetection() {
        guard phase == .idle else { return }
        wakeListener.stop()
        captureOrigin = .wake
        startVoiceRecording()
    }

    private func handleWakeListenerState(_ state: WakeListener.State) {
        wakeListenerArmed = (state == .armed)
        bubble.wakeListenerArmed = wakeListenerArmed
        switch state {
        case .armed:
            resetWakeRetry()
        case .retrying(let reason):
            guard !wakeRetryUsed else {
                disableWakeWord(reason: reason)
                return
            }
            wakeRetryTask?.cancel()
            wakeRetryTask = Task { [weak self] in
                try? await Task.sleep(nanoseconds: Self.wakeRetryDelayNanoseconds)
                guard !Task.isCancelled, let self else { return }
                self.wakeRetryTask = nil
                guard self.settings.wakeWordEnabled else { return }
                self.wakeRetryUsed = true
                if self.phase == .idle {
                    self.wakeListener.start()
                } else {
                    self.wakeListener.stop()
                }
            }
        case .failed(let reason):
            disableWakeWord(reason: reason)
        case .stopped, .starting:
            break
        }
    }

    /// Turns the setting off and records why, so Settings can explain it.
    private func disableWakeWord(reason: String) {
        resetWakeRetry()
        settings.wakeWordFailureReason = reason
        settings.wakeWordEnabled = false
    }

    deinit {
        pollTask?.cancel()
        captureLoopTask?.cancel()
        settleTask?.cancel()
        wakeRetryTask?.cancel()
    }

    // MARK: - Screen capture loop (macOS 14+)

    private func startScreenCaptureLoopIfEnabled() {
        guard settings.visionFallbackEnabled, !screenFramesRefused, captureLoopTask == nil else { return }
        if #available(macOS 14.0, *) {
            captureLoopTask = Task { [weak self] in
                var first = true
                while !Task.isCancelled {
                    guard let self, self.phase == .thinking || self.phase == .executing else { break }
                    if let frame = try? await self.screenCapture.captureOnce(forceEmit: first) {
                        guard await self.client.uploadScreenFrame(frame) else {
                            self.screenFramesRefused = true
                            break
                        }
                        first = false
                    }
                    try? await Task.sleep(nanoseconds: 2_500_000_000)
                }
            }
        }
    }

    private func stopScreenCaptureLoop() {
        captureLoopTask?.cancel()
        captureLoopTask = nil
    }

    // MARK: - Window / UI intents

    func toggleVoice() {
        guard backendAvailable else { return }
        bubble.kick()
        if speechOutput.isSpeaking {
            speechOutput.stop()
        }
        client.stopServerSpeech()

        if phase == .listening || phase == .confirming {
            if commandTimer != nil {
                // Wake-triggered capture: the hotkey submits immediately.
                sendCaptureEvent(.hotkeyOverride(at: Self.now))
            } else {
                stopAndSubmitVoice()
            }
        } else {
            guard !isWorking, voiceStream == nil else { return }
            if wakeListener.state != .stopped { wakeListener.stop() }
            captureOrigin = .manual
            commandTimer = nil
            startVoiceRecording()
        }
    }

    /// Cancels a wake-triggered capture or its Grace Window without submitting a command.
    func cancelGraceWindow() {
        guard commandTimer != nil else { return }
        sendCaptureEvent(.cancelRequested(at: Self.now))
    }

    private static var now: TimeInterval { ProcessInfo.processInfo.systemUptime }

    private func sendCaptureEvent(_ event: CaptureEvent) {
        guard var timer = commandTimer else { return }
        let outcome = timer.handle(event)
        commandTimer = timer
        applyCaptureOutcome(outcome)
    }

    private func feedCaptureTimer(level: CGFloat) {
        guard captureOrigin == .wake, commandTimer != nil else { return }
        sendCaptureEvent(.audioLevel(isSpeech: level >= Self.speechLevelThreshold, at: Self.now))
    }

    private func applyCaptureOutcome(_ outcome: CaptureOutcome) {
        switch outcome {
        case .continueCapturing:
            if phase == .confirming, let started = graceStartedAt {
                let left = Int(
                    (captureConfig.graceWindowDuration - (Self.now - started)).rounded(.up))
                let clamped = max(1, left)
                if clamped != graceSecondsRemaining { graceSecondsRemaining = clamped }
            }
        case .enteredGraceWindow:
            graceStartedAt = Self.now
            graceSecondsRemaining = max(1, Int(captureConfig.graceWindowDuration.rounded(.up)))
            phase = .confirming
            announcer.announce(
                "Sending in \(graceSecondsRemaining) seconds. Press Cancel or Escape to stop.",
                priority: .high)
        case .resumedCapturing:
            graceStartedAt = nil
            graceSecondsRemaining = 0
            phase = .listening
        case .submit:
            commandTimer = nil
            graceStartedAt = nil
            stopAndSubmitVoice()
        case .cancelled, .timedOutNoSpeech:
            abandonCapture()
        }
    }

    /// Discards the recording and cancels the local transcription without submitting it.
    private func abandonCapture() {
        commandTimer = nil
        graceStartedAt = nil
        cancelVoiceStream()
        _ = audioCapture.stopRecording(submit: false)
        _ = playListeningCue(named: "Pop")
        announcer.announce("Stopped listening")
        bubble.meter.reset()
        phase = .idle
    }

    func toggleExpanded() {
        setExpanded(!isExpanded)
    }

    func setExpanded(_ expanded: Bool) {
        guard expanded != isExpanded else {
            onFocusRequest?(expanded || pendingQuestion != nil)
            return
        }
        bubble.kick()
        if expanded {
            // Resize the NSPanel synchronously before SwiftUI renders the expanded card
            // so the card never clips or jumps mid-transition.
            onWillExpand?(true)
        }
        withAnimation(.easeOut(duration: 0.14)) {
            isExpanded = expanded
        }
        if !expanded {
            onWillExpand?(false)
        }
        onFocusRequest?(expanded || pendingQuestion != nil)
    }

    /// Escape / collapse. Dismissing also drops an unanswered follow-up question.
    func dismissExpanded() {
        if commandTimer != nil {
            // Escape cancels a wake-triggered capture or its Grace Window.
            cancelGraceWindow()
            return
        }
        if phase == .listening {
            abandonCapture()
            return
        }
        if pendingApproval != nil || pendingQuestion != nil {
            if voiceStream != nil { emergencyStop() }
            pendingApproval = nil
            pendingQuestion = nil
            if phase == .awaitingReply { phase = .idle }
        }
        setExpanded(false)
        onFocusRequest?(false)
    }

    /// Stops spoken output (local and server side). The speech service reports the end of speech,
    /// which moves a `.responding` phase back to idle or awaiting-reply.
    func stopSpeaking() {
        speechOutput.stop()
        client.stopServerSpeech()
    }

    /// Global emergency stop: halts speech, cancels any in-flight job on the server,
    /// and transitions to `.stopped(reason)` with completed/incomplete step context.
    func emergencyStop(reason: StopReason = .escape) {
        let wasActive = isWorking || phase == .listening || phase == .confirming || isSpeaking
        if phase == .listening || phase == .confirming {
            abandonCapture()
        }
        cancelVoiceStream()
        speechOutput.stop()
        client.stopServerSpeech()
        client.cancelActiveJob()
        stopScreenCaptureLoop()
        pollTask?.cancel()
        pollTask = nil
        activeJobId = nil
        pendingApproval = nil
        pendingQuestion = nil
        activityLabel = nil
        activeTargetApp = nil
        bubble.meter.reset()
        if wasActive {
            lastStopReason = reason
            phase = .stopped(reason)
            announcer.announce("Stopped: \(reason.title)", priority: .high)
            settleTask?.cancel()
            settleTask = Task { [weak self] in
                try? await Task.sleep(nanoseconds: 8_000_000_000)
                guard !Task.isCancelled, let self, case .stopped = self.phase else { return }
                self.phase = .idle
            }
        } else {
            phase = .idle
        }
    }

    /// Opens the conversation if needed and moves keyboard focus to the input field.
    func focusInput() {
        if isExpanded {
            onFocusRequest?(true)
        } else {
            setExpanded(true)
        }
        inputFocusToken += 1
    }

    /// Adds dropped text or file paths to the input and opens the conversation with the field
    /// focused. The text is never sent: the user decides what to ask and presses Return.
    func appendToInput(_ text: String) {
        let addition = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !addition.isEmpty else { return }
        if inputText.isEmpty || inputText.last?.isWhitespace == true {
            inputText += addition
        } else {
            inputText += " " + addition
        }
        focusInput()
    }

    func showSettings() {
        onShowSettings?()
    }

    func showModelsSettings() {
        if let onShowModelsSettings {
            onShowModelsSettings()
        } else {
            onShowSettings?()
        }
    }

    func clearConversation() {
        withAnimation(LokiDesign.Motion.message) {
            messages.removeAll()
        }
    }

    func resetPosition() {
        onResetPosition?()
    }

    // MARK: - Speech and announcements

    /// Loki's own voice stays off while VoiceOver is running, unless the user asked for both. Replies
    /// are then announced to VoiceOver and remain available as text in the conversation.
    private var speaksAloud: Bool {
        !(announcer.isVoiceOverRunning && settings.spokenRepliesWithVoiceOver == .letVoiceOverRead)
    }

    /// Speaks `text` unless VoiceOver is handling it. Returns when speech has finished (or at once
    /// when skipped); callers own the phase transition when nothing was spoken.
    private func speakIfAppropriate(_ text: String) async {
        guard speaksAloud else { return }
        await speechOutput.speak(text)
    }

    // MARK: - Voice

    /// How long the "Listening" announcement may take, so the microphone does not record it.
    private static let listeningAnnouncementAllowance: TimeInterval = 0.9

    private func startVoiceRecording() {
        do {
            announcer.beginJob()
            let announcesListening = announcer.isVoiceOverRunning
            var discard = playListeningCue(named: "Tink")
            if announcesListening {
                discard = max(discard, Self.listeningAnnouncementAllowance)
            }
            // Drop the start of the capture so the cue and any announcement are never sent as speech.
            let audio = streamingVoiceEnabled
                ? AsyncThrowingStream<Data, Error>.makeStream(bufferingPolicy: .bufferingOldest(40)) : nil
            try audioCapture.startRecording(discardingFirst: discard, stream: audio?.continuation)
            bubble.meter.reset()
            activityLabel = nil
            commandTimer =
                captureOrigin == .wake
                ? CommandCaptureTimer(startedAt: Self.now, config: captureConfig) : nil
            graceStartedAt = nil
            phase = .listening
            announcer.announce("Listening", priority: .high)
            if let audio {
                beginVoiceStream(
                    audio.stream, source: captureOrigin == .wake ? .wakeWord : .pushToTalk
                )
            }
        } catch {
            NSSound.beep()
            fail("Couldn't start the microphone.", detail: error.localizedDescription)
        }
    }

    private func stopAndSubmitVoice() {
        let isStreaming = voiceStream != nil
        let recorded = audioCapture.stopRecording()
        _ = playListeningCue(named: "Pop")
        announcer.announce("Stopped listening")
        partialTranscript = nil
        bubble.meter.reset()
        phase = .thinking
        if isStreaming {
            activityLabel = "Finalizing transcript"
            return
        }
        guard let wavData = recorded else {
            fail("No audio was captured.", detail: nil)
            return
        }
        activityLabel = nil

        pollTask?.cancel()
        pollTask = Task {
            do {
                let accepted = try await client.sendVoiceAudio(wavData)
                activeJobId = accepted.jobId
                if let heard = accepted.transcription?.trimmingCharacters(
                    in: .whitespacesAndNewlines), !heard.isEmpty
                {
                    append(ChatMessage(role: .user, text: heard))
                }
                await pollUntilFinished(jobId: accepted.jobId, speakFinalReply: true)
            } catch {
                if Task.isCancelled { return }
                fail("Couldn't reach the Loki server.", detail: Self.describe(error))
                await speakIfAppropriate("Sorry, I couldn't reach the Loki server.")
            }
        }
    }

    private func cancelVoiceStream() {
        voiceStream?.cancel()
        voiceStream = nil
        partialTranscript = nil
    }

    private func beginVoiceStream(_ audio: AsyncThrowingStream<Data, Error>, source: VoiceActivationSource) {
        let stream = VoiceStream(transport: client)
        voiceStream = stream
        activeJobId = nil
        Task { [weak self] in
            var reply: VoiceEvent?
            var noSpeech = false
            do {
                let state = try await stream.run(audio: audio, source: source) { [weak self] update in
                    for event in update.events {
                        guard let self, self.voiceStream === stream else { return }
                        switch event.type {
                        case "transcript.partial":
                            guard self.phase == .listening || self.phase == .confirming else { continue }
                            let heard = (event.text ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                            let partial = heard.isEmpty ? nil : heard
                            if self.partialTranscript != partial { self.partialTranscript = partial }
                        case "transcript.final":
                            self.partialTranscript = nil
                            self.activityLabel = nil
                            if let text = event.text, !text.isEmpty {
                                self.append(ChatMessage(role: .user, text: text))
                            }
                        case "voice.no_speech":
                            noSpeech = true
                        case "plan.status":
                            if let steps = event.steps, let statuses = event.statuses {
                                self.applyPlanStatus(steps: steps, statuses: statuses)
                            }
                        case "message":
                            if self.consume(JobMessage(type: event.messageType ?? "", content: event.content ?? "")),
                                self.pendingQuestion == nil, self.pendingApproval == nil, self.phase == .thinking {
                                self.phase = .executing
                            }
                        case "approval":
                            if let approval = event.approval { await self.presentApproval(approval) }
                        case "question":
                            if let text = event.text, !text.isEmpty { await self.presentQuestion(text) }
                        case "assistant.text":
                            reply = event
                        default:
                            break
                        }
                    }
                }
                guard let self, self.voiceStream === stream else { return }
                switch state {
                case .done where noSpeech:
                    self.voiceFailed("No speech was recognized. Try again.")
                case .done where reply?.status == "error":
                    self.voiceFailed(reply?.text ?? "Loki couldn't complete the voice command.")
                case .done where reply?.status == "cancelled":
                    self.abandonCapture()
                case .done:
                    self.pendingApproval = nil
                    self.pendingQuestion = nil
                    let message = reply?.text ?? ""
                    let delivered = await self.deliverReply(display: message, spoken: message, speak: true)
                    guard self.voiceStream === stream else { return }
                    self.cancelVoiceStream()
                    self.completeJob()
                    if !delivered { self.announcer.announce("Done") }
                case .cancelled:
                    self.abandonCapture()
                default:
                    self.voiceFailed("Local speech recognition stopped. Try again or use text.")
                }
            } catch {
                guard let self, self.voiceStream === stream else { return }
                let message = (error as? LocalAPIError)?.localizedDescription
                    ?? (error as? VoiceStreamError)?.localizedDescription
                    ?? "Couldn't stream to the local Loki server. Check that it's running, then try again."
                self.voiceFailed(message)
            }
        }
    }

    private func voiceFailed(_ message: String) {
        cancelVoiceStream()
        _ = audioCapture.stopRecording(submit: false)
        commandTimer = nil
        graceStartedAt = nil
        pendingApproval = nil
        pendingQuestion = nil
        activeJobId = nil
        speechOutput.stop()
        fail(message, detail: nil)
    }

    /// Plays a built-in macOS sound when listening cues are enabled. Returns how many seconds of
    /// microphone input the cue may contaminate (0 when nothing was played).
    private func playListeningCue(named name: String) -> TimeInterval {
        guard settings.playListeningSounds, let sound = NSSound(named: NSSound.Name(name)) else {
            return 0
        }
        sound.volume = 0.4
        cueSounds.removeAll { !$0.isPlaying }
        cueSounds.append(sound)
        sound.play()
        return min(0.5, sound.duration + 0.1)
    }

    // MARK: - Text

    func submitQuickReply(_ reply: String) {
        submitCommand(reply)
    }

    /// Sends a typed approval decision scoped strictly to the active `pendingApproval.id`.
    func respondToApproval(approved: Bool) {
        guard let approval = pendingApproval, let id = voiceStream?.sessionID ?? activeJobId else { return }
        let stream = voiceStream
        pendingApproval = nil
        pendingQuestion = nil
        speechOutput.stop()
        activityLabel = nil
        append(ChatMessage(role: .user, text: approved ? approval.confirmLabel : "Cancel"))
        phase = .thinking
        onFocusRequest?(false)
        Task {
            try? await Task.sleep(nanoseconds: 40_000_000)
            do {
                if stream != nil {
                    try await client.sendVoiceApproval(sessionID: id, approvalId: approval.id, approved: approved)
                } else {
                    try await client.sendApproval(jobId: id, approvalId: approval.id, approved: approved)
                }
            } catch let err as OrchestrationServerError where err.statusCode == 409 {
                let message = "That approval request expired and was not applied."
                append(ChatMessage(role: .error, text: message))
                announcer.announce(message, priority: .high)
            } catch {
                guard voiceStream === stream, stream != nil || activeJobId == id else { return }
                pendingApproval = approval
                phase = .awaitingReply
                let message = "Your decision couldn't be delivered. Try again."
                append(ChatMessage(role: .error, text: message))
                announcer.announce(message, priority: .high)
            }
        }
    }

    func submitCommand(_ command: String) {
        let trimmed = command.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        inputText = trimmed
        submitText()
    }

    func toggleExecutionMode() {
        executionMode = (executionMode == .background) ? .drive : .background
    }

    /// Starts a fresh task by clearing short-term conversation state locally and on the server.
    func startNewTask() {
        client.resetContext()
        clearConversation()
        activityLabel = nil
        activeTargetApp = nil
        lastStopReason = nil
        completedSteps = []
        skippedSteps = []
        pendingApproval = nil
        pendingQuestion = nil
        if !isWorking {
            phase = .idle
        }
    }

    func showOnboarding() {
        onShowOnboarding?()
    }

    func submitText() {
        let trimmed = inputText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        guard canSubmitText, backendAvailable else { return }
        inputText = ""
        append(ChatMessage(role: .user, text: trimmed))
        bubble.kick()

        if let question = pendingQuestion, let id = voiceStream?.sessionID ?? activeJobId {
            let stream = voiceStream
            pendingQuestion = nil
            speechOutput.stop()
            activityLabel = nil
            phase = .thinking
            onFocusRequest?(false)
            Task {
                try? await Task.sleep(nanoseconds: 60_000_000)
                do {
                    if stream != nil {
                        try await client.sendVoiceReply(sessionID: id, reply: trimmed)
                    } else {
                        try await client.sendReply(jobId: id, reply: trimmed)
                    }
                } catch {
                    guard voiceStream === stream, stream != nil || activeJobId == id else { return }
                    pendingQuestion = question
                    phase = .awaitingReply
                    let message = "Your reply couldn't be delivered. Try again."
                    append(ChatMessage(role: .error, text: message))
                    announcer.announce(message, priority: .high)
                }
            }
            return
        }

        speechOutput.stop()
        client.stopServerSpeech()
        announcer.beginJob()
        activityLabel = nil
        activeTargetApp = nil
        lastStopReason = nil
        completedSteps = []
        skippedSteps = []
        phase = .thinking
        // Return focus to the user's active macOS app so Accessibility / browser commands target it.
        onFocusRequest?(false)

        pollTask?.cancel()
        pollTask = Task {
            try? await Task.sleep(nanoseconds: 60_000_000)
            do {
                let accepted = try await client.sendTextCommand(trimmed)
                activeJobId = accepted.jobId
                await pollUntilFinished(jobId: accepted.jobId, speakFinalReply: false)
            } catch {
                if Task.isCancelled { return }
                fail("Couldn't reach the Loki server.", detail: Self.describe(error))
            }
        }
    }

    private var backendAvailable: Bool {
        let backend = ManagedBackend.shared
        if backend.isManaged && backend.state != .connected {
            showOnboarding()
            return false
        }
        return true
    }

    // MARK: - Job lifecycle

    private func pollUntilFinished(jobId: String, speakFinalReply: Bool) async {
        var lastQuestion: String? = nil
        var lastApprovalId: String? = nil
        var seenMessages = 0
        var hasExecuted = false
        let deadline = Date().addingTimeInterval(300)

        while !Task.isCancelled && Date() < deadline {
            let poll: JobPollResponse
            do {
                poll = try await client.pollResult(jobId: jobId, waitMs: 1000, after: seenMessages)
            } catch let error as LocalAPIError {
                if Task.isCancelled { return }
                await finishWithError(error.localizedDescription, detail: nil, speak: speakFinalReply)
                return
            } catch {
                try? await Task.sleep(nanoseconds: 250_000_000)
                continue
            }
            if Task.isCancelled { return }

            // Real progress from the backend: plan, thinking and executed-step entries.
            if poll.messages.count > seenMessages {
                for entry in poll.messages[seenMessages...] {
                    if consume(entry) { hasExecuted = true }
                }
                seenMessages = poll.messages.count
            }

            if let steps = poll.plan, let statuses = poll.stepStatuses {
                applyPlanStatus(steps: steps, statuses: statuses)
            }

            if let approval = poll.approval {
                if approval.id != lastApprovalId {
                    lastApprovalId = approval.id
                    await presentApproval(approval)
                    if Task.isCancelled { return }
                }
            } else {
                if lastApprovalId != nil {
                    lastApprovalId = nil
                    pendingApproval = nil
                }
                if poll.question != lastQuestion {
                    lastQuestion = poll.question
                    if let q = lastQuestion, !q.isEmpty {
                        await presentQuestion(q)
                        if Task.isCancelled { return }
                    }
                }
            }

            switch poll.status {
            case "running":
                if phase != .responding && phase != .listening && pendingQuestion == nil && pendingApproval == nil {
                    let busy: AssistantPhase = hasExecuted ? .executing : .thinking
                    if phase != busy { phase = busy }
                }
            case "done":
                pendingApproval = nil
                pendingQuestion = nil
                let payload = poll.result
                if payload?.status == "error" {
                    await finishWithError(
                        payload?.message ?? "Something went wrong.", detail: nil,
                        speak: speakFinalReply
                    )
                    return
                }
                let display = payload?.message ?? payload?.spokenMessage ?? ""
                let spoken = payload?.spokenMessage ?? payload?.message ?? ""
                let delivered = await deliverReply(
                    display: display, spoken: spoken, speak: speakFinalReply)
                if Task.isCancelled { return }
                completeJob()
                // A reply announces itself; "Done" is only needed when there was no reply text.
                if !delivered { announcer.announce("Done") }
                return
            case "error":
                pendingApproval = nil
                pendingQuestion = nil
                let errMsg = poll.result?.message ?? poll.message ?? "Something went wrong."
                await finishWithError(errMsg, detail: nil, speak: speakFinalReply)
                return
            default:
                completeJob(success: false)
                return
            }
        }
        if !Task.isCancelled {
            fail("Loki took too long to respond.", detail: "No result after 5 minutes.")
        }
    }

    private func applyPlanStatus(steps: [String], statuses: [String]) {
        guard !steps.isEmpty, steps.count == statuses.count else { return }
        completedSteps = zip(steps, statuses).compactMap { $1 == "done" ? $0 : nil }
        skippedSteps = zip(steps, statuses).compactMap { $1 != "done" ? $0 : nil }
    }

    private func presentApproval(_ approval: ApprovalRequest) async {
        pendingApproval = approval
        pendingQuestion = nil
        if !approval.targetApp.isEmpty {
            activeTargetApp = approval.targetApp
        }
        append(ChatMessage(role: .assistant, text: approval.detail))
        if settings.openConversationForQuestions { setExpanded(true) }
        announcer.announce("Approval needed: \(approval.action)", priority: .high)
        if speaksAloud {
            await speechOutput.speak(approval.detail)
        }
        bubble.meter.reset()
        if pendingApproval?.id == approval.id {
            phase = .needsApproval
        }
    }

    private func presentQuestion(_ text: String) async {
        pendingQuestion = text
        append(ChatMessage(role: .assistant, text: text))
        if settings.openConversationForQuestions { setExpanded(true) }
        announcer.announce(text, priority: .high)
        if speaksAloud {
            phase = .responding
            await speechOutput.speak(text)
        } else {
            bubble.meter.reset()
            phase = .awaitingReply
        }
    }

    /// Applies one backend log entry. Returns true when it marks the start of real execution.
    private func consume(_ entry: JobMessage) -> Bool {
        let content = entry.content.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !content.isEmpty else { return false }
        switch entry.type {
        case "plan":
            append(ChatMessage(role: .activity, text: content))
        case "thinking":
            if phase != .executing { activityLabel = Self.firstLine(content) }
        case "step":
            let line = Self.firstLine(content)
            activityLabel = line
            completedSteps.append(line)
            if let appRange = line.range(of: " in ", options: .backwards) {
                let candidate = String(line[appRange.upperBound...]).trimmingCharacters(in: CharacterSet.punctuationCharacters.union(.whitespaces))
                if !candidate.isEmpty && candidate.count <= 32 {
                    activeTargetApp = candidate
                }
            }
            append(ChatMessage(role: .activity, text: content))
            announcer.announceStep(line)
            return true
        default:
            // `transcription` is shown from the accept response; `question` is handled via
            // `poll.question`; `answer` is ambiguous (user echo or chat reply) and the final
            // reply arrives in the result, so none of these are added twice.
            break
        }
        return false
    }

    /// Shows the final reply. Spoken replies keep the bubble in `.responding` for the whole
    /// utterance; silent replies are revealed progressively while the bubble responds.
    /// Returns whether there was reply text to show.
    @discardableResult
    private func deliverReply(display: String, spoken: String, speak: Bool) async -> Bool {
        let text = display.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return false }
        activityLabel = nil
        announcer.announce(text, priority: .high)

        // Without speech (VoiceOver is reading it) the reply is shown at once and `completeJob`
        // leaves `.responding`, since no speech-end event will arrive.
        let willSpeak = speak && speaksAloud
        if phase != .listening { phase = .responding }

        if speak {
            append(ChatMessage(role: .assistant, text: text))
            let toSpeak = spoken.trimmingCharacters(in: .whitespacesAndNewlines)
            if willSpeak, !toSpeak.isEmpty, phase == .responding {
                await speechOutput.speak(toSpeak)
            }
        } else {
            await reveal(text)
        }
        return true
    }

    /// Progressive reveal of an already-complete reply (the backend returns whole results, not
    /// tokens). Duration scales with length but is capped so it never makes the user wait.
    private func reveal(_ text: String) async {
        let words = text.split(separator: " ", omittingEmptySubsequences: false).map(String.init)
        var message = ChatMessage(role: .assistant, text: "", isStreaming: true)
        let id = message.id
        append(message)

        let duration = min(4.0, max(0.9, Double(words.count) * 0.045))
        let tick: UInt64 = 35_000_000
        let ticks = max(1, Int(duration / 0.035))
        let chunk = max(1, Int((Double(words.count) / Double(ticks)).rounded(.up)))

        var shown = 0
        while shown < words.count, !Task.isCancelled {
            shown = min(words.count, shown + chunk)
            message.text = words[0..<shown].joined(separator: " ")
            update(id) { $0.text = message.text }
            try? await Task.sleep(nanoseconds: tick)
        }
        update(id) {
            $0.text = text
            $0.isStreaming = false
        }
    }

    private func completeJob(success: Bool = true) {
        activeJobId = nil
        activityLabel = nil
        bubble.meter.reset()
        guard phase != .listening else { return }
        if success {
            phase = .completed
            bubble.celebrate()
            settle(after: LokiDesign.Motion.completedHold)
        } else {
            phase = .idle
        }
    }

    private func finishWithError(_ message: String, detail: String?, speak: Bool) async {
        fail(message, detail: detail)
        if speak {
            await speakIfAppropriate(message)
        }
    }

    /// Error feedback: the state is visible and the full error text stays in the conversation,
    /// but the bubble recovers to idle on its own.
    private func fail(_ message: String, detail: String?) {
        activityLabel = nil
        bubble.meter.reset()
        append(ChatMessage(role: .error, text: message, detail: detail))
        announcer.announce(message, priority: .high)
        if phase != .listening {
            phase = .error
            settle(after: LokiDesign.Motion.errorHold)
        }
    }

    /// Returns to idle after a hold, unless another state change happens first.
    private func settle(after seconds: TimeInterval) {
        settleTask?.cancel()
        settleTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
            guard !Task.isCancelled, let self else { return }
            self.phase = .idle
        }
    }

    // MARK: - Conversation helpers

    private func append(_ message: ChatMessage) {
        withAnimation(LokiDesign.Motion.message) {
            messages.append(message)
            if messages.count > Self.maxMessages {
                messages.removeFirst(messages.count - Self.maxMessages)
            }
        }
    }

    private func update(_ id: UUID, _ change: (inout ChatMessage) -> Void) {
        guard let index = messages.lastIndex(where: { $0.id == id }) else { return }
        change(&messages[index])
    }

    private static func firstLine(_ text: String) -> String {
        let line = text.split(whereSeparator: \.isNewline).first.map(String.init) ?? text
        return line.count > 90 ? String(line.prefix(88)) + "…" : line
    }

    private static func describe(_ error: Error) -> String {
        let ns = error as NSError
        return "\(ns.localizedDescription) (\(ns.domain) \(ns.code))"
    }
}
