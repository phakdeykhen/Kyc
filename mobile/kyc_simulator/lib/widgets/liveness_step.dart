import 'dart:typed_data';

import 'package:camera/camera.dart';
import 'package:flutter/material.dart';

import '../api/api_error.dart';
import '../api/capture_api.dart';
import 'camera_pane.dart';
import '../sdk/sdk_style.dart';
import 'face_scan_ring.dart';
import 'no_covering_icons.dart';
import 'photo_step.dart';

const _stepText = {
  'LOOK_STRAIGHT': 'Look straight ahead.',
  'TURN_LEFT': 'Turn your head to your left.',
  'TURN_RIGHT': 'Turn your head to your right.',
  'LOOK_UP': 'Lift your chin slightly.',
  'LOOK_DOWN': 'Lower your chin slightly.',
};
const _faceText = {
  'NO_FACE': 'Tracking lost. Look straight ahead with your face in the oval.',
  'MULTIPLE_FACES': 'Only your face should be in view.',
  'UNCLEAR': 'Hold still with your whole face visible.',
};
const _recovery = {
  'MORE_LIGHT': 'Move to brighter, even light.',
  'REDUCE_LIGHT': 'Move away from direct bright light.',
  'EVEN_LIGHTING': 'Face an even light source.',
  'MOVE_CLOSER': 'Move closer to the camera.',
  'MOVE_BACK': 'Move back so your whole face is visible.',
  'CENTER_FACE': 'Center your face in the oval.',
  'HOLD_STILL': 'Hold still for a clear picture.',
  'FACE_CAMERA': 'Look straight ahead with your whole face visible.',
  'LOOK_STRAIGHT': 'Look straight ahead.',
};

const _interval = Duration(milliseconds: 650);
const _stepTimeout = Duration(seconds: 20);

class _Stop implements Exception {
  _Stop(this.reason, [this.message]);
  final String reason; // CANCELLED, CLOSED, TIMEOUT, ERROR
  final String? message;
}

/// The active liveness check: a random head-movement challenge judged by the server.
/// Frames go to the advisory guide endpoint while the person moves; the held frames are then
/// submitted together and judged again.
class LivenessStep extends StatefulWidget {
  const LivenessStep({super.key, required this.api, required this.onFinished});
  final CaptureApi api;

  /// Called when the server has recorded a result (or no retry is left): refresh the session.
  final VoidCallback onFinished;

  @override
  State<LivenessStep> createState() => _LivenessStepState();
}

class _LivenessStepState extends State<LivenessStep> {
  final _camera = GlobalKey<CameraPaneState>();
  bool _running = false;
  bool _stopped = false;
  bool _cancel = false;
  // What the ring and the text show, as on the web's LivenessStage.
  String _kind = 'idle'; // idle, baseline, move, center, checking, complete
  String _title = '';
  String _coach = '';
  ScanFeedback _phase = ScanFeedback.active;
  String? _step;
  int _moves = 0;
  int _confirmedMoves = 0;
  double _movement = 0;
  int _held = 0;
  int _hold = 2;
  String? _outcome;
  List<String> _tips = const [];

  @override
  void dispose() {
    _stopped = true;
    super.dispose();
  }

  void _say(String text, {ScanFeedback phase = ScanFeedback.active}) {
    if (mounted) {
      setState(() {
        _coach = text;
        _phase = phase;
      });
    }
  }

  Future<Uint8List?> _frame() async {
    final bytes = await _camera.currentState?.capture();
    return bytes == null ? null : Uint8List.fromList(bytes);
  }

