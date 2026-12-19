import 'dart:math' as math;

import 'package:flutter/material.dart';

/// The web's face scan ring (Frontend/src/pages/verify/components/FaceScanRing.tsx) for Flutter:
/// a round camera inside 72 ticks that fill blue as the head moves and green once a movement is
/// confirmed, a cue badge beside it, and Face ID–style arcs that lean the way to move.
enum ScanFeedback { active, hold, confirmed, correction }

const _ticks = 72;
const _idle = Color(0xFFCBD5E1);
const _aligned = Color(0xFF64748B);
const _blue = Color(0xFF0A84FF);
const _green = Color(0xFF22C55E);
const _arc = Color(0xFF38BDF8);

class FaceScanRing extends StatefulWidget {
  const FaceScanRing({
    super.key,
    required this.camera,
    this.progress = 0,
    this.confirmedProgress = 0,
    this.complete = false,
    this.aligned = false,
    this.cue,
    this.cueProgress = 0,
    this.feedback = ScanFeedback.active,
    this.scanning = false,
    this.running = false,
    this.center,
  });

  /// The camera preview; it is clipped to the circle.
  final Widget camera;

  /// Overall progress (0–1) from confirmed steps plus the current movement: blue ticks.
  final double progress;

  /// Confirmed movements only (0–1): green ticks.
  final double confirmedProgress;

  /// Every movement done: the whole ring turns green.
  final bool complete;

  /// Face held in the circle during a centring step: idle ticks brighten.
  final bool aligned;

  /// Where to move: LOOK_UP, LOOK_DOWN, TURN_LEFT or TURN_RIGHT.
  final String? cue;

  /// How far the current movement has got (0–1), for the arcs.
  final double cueProgress;
  final ScanFeedback feedback;

  /// Before the scan starts: a highlight sweeps round the ring and a line scans the face.
  final bool scanning;

  /// During the scan: the arcs are drawn over the face.
  final bool running;

  /// Drawn in the middle of the circle (spinner, camera-off icon).
  final Widget? center;

  @override
  State<FaceScanRing> createState() => _FaceScanRingState();
}

class _FaceScanRingState extends State<FaceScanRing> with SingleTickerProviderStateMixin {
  late final _loop = AnimationController(vsync: this, duration: const Duration(milliseconds: 2400));

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (MediaQuery.of(context).disableAnimations) {
      _loop.stop();
    } else if (!_loop.isAnimating) {
      _loop.repeat();
    }
  }

  @override
  void dispose() {
    _loop.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final still = MediaQuery.of(context).disableAnimations;
    final confirmed = widget.complete || widget.feedback == ScanFeedback.confirmed;
    return LayoutBuilder(builder: (context, box) {
      final size = math.min(box.maxWidth, box.maxHeight.isFinite ? box.maxHeight : double.infinity).clamp(80.0, 408.0);
      // The circle is centred. The arcs over the face show which way to move; there is no arrow.
      return Center(
        child: SizedBox(
          width: size,
          height: size,
          child: Stack(clipBehavior: Clip.none, children: [
            Positioned.fill(
              child: TweenAnimationBuilder<double>(
                tween: Tween(end: widget.progress.clamp(0, 1)),
                duration: const Duration(milliseconds: 300),
                builder: (context, progress, _) => TweenAnimationBuilder<double>(
                  tween: Tween(end: widget.complete ? 1 : widget.confirmedProgress.clamp(0, 1)),
                  duration: const Duration(milliseconds: 500),
                  curve: Curves.easeOut,
                  builder: (context, confirmedProgress, _) => CustomPaint(
                    painter: _TicksPainter(progress: progress, confirmed: confirmedProgress, aligned: widget.aligned),
                  ),
                ),
              ),
            ),
            if (widget.scanning && !still)
              Positioned.fill(
                child: RotationTransition(turns: _loop, child: const CustomPaint(painter: _SweepPainter())),
              ),
            Positioned(
              left: size * .11,
              top: size * .11,
              width: size * .78,
              height: size * .78,
              child: ClipOval(
                child: ColoredBox(
                  color: const Color(0xFFE2E8F0),
                  child: Stack(fit: StackFit.expand, children: [
                    widget.camera,
                    if (widget.running && !widget.complete)
                      TweenAnimationBuilder<double>(
                        tween: Tween(end: widget.cue == null ? 0 : widget.cueProgress.clamp(0, 1)),
                        duration: const Duration(milliseconds: 350),
                        curve: Curves.easeOut,
                        builder: (context, lean, _) => AnimatedBuilder(
                          animation: _loop,
                          builder: (context, _) => CustomPaint(
                            painter: _ArcsPainter(cue: widget.cue, lean: lean, phase: still ? 0 : _loop.value,
                                confirmed: confirmed),
                          ),
                        ),
                      ),
                    if (widget.scanning && !still)
                      AnimatedBuilder(
                        animation: _loop,
                        builder: (context, _) => CustomPaint(painter: _ScanLinePainter(_loop.value)),
                      ),
                    if (widget.center != null) Center(child: widget.center),
                  ]),
                ),
              ),
            ),
          ]),
        ),
      );
    });
  }
}

