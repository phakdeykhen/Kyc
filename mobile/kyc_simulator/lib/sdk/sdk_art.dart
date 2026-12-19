import 'dart:math' as math;
import 'dart:ui' show PointMode;

import 'package:flutter/material.dart';

import 'sdk_style.dart';

/// A repeating controller that stays still when the system asks for reduced motion.
mixin _Looping<T extends StatefulWidget> on State<T>, TickerProviderStateMixin<T> {
  final _controllers = <AnimationController>[];

  AnimationController loop(Duration duration) {
    final controller = AnimationController(vsync: this, duration: duration);
    _controllers.add(controller);
    // Created lazily on first build, so the context can be read here.
    if (!(MediaQuery.maybeOf(context)?.disableAnimations ?? false)) controller.repeat();
    return controller;
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final still = MediaQuery.of(context).disableAnimations;
    for (final controller in _controllers) {
      if (still) {
        controller.stop();
      } else if (!controller.isAnimating) {
        controller.repeat();
      }
    }
  }

  @override
  void dispose() {
    for (final controller in _controllers) {
      controller.dispose();
    }
    super.dispose();
  }
}

// ---------------------------------------------------------------------------------------------------
// Document: a card with a sweeping scan line and pulsing corners.

class DocumentArt extends StatefulWidget {
  const DocumentArt({super.key});

  @override
  State<DocumentArt> createState() => _DocumentArtState();
}

class _DocumentArtState extends State<DocumentArt> with TickerProviderStateMixin, _Looping {
  late final _scan = loop(const Duration(milliseconds: 2400));
  late final _float = loop(const Duration(seconds: 4));

  @override
  Widget build(BuildContext context) {
    final still = MediaQuery.of(context).disableAnimations;
    return Center(
      child: SizedBox(
        width: 220,
        child: AspectRatio(
          aspectRatio: 1.586,
          child: AnimatedBuilder(
            animation: Listenable.merge([_scan, _float]),
            builder: (context, _) {
              final wave = math.sin(_float.value * 2 * math.pi);
              final scan = Curves.easeInOut.transform((_scan.value / .55).clamp(0.0, 1.0));
              final pulse = (1 + math.cos(_scan.value * 2 * math.pi)) / 2; // 1 → 0 → 1
              return Stack(clipBehavior: Clip.none, children: [
                Positioned.fill(
                  child: Transform.translate(
                    offset: Offset(0, -2.5 + 2.5 * wave),
                    child: Transform.rotate(
                      angle: (wave * 1.25 - .25) * math.pi / 180,
                      child: _card(still ? null : scan),
                    ),
                  ),
                ),
                Positioned(
                  left: -10,
                  top: -10,
                  right: -10,
                  bottom: -10,
                  child: Transform.scale(
                    scale: still ? 1 : .92 + .08 * pulse,
                    child: Opacity(opacity: still ? 1 : .55 + .45 * pulse, child: const CustomPaint(painter: _CornersPainter())),
                  ),
                ),
              ]);
            },
          ),
        ),
      ),
    );
  }

  Widget _card(double? scan) {
    return Container(
      clipBehavior: Clip.antiAlias,
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(14),
        gradient: const LinearGradient(begin: Alignment.topLeft, end: Alignment.bottomRight, colors: [Color(0xFFFFFFFF), Color(0xFFE8F0FC)]),
        border: Border.all(color: const Color(0xFFD5E1F2)),
        boxShadow: const [BoxShadow(color: Color(0x1A0F172A), blurRadius: 24, offset: Offset(0, 10))],
      ),
      child: LayoutBuilder(builder: (context, box) {
        final w = box.maxWidth, h = box.maxHeight;
        return Stack(children: [
          Positioned(
            left: w * .09,
            top: h * .20,
            width: w * .26,
            height: h * .58,
            child: Container(
              decoration: BoxDecoration(color: const Color(0xFFDCE6F5), borderRadius: BorderRadius.circular(8)),
              child: const CustomPaint(painter: _PortraitPainter()),
            ),
          ),
          Positioned(
            left: w * .42,
            right: w * .09,
            top: h * .24,
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              for (final factor in [1.0, .7, .85, .5]) ...[
                FractionallySizedBox(
                  widthFactor: factor,
                  child: Container(height: 7, decoration: BoxDecoration(color: const Color(0xFFD3DEEE), borderRadius: BorderRadius.circular(4))),
                ),
                const SizedBox(height: 9),
              ],
            ]),
          ),
          if (scan != null) _scanLine(top: -h * .36 + scan * h * 1.36, height: h * .36, width: w),
        ]);
      }),
    );
  }
}

