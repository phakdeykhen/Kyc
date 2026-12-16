import 'package:flutter/material.dart';

import '../api/capture_api.dart';
import '../app_state.dart';
import '../countries.dart';
import '../theme.dart';
import 'flow_screen.dart';
import 'result_screen.dart';

/// Verification levels a session can ask for.
const levels = [
  ('DOCUMENT_FACE_LIVENESS', 'Full KYC', 'Document, selfie and liveness', Icons.verified_user_outlined),
  ('DOCUMENT_FACE', 'Document + selfie', 'Face on the document matched to a selfie', Icons.face_retouching_natural),
  ('DOCUMENT_ONLY', 'Document only', 'OCR, MRZ and document checks', Icons.document_scanner_outlined),
];

const documentLabels = {
  'KH_NATIONAL_ID': 'Cambodian ID card',
  'KH_PASSPORT': 'Cambodian passport',
  'KH_NSSF': 'NSSF card',
  'PASSPORT': 'Passport',
  'NATIONAL_ID': 'National ID card',
  'RESIDENCE_CARD': 'Residence card',
  'DRIVING_LICENSE': 'Driving licence',
};

String levelLabel(String level) => levels.firstWhere((item) => item.$1 == level, orElse: () => (level, humanize(level), '', Icons.check)).$2;

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key, required this.state});
  final AppState state;

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  final _userId = TextEditingController(text: 'sim-user-001');
  String _level = 'DOCUMENT_FACE_LIVENESS';
  String _document = 'KH_NATIONAL_ID';
  String _country = 'KH';
  bool _starting = false;
  String? _error;

  Future<void> _start() async {
    setState(() {
      _starting = true;
      _error = null;
    });
    try {
      final api = widget.state.api!;
      // What the partner's backend does: create the session, then give the device a client token.
      final session = await api.createSession(userId: _userId.text.trim(), country: _country, documentType: _document, level: _level);
      final sessionId = session['session_id'] as String;
      final token = await api.clientToken(sessionId);
      await widget.state.remember(RunRecord(sessionId: sessionId, level: _level, documentType: _document, createdAt: DateTime.now()));
      if (!mounted) return;
      await _openFlow(sessionId, token, _document, _level);
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _starting = false);
    }
  }

  Future<void> _openFlow(String sessionId, String token, String documentType, String level) async {
    final api = widget.state.api!;
    final capture = CaptureApi(baseUrl: api.baseUrl, sessionId: sessionId, organizationId: api.organizationId, token: token);
    await Navigator.of(context).push(MaterialPageRoute(
      builder: (_) => FlowScreen(state: widget.state, label: levelLabel(level), capture: capture, documentType: documentType),
    ));
    if (mounted) setState(() {});
  }

  Future<void> _openRun(RunRecord run) async {
    try {
      final result = await widget.state.api!.result(run.sessionId);
      if (!mounted) return;
      if (result['final_result'] == 'IN_PROGRESS' && result['status'] != 'PROCESSING') {
        final token = await widget.state.api!.clientToken(run.sessionId);
        if (mounted) await _openFlow(run.sessionId, token, run.documentType, run.level);
        return;
      }
    } catch (_) {
      // Fall through to the result screen, which shows the error.
    }
    if (!mounted) return;
    await Navigator.of(context).push(MaterialPageRoute(
        builder: (_) => ResultScreen(state: widget.state, sessionId: run.sessionId, label: levelLabel(run.level))));
  }

  Future<void> _disconnect() async {
    final sure = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Disconnect?'),
        content: const Text('The sandbox key and this phone\'s run history are removed from the phone.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text('Disconnect')),
        ],
      ),
    );
    if (sure == true) await widget.state.disconnect();
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme, text = Theme.of(context).textTheme;
    final history = widget.state.history;
    return Scaffold(
      appBar: AppBar(
        title: const Row(children: [KycBadge(height: 30), SizedBox(width: 10), Text('Simulator')]),
        actions: [
          PopupMenuButton<String>(
            icon: const Icon(Icons.more_vert),
            itemBuilder: (_) => [
              PopupMenuItem(enabled: false, child: Text('${widget.state.organizationName}\n${widget.state.server}')),
              const PopupMenuItem(value: 'out', child: Text('Disconnect')),
            ],
            onSelected: (value) => value == 'out' ? _disconnect() : null,
          ),
        ],
      ),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(16, 8, 16, 32),
        children: [
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
            decoration: BoxDecoration(color: const Color(0xFFE37400).withValues(alpha: .14), borderRadius: BorderRadius.circular(14)),
            child: Row(children: [
              const Icon(Icons.science_outlined, color: Color(0xFFE37400), size: 20),
              const SizedBox(width: 10),
              Expanded(child: Text('Sandbox · ${widget.state.organizationName}. Use synthetic or authorised test documents only.')),
            ]),
          ),
          const SizedBox(height: 16),
          if (_error != null) ...[
            Text(_error!, style: TextStyle(color: scheme.error)),
            const SizedBox(height: 12),
          ],
          Card(
            child: Padding(
              padding: const EdgeInsets.all(20),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text('New verification', style: text.titleLarge),
                const SizedBox(height: 16),
                for (final (value, label, detail, icon) in levels)
                  _LevelTile(icon: icon, label: label, detail: detail, selected: _level == value, onTap: () => setState(() => _level = value)),
                const SizedBox(height: 16),
                DropdownButtonFormField<String>(
                  initialValue: _document,
                  decoration: const InputDecoration(labelText: 'Document type *'),
                  items: [for (final entry in documentLabels.entries) DropdownMenuItem(value: entry.key, child: Text(entry.value))],
                  onChanged: (value) => setState(() => _document = value ?? _document),
                ),
                const SizedBox(height: 16),
                DropdownButtonFormField<String>(
                  initialValue: _country,
                  decoration: const InputDecoration(labelText: 'Issuing country *'),
                  menuMaxHeight: 420,
                  items: [for (final entry in countries.entries) DropdownMenuItem(value: entry.key, child: Text('${flag(entry.key)}  ${entry.value}'))],
                  onChanged: (value) => setState(() => _country = value ?? _country),
                ),
                const SizedBox(height: 16),
                TextField(
                  controller: _userId,
                  decoration: const InputDecoration(labelText: 'Your user ID *', helperText: 'The ID your system uses for this person (user_id).'),
                  onChanged: (_) => setState(() {}),
                ),
                const SizedBox(height: 20),
                FilledButton.icon(
                  onPressed: _starting || _userId.text.trim().isEmpty ? null : _start,
                  icon: _starting
                      ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2.5))
                      : const Icon(Icons.play_arrow_rounded),
                  label: const Text('Start verification'),
                ),
              ]),
            ),
          ),
          const SizedBox(height: 24),
          Text('On this phone', style: text.titleMedium),
          const SizedBox(height: 8),
          if (history.isEmpty)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 24),
              child: Text('No verifications yet.', textAlign: TextAlign.center, style: TextStyle(color: scheme.onSurfaceVariant)),
            ),
          for (final run in history)
            Card(
              margin: const EdgeInsets.only(bottom: 8),
              child: ListTile(
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
                title: Text('${levelLabel(run.level)} · ${documentLabels[run.documentType] ?? humanize(run.documentType)}'),
                subtitle: Text(_when(run.createdAt)),
                trailing: const Icon(Icons.chevron_right),
                onTap: () => _openRun(run),
              ),
            ),
        ],
      ),
    );
  }
}

String _when(DateTime time) {
  String two(int value) => value.toString().padLeft(2, '0');
  final local = time.toLocal();
  return '${local.year}-${two(local.month)}-${two(local.day)} ${two(local.hour)}:${two(local.minute)}';
}

class _LevelTile extends StatelessWidget {
  const _LevelTile({required this.icon, required this.label, required this.detail, required this.selected, required this.onTap});
  final IconData icon;
  final String label;
  final String detail;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Material(
        color: selected ? scheme.primaryContainer : scheme.surfaceContainerHighest.withValues(alpha: .5),
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(16),
          side: BorderSide(color: selected ? scheme.primary : Colors.transparent, width: 1.5),
        ),
        child: InkWell(
          borderRadius: BorderRadius.circular(16),
          onTap: onTap,
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
            child: Row(children: [
              Icon(icon, color: selected ? scheme.onPrimaryContainer : scheme.onSurfaceVariant),
              const SizedBox(width: 14),
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text(label, style: const TextStyle(fontWeight: FontWeight.w600)),
                  Text(detail, style: Theme.of(context).textTheme.bodySmall),
                ]),
              ),
              if (selected) Icon(Icons.check_circle, color: scheme.primary),
            ]),
          ),
        ),
      ),
    );
  }
}
