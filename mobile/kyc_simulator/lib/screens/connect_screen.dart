import 'package:flutter/material.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

import '../api/kyc_api.dart';
import '../app_state.dart';
import '../theme.dart';

/// Connect the simulator to a partner's SANDBOX with a sandbox key: scan the QR code the
/// partner portal shows after creating the key, or paste the key and Organization ID.
class ConnectScreen extends StatefulWidget {
  const ConnectScreen({super.key, required this.state});
  final AppState state;

  @override
  State<ConnectScreen> createState() => _ConnectScreenState();
}

class _ConnectScreenState extends State<ConnectScreen> {
  final _server = TextEditingController(text: productionServer.url);
  final _org = TextEditingController();
  final _key = TextEditingController();
  bool _busy = false;
  bool _hidden = true;
  String? _error;

  String get _preset => _server.text == productionServer.url
      ? 'prod'
      : _server.text == localServer.url
          ? 'local'
          : 'custom';

  /// Pasting the portal's whole "Key / API base URL / X-Organization-ID" block into any field fills them all.
  void _spread(String text) {
    final key = findApiKey(text), org = findOrganizationId(text), server = findServer(text);
    final several = [key, org, server].where((item) => item != null).length > 1;
    setState(() {
      if (several) {
        if (key != null) _key.text = key;
        if (org != null) _org.text = org;
        if (server != null) _server.text = server;
      }
    });
  }

  bool get _ready => _server.text.trim().isNotEmpty && _org.text.trim().isNotEmpty && _key.text.trim().isNotEmpty;

  Future<void> _connect() async {
    FocusScope.of(context).unfocus();
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.state.connect(_server.text, _org.text, _key.text);
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _scan() async {
    final raw = await Navigator.of(context).push<String>(MaterialPageRoute(builder: (_) => const _ScanScreen()));
    if (raw == null || !mounted) return;
    final code = parseConnectCode(raw);
    if (code == null) {
      setState(() => _error = 'That QR code is not a KYC Simulator code. Create a sandbox key in the partner portal and scan the code it shows.');
      return;
    }
    setState(() {
      _server.text = code.server;
      _org.text = code.organizationId;
      _key.text = code.apiKey;
    });
    await _connect();
  }

  @override
  Widget build(BuildContext context) {
    final text = Theme.of(context).textTheme, scheme = Theme.of(context).colorScheme;
    return Scaffold(
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(24, 32, 24, 24),
          children: [
            const Align(alignment: Alignment.centerLeft, child: KycBadge(height: 40)),
            const SizedBox(height: 28),
            Text('KYC Simulator', style: text.headlineMedium),
            const SizedBox(height: 8),
            Text('Connect your sandbox to test identity verification on this phone, the way your own app will run it.',
                style: text.bodyLarge?.copyWith(color: scheme.onSurfaceVariant)),
            const SizedBox(height: 20),
            _Steps(scheme: scheme),
            const SizedBox(height: 20),
            if (_error != null) ...[
              Container(
                padding: const EdgeInsets.all(14),
                decoration: BoxDecoration(color: scheme.errorContainer, borderRadius: BorderRadius.circular(14)),
                child: Text(_error!, style: TextStyle(color: scheme.onErrorContainer)),
              ),
              const SizedBox(height: 16),
            ],
            FilledButton.icon(
              onPressed: _busy ? null : _scan,
              icon: const Icon(Icons.qr_code_scanner),
              label: const Text('Scan QR code'),
            ),
            const SizedBox(height: 20),
            Row(children: [
              const Expanded(child: Divider()),
              Padding(padding: const EdgeInsets.symmetric(horizontal: 12), child: Text('or enter it', style: text.bodySmall)),
              const Expanded(child: Divider()),
            ]),
            const SizedBox(height: 20),
            TextField(
              controller: _key,
              obscureText: _hidden,
              autocorrect: false,
              decoration: InputDecoration(
                labelText: 'Sandbox API key *',
                hintText: 'kyc_test_…',
                suffixIcon: IconButton(
                  icon: Icon(_hidden ? Icons.visibility_outlined : Icons.visibility_off_outlined),
                  onPressed: () => setState(() => _hidden = !_hidden),
                ),
              ),
              onChanged: _spread,
            ),
            const SizedBox(height: 16),
            TextField(
              controller: _org,
              autocorrect: false,
              decoration: const InputDecoration(labelText: 'Organization ID *', helperText: 'X-Organization-ID on the API keys page, Sandbox tab.'),
              onChanged: _spread,
            ),
            const SizedBox(height: 20),
            Text('Server', style: text.labelLarge),
            const SizedBox(height: 8),
            SegmentedButton<String>(
              segments: const [
                ButtonSegment(value: 'prod', label: Text('Production')),
                ButtonSegment(value: 'local', label: Text('Local')),
                ButtonSegment(value: 'custom', label: Text('Custom')),
              ],
              selected: {_preset},
              showSelectedIcon: false,
              onSelectionChanged: (value) => setState(() {
                if (value.first == 'prod') _server.text = productionServer.url;
                if (value.first == 'local') _server.text = localServer.url;
              }),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: _server,
              keyboardType: TextInputType.url,
              autocorrect: false,
              decoration: const InputDecoration(labelText: 'Server address'),
              onChanged: _spread,
            ),
            const SizedBox(height: 24),
            FilledButton.tonal(
              style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(52), shape: const StadiumBorder()),
              onPressed: _busy || !_ready ? null : _connect,
              child: _busy
                  ? const SizedBox(width: 22, height: 22, child: CircularProgressIndicator(strokeWidth: 2.5))
                  : const Text('Connect'),
            ),
            const SizedBox(height: 12),
            Text('Only sandbox keys (kyc_test_) are accepted. The key stays in this phone\'s secure storage.',
                textAlign: TextAlign.center, style: text.bodySmall?.copyWith(color: scheme.onSurfaceVariant)),
          ],
        ),
      ),
    );
  }
}

