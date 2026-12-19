import 'dart:typed_data';

import 'package:camera/camera.dart';
import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';

import '../api/api_error.dart';
import '../theme.dart';
import 'camera_pane.dart';
import 'face_scan_ring.dart';

/// Advice for the instruction codes the capture API returns.
const instructionText = {
  'MOVE_CLOSER': 'Move closer so it fills the frame.',
  'MOVE_BACK': 'Move back so all of it fits inside the frame.',
  'HOLD_STILL': 'Hold still for a sharp photo.',
  'MORE_LIGHT': 'Find brighter light.',
  'REDUCE_LIGHT': 'Avoid direct bright light.',
  'REDUCE_GLARE': 'Tilt slightly to remove glare.',
  'AVOID_GLARE': 'Tilt slightly to remove glare.',
  'EVEN_LIGHTING': 'Use even light without shadows.',
  'SHOW_ALL_CORNERS': 'Show all four corners.',
  'CENTER_DOCUMENT': 'Center the document in the frame.',
  'CENTER_FACE': 'Center your face in the oval.',
  'FACE_CAMERA': 'Look straight at the camera.',
  'REMOVE_OBSTRUCTION': 'Remove anything covering your face.',
  'ONE_FACE_ONLY': 'Only your face should be in view.',
  'USE_ORIGINAL_DOCUMENT': 'Use the original document, not a copy or a screen.',
  'RETAKE': 'Please take the photo again.',
  'CAPTURE_FRONT': 'Show the front of the card, with your photo.',
  'CAPTURE_DATA_PAGE': 'Show the passport page with your photo.',
};

String adviceFor(String code) => instructionText[code] ?? humanize(code);

// Auto-capture timing: one guide check per interval; this many "ready" answers in a row upload the
// last frame; after a rejected photo, a pause so the person can adjust.
const _guideInterval = Duration(milliseconds: 700);
const _readyFrames = 2;
const _pauseAfterRetake = Duration(milliseconds: 2500);

/// One photo: a document side (back camera, card frame) or the selfie (front camera, oval).
/// [upload] sends the JPEG and returns the API answer; ACCEPTED calls [onAccepted].
/// With [guide], frames go to the server's document guide and the photo is taken automatically
/// once a whole card is in view, sharp and big enough; the shutter and Upload still work.
class PhotoStep extends StatefulWidget {
  const PhotoStep({super.key, required this.title, required this.hint, required this.selfie, required this.passport,
      required this.upload, required this.onAccepted, this.notice, this.guide});

  final String title;
  final String hint;
  final bool selfie;
  final bool passport;
  final List<String>? notice;
  final Future<Map<String, dynamic>> Function(Uint8List jpeg) upload;
  final Future<Map<String, dynamic>> Function(Uint8List jpeg)? guide;
  final VoidCallback onAccepted;

  @override
  State<PhotoStep> createState() => _PhotoStepState();
}

class _PhotoStepState extends State<PhotoStep> {
  final _camera = GlobalKey<CameraPaneState>();
  bool _busy = false;
  bool _accepted = false;
  String? _message;
  List<String> _advice = const [];

  String? _live;
  bool _ready = false;
  int _run = 0;

  @override
  void initState() {
    super.initState();
    _advice = widget.notice ?? const [];
    if (widget.guide != null) _autoCapture();
  }

  @override
  void dispose() {
    _run++;  // stops the auto-capture loop
    super.dispose();
  }

  Future<void> _autoCapture() async {
    final run = ++_run;
    var streak = 0;
    bool alive() => mounted && run == _run && !_accepted;
    while (alive()) {
      final tick = DateTime.now();
      final pane = _camera.currentState;
      if (!_busy && pane != null && pane.ready) {
        try {
          final bytes = await pane.capture();
          if (bytes != null && alive() && !_busy) {
            final frame = Uint8List.fromList(bytes);
            final body = await widget.guide!(frame);
            if (!alive() || _busy) {
              streak = 0;
            } else {
              final ready = body['ready'] == true;
              final codes = [for (final code in (body['instructions'] as List? ?? const [])) code as String];
              streak = ready ? streak + 1 : 0;
              setState(() {
                _ready = ready;
                _advice = const [];
                _live = ready
                    ? 'Hold still…'
                    : body['detected'] != true
                        ? 'Fit the whole card inside the frame.'
                        : codes.isEmpty ? 'Fit the whole card inside the frame.' : adviceFor(codes.first);
              });
              if (streak >= _readyFrames) {
                streak = 0;
                // The frame the guide just judged is a full-resolution photo: send it as the capture.
                await _send(frame);
                if (alive()) await Future<void>.delayed(_pauseAfterRetake);
              }
            }
          }
        } on ApiException catch (error) {
          // Capture closed, consent missing or rate-limited: stop; the shutter still works.
          if (error.status == 409 || error.status == 422 || error.status == 429) break;
          streak = 0;
        } on CameraException {
          streak = 0;
        }
      }
      final wait = _guideInterval - DateTime.now().difference(tick);
      await Future<void>.delayed(wait > Duration.zero ? wait : Duration.zero);
    }
  }

