import 'package:flutter/material.dart';

/// Face scan guidance: no glasses, no mask, no hat. White glyphs on a coloured disc, crossed by a
/// pale ring and slash — the drawings of the web's NoCoveringIcons, on a 64 × 64 grid.
class NoCoveringIcons extends StatelessWidget {
  const NoCoveringIcons({super.key, required this.color, required this.labelColor, this.size = 56});
  final Color color;
  final Color labelColor;
  final double size;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      label: 'Before you start: no glasses, no mask, no hat',
      child: ExcludeSemantics(
        child: Row(mainAxisAlignment: MainAxisAlignment.center, children: [
          for (final (glyph, label) in const [(_Glyph.glasses, 'No glasses'), (_Glyph.mask, 'No mask'), (_Glyph.hat, 'No hat')]) ...[
            if (glyph != _Glyph.glasses) const SizedBox(width: 28),
            Column(mainAxisSize: MainAxisSize.min, children: [
              Container(
                width: size,
                height: size,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: color,
                  boxShadow: [BoxShadow(color: color.withValues(alpha: .25), blurRadius: 14, offset: const Offset(0, 5))],
                ),
                child: CustomPaint(painter: _CoveringPainter(glyph, color)),
              ),
              const SizedBox(height: 6),
              Text(label, style: TextStyle(fontSize: 12, color: labelColor)),
            ]),
          ],
        ]),
      ),
    );
  }
}

enum _Glyph { glasses, mask, hat }

class _CoveringPainter extends CustomPainter {
  _CoveringPainter(this.glyph, this.disc);
  final _Glyph glyph;
  final Color disc;

  @override
  void paint(Canvas canvas, Size size) {
    // The web draws a 64-unit glyph inside a 2-unit padding.
    final unit = size.width / 68;
    canvas.translate(2 * unit, 2 * unit);
    canvas.scale(unit);
    final fill = Paint()..color = Colors.white;
    Paint stroke(Color color, double width) => Paint()
      ..color = color
      ..style = PaintingStyle.stroke
      ..strokeWidth = width
      ..strokeCap = StrokeCap.round;
    const r9 = Radius.circular(9);

    switch (glyph) {
      case _Glyph.glasses:
        for (final dx in [0.0, 27.0]) {
          canvas.drawPath(
            Path()
              ..moveTo(8 + dx, 26)
              ..lineTo(29 + dx, 26)
              ..lineTo(29 + dx, 31)
              ..arcToPoint(Offset(20 + dx, 40), radius: r9)
              ..lineTo(17 + dx, 40)
              ..arcToPoint(Offset(8 + dx, 31), radius: r9)
              ..close(),
            fill,
          );
        }
        canvas.drawLine(const Offset(7, 26), const Offset(57, 26), stroke(Colors.white, 3));
        canvas.drawPath(Path()
          ..moveTo(29, 29)
          ..quadraticBezierTo(32, 26, 35, 29), stroke(Colors.white, 3));
      case _Glyph.mask:
        canvas.drawPath(
          Path()
            ..moveTo(16, 22)
            ..quadraticBezierTo(32, 16, 48, 22)
            ..lineTo(48, 37)
            ..quadraticBezierTo(32, 49, 16, 37)
            ..close(),
          fill,
        );
        canvas.drawPath(
          Path()
            ..moveTo(16, 25)
            ..quadraticBezierTo(7, 25, 8, 33)
            ..quadraticBezierTo(9, 41, 16, 40)
            ..moveTo(48, 25)
            ..quadraticBezierTo(57, 25, 56, 33)
            ..quadraticBezierTo(55, 41, 48, 40),
          stroke(Colors.white, 3),
        );
        canvas.drawLine(const Offset(21, 29), const Offset(43, 29), stroke(disc, 2.2));
        canvas.drawLine(const Offset(21, 34), const Offset(43, 34), stroke(disc, 2.2));
      case _Glyph.hat:
        canvas.drawPath(
          Path()
            ..moveTo(11, 41)
            ..cubicTo(11, 27, 20, 18, 31, 18)
            ..cubicTo(40, 18, 46, 25, 47, 34)
            ..lineTo(47, 41)
            ..close(),
          fill,
        );
        canvas.drawPath(
          Path()
            ..moveTo(45, 34)
            ..quadraticBezierTo(56, 33, 59, 41)
            ..lineTo(45, 41)
            ..close(),
          fill,
        );
        canvas.drawCircle(const Offset(31, 17), 2.6, fill);
        canvas.drawPath(Path()
          ..moveTo(30, 20)
          ..quadraticBezierTo(25, 30, 27, 41), stroke(disc, 2));
    }

    // The "not allowed" ring and slash, white mixed 45 % into the disc colour.
    final pale = stroke(Color.lerp(disc, Colors.white, .45)!, 3);
    canvas.drawCircle(const Offset(32, 32), 29, pale);
    canvas.drawLine(const Offset(12, 52), const Offset(52, 12), pale);
  }

  @override
  bool shouldRepaint(_CoveringPainter old) => old.glyph != glyph || old.disc != disc;
}
