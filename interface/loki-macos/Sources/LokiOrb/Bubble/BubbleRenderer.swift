import SwiftUI

/// Renders the Liquid Glass optical layers on top of the `.ultraThinMaterial` lens in `BubbleView`.
/// Pure function of (style, time, audio level, burst progress): crisp precision geometry,
/// translucent caustic tint, curved specular crescent, refractive chromatic rim, and subtle state ripples.
enum BubbleRenderer {

    static func draw(
        into context: inout GraphicsContext,
        size: CGSize,
        style: BubbleStyle,
        time t: Double,
        level rawLevel: Double,
        burst: Double?
    ) {
        let side = Double(min(size.width, size.height))
        guard side > 1 else { return }
        let center = CGPoint(x: Double(size.width) / 2, y: Double(size.height) / 2)
        let maxRadius = side / 2 - 0.5
        let baseRadius = side * style.ratio / 2

        let level = min(1, max(0, rawLevel)) * style.audioGain
        let breathing = style.pulse * 0.45 * sin(t * 1.1) + style.pulseFast * 0.35 * sin(t * 3.4 + 0.6)
        var burstBump = 0.0
        if let burst { burstBump = 0.04 * sin(burst * .pi) }
        let scale = 1 + breathing + level * 0.12 + style.swell * 0.5 + burstBump
        let radius = min(baseRadius * scale, maxRadius * 0.88)

        let field0 = style.field0
        let field1 = style.field1
        let accent = style.accent
        let rim = style.rim

        // 1. Subtle ambient caustic halo behind the glass
        drawAmbientHalo(&context, center: center, radius: radius, outer: maxRadius, style: style, rim: rim, level: level)

        // 2. Crisp concentric glass ripples when listening / confirming
        if style.ripple > 0.01 {
            drawRipples(&context, center: center, radius: radius, outer: maxRadius, style: style, rim: rim, level: level, t: t)
        }

        let circleRect = CGRect(x: center.x - radius, y: center.y - radius, width: radius * 2, height: radius * 2)
        let body = Path(ellipseIn: circleRect)

        // 3. Internal Liquid Glass optics (clipped to precision circle)
        context.drawLayer { layer in
            layer.clip(to: body)

            // Soft translucent glass tint (keeps the underlying desktop visible)
            let tintAlpha = 0.14 + 0.10 * min(1, style.brightness * 0.5)
            layer.fill(
                body,
                with: .linearGradient(
                    Gradient(stops: [
                        .init(color: Color.white.opacity(0.22), location: 0.0),
                        .init(color: field0.color(opacity: tintAlpha), location: 0.48),
                        .init(color: field1.color(opacity: tintAlpha * 1.35), location: 1.0),
                    ]),
                    startPoint: CGPoint(x: center.x - radius * 0.7, y: center.y - radius),
                    endPoint: CGPoint(x: center.x + radius * 0.7, y: center.y + radius)
                )
            )

            // Gentle drifting internal caustic glow (restrained, never muddy)
            let roam = radius * 0.28 * max(0.25, style.flow)
            let caustic1 = CGPoint(
                x: center.x + roam * cos(t * 0.55),
                y: center.y + roam * sin(t * 0.71)
            )
            let caustic2 = CGPoint(
                x: center.x - roam * 0.85 * cos(t * 0.43 + 1.8),
                y: center.y + roam * 0.85 * sin(t * 0.61 + 1.2)
            )
            layer.blendMode = .plusLighter
            layer.fill(
                Path(ellipseIn: CGRect(x: caustic1.x - radius * 0.85, y: caustic1.y - radius * 0.85, width: radius * 1.7, height: radius * 1.7)),
                with: .radialGradient(
                    Gradient(stops: [
                        .init(color: field1.color(opacity: 0.28 + 0.16 * level), location: 0.0),
                        .init(color: field1.color(opacity: 0.0), location: 1.0),
                    ]),
                    center: caustic1,
                    startRadius: 0,
                    endRadius: radius * 0.85
                )
            )
            layer.fill(
                Path(ellipseIn: CGRect(x: caustic2.x - radius * 0.75, y: caustic2.y - radius * 0.75, width: radius * 1.5, height: radius * 1.5)),
                with: .radialGradient(
                    Gradient(stops: [
                        .init(color: accent.color(opacity: 0.22 * max(0.4, style.accentMix)), location: 0.0),
                        .init(color: accent.color(opacity: 0.0), location: 1.0),
                    ]),
                    center: caustic2,
                    startRadius: 0,
                    endRadius: radius * 0.75
                )
            )

            // Orbiting refractive sheen during thinking / executing
            if style.swirl > 0.01 || style.drift > 0.01 {
                let sweepAlpha = min(0.42, max(style.swirl, style.drift) * 0.36)
                layer.fill(
                    body,
                    with: .conicGradient(
                        Gradient(stops: [
                            .init(color: .clear, location: 0.0),
                            .init(color: Color.white.opacity(sweepAlpha), location: 0.10),
                            .init(color: rim.color(opacity: sweepAlpha * 0.8), location: 0.22),
                            .init(color: .clear, location: 0.38),
                            .init(color: .clear, location: 1.0),
                        ]),
                        center: center,
                        angle: .radians(t * 1.15)
                    )
                )
            }

            // Focused luminous core (reacts cleanly to audio level)
            let coreR = radius * (0.34 + 0.12 * level + 0.03 * sin(t * 1.4))
            layer.fill(
                Path(ellipseIn: CGRect(x: center.x - coreR, y: center.y - coreR, width: coreR * 2, height: coreR * 2)),
                with: .radialGradient(
                    Gradient(stops: [
                        .init(color: Color.white.opacity(min(0.75, 0.32 + style.core * 0.38 + level * 0.25)), location: 0.0),
                        .init(color: rim.color(opacity: 0.18 + level * 0.20), location: 0.55),
                        .init(color: .clear, location: 1.0),
                    ]),
                    center: center,
                    startRadius: 0,
                    endRadius: coreR
                )
            )

            layer.blendMode = .normal

            // Convex glass Fresnel inner rim (gives real lens thickness)
            layer.fill(
                body,
                with: .radialGradient(
                    Gradient(stops: [
                        .init(color: .clear, location: 0.0),
                        .init(color: .clear, location: 0.74),
                        .init(color: Color.white.opacity(0.18), location: 0.90),
                        .init(color: Color.white.opacity(0.48), location: 1.0),
                    ]),
                    center: center,
                    startRadius: 0,
                    endRadius: radius
                )
            )

            // Bottom-right subtle depth shadow for 3D curvature (softened for clear glass)
            layer.fill(
                body,
                with: .radialGradient(
                    Gradient(stops: [
                        .init(color: .clear, location: 0.0),
                        .init(color: .clear, location: 0.62),
                        .init(color: Color.black.opacity(0.10), location: 1.0),
                    ]),
                    center: CGPoint(x: center.x - radius * 0.22, y: center.y - radius * 0.22),
                    startRadius: 0,
                    endRadius: radius * 1.22
                )
            )

            // Signature Liquid Glass top-left curved specular meniscus
            let inset = radius * 0.08
            let arcRect = circleRect.insetBy(dx: inset, dy: inset)
            var topArc = Path()
            topArc.addArc(
                center: center,
                radius: arcRect.width / 2,
                startAngle: .degrees(205),
                endAngle: .degrees(325),
                clockwise: false
            )
            layer.stroke(
                topArc,
                with: .linearGradient(
                    Gradient(stops: [
                        .init(color: Color.white.opacity(0.0), location: 0.0),
                        .init(color: Color.white.opacity(0.78), location: 0.45),
                        .init(color: Color.white.opacity(0.0), location: 1.0),
                    ]),
                    startPoint: CGPoint(x: arcRect.minX, y: arcRect.midY),
                    endPoint: CGPoint(x: arcRect.maxX, y: arcRect.minY)
                ),
                style: StrokeStyle(lineWidth: max(1.2, radius * 0.075), lineCap: .round)
            )

            // Opposing bottom-right caustic bounce arc
            var bottomArc = Path()
            bottomArc.addArc(
                center: center,
                radius: arcRect.width / 2,
                startAngle: .degrees(25),
                endAngle: .degrees(120),
                clockwise: false
            )
            layer.stroke(
                bottomArc,
                with: .linearGradient(
                    Gradient(stops: [
                        .init(color: .clear, location: 0.0),
                        .init(color: rim.color(opacity: 0.45), location: 0.5),
                        .init(color: .clear, location: 1.0),
                    ]),
                    startPoint: CGPoint(x: arcRect.maxX, y: arcRect.midY),
                    endPoint: CGPoint(x: arcRect.minX, y: arcRect.maxY)
                ),
                style: StrokeStyle(lineWidth: max(0.9, radius * 0.045), lineCap: .round)
            )
        }

        // 4. Razor-sharp Liquid Glass outer bevel rim (chromatic light dispersion)
        context.stroke(
            body,
            with: .conicGradient(
                Gradient(stops: [
                    .init(color: Color.white.opacity(0.28), location: 0.0),
                    .init(color: rim.color(opacity: 0.42), location: 0.18),
                    .init(color: Color.white.opacity(0.14), location: 0.42),
                    .init(color: Color.white.opacity(0.75), location: 0.65),
                    .init(color: Color.white.opacity(0.88), location: 0.78),
                    .init(color: Color.white.opacity(0.28), location: 1.0),
                ]),
                center: center,
                angle: .degrees(0)
            ),
            lineWidth: max(1.0, side * 0.014)
        )

        // 5. Non-color state outline cues (dashed amber ring for needsApproval, rounded square frame for stopped)
        if style.alertRing > 0.01 {
            let r = min(radius * 1.14, maxRadius - 2)
            let ringRect = CGRect(x: center.x - r, y: center.y - r, width: r * 2, height: r * 2)
            context.stroke(
                Path(ellipseIn: ringRect),
                with: .color(LokiDesign.Palette.amber.color(opacity: 0.88 * style.alertRing)),
                style: StrokeStyle(
                    lineWidth: max(1.8, side * 0.022),
                    lineCap: .round,
                    dash: [max(5, side * 0.06), max(4, side * 0.04)],
                    dashPhase: t * 14
                )
            )
        }
        if style.stoppedCue > 0.01 {
            let boxSide = radius * 0.56
            let stopRect = CGRect(
                x: center.x - boxSide / 2,
                y: center.y - boxSide / 2,
                width: boxSide,
                height: boxSide
            )
            context.fill(
                Path(roundedRect: stopRect, cornerRadius: max(3, boxSide * 0.2)),
                with: .color(LokiDesign.Palette.ember.color(opacity: 0.78 * style.stoppedCue))
            )
        }

        if let burst {
            drawBurst(&context, center: center, radius: radius, outer: maxRadius, progress: burst)
        }
    }