  Future<void> _run() async {
    if (_running) return;
    setState(() {
      _running = true;
      _cancel = false;
      _outcome = null;
      _tips = const [];
      _kind = 'baseline';
      _title = 'Look straight ahead';
      _coach = 'Getting ready…';
      _phase = ScanFeedback.active;
      _confirmedMoves = 0;
      _movement = 0;
      _held = 0;
      _moves = 0;
    });
    Map<String, dynamic> issued;
    try {
      issued = await widget.api.livenessChallenge();
    } on ApiException catch (error) {
      _finish(error.message);
      return;
    }
    final steps = [for (final item in issued['steps'] as List) Map<String, dynamic>.from(item as Map)];
    final hold = ((issued['frames'] as Map?)?['stable_frames_per_step'] as int?) ?? 2;
    final frames = <Uint8List>[], frameSteps = <int>[];
    Uint8List? baseline;
    var extras = <Uint8List>[];
    setState(() {
      _moves = steps.length - 1;
      _hold = hold;
    });

    Future<List<Uint8List>> follow(int index, String kind) async {
      final step = steps[index]['step'] as String;
      if (mounted) {
        setState(() {
          _kind = kind;
          _step = kind == 'move' ? step : null;
          _title = kind == 'move' ? (_stepText[step] ?? 'Follow the arrow.').replaceAll('.', '') : 'Look straight ahead';
          _movement = 0;
          _held = 0;
        });
      }
      _say(kind == 'move' ? 'Move slowly, then hold.' : 'Keep your face in the circle and hold still.');
      var held = <Uint8List>[];
      // Like the web: hold state survives a wobble the server still calls HOLDING, and "Wrong way"
      // waits for two wrong frames in a row so a single noisy measurement does not flash it.
      var holding = false;
      var wrongFrames = 0;
      final started = DateTime.now();
      while (true) {
        if (_stopped || !mounted || _cancel) throw _Stop('CANCELLED');
        final tick = DateTime.now();
        final frame = await _frame();
        var satisfied = false;
        if (frame != null) {
          try {
            final body = await widget.api.livenessGuide(challengeId: issued['challenge_id'] as String,
                nonce: issued['nonce'] as String, step: index, frame: frame, baseline: baseline, baselineExtra: extras, holding: holding);
            if (_cancel) throw _Stop('CANCELLED');
            final instructions = [for (final code in (body['instructions'] as List? ?? const [])) code as String];
            final recovery = instructions.map((code) => _recovery[code]).whereType<String>().firstOrNull;
            final progress = (body['progress'] as num?)?.toDouble() ?? 0;
            if (body['face'] != 'OK') {
              held = [];
              holding = false;
              wrongFrames = 0;
              _say(recovery ?? _faceText[body['face']] ?? _faceText['UNCLEAR']!, phase: ScanFeedback.correction);
            } else {
              final state = body['state'];
              satisfied = kind == 'baseline' ? state == null || state == 'CENTERED' : state == (kind == 'center' ? 'CENTERED' : 'DONE');
              holding = satisfied || (holding && state == 'HOLDING');
              wrongFrames = state == 'WRONG_DIRECTION' ? wrongFrames + 1 : 0;
              if (mounted && kind == 'move') setState(() => _movement = satisfied ? 1 : progress);
              if (satisfied) {
                _say(held.length + 1 >= hold ? 'Step confirmed.' : 'Movement detected. Hold still.',
                    phase: held.length + 1 >= hold ? ScanFeedback.confirmed : ScanFeedback.hold);
              } else if (holding) {
                _say(kind == 'move' ? 'Movement detected. Hold still.' : 'Centered. Hold still.', phase: ScanFeedback.hold);
              } else if (wrongFrames >= 2) {
                _say('Wrong way. ${_stepText[step] ?? ''}', phase: ScanFeedback.correction);
              } else if (recovery != null) {
                _say(recovery, phase: ScanFeedback.correction);
              } else {
                _say(kind == 'move'
                    ? (DateTime.now().difference(started).inSeconds > 5 ? 'Keep the phone still and move only your head.' : 'Keep going, slowly.')
                    : 'Keep your face in the circle and hold still.');
              }
            }
          } on ApiException catch (error) {
            holding = false;
            wrongFrames = 0;
            if (error.status == 409 || error.status == 404) throw _Stop('CLOSED');
            if (error.status != 0 && error.status != 429 && error.status < 500) throw _Stop('ERROR', error.message);
            _say('The connection is slow. Keep still…', phase: ScanFeedback.correction);
          }
        }
        if (satisfied) {
          held.add(frame!);
          if (mounted) setState(() => _held = held.length);
          if (held.length >= hold) return held;
        } else {
          held = [];
          if (mounted && _held != 0) setState(() => _held = 0);
          if (DateTime.now().difference(started) > _stepTimeout) throw _Stop('TIMEOUT');
        }
        final wait = _interval - DateTime.now().difference(tick);
        if (wait > Duration.zero) await Future<void>.delayed(wait);
      }
    }

    try {
      final first = await follow(0, 'baseline');
      baseline = first.first;
      extras = first.skip(1).take(2).toList();
      for (final frame in first) {
        frames.add(frame);
        frameSteps.add(0);
      }
      for (var index = 1; index < steps.length; index++) {
        final moved = await follow(index, 'move');
        for (final frame in moved) {
          frames.add(frame);
          frameSteps.add(index);
        }
        if (mounted) setState(() => _confirmedMoves = index);
        if (index < steps.length - 1) await follow(0, 'center');
      }
    } on _Stop catch (stop) {
      if (!mounted) return;
      _finish(switch (stop.reason) {
        'CLOSED' => 'Time ran out for this check. Try again.',
        'TIMEOUT' => 'That step was not detected. Try again.',
        'ERROR' => stop.message ?? 'Something went wrong. Try again.',
        _ => null,
      }, tips: stop.reason == 'TIMEOUT'
          ? const ['Keep the phone still at eye level and move only your head.', 'Keep your whole face inside the circle.', 'Find even light.']
          : const []);
      return;
    }

    setState(() {
      _step = null;
      _kind = 'checking';
      _title = 'Submitting';
    });
    _say('Movement complete. Waiting for the server result.');
    try {
      final result = await widget.api.submitLiveness(challengeId: issued['challenge_id'] as String,
          nonce: issued['nonce'] as String, frames: frames, steps: frameSteps);
      if (!mounted) return;
      final retry = result['retry_allowed'] == true && result['status'] == 'LIVENESS_REQUIRED';
      if (retry) {
        _finish('Not confirmed. ${result['attempts_remaining']} attempts left.',
            tips: [for (final code in (result['instructions'] as List? ?? const [])) adviceFor(code as String)]);
      } else {
        setState(() {
          _kind = 'complete';
          _title = 'Face scan complete';
        });
        _say('Liveness check complete.', phase: ScanFeedback.confirmed);
        await Future<void>.delayed(const Duration(milliseconds: 900));
        widget.onFinished();
      }
    } on ApiException catch (error) {
      if (mounted) _finish(error.message);
    }
  }

