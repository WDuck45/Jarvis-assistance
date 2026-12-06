import Combine
import Foundation

@MainActor
final class JarvisClient: ObservableObject {
    @Published var isConnected = false
    @Published var assistantState: AssistantState = .idle
    @Published var outputMode: OutputMode = .text
    @Published var providerStatus = ProviderStatus(
        provider: "ollama",
        tier: "local",
        model: "llama3.1:8b",
        fallbackReason: "Connecting..."
    )
    @Published var ttsEngine: String = "kokoro"
    @Published var audioLevel: Double = 0.0
    @Published var lastUserPrompt: String = ""
    @Published var responseText: String = ""
    @Published var activeTools: [ToolActivity] = []
    @Published var pendingConfirmation: ConfirmationPrompt?
    @Published var errorMessage: String?

    var onWakeTriggered: (() -> Void)?
    var onConfirmationRequested: (() -> Void)?

    private var webSocketTask: URLSessionWebSocketTask?
    private let endpointURL: URL
    private var reconnectTask: Task<Void, Never>?

    init(urlString: String = "ws://127.0.0.1:8765/ws") {
        self.endpointURL = URL(string: urlString)!
    }

    func connect() {
        disconnect()
        let session = URLSession(configuration: .default)
        let task = session.webSocketTask(with: endpointURL)
        self.webSocketTask = task
        task.resume()
        receiveLoop(for: task)
    }

    func disconnect() {
        reconnectTask?.cancel()
        reconnectTask = nil
        webSocketTask?.cancel(with: .goingAway, reason: nil)
        webSocketTask = nil
        isConnected = false
    }

    func sendQuery(_ text: String) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        lastUserPrompt = trimmed
        responseText = ""
        errorMessage = nil
        activeTools.removeAll()
        sendJSON([
            "type": "query",
            "text": trimmed,
            "output_mode": outputMode.rawValue
        ])
    }

    func setOutputMode(_ mode: OutputMode) {
        outputMode = mode
        sendJSON([
            "type": "set_output_mode",
            "output_mode": mode.rawValue
        ])
    }

    func setCloudProvider(_ provider: String) {
        sendJSON([
            "type": "set_cloud_provider",
            "provider": provider
        ])
    }

    func stopSpeaking() {
        sendJSON(["type": "stop_speaking"])
    }

    func triggerListen() {
        sendJSON(["type": "trigger_listen"])
    }

    func clearHistory() {
        lastUserPrompt = ""
        responseText = ""
        activeTools.removeAll()
        errorMessage = nil
        sendJSON(["type": "clear_history"])
    }

    func respondConfirmation(requestID: String, approved: Bool) {
        pendingConfirmation = nil
        sendJSON([
            "type": "confirmation_response",
            "request_id": requestID,
            "approved": approved
        ])
    }

    private func sendJSON(_ payload: [String: Any]) {
        guard let data = try? JSONSerialization.data(withJSONObject: payload),
              let text = String(data: data, encoding: .utf8)
        else { return }

        webSocketTask?.send(.string(text)) { [weak self] error in
            if error != nil {
                Task { @MainActor in
                    self?.scheduleReconnect()
                }
            }
        }
    }

    private func receiveLoop(for task: URLSessionWebSocketTask) {
        task.receive { [weak self] result in
            Task { @MainActor in
                guard let self, self.webSocketTask === task else { return }
                switch result {
                case .success(let message):
                    self.isConnected = true
                    if case .string(let text) = message {
                        self.handleIncoming(text)
                    }
                    self.receiveLoop(for: task)
                case .failure:
                    self.isConnected = false
                    self.scheduleReconnect()
                }
            }
        }
    }

    private func scheduleReconnect() {
        isConnected = false
        guard reconnectTask == nil else { return }
        reconnectTask = Task { @MainActor in
            try? await Task.sleep(for: .seconds(2))
            self.reconnectTask = nil
            self.connect()
        }
    }

    private func handleIncoming(_ raw: String) {
        guard let data = raw.data(using: .utf8),
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let type = json["type"] as? String
        else { return }

        switch type {
        case "status":
            if let stateRaw = json["state"] as? String,
               let st = AssistantState(rawValue: stateRaw) {
                assistantState = st
            }
            if let modeRaw = json["output_mode"] as? String,
               let mode = OutputMode(rawValue: modeRaw) {
                outputMode = mode
            }
            if let tts = json["tts_engine"] as? String {
                ttsEngine = tts
            }
            if let provObj = json["provider"],
               let provData = try? JSONSerialization.data(withJSONObject: provObj),
               let prov = try? JSONDecoder().decode(ProviderStatus.self, from: provData) {
                providerStatus = prov
            }

        case "wake_triggered":
            outputMode = .auditory
            onWakeTriggered?()

        case "audio_level":
            if let lvl = json["level"] as? Double {
                audioLevel = lvl
            }

        case "transcript":
            if let text = json["text"] as? String {
                lastUserPrompt = text
                responseText = ""
                activeTools.removeAll()
                errorMessage = nil
            }

        case "response_start":
            responseText = ""
            errorMessage = nil

        case "response_delta":
            if let delta = json["delta"] as? String {
                responseText += delta
            }

        case "response_done":
            if let text = json["text"] as? String, !text.isEmpty {
                responseText = text
            }
            if let provObj = json["provider"],
               let provData = try? JSONSerialization.data(withJSONObject: provObj),
               let prov = try? JSONDecoder().decode(ProviderStatus.self, from: provData) {
                providerStatus = prov
            }

        case "tool_call":
            if let name = json["name"] as? String {
                activeTools.append(ToolActivity(name: name, status: "running"))
            }

        case "tool_result":
            if let name = json["name"] as? String,
               let idx = activeTools.lastIndex(where: { $0.name == name }) {
                activeTools[idx] = ToolActivity(name: name, status: "done")
            }

        case "confirmation_request":
            if let reqID = json["request_id"] as? String,
               let tool = json["tool"] as? String,
               let reason = json["reason"] as? String {
                pendingConfirmation = ConfirmationPrompt(id: reqID, tool: tool, reason: reason)
                onConfirmationRequested?()
            }

        case "error":
            if let msg = json["message"] as? String {
                errorMessage = msg
            }

        default:
            break
        }
    }
}
