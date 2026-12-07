import SwiftUI

/// Layered SwiftUI gradients, offsets and shadows provide depth without a heavy 3D scene.
struct ArcReactorOrb: View {
    let state: AssistantState
    let audioLevel: Double
    let isCloud: Bool
    let isConnected: Bool
    var size: CGFloat = 46

    private var accentColor: Color {
        switch state {
        case .idle: return isConnected ? Color(red: 0.20, green: 0.82, blue: 0.98) : .gray
        case .listening: return Color(red: 0.25, green: 0.95, blue: 0.72)
        case .thinking: return Color(red: 0.98, green: 0.76, blue: 0.24)
        case .speaking: return Color(red: 0.22, green: 0.86, blue: 1.0)
        case .confirming: return Color(red: 1.0, green: 0.42, blue: 0.35)
        }
    }

    private var statusDotColor: Color {
        guard isConnected else { return .red }
        return isCloud ? Color(red: 0.24, green: 0.88, blue: 0.98) : Color(red: 0.98, green: 0.72, blue: 0.20)
    }

    var body: some View {
        TimelineView(.animation(minimumInterval: 1.0 / 60.0)) { context in
            let t = context.date.timeIntervalSinceReferenceDate
            let spin = (t * 32).truncatingRemainder(dividingBy: 360)
            let breath = 0.5 + 0.5 * sin(t * (state == .speaking ? 5.0 : 2.5))
            let energyScale = state == .listening
                ? 1 + CGFloat(min(0.25, audioLevel * 0.30))
                : 0.98 + CGFloat(breath * (state == .speaking ? 0.13 : 0.045))

            ZStack {
                // Recessed obsidian backplate, lower than the metal rings.
                Circle()
                    .fill(RadialGradient(colors: [Color.black.opacity(0.96), Color(red: 0.025, green: 0.04, blue: 0.07), .black], center: .center, startRadius: 1, endRadius: size * 0.55))
                    .frame(width: size * 1.14, height: size * 1.14)
                    .shadow(color: .black.opacity(0.85), radius: size * 0.13, x: 0, y: size * 0.10)

                // Raised titanium/copper outer housing, lit from the top left.
                Circle()
                    .stroke(LinearGradient(colors: [Color.white.opacity(0.80), Color(red: 0.28, green: 0.34, blue: 0.39), Color(red: 0.10, green: 0.13, blue: 0.17), Color(red: 0.68, green: 0.34, blue: 0.16), Color.white.opacity(0.36)], startPoint: .topLeading, endPoint: .bottomTrailing), lineWidth: size * 0.105)
                    .frame(width: size, height: size)
                    .shadow(color: .black.opacity(0.9), radius: 3, x: 0, y: 3)
                    .overlay(Circle().stroke(Color.white.opacity(0.38), lineWidth: 0.8).padding(size * 0.055).offset(x: -0.8, y: -0.8))

                // Deep inner bezel establishes a distinct second z-plane.
                Circle()
                    .stroke(LinearGradient(colors: [.black, Color(red: 0.08, green: 0.12, blue: 0.16), Color.white.opacity(0.20), .black], startPoint: .bottomTrailing, endPoint: .topLeading), lineWidth: size * 0.082)
                    .frame(width: size * 0.72, height: size * 0.72)
                    .shadow(color: .black.opacity(0.85), radius: 2, x: 0, y: 2)

                // Volumetric core with radial falloff.
                Circle()
                    .fill(RadialGradient(colors: [accentColor.opacity(0.96), accentColor.opacity(0.30), Color(red: 0.01, green: 0.07, blue: 0.11)], center: .topLeading, startRadius: 1, endRadius: size * 0.34))
                    .frame(width: size * 0.52, height: size * 0.52)
                    .shadow(color: accentColor.opacity(0.78), radius: size * 0.15)
                    .scaleEffect(energyScale)

                // Energy segments float above the recessed core.
                Circle()
                    .stroke(AngularGradient(colors: [accentColor.opacity(0.98), accentColor.opacity(0.12), Color.cyan.opacity(0.85), accentColor.opacity(0.08), accentColor.opacity(0.98)], center: .center), style: StrokeStyle(lineWidth: size * 0.043, lineCap: .round, dash: [size * 0.13, size * 0.075]))
                    .frame(width: size * 0.83, height: size * 0.83)
                    .rotationEffect(.degrees(spin))
                    .shadow(color: accentColor.opacity(0.72), radius: 2)

                Circle()
                    .fill(RadialGradient(colors: [.white.opacity(0.98), accentColor.opacity(0.95), accentColor.opacity(0.05)], center: .topLeading, startRadius: 0, endRadius: size * 0.20))
                    .frame(width: size * 0.31, height: size * 0.31)
                    .scaleEffect(energyScale)

                Circle()
                    .fill(statusDotColor)
                    .frame(width: max(7, size * 0.17), height: max(7, size * 0.17))
                    .overlay(Circle().stroke(Color.black.opacity(0.85), lineWidth: 1.2))
                    .offset(x: size * 0.37, y: size * 0.37)
            }
            // Active listening/speaking supplies a gentle state-driven tilt.
            .rotation3DEffect(.degrees(state == .listening ? -5 : -1), axis: (x: 1, y: 0, z: 0), perspective: 0.55)
            .rotation3DEffect(.degrees(state == .speaking ? 5 : 0), axis: (x: 0, y: 1, z: 0), perspective: 0.55)
        }
        .frame(width: size * 1.22, height: size * 1.22)
    }
}

struct AudioWaveformView: View {
    let state: AssistantState
    let audioLevel: Double

    var body: some View {
        TimelineView(.animation(minimumInterval: 1.0 / 30.0)) { context in
            let phase = context.date.timeIntervalSinceReferenceDate * 6.0
            HStack(spacing: 3) {
                ForEach(0..<18, id: \.self) { idx in
                    RoundedRectangle(cornerRadius: 2)
                        .fill(state == .listening ? Color(red: 0.25, green: 0.95, blue: 0.72) : Color(red: 0.22, green: 0.86, blue: 1.0))
                        .frame(width: 3, height: max(4, barHeight(for: idx, phase: phase) * 24))
                }
            }
            .frame(height: 26)
        }
    }

    private func barHeight(for index: Int, phase: Double) -> CGFloat {
        let envelope = 1.0 - (abs(Double(index) - 8.5) / 8.5 * 0.55)
        if state == .listening { return CGFloat(min(1.0, max(0.15, audioLevel * 1.15 * (0.4 + 0.6 * abs(sin(phase + Double(index) * 0.45))) * envelope))) }
        if state == .speaking { return CGFloat((0.35 + 0.65 * abs(sin(phase * 1.4 + Double(index) * 0.55))) * envelope) }
        return 0.16
    }
}