  void _finish(String? outcome, {List<String> tips = const []}) {
    if (!mounted) return;
    setState(() {
      _running = false;
      _kind = 'idle';
      _step = null;
      _outcome = outcome;
      _tips = tips;
    });
  }

  @override
  Widget build(BuildContext context) {
    final checking = _kind == 'checking';
    final complete = _kind == 'complete';
    final camera = CameraPane(
      key: _camera,
      lens: CameraLensDirection.front,
      preset: ResolutionPreset.medium,
      shape: FrameShape.none,
    );
    final ring = FaceScanRing(
      camera: camera,
      running: _running,
      scanning: !_running,
      complete: complete || (checking && _moves > 0 && _confirmedMoves == _moves),
      aligned: _running && _kind != 'move' && (_phase == ScanFeedback.hold || _phase == ScanFeedback.confirmed),
      cue: _running && _kind == 'move' ? _step : null,
      cueProgress: _movement,
      feedback: _phase,
      center: checking
          ? Container(
              width: 64,
              height: 64,
              decoration: const BoxDecoration(shape: BoxShape.circle, color: Color(0xB3FFFFFF)),
              padding: const EdgeInsets.all(18),
              child: const CircularProgressIndicator(strokeWidth: 3, color: Sdk.accent),
            )
          : null,
    );

    if (!_running) {
      // Before the scan: the circle with a sweeping highlight, what to do, and the start button.
      return Padding(
        padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          const Text('Movement check', textAlign: TextAlign.center, style: TextStyle(fontSize: 20, fontWeight: FontWeight.w600, color: Sdk.ink)),
          const SizedBox(height: 6),
          const Text(
            'Position your face in the circle, then follow each arrow with a slight head movement. '
            'Keep the camera still and your whole face visible. No video is kept.',
            textAlign: TextAlign.center,
            style: TextStyle(fontSize: 15, height: 1.5, color: Sdk.soft),
          ),
          const SizedBox(height: 14),
          const NoCoveringIcons(color: Sdk.accent, labelColor: Sdk.soft, size: 48),
          const SizedBox(height: 12),
          Expanded(child: Center(child: ring)),
          if (_outcome != null) ...[
            const SizedBox(height: 8),
            Text(_outcome!, textAlign: TextAlign.center, style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600, color: Sdk.sandboxText)),
          ],
          for (final tip in _tips)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text('• $tip', textAlign: TextAlign.center, style: const TextStyle(fontSize: 13, color: Sdk.soft)),
            ),
          const SizedBox(height: 14),
          FilledButton(onPressed: _run, child: Text(_outcome != null ? 'Try again' : 'Start face scan')),
        ]),
      );
    }

    // During the scan: full screen, dark, the ring large, one instruction and a hold bar.
    final tone = switch (_phase) {
      ScanFeedback.confirmed || ScanFeedback.hold => const Color(0xFF15803D),
      ScanFeedback.correction => const Color(0xFFB45309),
      ScanFeedback.active => const Color(0xFF1D4ED8),
    };
    final mark = switch (_phase) { ScanFeedback.confirmed => '✓ ', ScanFeedback.correction => '⚠ ', _ => '' };
    return Material(
      color: Colors.transparent,
      child: SafeArea(
        top: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(12, 0, 12, 12),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            SizedBox(
              height: 48,
              child: Row(children: [
                TextButton(
                  onPressed: checking || complete ? null : () => setState(() => _cancel = true),
                  child: const Text('Cancel', style: TextStyle(color: Sdk.accent, fontSize: 15, fontWeight: FontWeight.w600)),
                ),
                Expanded(
                  child: Text(_moves > 0 ? '$_confirmedMoves of $_moves done' : 'Positioning',
                      textAlign: TextAlign.center, style: const TextStyle(color: Sdk.soft, fontSize: 14, fontWeight: FontWeight.w500)),
                ),
                const SizedBox(width: 72),
              ]),
            ),
            const SizedBox(height: 8),
            Expanded(child: Center(child: ring)),
            const SizedBox(height: 16),
            Semantics(
              liveRegion: true,
              child: Column(children: [
                Text(_title, textAlign: TextAlign.center,
                    style: const TextStyle(fontSize: 22, height: 1.3, fontWeight: FontWeight.w600, color: Sdk.ink)),
                const SizedBox(height: 8),
                Text('$mark$_coach', textAlign: TextAlign.center, style: TextStyle(fontSize: 15, height: 1.5, color: tone)),
              ]),
            ),
            const SizedBox(height: 16),
            SizedBox(
              height: 8,
              child: checking || complete
                  ? null
                  : Center(
                      child: ConstrainedBox(
                        constraints: const BoxConstraints(maxWidth: 360),
                        child: ClipRRect(
                          borderRadius: BorderRadius.circular(99),
                          child: TweenAnimationBuilder<double>(
                            tween: Tween(end: (_held / _hold).clamp(0.0, 1.0)),
                            duration: const Duration(milliseconds: 200),
                            builder: (context, value, _) => LinearProgressIndicator(
                              value: value,
                              minHeight: 8,
                              backgroundColor: const Color(0xFFE2E8F0),
                              color: _phase == ScanFeedback.confirmed ? const Color(0xFF22C55E) : Sdk.accent,
                            ),
                          ),
                        ),
                      ),
                    ),
            ),
            const SizedBox(height: 24),
          ]),
        ),
      ),
    );
  }
}