class _TicksPainter extends CustomPainter {
  _TicksPainter({required this.progress, required this.confirmed, required this.aligned});
  final double progress;
  final double confirmed;
  final bool aligned;

  @override
  void paint(Canvas canvas, Size size) {
    final scale = size.width / 200;
    canvas.save();
    canvas.scale(scale);
    final green = (confirmed * _ticks).floor(), blue = (progress * _ticks).floor();
    for (var i = 0; i < _ticks; i++) {
      final lit = i < green || i < blue;
      final paint = Paint()
        ..color = i < green ? _green : i < blue ? _blue : (aligned ? _aligned : _idle)
        ..strokeWidth = 2.4
        ..strokeCap = StrokeCap.round;
      canvas.save();
      canvas.translate(100, 100);
      canvas.rotate(i * 2 * math.pi / _ticks);
      canvas.drawLine(const Offset(0, -84), Offset(0, lit ? -96 : -91), paint);
      canvas.restore();
    }
    canvas.restore();
  }

  @override
  bool shouldRepaint(_TicksPainter old) => old.progress != progress || old.confirmed != confirmed || old.aligned != aligned;
}

/// A bright highlight running round the tick band.
class _SweepPainter extends CustomPainter {
  const _SweepPainter();

  @override
  void paint(Canvas canvas, Size size) {
    final rect = Offset.zero & size;
    final radius = size.width / 2;
    final paint = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = radius * .14
      ..shader = const SweepGradient(
        colors: [Color(0x004EA1F3), Color(0x004EA1F3), Color(0x8C4EA1F3), Color(0x004EA1F3)],
        stops: [0, .69, .92, 1],
        transform: GradientRotation(-math.pi / 2),
      ).createShader(rect);
    canvas.drawCircle(rect.center, radius * .9, paint);
  }

  @override
  bool shouldRepaint(covariant CustomPainter oldDelegate) => false;
}

class _ScanLinePainter extends CustomPainter {
  _ScanLinePainter(this.t);
  final double t;

  @override
  void paint(Canvas canvas, Size size) {
    final run = Curves.easeInOut.transform((t / .6).clamp(0.0, 1.0));
    final band = size.height * .4;
    final bottom = run * (size.height + band);
    final rect = Rect.fromLTRB(0, bottom - band, size.width, bottom);
    canvas.drawRect(
      rect,
      Paint()
        ..shader = const LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: [Color(0x004EA1F3), Color(0x474EA1F3)],
        ).createShader(rect),
    );
    canvas.drawLine(Offset(0, bottom), Offset(size.width, bottom), Paint()
      ..color = const Color(0xE66EB4F8)
      ..strokeWidth = 2);
  }

  @override
  bool shouldRepaint(_ScanLinePainter old) => old.t != t;
}

