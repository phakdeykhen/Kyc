import 'dart:async';

import 'package:flutter/material.dart';

import '../api/api_error.dart';
import '../app_state.dart';
import '../theme.dart';

/// The run's outcome, as the partner's backend would read it. Polls while the engines decide.
class ResultScreen extends StatefulWidget {
  const ResultScreen({super.key, required this.state, required this.runId});
  final AppState state;
  final String runId;

  @override
  State<ResultScreen> createState() => _ResultScreenState();
}

class _ResultScreenState extends State<ResultScreen> {
  Map<String, dynamic>? _run;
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
    try {
      final run = await widget.state.api.run(widget.runId);
      if (!mounted) return;
      setState(() {
        _run = run;
        _error = null;
      });
      if (run['status'] == 'IN_PROGRESS' && _polls++ < 90) _timer = Timer(const Duration(seconds: 2), _load);
    } on ApiException catch (error) {
      if (mounted) setState(() => _error = error.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    final run = _run;
    return Scaffold(
      appBar: AppBar(title: Text(run?['label'] as String? ?? 'Result')),
      body: run == null
          ? Center(child: _error == null ? const CircularProgressIndicator() : Text(_error!))
          : RefreshIndicator(onRefresh: _load, child: _details(run)),
    );
  }

  Widget _details(Map<String, dynamic> run) {
    final text = Theme.of(context).textTheme, scheme = Theme.of(context).colorScheme;
    final result = Map<String, dynamic>.from(run['result'] as Map? ?? const {});
    final decision = run['decision'] as String?;
    final inProgress = run['status'] == 'IN_PROGRESS';
    final checks = Map<String, dynamic>.from(result['checks'] as Map? ?? const {});
    final face = result['face_match'] as Map?;
    final mrz = result['mrz'] as Map?;
    final document = result['document'] as Map?;
    final finalDecision = result['decision'] as Map?;
    final signals = result['fraud_signals'] as List? ?? const [];

    final (icon, color, headline) = switch (decision) {
      'PASS' => (Icons.verified, const Color(0xFF1E8E3E), 'Passed'),
      'FAIL' => (Icons.cancel, const Color(0xFFD93025), 'Failed'),
      'REVIEW' => (Icons.manage_search, const Color(0xFFE37400), 'Needs review'),
      _ => inProgress ? (Icons.hourglass_top, brandBlue, 'Checking…') : (Icons.error_outline, const Color(0xFFD93025), humanize(run['error_code'] as String? ?? 'Not completed')),
    };

    return ListView(padding: const EdgeInsets.all(16), children: [
      Card(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(children: [
            Icon(icon, size: 64, color: color),
            const SizedBox(height: 10),
            Text(headline, style: text.headlineSmall?.copyWith(color: color, fontWeight: FontWeight.w700)),
            if (inProgress) ...[const SizedBox(height: 12), const LinearProgressIndicator()],
            const SizedBox(height: 8),
            Text('Session ${result['session_status'] != null ? humanize(result['session_status'] as String) : ''}',
                style: TextStyle(color: scheme.onSurfaceVariant)),
          ]),
        ),
      ),
      const SizedBox(height: 12),
      if (checks.isNotEmpty) _Section('Checks', [for (final entry in checks.entries) _Row(humanize(entry.key), chip: '${entry.value}')]),
      if (face != null)
        _Section('Face match', [
          _Row('Result', chip: '${face['result']}'),
          if (face['score'] != null) _Row('Score', value: (face['score'] as num).toStringAsFixed(3)),
          if (face['model'] != null) _Row('Model', value: '${face['model']}'),
        ]),
      if (document != null)
        _Section('Document', [
          _Row('Type', value: humanize('${document['type']}')),
          _Row('Country', value: '${document['country'] ?? '—'}'),
          if (document['expiry_status'] != null) _Row('Expiry', chip: '${document['expiry_status']}'),
        ]),
      if (mrz != null)
        _Section('MRZ', [
          _Row('Format', value: '${mrz['format'] ?? '—'}'),
          _Row('Valid', chip: mrz['mrz_valid'] == true ? 'PASS' : 'FAIL'),
          _Row('Check digits', chip: mrz['check_digits_valid'] == true ? 'PASS' : 'FAIL'),
        ]),
      if (finalDecision != null)
        _Section('Risk decision', [
          _Row('Result', chip: '${finalDecision['result']}'),
          for (final code in (finalDecision['reason_codes'] as List? ?? const [])) _Row(humanize('$code')),
        ]),
      if (signals.isNotEmpty)
        _Section('Fraud signals', [for (final item in signals) _Row(humanize('${(item as Map)['signal']}'), chip: '${item['severity']}')]),
      const SizedBox(height: 8),
      Text('Run ${run['id']}', textAlign: TextAlign.center, style: text.bodySmall?.copyWith(color: scheme.onSurfaceVariant)),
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
        if (chip != null) StatusChip(chip!) else if (value != null) Text(value!, style: const TextStyle(fontWeight: FontWeight.w600)),
      ]),
    );
  }
}
