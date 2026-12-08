import SwiftUI

struct HudCardView: View {
    @ObservedObject var client: JarvisClient
    @ObservedObject var controller: HudRootController
    var onDismiss: () -> Void
    var onExpand: () -> Void
    var onOrbDrag: (Bool) -> Void

    @FocusState private var isInputFocused: Bool

    var body: some View {
        Group {
            if controller.isExpanded {
                expandedCard
                    .transition(.asymmetric(
                        insertion: .scale(scale: 0.94, anchor: .topTrailing).combined(with: .opacity),
                        removal: .scale(scale: 0.97, anchor: .topTrailing).combined(with: .opacity)
                    ))
            } else {
                collapsedOrb
                    .transition(.scale(scale: 0.82).combined(with: .opacity))
            }
        }
        .onChange(of: controller.focusNonce) { _, _ in
            if controller.isExpanded {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.05) {
                    isInputFocused = true
                }
            }
        }
        .animation(.spring(response: 0.38, dampingFraction: 0.86), value: controller.isExpanded)
        .animation(.easeOut(duration: 0.2), value: client.assistantState)
    }

    private var collapsedOrb: some View {
        ZStack {
            Circle()
                .fill(Color(red: 0.05, green: 0.08, blue: 0.14).opacity(0.84))
                .frame(width: 64, height: 64)
                .overlay(Circle().stroke(Color(red: 0.22, green: 0.82, blue: 0.98).opacity(0.45), lineWidth: 1))
                .shadow(color: Color.black.opacity(0.35), radius: 5, x: 0, y: 2)
            ArcReactorOrb(state: client.assistantState, audioLevel: client.audioLevel, isCloud: client.providerStatus.isCloud, isConnected: client.isConnected, size: 44)
        }
        .contentShape(Circle())
        .gesture(
            DragGesture(minimumDistance: 0)
                .onChanged { _ in
                    var transaction = Transaction()
                    transaction.disablesAnimations = true
                    withTransaction(transaction) { onOrbDrag(false) }
                }
                .onEnded {
                    if hypot($0.translation.width, $0.translation.height) < 4 {
                        onOrbDrag(true)
                        onExpand()
                    } else {
                        onOrbDrag(true)
                    }
                }
        )
        .help("Click or press ⌘/ to open J.A.R.V.I.S.")
        .padding(8)
    }

    private var expandedCard: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .fill(Color.clear)
                .contentShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
                .onTapGesture(perform: onDismiss)

            VStack(alignment: .leading, spacing: 12) {
                headerBar

            if client.assistantState == .listening || client.assistantState == .speaking {
                activityStrip
            }

            if let confirmation = client.pendingConfirmation {
                confirmationBanner(confirmation)
            }

            if !client.lastUserPrompt.isEmpty || !client.responseText.isEmpty || !client.activeTools.isEmpty || client.errorMessage != nil {
                transcriptArea
            }

                inputBar
            }
        }
        .padding(16)
        .frame(width: 520)
        .background(
            ZStack {
                VisualEffectBackground(material: .hudWindow, blendingMode: .behindWindow)
                Color(red: 0.04, green: 0.07, blue: 0.12).opacity(0.68)
            }
        )
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .stroke(
                    LinearGradient(
                        colors: [
                            Color(red: 0.25, green: 0.85, blue: 1.0).opacity(0.55),
                            Color(red: 0.25, green: 0.85, blue: 1.0).opacity(0.12)
                        ],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    ),
                    lineWidth: 1
                )
        )
        .shadow(color: Color.black.opacity(0.35), radius: 8, x: 0, y: 4)
        .padding(10)
    }

    private var headerBar: some View {
        HStack(spacing: 10) {
            ArcReactorOrb(
                state: client.assistantState,
                audioLevel: client.audioLevel,
                isCloud: client.providerStatus.isCloud,
                isConnected: client.isConnected,
                size: 28
            )

            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    Text("J.A.R.V.I.S.")
                        .font(.system(size: 13, weight: .semibold, design: .rounded))
                        .foregroundStyle(.white)

                    statusBadge
                }

                Text(stateSubtitle)
                    .font(.system(size: 10.5))
                    .foregroundStyle(Color.white.opacity(0.6))
                    .lineLimit(1)
            }

            Spacer()

            // Output Mode Slider / Segmented Control (Text Only vs Auditory + Text)
            Picker("", selection: Binding(
                get: { client.outputMode },
                set: { client.setOutputMode($0) }
            )) {
                Text("Silent").tag(OutputMode.text)
                Text("Voice").tag(OutputMode.auditory)
            }
            .pickerStyle(.segmented)
            .frame(width: 132)
            .help("Switch between Text Only (Silent) and Auditory + Text mode")

            Button(action: onDismiss) {
                Image(systemName: "minus.circle")
                    .font(.system(size: 15))
                    .foregroundStyle(Color.white.opacity(0.65))
            }
            .buttonStyle(.plain)
            .help("Minimize (Esc)")
        }
    }

    private var statusBadge: some View {
        HStack(spacing: 5) {
            Circle()
                .fill(
                    !client.isConnected
                        ? Color.red
                        : (client.providerStatus.isCloud
                            ? Color(red: 0.24, green: 0.88, blue: 0.98)
                            : Color(red: 0.98, green: 0.72, blue: 0.20))
                )
                .frame(width: 6.5, height: 6.5)

            Text(client.isConnected ? client.providerStatus.displayLabel : "Offline")
                .font(.system(size: 10, weight: .medium, design: .monospaced))
                .foregroundStyle(Color.white.opacity(0.85))
        }
        .padding(.horizontal, 7)
        .padding(.vertical, 3)
        .background(Color.white.opacity(0.08))
        .clipShape(Capsule())
        .help(client.providerStatus.fallbackReason ?? "Automatic cloud failover: Groq → Gemini → OpenRouter → Ollama")
    }

    private var stateSubtitle: String {
        switch client.assistantState {
        case .idle:
            return client.outputMode == .auditory
                ? "Ready · Voice + Text (\(client.ttsEngine))"
                : "Ready · Silent Text Mode"
        case .listening:
            return "Listening for your command..."
        case .thinking:
            return "Processing request..."
        case .speaking:
            return "Speaking · Press Esc to interrupt"
        case .confirming:
            return "Awaiting authorization..."
        }
    }

    private var activityStrip: some View {
        HStack(spacing: 10) {
            AudioWaveformView(state: client.assistantState, audioLevel: client.audioLevel)
            Spacer()
            if client.assistantState == .speaking {
                Button {
                    client.stopSpeaking()
                } label: {
                    Label("Stop Speaking", systemImage: "stop.circle.fill")
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(.white)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 5)
                        .background(Color.red.opacity(0.72))
                        .clipShape(Capsule())
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background(Color.white.opacity(0.05))
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
    }

    private func confirmationBanner(_ prompt: ConfirmationPrompt) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                Image(systemName: "exclamationmark.shield.fill")
                    .foregroundStyle(Color(red: 1.0, green: 0.72, blue: 0.25))
                Text("Authorization Required (\(prompt.tool))")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(.white)
            }

            Text(prompt.reason)
                .font(.system(size: 11.5, design: .monospaced))
                .foregroundStyle(Color.white.opacity(0.88))
                .fixedSize(horizontal: false, vertical: true)

            HStack {
                Spacer()
                Button("Deny") {
                    client.respondConfirmation(requestID: prompt.id, approved: false)
                }
                .buttonStyle(.bordered)
                .tint(.gray)

                Button("Approve") {
                    client.respondConfirmation(requestID: prompt.id, approved: true)
                }
                .buttonStyle(.borderedProminent)
                .tint(Color(red: 0.16, green: 0.68, blue: 0.88))
            }
        }
        .padding(10)
        .background(Color(red: 0.95, green: 0.55, blue: 0.12).opacity(0.16))
        .overlay(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .stroke(Color(red: 1.0, green: 0.65, blue: 0.2).opacity(0.5), lineWidth: 1)
        )
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
    }

    private var transcriptArea: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 8) {
                if !client.lastUserPrompt.isEmpty {
                    Text(client.lastUserPrompt)
                        .font(.system(size: 12))
                        .foregroundStyle(Color(red: 0.55, green: 0.88, blue: 1.0))
                        .textSelection(.enabled)
                }

                if !client.activeTools.isEmpty {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 6) {
                            ForEach(client.activeTools) { tool in
                                HStack(spacing: 4) {
                                    Image(
                                        systemName: tool.status == "running"
                                            ? "gearshape.fill"
                                            : "checkmark.circle.fill"
                                    )
                                    .font(.system(size: 10))
                                    Text(tool.name)
                                        .font(.system(size: 10.5, design: .monospaced))
                                }
                                .foregroundStyle(Color.white.opacity(0.85))
                                .padding(.horizontal, 8)
                                .padding(.vertical, 3)
                                .background(Color.white.opacity(0.09))
                                .clipShape(Capsule())
                            }
                        }
                    }
                }

                if !client.responseText.isEmpty {
                    Text(client.responseText)
                        .font(.system(size: 13))
                        .foregroundStyle(.white.opacity(0.95))
                        .lineSpacing(3)
                        .textSelection(.enabled)
                } else if client.assistantState == .thinking {
                    ProgressView()
                        .scaleEffect(0.65)
                        .tint(Color(red: 0.24, green: 0.88, blue: 0.98))
                }

                if let err = client.errorMessage {
                    Text(err)
                        .font(.system(size: 11.5))
                        .foregroundStyle(Color(red: 1.0, green: 0.45, blue: 0.45))
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .frame(maxHeight: 220)
        .padding(10)
        .background(Color.black.opacity(0.24))
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
    }

    private var inputBar: some View {
        HStack(spacing: 8) {
            Button {
                client.triggerListen()
            } label: {
                Image(systemName: client.assistantState == .listening ? "mic.fill" : "mic")
                    .font(.system(size: 14, weight: .medium))
                    .foregroundStyle(
                        client.assistantState == .listening
                            ? Color(red: 0.25, green: 0.95, blue: 0.72)
                            : Color(red: 0.24, green: 0.88, blue: 0.98)
                    )
                    .frame(width: 30, height: 30)
                    .background(Color.white.opacity(0.08))
                    .clipShape(Circle())
            }
            .buttonStyle(.plain)
            .help("Speak to J.A.R.V.I.S.")

            TextField("Ask J.A.R.V.I.S. anything... (⌘/ to toggle)", text: $controller.promptInput)
                .textFieldStyle(.plain)
                .font(.system(size: 13.5))
                .foregroundStyle(.white)
                .focused($isInputFocused)
                .onSubmit {
                    submitPrompt()
                }

            Button(action: submitPrompt) {
                Image(systemName: "arrow.up.circle.fill")
                    .font(.system(size: 20))
                    .foregroundStyle(
                        controller.promptInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                            ? Color.white.opacity(0.25)
                            : Color(red: 0.24, green: 0.88, blue: 0.98)
                    )
            }
            .buttonStyle(.plain)
            .disabled(controller.promptInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .background(Color.white.opacity(0.08))
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
    }

    private func submitPrompt() {
        let text = controller.promptInput.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        controller.promptInput = ""
        client.sendQuery(text)
    }
}

struct VisualEffectBackground: NSViewRepresentable {
    let material: NSVisualEffectView.Material
    let blendingMode: NSVisualEffectView.BlendingMode

    func makeNSView(context: Context) -> NSVisualEffectView {
        let view = NSVisualEffectView()
        view.material = material
        view.blendingMode = blendingMode
        view.state = .active
        return view
    }

    func updateNSView(_ nsView: NSVisualEffectView, context: Context) {
        nsView.material = material
        nsView.blendingMode = blendingMode
    }
}