  Future<void> _send(Uint8List? bytes) async {
    if (bytes == null || _busy) return;
    setState(() {
      _busy = true;
      _live = null;
      _ready = false;
      _message = widget.selfie ? 'Checking your selfie…' : 'Checking quality…';
      _advice = const [];
    });
    try {
      final answer = await widget.upload(bytes);
      if (!mounted) return;
      if (answer['capture_status'] == 'ACCEPTED') {
        setState(() {
          _accepted = true;
          _message = widget.selfie ? 'Selfie accepted' : 'Photo accepted';
        });
        await Future<void>.delayed(const Duration(milliseconds: 900));
        widget.onAccepted();
      } else {
        final left = answer['attempts_remaining'];
        setState(() {
          _message = 'Please take the photo again${left is int ? ' ($left attempts left)' : ''}.';
          _advice = [for (final code in (answer['instructions'] as List? ?? const [])) adviceFor(code as String)];
        });
      }
    } on ApiException catch (error) {
      if (mounted) setState(() => _message = error.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _shoot() async {
    var bytes = await _camera.currentState?.capture();
    // The auto-capture loop may be taking a frame right now.
    for (var i = 0; bytes == null && i < 5 && (_camera.currentState?.ready ?? false); i++) {
      await Future<void>.delayed(const Duration(milliseconds: 200));
      bytes = await _camera.currentState?.capture();
    }
    if (bytes == null) {
      setState(() => _message = 'The camera is not ready. Upload a photo instead.');
      return;
    }
    await _send(Uint8List.fromList(bytes));
  }

  Future<void> _pick() async {
    final file = await ImagePicker().pickImage(source: ImageSource.gallery, maxWidth: 2400, imageQuality: 92);
    if (file != null) await _send(await file.readAsBytes());
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme, text = Theme.of(context).textTheme;
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Text(widget.title, textAlign: widget.selfie ? TextAlign.center : TextAlign.start,
            style: text.headlineSmall?.copyWith(fontWeight: FontWeight.w600)),
        const SizedBox(height: 6),
        Text(widget.hint, textAlign: widget.selfie ? TextAlign.center : TextAlign.start,
            style: text.bodyMedium?.copyWith(color: scheme.onSurfaceVariant)),
        const SizedBox(height: 14),
        Expanded(
          child: widget.selfie
              // The selfie uses the same round camera and tick ring as the face scan.
              ? FaceScanRing(
                  camera: CameraPane(key: _camera, lens: CameraLensDirection.front, preset: ResolutionPreset.high, shape: FrameShape.none),
                  scanning: !_busy && !_accepted,
                  complete: _accepted,
                  feedback: _accepted ? ScanFeedback.confirmed : ScanFeedback.active,
                  center: _busy && !_accepted
                      ? Container(
                          width: 64,
                          height: 64,
                          padding: const EdgeInsets.all(18),
                          decoration: const BoxDecoration(shape: BoxShape.circle, color: Color(0xB3FFFFFF)),
                          child: const CircularProgressIndicator(strokeWidth: 3),
                        )
                      : null,
                )
              : CameraPane(
                  key: _camera,
                  lens: CameraLensDirection.back,
                  preset: ResolutionPreset.veryHigh,
                  shape: widget.passport ? FrameShape.passport : FrameShape.card,
                  ringColor: _accepted || _ready ? const Color(0xFF34A853) : null,
                  overlay: _accepted
                      ? const Center(
                          child: CircleAvatar(radius: 36, backgroundColor: Color(0xFF34A853), child: Icon(Icons.check, color: Colors.white, size: 44)))
                      : null,
                ),
        ),
        const SizedBox(height: 12),
        if (!_busy && !_accepted && _live != null)
          Text(_live!, textAlign: TextAlign.center, style: text.titleSmall)
        else if (_message != null)
          Text(_message!, textAlign: TextAlign.center, style: text.titleSmall),
        for (final line in _advice)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text('• $line', textAlign: TextAlign.center, style: TextStyle(color: scheme.onSurfaceVariant)),
          ),
        const SizedBox(height: 12),
        Row(mainAxisAlignment: MainAxisAlignment.spaceEvenly, children: [
          _RoundButton(icon: Icons.photo_library_outlined, label: 'Upload', onTap: _busy || _accepted ? null : _pick),
          _Shutter(busy: _busy, onTap: _busy || _accepted ? null : _shoot),
          const SizedBox(width: 64),
        ]),
      ]),
    );
  }
}

class _Shutter extends StatelessWidget {
  const _Shutter({required this.busy, required this.onTap});
  final bool busy;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Semantics(
      button: true,
      label: 'Take photo',
      child: GestureDetector(
        onTap: onTap,
        child: Container(
          width: 76,
          height: 76,
          decoration: BoxDecoration(shape: BoxShape.circle, border: Border.all(color: scheme.primary, width: 4)),
          padding: const EdgeInsets.all(5),
          child: Container(
            decoration: BoxDecoration(shape: BoxShape.circle, color: onTap == null && !busy ? scheme.outline : scheme.primary),
            child: busy ? const Padding(padding: EdgeInsets.all(18), child: CircularProgressIndicator(color: Colors.white, strokeWidth: 3)) : null,
          ),
        ),
      ),
    );
  }
}

class _RoundButton extends StatelessWidget {
  const _RoundButton({required this.icon, required this.label, required this.onTap});
  final IconData icon;
  final String label;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      width: 64,
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        IconButton.filledTonal(onPressed: onTap, icon: Icon(icon)),
        Text(label, style: Theme.of(context).textTheme.labelSmall),
      ]),
    );
  }
}
