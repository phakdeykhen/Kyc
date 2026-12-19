import 'dart:async';

import 'package:flutter/material.dart';

import '../api/api_error.dart';
import '../app_state.dart';
import '../sdk/sdk_art.dart';
import '../sdk/sdk_screens.dart';
import '../sdk/sdk_shell.dart';
import '../sdk/sdk_style.dart';
import '../theme.dart';

/// The session result, read the way the partner's backend reads it (GET /v1/kyc/{id}/result).
/// Polls while the engines decide.
class ResultScreen extends StatefulWidget {
  const ResultScreen({super.key, required this.state, required this.sessionId, required this.label});
  final AppState state;
  final String sessionId;
  final String label;

  @override
  State<ResultScreen> createState() => _ResultScreenState();
}

class _ResultScreenState extends State<ResultScreen> {
  Map<String, dynamic>? _result;
  String? _error;
  Timer? _timer;
  int _polls = 0;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  Future<void> _load() async {
    _timer?.cancel();
    try {
      final result = await widget.state.api!.result(widget.sessionId);
      if (!mounted) return;
      setState(() {
        _result = result;
        _error = null;
      });
      if (result['final_result'] == 'IN_PROGRESS' && _polls++ < 90) _timer = Timer(const Duration(seconds: 2), _load);
    } on ApiException catch (error) {
      if (mounted) setState(() => _error = error.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    final result = _result;
    final Widget child;
    if (result == null) {
      child = _error == null
          ? const Center(child: SizedBox(width: 22, height: 22, child: CircularProgressIndicator(strokeWidth: 2.4, color: Sdk.muted)))
          : Padding(padding: const EdgeInsets.all(20), child: Align(alignment: Alignment.topCenter, child: SdkError(_error!, onRetry: _load)));
    } else if (result['final_result'] == 'IN_PROGRESS') {
      child = SdkProcessing(readingDocument: false, onRefresh: _load);
    } else {
      child = _details(result);
    }
    return SdkShell(partnerName: widget.state.organizationName, onClose: () => Navigator.of(context).maybePop(), child: child);
  }

  Widget _details(Map<String, dynamic> result) {
    final finalResult = result['final_result'] as String? ?? 'IN_PROGRESS';
    final checks = [for (final item in (result['check_results'] as List? ?? const [])) Map<String, dynamic>.from(item as Map)];
    final simpleChecks = Map<String, dynamic>.from(result['checks'] as Map? ?? const {});
    final identity = result['identity'] as Map?;
    final face = result['face_comparison'] as Map?;
    final mrz = result['mrz'] as Map?;
    final document = result['document'] as Map?;
    final decision = result['decision'] as Map?;
    final signals = result['fraud_signals'] as List? ?? const [];
    final message = result['end_user_message'] as String?;

    // The person's view, worded as on the web result page; the partner details follow below.
    final (tone, title, text) = switch (finalResult) {
      'VERIFIED' => (ResultTone.ok, 'Identity verified', 'You are done. You can close this page.'),
      'MANUAL_REVIEW' => (ResultTone.neutral, 'Your details are being reviewed',
          'A member of staff will check your verification. The service that sent you will be told the result.'),
      'REJECTED' => (ResultTone.warn, 'We could not verify your identity', 'Contact the service that sent you if you think this is a mistake.'),
      'EXPIRED' => (ResultTone.warn, 'This verification expired', 'It was not completed in time. Ask the service that sent you for a new link.'),
      _ => (ResultTone.warn, 'Something went wrong', 'The verification could not be completed.'),
    };

    return SdkSheet(
      screenKey: 'result-$finalResult',
      footer: SdkButton(
        label: SdkLangScope.textOf(context).done,
        trailing: Icons.arrow_forward_rounded,
        onPressed: () => Navigator.of(context).maybePop(),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          ResultMark(tone: tone),
          const SizedBox(height: 24),
          Text(title, textAlign: TextAlign.center, style: Sdk.h1),
          const SizedBox(height: 10),
          Text(message ?? text, textAlign: TextAlign.center, style: Sdk.lead),
          const SizedBox(height: 10),
          Center(child: StatusChip(finalResult)),
          const SizedBox(height: 28),
          const Text('Partner view (GET /v1/kyc/{id}/result)',
              style: TextStyle(fontSize: 12, letterSpacing: .4, color: Sdk.muted, fontWeight: FontWeight.w600)),
          const SizedBox(height: 10),
          if (identity != null && identity.values.any((value) => value != null))
            _Section('Identity${result['identity_masked'] == true ? ' (masked)' : ''}', [
              for (final entry in identity.entries)
                if (entry.value != null) _Row(humanize(entry.key), value: '${entry.value}'),
            ]),
          if (checks.isNotEmpty)
            _Section('Checks', [for (final item in checks) _Row(humanize('${item['check_name']}'), chip: '${item['status']}')])
          else if (simpleChecks.isNotEmpty)
            _Section('Checks', [for (final entry in simpleChecks.entries) _Row(humanize(entry.key), chip: '${entry.value}')]),
          if (face != null)
            _Section('Face match', [
              _Row('Result', chip: '${face['result']}'),
              if (face['score'] != null) _Row('Score', value: (face['score'] as num).toStringAsFixed(3)),
            ]),
          if (document != null)
            _Section('Document', [
              for (final entry in document.entries)
                if (entry.value is String || entry.value is num) _Row(humanize(entry.key), value: '${entry.value}'),
            ]),
          if (mrz != null)
            _Section('MRZ', [
              if (mrz['format'] != null) _Row('Format', value: '${mrz['format']}'),
              if (mrz['mrz_valid'] != null) _Row('Valid', chip: mrz['mrz_valid'] == true ? 'PASS' : 'FAIL'),
            ]),
          if (decision != null)
            _Section('Risk decision', [
              _Row('Result', chip: '${decision['result']}'),
              for (final code in (decision['reason_codes'] as List? ?? const [])) _Row(humanize('$code')),
            ]),
          if (signals.isNotEmpty)
            _Section('Fraud signals', [for (final item in signals) _Row(humanize('${(item as Map)['signal']}'), chip: '${item['severity']}')]),
          const SizedBox(height: 4),
          SelectableText('Session ${widget.sessionId}', textAlign: TextAlign.center, style: const TextStyle(fontSize: 12, color: Sdk.faint)),
        ]),
    );
  }
}

class _Section extends StatelessWidget {
  const _Section(this.title, this.rows);
  final String title;
  final List<Widget> rows;

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.fromLTRB(16, 14, 16, 4),
      decoration: BoxDecoration(color: Sdk.field, border: Border.all(color: Sdk.rim), borderRadius: BorderRadius.circular(16)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text(title, style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600, color: Sdk.ink)),
        const SizedBox(height: 10),
        ...rows,
      ]),
    );
  }
}

class _Row extends StatelessWidget {
  const _Row(this.label, {this.value, this.chip});
  final String label;
  final String? value;
  final String? chip;

  static const _labelStyle = TextStyle(fontSize: 14, color: Sdk.soft);
  static const _valueStyle = TextStyle(fontSize: 14, height: 1.45, fontWeight: FontWeight.w600, color: Sdk.ink);

  @override
  Widget build(BuildContext context) {
    final text = value;
    // Long values (an address, a place of birth) get their own full-width line under the label,
    // instead of wrapping into a narrow right-hand column.
    if (chip == null && text != null && text.characters.length > 18) {
      return Padding(
        padding: const EdgeInsets.only(bottom: 12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(label, style: _labelStyle),
          const SizedBox(height: 3),
          Text(text, style: _valueStyle),
        ]),
      );
    }
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Expanded(child: Text(label, style: _labelStyle)),
        const SizedBox(width: 12),
        if (chip != null)
          StatusChip(chip!)
        else if (text != null)
          Flexible(child: Text(text, textAlign: TextAlign.end, style: _valueStyle)),
      ]),
    );
  }
}
