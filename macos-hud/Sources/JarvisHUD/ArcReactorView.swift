import SwiftUI

struct ArcReactorOrb: View {
    let state: AssistantState
    let audioLevel: Double
    let isCloud: Bool
    let isConnected: Bool
    var size: CGFloat = 46

    private var accentColor: Color {
        switch state {
        case .idle:
            return isConnected ? Color(red: 0.20, green: 0.82, blue: 0.98) : Color.gray
        case .listening:
            return Color(red: 0.25, green: 0.95, blue: 0.72)
        case .thinking:
            return Color(red: 0.98, green: 0.76, blue: 0.24)
        case .speaking:
            return Color(red: 0.22, green: 0.86, blue: 1.0)
        case .confirming:
            return Color(red: 1.0, green: 0.42, blue: 0.35)
        }
    }

    private var statusDotColor: Color {
        guard isConnected else { return .red }
        return isCloud
            ? Color(red: 0.24, green: 0.88, blue: 0.98)
            : Color(red: 0.98, green: 0.72, blue: 0.20)
    }

    var body: some View {
        TimelineView(.animation(minimumInterval: 1.0 / 30.0)) { context in
            let t = context.date.timeIntervalSinceReferenceDate
            let rotation = (t * 40.0).truncatingRemainder(dividingBy: 360.0)
            let breath = 0.5 + 0.5 * sin(t * 3.0)
            let dynamicScale: CGFloat = {
                if state == .listening {
                    return 1.0 + CGFloat(min(0.28, audioLevel * 0.32))
                }
                if state == .speaking {
                    return 0.96 + CGFloat(breath * 0.16)
                }
                return 0.98 + CGFloat(breath * 0.06)
            }()

            ZStack {
                Circle()
                    .fill(
                        RadialGradient(
                            colors: [accentColor.opacity(0.45), accentColor.opacity(0.0)],
                            center: .center,
                            startRadius: size * 0.15,
                            endRadius: size * 0.72
                        )
                    )
                    .frame(width: size * 1.35, height: size * 1.35)
                    .scaleEffect(dynamicScale)

                Circle()
                    .stroke(
                        AngularGradient(
                            colors: [
                                accentColor.opacity(0.95),
                                accentColor.opacity(0.2),
                                accentColor.opacity(0.85),
                                accentColor.opacity(0.15),
                                accentColor.opacity(0.95)
                            ],
                            center: .center
                        ),
                        style: StrokeStyle(lineWidth: 2.2, lineCap: .round, dash: [6, 4])
                    )
                    .frame(width: size, height: size)
                    .rotationEffect(.degrees(rotation))

                Circle()
                    .stroke(accentColor.opacity(0.75), lineWidth: 1.5)
                    .frame(width: size * 0.66, height: size * 0.66)
                    .rotationEffect(.degrees(-rotation * 1.4))

                Circle()
                    .fill(
                        RadialGradient(
                            colors: [.white, accentColor, accentColor.opacity(0.3)],
                            center: .center,
                            startRadius: 1,
                            endRadius: size * 0.24
                        )
                    )
                    .frame(width: size * 0.34, height: size * 0.34)
                    .scaleEffect(dynamicScale)

                Circle()
                    .fill(statusDotColor)
                    .frame(width: 8, height: 8)
                    .overlay(Circle().stroke(Color.black.opacity(0.8), lineWidth: 1.2))
                    .offset(x: size * 0.36, y: size * 0.36)
            }
        }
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
                    let normalized = barHeight(for: idx, phase: phase)
                    RoundedRectangle(cornerRadius: 2)
                        .fill(
                            state == .listening
                                ? Color(red: 0.25, green: 0.95, blue: 0.72)
                                : Color(red: 0.22, green: 0.86, blue: 1.0)
                        )
                        .frame(width: 3, height: max(4, normalized * 24))
                }
            }
            .frame(height: 26)
        }
    }

    private func barHeight(for index: Int, phase: Double) -> CGFloat {
        let centerOffset = abs(Double(index) - 8.5) / 8.5
        let envelope = 1.0 - (centerOffset * 0.55)
        if state == .listening {
            let ripple = 0.4 + 0.6 * abs(sin(phase + Double(index) * 0.45))
            return CGFloat(min(1.0, max(0.15, audioLevel * 1.15 * ripple * envelope)))
        }
        if state == .speaking {
            let ripple = 0.35 + 0.65 * abs(sin(phase * 1.4 + Double(index) * 0.55))
            return CGFloat(ripple * envelope)
        }
        return 0.16
    }
}
