import 'dart:math' as math;

import 'package:flutter/material.dart';

/// The web's face scan ring (Frontend/src/pages/verify/components/FaceScanRing.tsx) for Flutter:
/// a round camera inside 72 ticks that fill blue as the head moves and green once a movement is
/// confirmed, a cue badge beside it, and Face ID–style arcs that lean the way to move.
enum ScanFeedback { active, hold, confirmed, correction }

const _ticks = 72;
const _idle = Color(0x59FFFFFF); // white 35 %
const _aligned = Color(0xB3FFFFFF); // white 70 %
const _blue = Color(0xFF60A5FA);
const _green = Color(0xFF4ADE80);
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
    final showBadge = widget.cue != null || confirmed || widget.feedback == ScanFeedback.correction;
    return LayoutBuilder(builder: (context, box) {
      const badge = 54.0, gap = 12.0;
      final size = math.min(box.maxWidth - badge - gap, box.maxHeight.isFinite ? box.maxHeight : double.infinity).clamp(80.0, 408.0);
      return Row(mainAxisAlignment: MainAxisAlignment.center, children: [
        SizedBox(
          width: size,
          height: size,
          child: Stack(children: [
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
                  color: const Color(0xFF111827),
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
        const SizedBox(width: gap),
        SizedBox(
          width: badge,
          height: badge,
          child: showBadge
              ? _CueBadge(cue: widget.cue, confirmed: confirmed, correction: widget.feedback == ScanFeedback.correction, loop: _loop)
              : null,
        ),
      ]);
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

/// Two glowing arcs over the face, like a globe's meridian and parallel. With no cue they drift
/// gently; with a cue they lean towards it, further as the movement progresses.
class _ArcsPainter extends CustomPainter {
  _ArcsPainter({required this.cue, required this.lean, required this.phase, required this.confirmed});
  final String? cue;
  final double lean;
  final double phase;
  final bool confirmed;

  @override
  void paint(Canvas canvas, Size size) {
    final r = size.width / 2;
    final c = size.center(Offset.zero);
    final drift = math.sin(phase * 2 * math.pi);
    final horizontal = cue == 'TURN_LEFT' || cue == 'TURN_RIGHT';
    final vertical = cue == 'LOOK_UP' || cue == 'LOOK_DOWN';
    final color = confirmed ? _green : _arc;

    // Meridian: a vertical half-ellipse. Leaning left or right narrows it towards that side.
    final meridianSide = cue == 'TURN_LEFT' ? -1.0 : 1.0;
    final meridianWidth = horizontal ? r * (.95 - .8 * lean) : r * (.35 + .12 * drift);
    final meridian = Rect.fromCenter(center: c, width: meridianWidth * 2, height: r * 1.9);
    _glowArc(canvas, meridian, meridianSide > 0 ? -math.pi / 2 : math.pi / 2, math.pi, color,
        trail: horizontal ? Offset(-meridianSide * r * .03, 0) : Offset.zero, emphasis: horizontal ? .6 + .4 * lean : .55);

    // Parallel: a horizontal half-ellipse. Leaning up or down flattens it towards that side.
    final parallelSide = cue == 'LOOK_DOWN' ? 1.0 : -1.0;
    final parallelHeight = vertical ? r * (.95 - .8 * lean) : r * (.32 + .1 * drift);
    final parallel = Rect.fromCenter(center: c, width: r * 1.9, height: parallelHeight * 2);
    _glowArc(canvas, parallel, parallelSide < 0 ? math.pi : 0, math.pi, color,
        trail: vertical ? Offset(0, -parallelSide * r * .03) : Offset(0, r * .025), emphasis: vertical ? .6 + .4 * lean : .55);
  }

  /// One arc with a soft glow and a few fading echoes behind it, as in the reference scans.
  void _glowArc(Canvas canvas, Rect rect, double start, double sweep, Color color, {required Offset trail, required double emphasis}) {
    for (var i = 5; i >= 1; i--) {
      canvas.drawArc(rect.shift(trail * i.toDouble()), start, sweep, false, Paint()
        ..color = color.withValues(alpha: .10 * emphasis * (6 - i) / 5)
        ..style = PaintingStyle.stroke
        ..strokeWidth = 2);
    }
    canvas.drawArc(rect, start, sweep, false, Paint()
      ..color = color.withValues(alpha: .45 * emphasis)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 8
      ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 6));
    canvas.drawArc(rect, start, sweep, false, Paint()
      ..color = color.withValues(alpha: .95 * emphasis + .05)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 3
      ..strokeCap = StrokeCap.round);
  }

  @override
  bool shouldRepaint(_ArcsPainter old) => old.cue != cue || old.lean != lean || old.phase != phase || old.confirmed != confirmed;
}

class _CueBadge extends StatelessWidget {
  const _CueBadge({required this.cue, required this.confirmed, required this.correction, required this.loop});
  final String? cue;
  final bool confirmed;
  final bool correction;
  final Animation<double> loop;

  static const _icons = {
    'LOOK_UP': Icons.arrow_upward_rounded,
    'LOOK_DOWN': Icons.arrow_downward_rounded,
    'TURN_LEFT': Icons.arrow_back_rounded,
    'TURN_RIGHT': Icons.arrow_forward_rounded,
  };
  static const _nudge = {'LOOK_UP': Offset(0, -1), 'LOOK_DOWN': Offset(0, 1), 'TURN_LEFT': Offset(-1, 0), 'TURN_RIGHT': Offset(1, 0)};

  @override
  Widget build(BuildContext context) {
    final icon = confirmed ? Icons.check_rounded : _icons[cue] ?? Icons.warning_amber_rounded;
    final still = MediaQuery.of(context).disableAnimations;
    return Stack(clipBehavior: Clip.none, children: [
      AnimatedContainer(
        duration: const Duration(milliseconds: 200),
        decoration: BoxDecoration(shape: BoxShape.circle, color: confirmed ? const Color(0xFF15803D) : const Color(0xFF1D4ED8)),
        child: Center(
          child: AnimatedBuilder(
            animation: loop,
            builder: (context, child) {
              final moving = !confirmed && !correction && !still && cue != null;
              final amount = moving ? 3 * math.sin(loop.value * 2 * math.pi * 1.5) : 0.0;
              return Transform.translate(offset: (_nudge[cue] ?? Offset.zero) * amount, child: child);
            },
            child: Icon(icon, color: Colors.white, size: 32),
          ),
        ),
      ),
      if (correction && cue != null && !confirmed)
        const Positioned(right: -2, bottom: -2, child: Icon(Icons.warning_rounded, size: 22, color: Color(0xFFFBBF24))),
    ]);
  }
}
