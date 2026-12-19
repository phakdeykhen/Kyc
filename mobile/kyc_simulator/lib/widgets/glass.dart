import 'dart:ui' as ui;

import 'package:flutter/material.dart';

/// An iOS "liquid glass" surface: whatever is behind it is blurred and made more vivid, a light
/// tint colours it, a bright rim catches the light at the top-left and bottom-right, and a soft
/// highlight sits near the top. Use [GlassSurface.circle] for round buttons and the default
/// (stadium) shape for pills.
class GlassSurface extends StatelessWidget {
  const GlassSurface({super.key, required this.child, this.tint = Colors.white, this.tintStrength = .18,
      this.blur = 14, this.padding = EdgeInsets.zero}) : circle = false;

  const GlassSurface.circle({super.key, required this.child, this.tint = Colors.white, this.tintStrength = .18,
      this.blur = 14}) : circle = true, padding = EdgeInsets.zero;

  final Widget child;

  /// Colour mixed into the glass; keep [tintStrength] low so the background still shows.
  final Color tint;
  final double tintStrength;
  final double blur;
  final bool circle;
  final EdgeInsetsGeometry padding;

  // Raises saturation so colours behind the glass glow through it, as on iOS.
  static const _saturate = ColorFilter.matrix([
    1.45, -.39, -.06, 0, 0,
    -.13, 1.25, -.12, 0, 0,
    -.13, -.39, 1.52, 0, 0,
    0, 0, 0, 1, 0,
  ]);

  @override
  Widget build(BuildContext context) {
    final ShapeBorder shape = circle ? const CircleBorder() : const StadiumBorder();
    return DecoratedBox(
      decoration: ShapeDecoration(shape: shape, shadows: [
        BoxShadow(color: Colors.black.withValues(alpha: .18), blurRadius: 18, offset: const Offset(0, 6)),
      ]),
      child: ClipPath(
        clipper: ShapeBorderClipper(shape: shape),
        child: BackdropFilter(
          filter: ui.ImageFilter.compose(outer: _saturate, inner: ui.ImageFilter.blur(sigmaX: blur, sigmaY: blur)),
          child: CustomPaint(
            foregroundPainter: _RimPainter(shape),
            child: DecoratedBox(
              decoration: BoxDecoration(
                gradient: LinearGradient(
                  begin: Alignment.topLeft,
                  end: Alignment.bottomRight,
                  colors: [
                    Color.lerp(tint, Colors.white, .35)!.withValues(alpha: tintStrength + .12),
                    tint.withValues(alpha: tintStrength),
                    tint.withValues(alpha: tintStrength + .06),
                  ],
                ),
              ),
              child: DecoratedBox(
                // The soft highlight near the top.
                decoration: BoxDecoration(
                  gradient: RadialGradient(
                    center: const Alignment(-.3, -.85),
                    radius: circle ? .9 : 1.6,
                    colors: [Colors.white.withValues(alpha: .38), Colors.white.withValues(alpha: 0)],
                  ),
                ),
                child: Padding(padding: padding, child: Center(widthFactor: circle ? null : 1, child: child)),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// The thin bright edge: strongest at the top-left and bottom-right, faint at the sides.
class _RimPainter extends CustomPainter {
  _RimPainter(this.shape);
  final ShapeBorder shape;

  @override
  void paint(Canvas canvas, Size size) {
    final rect = Offset.zero & size;
    final width = (size.shortestSide * .035).clamp(1.2, 2.4);
    final path = shape.getInnerPath(rect.deflate(width / 2));
    canvas.drawPath(path, Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = width
      ..shader = LinearGradient(
        begin: Alignment.topLeft,
        end: Alignment.bottomRight,
        colors: [
          Colors.white.withValues(alpha: .95),
          Colors.white.withValues(alpha: .18),
          Colors.white.withValues(alpha: .12),
          Colors.white.withValues(alpha: .7),
        ],
        stops: const [0, .4, .6, 1],
      ).createShader(rect));
  }

  @override
  bool shouldRepaint(_RimPainter old) => old.shape != shape;
}