    // MARK: - Ambient Halo, Ripples & Burst

    private static func drawAmbientHalo(
        _ context: inout GraphicsContext,
        center: CGPoint,
        radius: Double,
        outer: Double,
        style: BubbleStyle,
        rim: LokiRGB,
        level: Double
    ) {
        let g = min(0.55, style.glow * 0.45 * (1 + 0.5 * level))
        guard g > 0.01 else { return }
        let rect = CGRect(x: center.x - outer, y: center.y - outer, width: outer * 2, height: outer * 2)
        context.fill(
            Path(ellipseIn: rect),
            with: .radialGradient(
                Gradient(stops: [
                    .init(color: rim.color(opacity: g * 0.42), location: 0.0),
                    .init(color: rim.color(opacity: g * 0.14), location: 0.45),
                    .init(color: rim.color(opacity: 0.0), location: 1.0),
                ]),
                center: center,
                startRadius: radius * 0.92,
                endRadius: outer
            )
        )
    }

    private static func drawRipples(
        _ context: inout GraphicsContext,
        center: CGPoint,
        radius: Double,
        outer: Double,
        style: BubbleStyle,
        rim: LokiRGB,
        level: Double,
        t: Double
    ) {
        let reach = outer - radius
        let drive = 0.25 + 0.75 * min(1, level * 1.6)
        for i in 0..<2 {
            let p = (t * 0.45 + Double(i) / 2.0).truncatingRemainder(dividingBy: 1)
            let eased = 1 - pow(1 - p, 2)
            let r = radius * 1.04 + reach * eased * (0.55 + 0.45 * drive)
            let alpha = pow(1 - p, 2) * style.ripple * drive * 0.55
            guard alpha > 0.01, r < outer else { continue }
            context.stroke(
                Path(ellipseIn: CGRect(x: center.x - r, y: center.y - r, width: r * 2, height: r * 2)),
                with: .linearGradient(
                    Gradient(colors: [Color.white.opacity(alpha * 0.9), rim.color(opacity: alpha * 0.6)]),
                    startPoint: CGPoint(x: center.x - r, y: center.y - r),
                    endPoint: CGPoint(x: center.x + r, y: center.y + r)
                ),
                lineWidth: 1.0
            )
        }
    }

    private static func drawBurst(
        _ context: inout GraphicsContext,
        center: CGPoint,
        radius: Double,
        outer: Double,
        progress p: Double
    ) {
        let eased = 1 - pow(1 - p, 3)
        let r = radius * 1.05 + (outer - radius * 1.05) * eased
        let alpha = pow(1 - p, 1.5) * 0.7
        context.stroke(
            Path(ellipseIn: CGRect(x: center.x - r, y: center.y - r, width: r * 2, height: r * 2)),
            with: .color(LokiDesign.Palette.mint.color(opacity: alpha)),
            lineWidth: 1.0 + 1.2 * (1 - p)
        )
    }
}
