import 'dart:async';

import 'package:flutter/material.dart';

import '../api/api_error.dart';
import '../api/capture_api.dart';
import '../app_state.dart';
import '../countries.dart';
import '../sdk/sdk_shell.dart';
import '../sdk/sdk_screens.dart';
import '../sdk/sdk_style.dart';
import '../theme.dart';
import '../widgets/liveness_step.dart';
import '../widgets/photo_step.dart';
import 'home_screen.dart' show documentLabels;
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
  // Intros shown once before the first camera of each kind, as on the web.
  bool _introDocument = false;
  bool _introFace = false;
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
    setState(() {
      _savingConsent = true;
      _error = null;
    });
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

  /// The steps after consent, as the web shows them in its step bar.
  List<String> _steps(String level) => [
        'document',
        if (level != 'DOCUMENT_ONLY') 'selfie',
        if (level == 'DOCUMENT_FACE_LIVENESS' || level == 'DOCUMENT_FACE_LIVENESS_NFC') 'liveness',
        if (level == 'DOCUMENT_FACE_LIVENESS_NFC') 'nfc',
        'decision',
      ];

  static const _stepOf = {
    'CREATED': 'document',
    'DOCUMENT_REQUIRED': 'document',
    'DOCUMENT_PROCESSING': 'document',
    'SELFIE_REQUIRED': 'selfie',
    'LIVENESS_REQUIRED': 'liveness',
    'NFC_REQUIRED': 'nfc',
    'PROCESSING': 'decision',
  };

  List<ProgressState>? _progress() {
    final session = _session;
    if (session == null) return null;
    final status = session['status'] as String;
    final steps = _steps('${session['verification_level']}');
    // The consent screen is step one; the capture steps follow.
    final position = !_consented ? 0 : steps.indexOf(_stepOf[status] ?? 'document').clamp(0, steps.length - 1) + 1;
    return [
      for (var i = 0; i <= steps.length; i++) i < position ? ProgressState.done : i == position ? ProgressState.active : ProgressState.todo,
    ];
  }

  String get _documentLabel => documentLabels[widget.documentType] ?? humanize(widget.documentType);

  int get _sideCount {
    final capture = _session?['document_capture'] as Map?;
    final required = capture?['required_sides'] as List?;
    if (required != null && required.isNotEmpty) return required.length;
    return _isPassport(widget.documentType) ? 1 : 2;
  }

  Widget _screen() {
    final session = _session;
    if (session == null) {
      if (_error != null) {
        return Padding(padding: const EdgeInsets.all(20), child: Align(alignment: Alignment.topCenter, child: SdkError(_error!, onRetry: _refresh)));
      }
      return const Center(
        child: Row(mainAxisSize: MainAxisSize.min, children: [
          SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2.2, color: Sdk.muted)),
          SizedBox(width: 10),
          Text('Loading your verification…', style: TextStyle(fontSize: 14, color: Sdk.muted)),
        ]),
      );
    }
    final status = session['status'] as String;
    final docStatus = status == 'CREATED' || status == 'DOCUMENT_REQUIRED';
    if (!_consented) {
      final country = '${session['country'] ?? ''}'.toUpperCase();
      return SdkWelcome(
        countryFlag: country.length == 2 ? flag(country) : '',
        countryName: countries[country] ?? (country.isEmpty ? '—' : country),
        documentLabel: _documentLabel,
        includesFace: session['verification_level'] != 'DOCUMENT_ONLY',
        busy: _savingConsent,
        error: _error,
        onAgree: _consent,
      );
    }
    final recapture = (session['document_capture'] as Map?)?['state'] == 'RECAPTURE';
    if (docStatus && !_introDocument && !recapture) {
      return SdkIntro.document(documentLabel: _documentLabel, sideCount: _sideCount, onContinue: () => setState(() => _introDocument = true));
    }
    if (status == 'SELFIE_REQUIRED' && !_introFace) {
      return SdkIntro.face(onContinue: () => setState(() => _introFace = true));
    }
    if (status == 'DOCUMENT_PROCESSING' || status == 'PROCESSING') {
      return SdkProcessing(key: ValueKey(status), readingDocument: status == 'DOCUMENT_PROCESSING', onRefresh: _refresh);
    }
    if (docStatus && _nextSide() == null) {
      return SdkProcessing(key: const ValueKey('DOCUMENT_PROCESSING'), readingDocument: true, onRefresh: _refresh);
    }
    return SdkEnter(
      key: ValueKey('stage-$status'),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        if (_error != null) Padding(padding: const EdgeInsets.fromLTRB(16, 16, 16, 0), child: SdkError(_error!, onRetry: _refresh)),
        const SizedBox(height: 22),
        Expanded(child: _stage(session, status)),
      ]),
    );
  }

  Widget _stage(Map<String, dynamic> session, String status) {
    switch (status) {
      case 'CREATED':
      case 'DOCUMENT_REQUIRED':
        final side = _nextSide()!;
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
        return SdkProcessing(key: ValueKey(status), readingDocument: false, onRefresh: _refresh);
    }
  }

  @override
  Widget build(BuildContext context) {
    return SdkShell(
      partnerName: widget.state.organizationName,
      progress: _progress(),
      onClose: () => Navigator.of(context).maybePop(),
      child: _screen(),
    );
  }
}

class _Problem extends StatelessWidget {
  const _Problem(this.message);
  final String message;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.all(24),
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        Icon(Icons.error_outline, size: 48, color: Theme.of(context).colorScheme.error),
        const SizedBox(height: 12),
        Text(message, textAlign: TextAlign.center),
      ]),
    );
  }
}
