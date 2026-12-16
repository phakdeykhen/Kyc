import 'package:flutter/material.dart';

import '../api/capture_api.dart';
import '../app_state.dart';
import '../countries.dart';
import '../theme.dart';
import 'flow_screen.dart';
import 'result_screen.dart';

const _kindIcons = {
  'OCR': Icons.document_scanner_outlined,
  'MRZ': Icons.qr_code_2,
  'FACE_MATCH': Icons.face_retouching_natural,
  'LIVENESS': Icons.motion_photos_on_outlined,
  'FULL': Icons.verified_user_outlined,
};

const _documentLabels = {
  'KH_NATIONAL_ID': 'Cambodian ID card',
  'KH_PASSPORT': 'Cambodian passport',
  'KH_NSSF': 'NSSF card',
  'PASSPORT': 'Passport',
  'NATIONAL_ID': 'National ID card',
  'RESIDENCE_CARD': 'Residence card',
  'DRIVING_LICENSE': 'Driving licence',
};

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key, required this.state});
  final AppState state;

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  Map<String, dynamic>? _catalog;
  List<Map<String, dynamic>> _runs = [];
  String _kind = 'FULL';
  String _document = 'KH_NATIONAL_ID';
  String _country = 'KH';
  bool _starting = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final results = await Future.wait([widget.state.api.catalog(), widget.state.api.runs()]);
      if (!mounted) return;
      setState(() {
        _catalog = results[0] as Map<String, dynamic>;
        _runs = (results[1] as List).cast<Map<String, dynamic>>().where((run) => run['kind'] != 'NFC').toList();
        _error = null;
      });
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    }
  }

  Future<void> _start() async {
    setState(() {
      _starting = true;
      _error = null;
    });
    try {
      final started = await widget.state.api.startRun(_kind, _document, _country);
      final run = started['run'] as Map<String, dynamic>, capture = started['capture'] as Map<String, dynamic>;
      if (!mounted) return;
      await _openFlow(run, capture);
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _starting = false);
    }
  }

  Future<void> _openFlow(Map<String, dynamic> run, Map<String, dynamic> capture) async {
    final api = CaptureApi(
      baseUrl: widget.state.server,
      sessionId: capture['session_id'] as String,
      organizationId: capture['organization_id'] as String,
      token: capture['client_token'] as String,
    );
    await Navigator.of(context).push(MaterialPageRoute(
      builder: (_) => FlowScreen(state: widget.state, runId: run['id'] as String, label: run['label'] as String, capture: api,
          documentType: (run['result'] as Map?)?['document_type'] as String? ?? _document),
    ));
    _load();
  }

  Future<void> _openRun(Map<String, dynamic> run) async {
    if (run['status'] == 'IN_PROGRESS') {
      try {
        final capture = await widget.state.api.captureToken(run['id'] as String);
        if (mounted) await _openFlow(run, capture);
        return;
      } catch (_) {
        // The session may be past capture (processing or decided): show the result instead.
      }
    }
    if (!mounted) return;
    await Navigator.of(context).push(MaterialPageRoute(builder: (_) => ResultScreen(state: widget.state, runId: run['id'] as String)));
    _load();
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme, text = Theme.of(context).textTheme;
    final kinds = [for (final item in (_catalog?['session_kinds'] as List? ?? [])) Map<String, dynamic>.from(item as Map)];
    final documents = [
      for (final item in (_catalog?['document_types'] as List? ?? _documentLabels.keys))
        if (_documentLabels.containsKey(item)) item as String
    ];
    return Scaffold(
      appBar: AppBar(
        title: const Row(children: [KycBadge(height: 30), SizedBox(width: 10), Text('Simulator')]),
        actions: [
          PopupMenuButton<String>(
            icon: CircleAvatar(
              radius: 16,
              backgroundColor: scheme.primaryContainer,
              child: Text(widget.state.userName.isEmpty ? '?' : widget.state.userName[0].toUpperCase(),
                  style: TextStyle(color: scheme.onPrimaryContainer, fontWeight: FontWeight.w700)),
            ),
            itemBuilder: (_) => [
              PopupMenuItem(enabled: false, child: Text('${widget.state.userName}\n${widget.state.companyName}')),
              PopupMenuItem(enabled: false, child: Text(widget.state.server, style: text.bodySmall)),
              const PopupMenuItem(value: 'out', child: Text('Sign out')),
            ],
            onSelected: (value) => value == 'out' ? widget.state.signOut() : null,
          ),
          const SizedBox(width: 8),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _load,
        child: ListView(
          padding: const EdgeInsets.fromLTRB(16, 8, 16, 32),
          children: [
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
              decoration: BoxDecoration(color: const Color(0xFFE37400).withValues(alpha: .14), borderRadius: BorderRadius.circular(14)),
              child: const Row(children: [
                Icon(Icons.science_outlined, color: Color(0xFFE37400), size: 20),
                SizedBox(width: 10),
                Expanded(child: Text('Sandbox. Use synthetic or explicitly authorised test documents only.')),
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
                  if (_catalog == null && _error == null) const LinearProgressIndicator(),
                  for (final kind in kinds)
                    _KindTile(
                      icon: _kindIcons[kind['kind']] ?? Icons.check_circle_outline,
                      label: kind['label'] as String,
                      selected: _kind == kind['kind'],
                      onTap: () => setState(() => _kind = kind['kind'] as String),
                    ),
                  const SizedBox(height: 16),
                  DropdownButtonFormField<String>(
                    initialValue: documents.contains(_document) ? _document : null,
                    decoration: const InputDecoration(labelText: 'Document type *'),
                    items: [for (final item in documents) DropdownMenuItem(value: item, child: Text(_documentLabels[item]!))],
                    onChanged: (value) => setState(() => _document = value ?? _document),
                  ),
                  const SizedBox(height: 16),
                  DropdownButtonFormField<String>(
                    initialValue: _country,
                    decoration: const InputDecoration(labelText: 'Issuing country *'),
                    menuMaxHeight: 420,
                    items: [
                      for (final entry in countries.entries)
                        DropdownMenuItem(value: entry.key, child: Text('${flag(entry.key)}  ${entry.value}')),
                    ],
                    onChanged: (value) => setState(() => _country = value ?? _country),
                  ),
                  const SizedBox(height: 20),
                  FilledButton.icon(
                    onPressed: _starting || _catalog == null ? null : _start,
                    icon: _starting
                        ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2.5))
                        : const Icon(Icons.play_arrow_rounded),
                    label: const Text('Start sandbox session'),
                  ),
                ]),
              ),
            ),
            const SizedBox(height: 24),
            Text('History', style: text.titleMedium),
            const SizedBox(height: 8),
            if (_runs.isEmpty)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 24),
                child: Text('No runs yet.', textAlign: TextAlign.center, style: TextStyle(color: scheme.onSurfaceVariant)),
              ),
            for (final run in _runs)
              Card(
                margin: const EdgeInsets.only(bottom: 8),
                child: ListTile(
                  shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
                  leading: Icon(_kindIcons[run['kind']] ?? Icons.check_circle_outline),
                  title: Text(run['label'] as String? ?? run['kind'] as String),
                  subtitle: Text(_when(run['created_at'] as String?)),
                  trailing: StatusChip((run['decision'] ?? run['status']) as String),
                  onTap: () => _openRun(run),
                ),
              ),
          ],
        ),
      ),
    );
  }
}

String _when(String? iso) {
  final time = iso == null ? null : DateTime.tryParse(iso)?.toLocal();
  if (time == null) return '';
  String two(int value) => value.toString().padLeft(2, '0');
  return '${time.year}-${two(time.month)}-${two(time.day)} ${two(time.hour)}:${two(time.minute)}';
}

class _KindTile extends StatelessWidget {
  const _KindTile({required this.icon, required this.label, required this.selected, required this.onTap});
  final IconData icon;
  final String label;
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
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
            child: Row(children: [
              Icon(icon, color: selected ? scheme.onPrimaryContainer : scheme.onSurfaceVariant),
              const SizedBox(width: 14),
              Expanded(child: Text(label, style: const TextStyle(fontWeight: FontWeight.w600))),
              if (selected) Icon(Icons.check_circle, color: scheme.primary),
            ]),
          ),
        ),
      ),
    );
  }
}
