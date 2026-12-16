import 'dart:typed_data';

import 'package:camera/camera.dart';
import 'package:flutter/material.dart';

import '../api/api_error.dart';
import '../api/capture_api.dart';
import 'camera_pane.dart';
import 'photo_step.dart';

const _stepText = {
  'LOOK_STRAIGHT': 'Look straight ahead.',
  'TURN_LEFT': 'Turn your head to your left.',
  'TURN_RIGHT': 'Turn your head to your right.',
  'LOOK_UP': 'Lift your chin slightly.',
  'LOOK_DOWN': 'Lower your chin slightly.',
};
const _arrow = {
  'TURN_LEFT': Icons.arrow_back_rounded,
  'TURN_RIGHT': Icons.arrow_forward_rounded,
  'LOOK_UP': Icons.arrow_upward_rounded,
  'LOOK_DOWN': Icons.arrow_downward_rounded,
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
  String _coach = 'Hold the phone at eye level, about an arm\'s length away, with your face in the oval.';
  String? _step;
  int _current = 0;
  int _total = 0;
  bool _good = false;
  List<String> _tips = const [];

  @override
  void dispose() {
    _stopped = true;
    super.dispose();
  }

  void _say(String text, {bool good = false}) {
    if (mounted) {
      setState(() {
        _coach = text;
        _good = good;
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
      _tips = const [];
    });
    Map<String, dynamic> issued;
    try {
      issued = await widget.api.livenessChallenge();
    } on ApiException catch (error) {
      setState(() => _running = false);
      _say(error.message);
      return;
    }
    final steps = [for (final item in issued['steps'] as List) Map<String, dynamic>.from(item as Map)];
    final hold = ((issued['frames'] as Map?)?['stable_frames_per_step'] as int?) ?? 2;
    final frames = <Uint8List>[], frameSteps = <int>[];
    Uint8List? baseline;
    var extras = <Uint8List>[];
    setState(() => _total = steps.length);

    Future<List<Uint8List>> follow(int index, String kind) async {
      final step = steps[index]['step'] as String;
      if (mounted) {
        setState(() {
          _current = index;
          _step = kind == 'move' ? step : null;
        });
      }
      _say(kind == 'move' ? _stepText[step] ?? 'Follow the arrow.' : 'Look straight ahead and hold still.');
      var held = <Uint8List>[];
      final started = DateTime.now();
      while (true) {
        if (_stopped || !mounted) throw _Stop('CANCELLED');
        final tick = DateTime.now();
        final frame = await _frame();
        var satisfied = false;
        if (frame != null) {
          try {
            final body = await widget.api.livenessGuide(challengeId: issued['challenge_id'] as String,
                nonce: issued['nonce'] as String, step: index, frame: frame, baseline: baseline, baselineExtra: extras);
            final instructions = [for (final code in (body['instructions'] as List? ?? const [])) code as String];
            final recovery = instructions.map((code) => _recovery[code]).whereType<String>().firstOrNull;
            if (body['face'] != 'OK') {
              held = [];
              _say(recovery ?? _faceText[body['face']] ?? _faceText['UNCLEAR']!);
            } else {
              final state = body['state'];
              satisfied = kind == 'baseline' ? state == null || state == 'CENTERED' : state == (kind == 'center' ? 'CENTERED' : 'DONE');
              if (satisfied) {
                _say(held.length + 1 >= hold ? 'Step confirmed.' : 'Movement detected. Hold still.', good: true);
              } else {
                _say(recovery ??
                    (state == 'WRONG_DIRECTION'
                        ? 'Wrong way. ${_stepText[step] ?? ''}'
                        : kind == 'move'
                            ? (DateTime.now().difference(started).inSeconds > 5 ? 'Keep the phone still and move only your head.' : 'Keep going, slowly.')
                            : 'Look straight ahead and hold still.'));
              }
            }
          } on ApiException catch (error) {
            if (error.status == 409 || error.status == 404) throw _Stop('CLOSED');
            if (error.status != 0 && error.status != 429 && error.status < 500) throw _Stop('ERROR', error.message);
            _say('The connection is slow. Keep still…');
          }
        }
        if (satisfied) {
          held.add(frame!);
          if (held.length >= hold) return held;
        } else {
          held = [];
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
        if (index < steps.length - 1) await follow(0, 'center');
      }
    } on _Stop catch (stop) {
      if (!mounted) return;
      setState(() {
        _running = false;
        _step = null;
        _tips = stop.reason == 'TIMEOUT'
            ? const ['Keep the phone still at eye level and move only your head.', 'Keep your whole face inside the oval.', 'Find even light.']
            : const [];
      });
      _say(switch (stop.reason) {
        'CLOSED' => 'Time ran out for this check. Press Start to try again.',
        'TIMEOUT' => 'That step was not detected. Press Start to try again.',
        'ERROR' => stop.message ?? 'Something went wrong. Try again.',
        _ => '',
      });
      return;
    }

    setState(() => _step = null);
    _say('All steps done. Checking…', good: true);
    try {
      final result = await widget.api.submitLiveness(challengeId: issued['challenge_id'] as String,
          nonce: issued['nonce'] as String, frames: frames, steps: frameSteps);
      if (!mounted) return;
      final retry = result['retry_allowed'] == true && result['status'] == 'LIVENESS_REQUIRED';
      if (retry) {
        setState(() {
          _running = false;
          _tips = [for (final code in (result['instructions'] as List? ?? const [])) adviceFor(code as String)];
        });
        _say('Not confirmed. ${result['attempts_remaining']} attempts left. Press Start to try again.');
      } else {
        _say('Liveness check complete.', good: true);
        await Future<void>.delayed(const Duration(milliseconds: 700));
        widget.onFinished();
      }
    } on ApiException catch (error) {
      if (!mounted) return;
      setState(() => _running = false);
      _say(error.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme, text = Theme.of(context).textTheme;
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Text('Liveness check', style: text.headlineSmall),
        const SizedBox(height: 6),
        Text('A few slow head movements show that you are present.', style: text.bodyMedium?.copyWith(color: scheme.onSurfaceVariant)),
        const SizedBox(height: 14),
        Expanded(
          child: CameraPane(
            key: _camera,
            lens: CameraLensDirection.front,
            preset: ResolutionPreset.medium,
            shape: FrameShape.oval,
            ringColor: _good ? const Color(0xFF34A853) : null,
            overlay: _step != null && _arrow[_step] != null
                ? Align(
                    alignment: const Alignment(0, .78),
                    child: CircleAvatar(radius: 28, backgroundColor: scheme.primary, child: Icon(_arrow[_step], color: Colors.white, size: 34)),
                  )
                : null,
          ),
        ),
        const SizedBox(height: 12),
        if (_total > 0)
          Row(mainAxisAlignment: MainAxisAlignment.center, children: [
            for (var i = 0; i < _total; i++)
              Container(
                width: 10,
                height: 10,
                margin: const EdgeInsets.symmetric(horizontal: 4),
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: i < _current ? const Color(0xFF34A853) : i == _current && _running ? scheme.primary : scheme.outlineVariant,
                ),
              ),
          ]),
        const SizedBox(height: 10),
        Text(_coach, textAlign: TextAlign.center, style: text.titleSmall?.copyWith(color: _good ? const Color(0xFF1E8E3E) : null)),
        for (final tip in _tips)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text('• $tip', textAlign: TextAlign.center, style: TextStyle(color: scheme.onSurfaceVariant)),
          ),
        const SizedBox(height: 14),
        FilledButton(
          onPressed: _running ? null : _run,
          child: _running ? const Text('Follow the instructions…') : const Text("Start — I'm ready"),
        ),
      ]),
    );
  }
}
