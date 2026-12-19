import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'glass.dart';

/// The web's face scan ring (Frontend/src/pages/verify/components/FaceScanRing.tsx) for Flutter:
/// a round camera inside 72 ticks, an arrow on the edge of the circle on the side to move toward,
/// and Face ID–style arcs that lean the same way. Only the ticks on that side light up: they fill
/// outward from the arrow as the head moves, and turn green once the movement is confirmed.
enum ScanFeedback { active, hold, confirmed, correction }

const _ticks = 72;
const _idle = Color(0xFFCBD5E1);
const _aligned = Color(0xFF64748B);
const _blue = Color(0xFF0A84FF);
const _green = Color(0xFF22C55E);
const _arc = Color(0xFF38BDF8);
const _amber = Color(0xFFD97706);

/// Where each movement sits on the ring, in degrees clockwise from the top. The preview is a
/// mirror, so the user's right is on the screen's right.
const _centres = {'LOOK_UP': 0.0, 'TURN_RIGHT': 90.0, 'LOOK_DOWN': 180.0, 'TURN_LEFT': 270.0};

/// Half the width of the lit sector, in degrees.
const _sector = 45.0;

class FaceScanRing extends StatefulWidget {
  const FaceScanRing({
    super.key,
    required this.camera,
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
      // The ring fills 80% of the box; the margin holds the arrow on the side to move toward.
      final ring = size * .8;
      final inset = (size - ring) / 2;
      final badge = size * .13;
      final centre = widget.cue == null ? null : _centres[widget.cue];
      return Center(
        child: SizedBox(
          width: size,
          height: size,
          child: Stack(clipBehavior: Clip.none, children: [
            Positioned(
              left: inset,
              top: inset,
              width: ring,
              height: ring,
              child: TweenAnimationBuilder<double>(
                tween: Tween(end: centre == null ? 0 : widget.cueProgress.clamp(0, 1)),
                duration: const Duration(milliseconds: 300),
                curve: Curves.easeOut,
                builder: (context, fill, _) => CustomPaint(
                  painter: _TicksPainter(centre: centre, fill: fill, complete: widget.complete,
                      confirmed: confirmed, correction: widget.feedback == ScanFeedback.correction, aligned: widget.aligned),
                ),
              ),
            ),
            if (widget.scanning && !still)
              Positioned(
                left: inset,
                top: inset,
                width: ring,
                height: ring,
                child: RotationTransition(turns: _loop, child: const CustomPaint(painter: _SweepPainter())),
              ),
            Positioned(
              left: inset + ring * .11,
              top: inset + ring * .11,
              width: ring * .78,
              height: ring * .78,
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
            if (centre != null && widget.running && !widget.complete)
              AnimatedBuilder(
                animation: _loop,
                builder: (context, _) {
                  // On the ring's edge in the cue direction, nudging outward: "move this way".
                  final nudge = still ? 0.0 : math.sin(_loop.value * 2 * math.pi * 2).abs() * size * .025;
                  final angle = centre * math.pi / 180;
                  final distance = ring / 2 + badge * .3 + nudge;
                  final x = size / 2 + math.sin(angle) * distance - badge / 2;
                  final y = size / 2 - math.cos(angle) * distance - badge / 2;
                  return Positioned(
                    left: x,
                    top: y,
                    width: badge,
                    height: badge,
                    child: _CueBadge(cue: widget.cue!, confirmed: confirmed,
                        correction: widget.feedback == ScanFeedback.correction),
                  );
                },
              ),
          ]),
        ),
      );
    });
  }
}

/// A round glass badge, tinted by state, with a thick arrow (or a tick once confirmed).
class _CueBadge extends StatelessWidget {
  const _CueBadge({required this.cue, required this.confirmed, required this.correction});
  final String cue;
  final bool confirmed;
  final bool correction;

  static const _icons = {
    'LOOK_UP': Icons.arrow_upward_rounded,
    'TURN_RIGHT': Icons.arrow_forward_rounded,
    'LOOK_DOWN': Icons.arrow_downward_rounded,
    'TURN_LEFT': Icons.arrow_back_rounded,
  };

  @override
  Widget build(BuildContext context) {
    final colour = confirmed ? _green : correction ? _amber : _blue;
    return LayoutBuilder(builder: (context, box) => TweenAnimationBuilder<Color?>(
      tween: ColorTween(end: colour),
      duration: const Duration(milliseconds: 200),
      builder: (context, tint, _) => GlassSurface.circle(
        tint: tint ?? colour,
        // Strong enough to read on the light page, light enough for the glass to show.
        tintStrength: .78,
        child: Icon(confirmed ? Icons.check_rounded : _icons[cue] ?? Icons.arrow_upward_rounded,
            color: Colors.white, size: box.maxWidth * .6,
            shadows: [Shadow(color: Colors.black.withValues(alpha: .25), blurRadius: 4)]),
      ),
    ));
  }
}

class _TicksPainter extends CustomPainter {
  _TicksPainter({required this.centre, required this.fill, required this.complete, required this.confirmed,
      required this.correction, required this.aligned});

  /// The cue direction in degrees, or null between movements.
  final double? centre;

  /// How far the current movement has got (0–1): the lit part spreads out from the centre.
  final double fill;
  final bool complete;
  final bool confirmed;
  final bool correction;
  final bool aligned;

  @override
  void paint(Canvas canvas, Size size) {
    final scale = size.width / 200;
    canvas.save();
    canvas.scale(scale);
    final idle = aligned ? _aligned : _idle;
    final tone = confirmed ? _green : correction ? _amber : _blue;
    for (var i = 0; i < _ticks; i++) {
      final angle = i * 360 / _ticks;
      var colour = idle;
      var long = false;
      if (complete) {
        colour = _green;
        long = true;
      } else if (centre != null) {
        final raw = (angle - centre!).abs() % 360;
        final offset = math.min(raw, 360 - raw);
        if (offset <= _sector) {
          // The whole sector shows the direction; the moved part is solid and longer.
          final moved = confirmed || offset <= fill * _sector;
          colour = moved ? tone : tone.withValues(alpha: .35);
          long = moved;
        }
      }
      final paint = Paint()
        ..color = colour
        ..strokeWidth = 2.4
        ..strokeCap = StrokeCap.round;
      canvas.save();
      canvas.translate(100, 100);
      canvas.rotate(angle * math.pi / 180);
      canvas.drawLine(const Offset(0, -84), Offset(0, long ? -97 : -91), paint);
      canvas.restore();
    }
    canvas.restore();
  }

  @override
  bool shouldRepaint(_TicksPainter old) => old.centre != centre || old.fill != fill || old.complete != complete
      || old.confirmed != confirmed || old.correction != correction || old.aligned != aligned;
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

/// Face ID–style guide over the face, beside the arrow. With a cue, a fan of thin glowing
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
