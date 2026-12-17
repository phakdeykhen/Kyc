import 'dart:async';

import 'package:flutter/material.dart';

import '../api/api_error.dart';
import '../api/capture_api.dart';
import '../app_state.dart';
import '../widgets/liveness_step.dart';
import '../widgets/photo_step.dart';
import 'result_screen.dart';

const _sideNames = {'DATA_PAGE': 'Photo page', 'FRONT': 'Front side', 'BACK': 'Back side'};
const _finished = {'PROCESSING', 'MANUAL_REVIEW', 'VERIFIED', 'REJECTED', 'EXPIRED'};

bool _isPassport(String type) => type.contains('PASSPORT');

/// Runs one sandbox session the way a partner's app would: consent, document sides, selfie and
/// liveness, each driven by the session status the server reports.
class FlowScreen extends StatefulWidget {
  const FlowScreen({super.key, required this.state, required this.label, required this.capture, required this.documentType});

  final AppState state;
  final String label;
  final CaptureApi capture;
  final String documentType;

  @override
  State<FlowScreen> createState() => _FlowScreenState();
}

class _FlowScreenState extends State<FlowScreen> {
  Map<String, dynamic>? _session;
  bool _consented = false;
  bool _documentConsent = false;
  bool _biometricConsent = false;
  bool _savingConsent = false;
  String? _error;
  Timer? _poll;
  int _stepKey = 0;
  // Sides as the last upload answer reported them (GET /v1/kyc/{id} does not include them).
  Map<String, String> _sides = {};
  String? _lastStatus;

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  @override
  void dispose() {
    _poll?.cancel();
    super.dispose();
  }

  /// Calls the capture API, renewing the client token once if it has expired.
  Future<T> _withToken<T>(Future<T> Function() call) async {
    try {
      return await call();
    } on ApiException catch (error) {
      if (error.status != 401) rethrow;
      widget.capture.token = await widget.state.api!.clientToken(widget.capture.sessionId);
      return call();
    }
  }

  Future<void> _refresh() async {
    _poll?.cancel();
    try {
      final session = await _withToken(widget.capture.session);
      if (!mounted) return;
      final status = session['status'] as String;
      // After processing asks for new photos, every side is needed again.
      if (_lastStatus == 'DOCUMENT_PROCESSING' && status == 'DOCUMENT_REQUIRED') _sides = {};
      _lastStatus = status;
      setState(() {
        _session = session;
        _error = null;
        _stepKey++;
      });
      if (_finished.contains(status)) {
        _showResult();
      } else if (status == 'DOCUMENT_PROCESSING') {
        _poll = Timer(const Duration(seconds: 2), _refresh);
      }
    } on ApiException catch (error) {
      if (mounted) setState(() => _error = error.message);
    }
  }

  void _showResult() {
    Navigator.of(context).pushReplacement(MaterialPageRoute(builder: (_) => ResultScreen(state: widget.state, sessionId: widget.capture.sessionId, label: widget.label)));
  }

  Future<void> _consent() async {
    setState(() => _savingConsent = true);
    try {
      // Document consent is recorded once, before the first upload; a resumed run may be past it.
      final status = _session?['status'];
      if (status == 'CREATED' || status == 'DOCUMENT_REQUIRED') await _withToken(widget.capture.consentToDocuments);
      if (mounted) setState(() => _consented = true);
    } on ApiException catch (error) {
      if (mounted) setState(() => _error = error.message);
    } finally {
      if (mounted) setState(() => _savingConsent = false);
    }
  }

  /// The next side still needed, from the server's document_capture (or the document type).
  String? _nextSide() {
    final capture = _session?['document_capture'] as Map?;
    final required = [for (final side in (capture?['required_sides'] as List? ?? const [])) side as String];
    final sides = <String, dynamic>{..._sides, ...Map<String, dynamic>.from(capture?['sides'] as Map? ?? const {})};
    final order = required.isNotEmpty
        ? required
        : _sides.isNotEmpty
            ? _sides.keys.toList()
            : (_isPassport(widget.documentType) ? ['DATA_PAGE'] : ['FRONT', 'BACK']);
    for (final side in order) {
      if (sides[side] != 'ACCEPTED') return side;
    }
    return null;
  }