Widget _scanLine({required double top, required double height, required double width}) {
  return Positioned(
    left: 0,
    top: top,
    width: width,
    height: height,
    child: Container(
      decoration: BoxDecoration(
        gradient: LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: [Sdk.accent.withValues(alpha: 0), Sdk.accent.withValues(alpha: .35)],
        ),
        border: const Border(bottom: BorderSide(color: Sdk.link, width: 2)),
        boxShadow: [BoxShadow(color: Sdk.link.withValues(alpha: .55), blurRadius: 18, offset: const Offset(0, 6))],
      ),
    ),
  );
}

class _PortraitPainter extends CustomPainter {
  const _PortraitPainter();

  @override
  void paint(Canvas canvas, Size size) {
    final paint = Paint()..color = const Color(0xFFA9BCD8);
    final head = Rect.fromLTWH(size.width * .30, size.height * .18, size.width * .40, size.height * .34);
    canvas.drawOval(head, paint);
    canvas.drawOval(Rect.fromCenter(center: Offset(size.width / 2, size.height * .86), width: size.width * .74, height: size.height * .42), paint);
  }

  @override
  bool shouldRepaint(covariant CustomPainter oldDelegate) => false;
}

class _CornersPainter extends CustomPainter {
  const _CornersPainter();

  @override
  void paint(Canvas canvas, Size size) {
    const arm = 22.0, r = 10.0;
    final paint = Paint()
      ..color = Sdk.link
      ..style = PaintingStyle.stroke
      ..strokeWidth = 3
      ..strokeCap = StrokeCap.round;
    final w = size.width, h = size.height;
    void corner(Offset at, double sx, double sy) {
      final path = Path()
        ..moveTo(at.dx, at.dy + sy * arm)
        ..lineTo(at.dx, at.dy + sy * r)
        ..arcToPoint(Offset(at.dx + sx * r, at.dy), radius: const Radius.circular(r), clockwise: sx * sy > 0)
        ..lineTo(at.dx + sx * arm, at.dy);
      canvas.drawPath(path, paint);
    }

    corner(const Offset(1.5, 1.5), 1, 1);
    corner(Offset(w - 1.5, 1.5), -1, 1);
    corner(Offset(1.5, h - 1.5), 1, -1);
    corner(Offset(w - 1.5, h - 1.5), -1, -1);
  }

  @override
  bool shouldRepaint(covariant CustomPainter oldDelegate) => false;
}

// ---------------------------------------------------------------------------------------------------
// Face: a head outline inside a rotating tick ring, with a scan sweep.

class FaceArt extends StatefulWidget {
  const FaceArt({super.key});

  @override
  State<FaceArt> createState() => _FaceArtState();
}

class _FaceArtState extends State<FaceArt> with TickerProviderStateMixin, _Looping {
  late final _spin = loop(const Duration(seconds: 9));
  late final _turn = loop(const Duration(milliseconds: 4800));
  late final _scan = loop(const Duration(milliseconds: 2800));

  @override
  Widget build(BuildContext context) {
    final still = MediaQuery.of(context).disableAnimations;
    return Center(
      child: SizedBox(
        width: 168,
        height: 168,
        child: AnimatedBuilder(
          animation: Listenable.merge([_spin, _turn, _scan]),
          builder: (context, _) {
            // Turn left, back, right, back: like the CSS keyframes.
            final sway = math.sin(_turn.value * 2 * math.pi) * -7;
            final scan = Curves.easeInOut.transform((_scan.value / .55).clamp(0.0, 1.0));
            const inset = 168 * .13, core = 168 - 2 * inset;
            return Stack(children: [
              Positioned.fill(
                child: Transform.rotate(angle: _spin.value * 2 * math.pi, child: const CustomPaint(painter: _TicksPainter())),
              ),
              Positioned(
                left: inset,
                top: inset,
                width: core,
                height: core,
                child: ClipOval(
                  child: DecoratedBox(
                    decoration: const BoxDecoration(
                      gradient: RadialGradient(center: Alignment(0, -.2), colors: [Color(0xFFFFFFFF), Color(0xFFE3ECFA)]),
                    ),
                    child: Stack(children: [
                      Positioned.fill(
                        child: Transform.translate(offset: Offset(sway, 0), child: const CustomPaint(painter: _HeadPainter())),
                      ),
                      if (!still) _scanLine(top: -core * .45 + scan * core * 1.45, height: core * .45, width: core),
                    ]),
                  ),
                ),
              ),
            ]);
          },
        ),
      ),
    );
  }
}