/// Face ID–style guide over the face, in place of an arrow. With a cue, a fan of thin glowing
/// lines opens on that side (a meridian for left/right, a parallel for up/down); a light wave runs
/// outward along it, and the further the head has moved, the more lines are lit. With no cue,
/// both arcs breathe gently.
class _ArcsPainter extends CustomPainter {
  _ArcsPainter({required this.cue, required this.lean, required this.phase, required this.confirmed});
  final String? cue;
  final double lean;
  final double phase;
  final bool confirmed;

  static const _lines = 16;

  @override
  void paint(Canvas canvas, Size size) {
    final r = size.width / 2;
    final c = size.center(Offset.zero);
    final color = confirmed ? _green : _arc;
    final horizontal = cue == 'TURN_LEFT' || cue == 'TURN_RIGHT';
    final vertical = cue == 'LOOK_UP' || cue == 'LOOK_DOWN';

    if (!horizontal && !vertical) {
      final drift = math.sin(phase * 2 * math.pi);
      _line(canvas, Rect.fromCenter(center: c, width: r * (.7 + .2 * drift), height: r * 1.9), 0, 2 * math.pi, color, .55, glow: true);
      _line(canvas, Rect.fromCenter(center: c, width: r * 1.9, height: r * (.62 - .18 * drift)), 0, 2 * math.pi, color, .55, glow: true);
      return;
    }

    // A quiet cross line, so the guide still reads as a sphere.
    if (horizontal) {
      _line(canvas, Rect.fromCenter(center: c, width: r * 1.9, height: r * .5), 0, 2 * math.pi, color, .28);
    } else {
      _line(canvas, Rect.fromCenter(center: c, width: r * .5, height: r * 1.9), 0, 2 * math.pi, color, .28);
    }

    // Which half to draw, how far the lit part of the fan reaches, and the outward pulse.
    final start = switch (cue) { 'TURN_RIGHT' => -math.pi / 2, 'TURN_LEFT' => math.pi / 2, 'LOOK_DOWN' => 0.0, _ => math.pi };
    final reach = .3 + .7 * lean;
    final wave = (phase * 1.25) % 1.0;
    for (var k = 0; k < _lines; k++) {
      final f = k / (_lines - 1);
      final extent = r * (.10 + .85 * f);
      final rect = horizontal
          ? Rect.fromCenter(center: c, width: extent * 2, height: r * 1.9)
          : Rect.fromCenter(center: c, width: r * 1.9, height: extent * 2);
      final lit = f <= reach;
      final lead = lit && f > reach - 1 / (_lines - 1);
      final pulse = math.exp(-math.pow((f - wave) / .09, 2).toDouble());
      final alpha = lit ? .22 + .45 * pulse + (lead ? .33 : 0) : .06 + .1 * pulse;
      _line(canvas, rect, start, math.pi, color, alpha.clamp(0.0, 1.0), width: lit ? 1.6 : 1.2, glow: lead);
    }
  }

  void _line(Canvas canvas, Rect rect, double start, double sweep, Color color, double alpha, {double width = 2, bool glow = false}) {
    if (glow) {
      canvas.drawArc(rect, start, sweep, false, Paint()
        ..color = color.withValues(alpha: alpha * .6)
        ..style = PaintingStyle.stroke
        ..strokeWidth = 8
        ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 6));
    }
    canvas.drawArc(rect, start, sweep, false, Paint()
      ..color = color.withValues(alpha: alpha)
      ..style = PaintingStyle.stroke
      ..strokeWidth = glow ? 3 : width
      ..strokeCap = StrokeCap.round);
  }

  @override
  bool shouldRepaint(_ArcsPainter old) => old.cue != cue || old.lean != lean || old.phase != phase || old.confirmed != confirmed;
}
