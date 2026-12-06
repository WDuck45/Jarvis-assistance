import Foundation

enum AssistantState: String, Codable {
    case idle
    case listening
    case thinking
    case speaking
    case confirming
}

enum OutputMode: String, Codable, CaseIterable, Identifiable {
    case text
    case auditory

    var id: String { rawValue }

    var label: String {
        switch self {
        case .text: return "Text Only"
        case .auditory: return "Voice + Text"
        }
    }

    var shortLabel: String {
        switch self {
        case .text: return "Silent"
        case .auditory: return "Auditory"
        }
    }
}

struct ProviderStatus: Codable, Equatable {
    var provider: String
    var tier: String // "cloud" or "local"
    var model: String
    var fallbackReason: String?

    enum CodingKeys: String, CodingKey {
        case provider
        case tier
        case model
        case fallbackReason = "fallback_reason"
    }

    var isCloud: Bool { tier == "cloud" }

    var displayLabel: String {
        let name: String
        switch provider {
        case "groq": name = "Groq"
        case "gemini": name = "Gemini"
        case "openrouter": name = "OpenRouter"
        case "ollama": name = "Ollama"
        default: name = provider.capitalized
        }
        return "\(name) · \(model)"
    }
}

struct ConfirmationPrompt: Identifiable, Equatable {
    let id: String
    let tool: String
    let reason: String
}

struct ToolActivity: Identifiable, Equatable {
    let id = UUID()
    let name: String
    let status: String
}