class _TicksPainter extends CustomPainter {
  const _TicksPainter();

  @override
  void paint(Canvas canvas, Size size) {
    final scale = size.width / 200;
    canvas.save();
    canvas.scale(scale);
    for (var i = 0; i < 48; i++) {
      final lit = i % 12 < 4;
      final paint = Paint()
        ..color = lit ? Sdk.link : const Color(0xFFCBD5E1)
        ..strokeWidth = 3
        ..strokeCap = StrokeCap.round;
      canvas.save();
      canvas.translate(100, 100);
      canvas.rotate(i * 7.5 * math.pi / 180);
      canvas.drawLine(const Offset(0, -94), Offset(0, lit ? -82 : -87), paint);
      canvas.restore();
    }
    canvas.restore();
  }

  @override
  bool shouldRepaint(covariant CustomPainter oldDelegate) => false;
}

class _HeadPainter extends CustomPainter {
  const _HeadPainter();

  @override
  void paint(Canvas canvas, Size size) {
    canvas.save();
    canvas.scale(size.width / 100);
    final paint = Paint()
      ..color = const Color(0xFF8AA0BF)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 2.4
      ..strokeCap = StrokeCap.round;
    canvas.drawOval(Rect.fromCenter(center: const Offset(50, 46), width: 40, height: 50), paint);
    final eyes = Paint()
      ..color = const Color(0xFF8AA0BF)
      ..strokeWidth = 5
      ..strokeCap = StrokeCap.round;
    canvas.drawPoints(PointMode.points, const [Offset(42, 42), Offset(58, 42)], eyes);
    canvas.drawPath(Path()
      ..moveTo(44, 56)
      ..cubicTo(47.5, 59, 52.5, 59, 56, 56), paint);
    canvas.drawPath(Path()
      ..moveTo(22, 98)
      ..cubicTo(24, 83, 35, 76, 50, 76)
      ..cubicTo(65, 76, 76, 83, 78, 98), paint);
    canvas.restore();
  }

  @override
  bool shouldRepaint(covariant CustomPainter oldDelegate) => false;
}

// ---------------------------------------------------------------------------------------------------
// Processing: a spinning arc around a pulsing shield.

class ProcessingArt extends StatefulWidget {
  const ProcessingArt({super.key, required this.icon});
  final IconData icon;

  @override
  State<ProcessingArt> createState() => _ProcessingArtState();
}

class _ProcessingArtState extends State<ProcessingArt> with TickerProviderStateMixin, _Looping {
  late final _spin = loop(const Duration(milliseconds: 1100));
  late final _pulse = loop(const Duration(milliseconds: 1800));

  @override
  Widget build(BuildContext context) {
    return Center(
      child: SizedBox(
        width: 118,
        height: 118,
        child: AnimatedBuilder(
          animation: Listenable.merge([_spin, _pulse]),
          builder: (context, _) {
            final wave = (1 - math.cos(_pulse.value * 2 * math.pi)) / 2; // 0 → 1 → 0
            return Stack(children: [
              Positioned.fill(
                child: Transform.rotate(angle: _spin.value * 2 * math.pi, child: const CustomPaint(painter: _ArcPainter())),
              ),
              Positioned.fill(
                left: 16,
                top: 16,
                right: 16,
                bottom: 16,
                child: Transform.scale(
                  scale: 1 - .04 * wave,
                  child: Container(
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      color: Sdk.accent.withValues(alpha: .14),
                      boxShadow: [BoxShadow(color: Sdk.accent.withValues(alpha: .35 * (1 - _pulse.value)), spreadRadius: 14 * _pulse.value)],
                    ),
                    child: Icon(widget.icon, size: 38, color: Sdk.tipIcon),
                  ),
                ),
              ),
            ]);
          },
        ),
      ),
    );
  }
}

class _ArcPainter extends CustomPainter {
  const _ArcPainter();

