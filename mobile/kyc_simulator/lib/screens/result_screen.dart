import 'dart:async';

import 'package:flutter/material.dart';

import '../api/api_error.dart';
import '../app_state.dart';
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
    return Scaffold(
      appBar: AppBar(title: Text(widget.label)),
      body: result == null
          ? Center(child: _error == null ? const CircularProgressIndicator() : Padding(padding: const EdgeInsets.all(24), child: Text(_error!)))
          : RefreshIndicator(onRefresh: _load, child: _details(result)),
    );
  }

  Widget _details(Map<String, dynamic> result) {
    final text = Theme.of(context).textTheme, scheme = Theme.of(context).colorScheme;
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

    final (icon, color, headline) = switch (finalResult) {
      'VERIFIED' => (Icons.verified, const Color(0xFF1E8E3E), 'Verified'),
      'REJECTED' => (Icons.cancel, const Color(0xFFD93025), 'Rejected'),
      'MANUAL_REVIEW' => (Icons.manage_search, const Color(0xFFE37400), 'Manual review'),
      'EXPIRED' => (Icons.timer_off_outlined, const Color(0xFFD93025), 'Expired'),
      'TECHNICAL_ERROR' => (Icons.error_outline, const Color(0xFFD93025), 'Technical error'),
      _ => (Icons.hourglass_top, brandBlue, 'Checking…'),
    };

    return ListView(padding: const EdgeInsets.all(16), children: [
      Card(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(children: [
            Icon(icon, size: 64, color: color),
            const SizedBox(height: 10),
            Text(headline, style: text.headlineSmall?.copyWith(color: color, fontWeight: FontWeight.w700)),
            if (finalResult == 'IN_PROGRESS') ...[const SizedBox(height: 12), const LinearProgressIndicator()],
            if (message != null) ...[const SizedBox(height: 10), Text(message, textAlign: TextAlign.center)],
            const SizedBox(height: 8),
            Text('Status: ${humanize('${result['status']}')}', style: TextStyle(color: scheme.onSurfaceVariant)),
          ]),
        ),
      ),
      const SizedBox(height: 12),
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
        _Section('Document', [for (final entry in document.entries) if (entry.value is String || entry.value is num) _Row(humanize(entry.key), value: '${entry.value}')]),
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
      const SizedBox(height: 8),
      SelectableText('Session ${widget.sessionId}', textAlign: TextAlign.center, style: text.bodySmall?.copyWith(color: scheme.onSurfaceVariant)),
    ]);
  }
}

class _Section extends StatelessWidget {
  const _Section(this.title, this.rows);
  final String title;
  final List<Widget> rows;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: Card(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(20, 16, 20, 8),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(title, style: Theme.of(context).textTheme.titleMedium),
            const SizedBox(height: 8),
            ...rows,
          ]),
        ),
      ),
    );
  }
}

class _Row extends StatelessWidget {
  const _Row(this.label, {this.value, this.chip});
  final String label;
  final String? value;
  final String? chip;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Row(children: [
        Expanded(child: Text(label)),
        if (chip != null) StatusChip(chip!) else if (value != null) Flexible(child: Text(value!, textAlign: TextAlign.end, style: const TextStyle(fontWeight: FontWeight.w600))),
      ]),
    );
  }
}