class _Steps extends StatelessWidget {
  const _Steps({required this.scheme});
  final ColorScheme scheme;

  @override
  Widget build(BuildContext context) {
    const steps = [
      'Get approved as a partner in the KYC partner portal.',
      'Open API keys → Sandbox and create a key.',
      'Scan the QR code shown with the new key.',
    ];
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(color: scheme.surfaceContainerHighest.withValues(alpha: .5), borderRadius: BorderRadius.circular(16)),
      child: Column(children: [
        for (var i = 0; i < steps.length; i++)
          Padding(
            padding: EdgeInsets.only(bottom: i == steps.length - 1 ? 0 : 10),
            child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
              CircleAvatar(radius: 12, backgroundColor: scheme.primary, child: Text('${i + 1}', style: TextStyle(color: scheme.onPrimary, fontSize: 12))),
              const SizedBox(width: 12),
              Expanded(child: Padding(padding: const EdgeInsets.only(top: 2), child: Text(steps[i]))),
            ]),
          ),
      ]),
    );
  }
}

class _ScanScreen extends StatefulWidget {
  const _ScanScreen();

  @override
  State<_ScanScreen> createState() => _ScanScreenState();
}

class _ScanScreenState extends State<_ScanScreen> {
  bool _done = false;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(backgroundColor: Colors.black, foregroundColor: Colors.white, title: const Text('Scan the key QR code')),
      body: Stack(fit: StackFit.expand, children: [
        MobileScanner(
          onDetect: (capture) {
            final value = capture.barcodes.map((code) => code.rawValue).whereType<String>().firstOrNull;
            if (value == null || _done) return;
            _done = true;
            Navigator.of(context).pop(value);
          },
          errorBuilder: (context, error) => const Center(
            child: Padding(
              padding: EdgeInsets.all(24),
              child: Text('No camera here. Go back and enter the key instead.', textAlign: TextAlign.center, style: TextStyle(color: Colors.white70)),
            ),
          ),
        ),
        Center(
          child: Container(
            width: 260,
            height: 260,
            decoration: BoxDecoration(border: Border.all(color: Colors.white, width: 3), borderRadius: BorderRadius.circular(24)),
          ),
        ),
      ]),
    );
  }
}