  Widget _body() {
    final session = _session;
    if (session == null) {
      return Center(child: _error == null ? const CircularProgressIndicator() : _Problem(_error!, onRetry: _refresh));
    }
    if (!_consented) return _consentView();
    final status = session['status'] as String;
    switch (status) {
      case 'CREATED':
      case 'DOCUMENT_REQUIRED':
        final side = _nextSide();
        if (side == null) return _waiting('Checking your document…');
        final capture = session['document_capture'] as Map?;
        final recapture = capture?['state'] == 'RECAPTURE';
        final passport = _isPassport(widget.documentType);
        return PhotoStep(
          key: ValueKey('doc-$side-$_stepKey'),
          title: _sideNames[side] ?? side,
          hint: passport
              ? 'Place the passport photo page inside the frame, with all four corners visible.'
              : 'Place the ${side == 'BACK' ? 'back' : 'front'} of the card inside the frame. The photo is taken automatically.',
          selfie: false,
          passport: passport,
          notice: recapture
              ? ['New photos are needed.', for (final code in (capture?['instructions'] as List? ?? const [])) adviceFor(code as String)]
              : null,
          upload: (jpeg) async {
            final answer = await _withToken(() => widget.capture.uploadDocument(side, jpeg));
            final reported = answer['sides'];
            if (reported is Map) _sides = {for (final entry in reported.entries) '${entry.key}': '${entry.value}'};
            return answer;
          },
          guide: (jpeg) => _withToken(() => widget.capture.documentGuide(side, jpeg)),
          onAccepted: _refresh,
        );
      case 'DOCUMENT_PROCESSING':
        return _waiting('Reading your document…');
      case 'SELFIE_REQUIRED':
        return PhotoStep(
          key: ValueKey('selfie-$_stepKey'),
          title: 'Selfie',
          hint: "Hold the phone at eye level, about an arm's length away, and keep your face inside the oval.",
          selfie: true,
          passport: false,
          upload: (jpeg) => _withToken(() => widget.capture.uploadSelfie(jpeg)),
          onAccepted: _refresh,
        );
      case 'LIVENESS_REQUIRED':
        return LivenessStep(key: ValueKey('live-$_stepKey'), api: widget.capture, onFinished: _refresh);
      case 'NFC_REQUIRED':
        return const _Problem('This workflow needs an NFC chip read, which the simulator does not do.');
      default:
        return _waiting('Finishing…');
    }
  }

  Widget _waiting(String text) => Center(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          const CircularProgressIndicator(),
          const SizedBox(height: 16),
          Text(text, style: Theme.of(context).textTheme.titleMedium),
        ]),
      );

  Widget _consentView() {
    final text = Theme.of(context).textTheme, scheme = Theme.of(context).colorScheme;
    return ListView(padding: const EdgeInsets.all(20), children: [
      Icon(Icons.badge_outlined, size: 56, color: scheme.primary),
      const SizedBox(height: 16),
      Text('Verify your identity', style: text.headlineSmall),
      const SizedBox(height: 8),
      Text("You'll photograph your ID document, take a selfie and do a short head-movement check. It takes about two minutes.",
          style: text.bodyLarge?.copyWith(color: scheme.onSurfaceVariant)),
      const SizedBox(height: 20),
      for (final (icon, label) in [
        (Icons.credit_card, 'Your ID document'),
        (Icons.wb_sunny_outlined, 'Good, even light'),
        (Icons.face_outlined, 'Nothing covering your face'),
      ])
        ListTile(contentPadding: EdgeInsets.zero, leading: Icon(icon), title: Text(label)),
      const SizedBox(height: 8),
      _Tick(
        value: _documentConsent,
        onChanged: (value) => setState(() => _documentConsent = value),
        text: 'I agree that my identity document is processed to verify who I am.',
      ),
      _Tick(
        value: _biometricConsent,
        onChanged: (value) => setState(() => _biometricConsent = value),
        text: 'I agree that my selfie and face movements are processed to match me to the document and check that I am present.',
      ),
      if (_error != null) Padding(padding: const EdgeInsets.only(top: 8), child: Text(_error!, style: TextStyle(color: scheme.error))),
      const SizedBox(height: 20),
      FilledButton(
        onPressed: _documentConsent && _biometricConsent && !_savingConsent ? _consent : null,
        child: _savingConsent ? const SizedBox(width: 22, height: 22, child: CircularProgressIndicator(strokeWidth: 2.5)) : const Text('Continue'),
      ),
    ]);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: Text(widget.label),
        actions: [IconButton(tooltip: 'Refresh', onPressed: _refresh, icon: const Icon(Icons.refresh))],
      ),
      body: SafeArea(child: _body()),
    );
  }
}

class _Tick extends StatelessWidget {
  const _Tick({required this.value, required this.onChanged, required this.text});
  final bool value;
  final ValueChanged<bool> onChanged;
  final String text;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Material(
        color: Theme.of(context).colorScheme.surfaceContainerHighest.withValues(alpha: .5),
        borderRadius: BorderRadius.circular(16),
        child: CheckboxListTile(
          value: value,
          onChanged: (next) => onChanged(next ?? false),
          controlAffinity: ListTileControlAffinity.leading,
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
          title: Text(text),
        ),
      ),
    );
  }
}

class _Problem extends StatelessWidget {
  const _Problem(this.message, {this.onRetry});
  final String message;
  final VoidCallback? onRetry;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.all(24),
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        Icon(Icons.error_outline, size: 48, color: Theme.of(context).colorScheme.error),
        const SizedBox(height: 12),
        Text(message, textAlign: TextAlign.center),
        if (onRetry != null) ...[const SizedBox(height: 16), OutlinedButton(onPressed: onRetry, child: const Text('Try again'))],
      ]),
    );
  }
}
