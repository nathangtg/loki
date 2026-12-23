import SwiftUI

/// The Liquid Glass orb. Backed by real macOS `.ultraThinMaterial` so desktop content
/// subtly refracts through the glass sphere, with optical bevels, caustic refraction,
/// and specular highlights drawn on top in `BubbleRenderer`.
struct BubbleView: View {
    @ObservedObject var model: BubbleModel
    var mini = false

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        let reduce = reduceMotion || LokiDesign.Motion.reduceMotion
        var style = BubbleStyle.preset(for: model.phase)
            .adapted(mini: mini, emphasis: reduce ? 0 : model.emphasis)
        if reduce { style = style.reducedMotion() }

        let isStaticPhase = {
            switch model.phase {
            case .error, .stopped: return true
            default: return false
            }
        }()

        return ZStack {
            // True Liquid Glass lens base (no drop shadow behind the lens)
            lensBase(reduceTransparency: reduceTransparency, style: style)
                .scaleEffect(style.ratio)

            // Optical caustics, specular crescent, refractive rim & state ripples
            BubbleCanvas(
                style: style,
                meter: model.meter,
                burstStart: model.burstStart,
                interval: model.phase.renderInterval,
                paused: !model.isRendering
                    || isStaticPhase
                    || (model.phase == .idle && !model.isHovering)
                    || (reduce && model.phase != .listening && model.phase != .confirming),
                frozen: reduce
            )
        }
        .animation(
            reduce ? LokiDesign.Motion.reduced : LokiDesign.Motion.stateChange, value: model.phase
        )
        .overlay(alignment: .topTrailing) {
            if model.wakeListenerArmed && model.phase == .idle {
                Circle()
                    .fill(LokiDesign.Colors.tint(LokiDesign.Palette.cyan))
                    .frame(width: mini ? 5 : 7, height: mini ? 5 : 7)
                    .shadow(color: LokiDesign.Palette.cyan.color(opacity: 0.6), radius: 3)
                    .padding(mini ? 2 : LokiDesign.Bubble.compactFrame * 0.2)
            }
        }
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }

    @ViewBuilder
    private func lensBase(reduceTransparency: Bool, style: BubbleStyle) -> some View {
        if reduceTransparency {
            Circle()
                .fill(colorScheme == .dark ? Color(white: 0.14) : Color(white: 0.94))
        } else {
            #if compiler(>=6.2)
            if #available(macOS 26.0, *) {
                Color.clear
                    .glassEffect(.clear, in: Circle())
            } else {
                VisualEffectView(
                    material: colorScheme == .dark ? .hudWindow : .popover,
                    blendingMode: .behindWindow,
                    state: model.isRendering ? .active : .inactive
                )
                .clipShape(Circle())
            }
            #else
            VisualEffectView(
                material: colorScheme == .dark ? .hudWindow : .popover,
                blendingMode: .behindWindow,
                state: model.isRendering ? .active : .inactive
            )
            .clipShape(Circle())
            #endif
        }
    }
}

/// `Animatable` so one spring interpolates the whole style vector (colors included) on every state
/// change. The timeline inside keeps its own clock, so retargeting never restarts the motion.
struct BubbleCanvas: View, Animatable {
    var style: BubbleStyle
    let meter: AudioMeter
    let burstStart: TimeInterval?
    let interval: TimeInterval
    let paused: Bool
    let frozen: Bool

    var animatableData: BubbleStyle {
        get { style }
        set { style = newValue }
    }

    var body: some View {
        TimelineView(.animation(minimumInterval: interval, paused: paused)) { timeline in
            Canvas(rendersAsynchronously: false) { context, size in
                let now = timeline.date.timeIntervalSinceReferenceDate
                let level = meter.sample(at: now)
                let t = frozen ? 7.3 : now

                var burst: Double?
                if let burstStart {
                    let p = (now - burstStart) / LokiDesign.Motion.burstDuration
                    if p >= 0, p < 1 { burst = p }
                }

                var ctx = context
                BubbleRenderer.draw(
                    into: &ctx, size: size, style: style, time: t, level: level, burst: burst)
            }
        }
    }
}