  @override
  void paint(Canvas canvas, Size size) {
    final rect = (Offset.zero & size).deflate(2);
    final base = Paint()
      ..color = const Color(0xFFDDE5F0)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 4;
    canvas.drawOval(rect, base);
    canvas.drawArc(rect, -math.pi * .75, math.pi, false, base..color = Sdk.accent);
  }

  @override
  bool shouldRepaint(covariant CustomPainter oldDelegate) => false;
}

/// A small spinner ring for the active checklist item.
class CheckSpinner extends StatefulWidget {
  const CheckSpinner({super.key});

  @override
  State<CheckSpinner> createState() => _CheckSpinnerState();
}

class _CheckSpinnerState extends State<CheckSpinner> with TickerProviderStateMixin, _Looping {
  late final _spin = loop(const Duration(milliseconds: 900));

  @override
  Widget build(BuildContext context) {
    return RotationTransition(
      turns: _spin,
      child: const SizedBox(width: 24, height: 24, child: CustomPaint(painter: _CheckRingPainter())),
    );
  }
}

class _CheckRingPainter extends CustomPainter {
  const _CheckRingPainter();

  @override
  void paint(Canvas canvas, Size size) {
    final paint = Paint()
      ..color = Sdk.accent
      ..style = PaintingStyle.stroke
      ..strokeWidth = 2;
    canvas.drawArc((Offset.zero & size).deflate(1), math.pi * .25, math.pi * 1.5, false, paint);
  }

  @override
  bool shouldRepaint(covariant CustomPainter oldDelegate) => false;
}

// ---------------------------------------------------------------------------------------------------
// Result: the mark draws itself.

enum ResultTone { ok, neutral, warn }

class ResultMark extends StatefulWidget {
  const ResultMark({super.key, required this.tone});
  final ResultTone tone;

  @override
  State<ResultMark> createState() => _ResultMarkState();
}

class _ResultMarkState extends State<ResultMark> with SingleTickerProviderStateMixin {
  late final _controller = AnimationController(vsync: this, duration: const Duration(milliseconds: 1000));

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (MediaQuery.of(context).disableAnimations) {
      _controller.value = 1;
    } else if (_controller.value == 0) {
      _controller.forward();
    }
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Center(
      child: SizedBox(
        width: 104,
        height: 104,
        child: AnimatedBuilder(
          animation: _controller,
          builder: (context, _) {
            final t = _controller.value * 1000; // ms
            final circle = Curves.easeOut.transform((t / 700).clamp(0.0, 1.0));
            final mark = Curves.easeOut.transform(((t - 550) / 450).clamp(0.0, 1.0));
            return CustomPaint(painter: _ResultPainter(widget.tone, circle, mark));
          },
        ),
      ),
    );
  }
}

class _ResultPainter extends CustomPainter {
  _ResultPainter(this.tone, this.circle, this.mark);
  final ResultTone tone;
  final double circle;
  final double mark;

  @override
  void paint(Canvas canvas, Size size) {
    final color = switch (tone) { ResultTone.ok => Sdk.ok, ResultTone.warn => Sdk.warn, ResultTone.neutral => Sdk.accent };
    canvas.scale(size.width / 104);
    final ring = Paint()
      ..color = color.withValues(alpha: .9)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 5;
    canvas.drawArc(Rect.fromCircle(center: const Offset(52, 52), radius: 46), -math.pi / 2, 2 * math.pi * circle, false, ring);
    final path = switch (tone) {
      ResultTone.ok => Path()
        ..moveTo(34, 53)
        ..lineTo(46, 65)
        ..lineTo(70, 39),
      ResultTone.warn => Path()
        ..moveTo(52, 32)
        ..lineTo(52, 56)
        ..moveTo(52, 70)
        ..lineTo(52, 70.5),
      ResultTone.neutral => Path()
        ..moveTo(52, 34)
        ..lineTo(52, 54)
        ..lineTo(64, 62),
    };
    final stroke = Paint()
      ..color = color
      ..style = PaintingStyle.stroke
      ..strokeWidth = 6
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round;
    if (mark <= 0) return;
    final total = path.computeMetrics().fold<double>(0, (sum, metric) => sum + metric.length);
    var left = total * mark;
    for (final metric in path.computeMetrics()) {
      if (left <= 0) break;
      canvas.drawPath(metric.extractPath(0, math.min(left, metric.length)), stroke);
      left -= metric.length;
    }
  }

  @override
  bool shouldRepaint(_ResultPainter old) => old.circle != circle || old.mark != mark || old.tone != tone;
}
