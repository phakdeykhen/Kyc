import 'package:flutter/material.dart';

import '../app_state.dart';
import '../theme.dart';

class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key, required this.state});
  final AppState state;

  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  final _email = TextEditingController();
  final _password = TextEditingController();
  final _code = TextEditingController();
  late final _server = TextEditingController(text: widget.state.server);
  bool _needsCode = false;
  bool _busy = false;
  bool _hidden = true;
  String? _error;

  String get _preset => widget.state.server == productionServer.url
      ? 'prod'
      : widget.state.server == localServer.url
          ? 'local'
          : 'custom';

  Future<void> _submit() async {
    FocusScope.of(context).unfocus();
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      if (_needsCode) {
        await widget.state.verifyCode(_code.text.trim());
      } else {
        await widget.state.useServer(_server.text);
        final needsCode = await widget.state.signIn(_email.text.trim(), _password.text);
        if (mounted) setState(() => _needsCode = needsCode);
      }
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  void _pick(String preset) {
    final url = switch (preset) { 'prod' => productionServer.url, 'local' => localServer.url, _ => _server.text };
    setState(() => _server.text = url);
    widget.state.useServer(url);
  }

  @override
  Widget build(BuildContext context) {
    final text = Theme.of(context).textTheme;
    final ready = _needsCode ? _code.text.trim().length == 6 : _email.text.trim().isNotEmpty && _password.text.isNotEmpty;
    return Scaffold(
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(24, 32, 24, 24),
          children: [
            const Align(alignment: Alignment.centerLeft, child: KycBadge(height: 40)),
            const SizedBox(height: 28),
            Text(_needsCode ? 'Two-factor authentication' : 'KYC Simulator', style: text.headlineMedium),
            const SizedBox(height: 8),
            Text(
              _needsCode
                  ? 'Enter the 6-digit code from your authenticator app.'
                  : 'Sign in with your partner portal account to run real sandbox verifications from this phone.',
              style: text.bodyLarge?.copyWith(color: Theme.of(context).colorScheme.onSurfaceVariant),
            ),
            const SizedBox(height: 28),
            if (_error != null) ...[
              _ErrorBox(_error!),
              const SizedBox(height: 16),
            ],
            if (_needsCode)
              TextField(
                controller: _code,
                autofocus: true,
                keyboardType: TextInputType.number,
                maxLength: 6,
                decoration: const InputDecoration(labelText: 'Authentication code', counterText: ''),
                onChanged: (_) => setState(() {}),
                onSubmitted: (_) => ready ? _submit() : null,
              )
            else ...[
              TextField(
                controller: _email,
                keyboardType: TextInputType.emailAddress,
                autofillHints: const [AutofillHints.username],
                decoration: const InputDecoration(labelText: 'Work email *'),
                onChanged: (_) => setState(() {}),
              ),
              const SizedBox(height: 16),
              TextField(
                controller: _password,
                obscureText: _hidden,
                autofillHints: const [AutofillHints.password],
                decoration: InputDecoration(
                  labelText: 'Password *',
                  suffixIcon: IconButton(
                    icon: Icon(_hidden ? Icons.visibility_outlined : Icons.visibility_off_outlined),
                    onPressed: () => setState(() => _hidden = !_hidden),
                  ),
                ),
                onChanged: (_) => setState(() {}),
                onSubmitted: (_) => ready ? _submit() : null,
              ),
              const SizedBox(height: 24),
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
                onSelectionChanged: (value) => _pick(value.first),
              ),
              const SizedBox(height: 12),
              TextField(
                controller: _server,
                keyboardType: TextInputType.url,
                decoration: const InputDecoration(labelText: 'Server address', helperText: 'Runs always use your SANDBOX environment.'),
                onSubmitted: (value) => widget.state.useServer(value),
              ),
            ],
            const SizedBox(height: 28),
            FilledButton(
              onPressed: _busy || !ready ? null : _submit,
              child: _busy
                  ? const SizedBox(width: 22, height: 22, child: CircularProgressIndicator(strokeWidth: 2.5))
                  : Text(_needsCode ? 'Verify' : 'Sign in'),
            ),
            if (_needsCode)
              TextButton(onPressed: () => setState(() => _needsCode = false), child: const Text('Back')),
          ],
        ),
      ),
    );
  }
}

class _ErrorBox extends StatelessWidget {
  const _ErrorBox(this.message);
  final String message;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(color: scheme.errorContainer, borderRadius: BorderRadius.circular(14)),
      child: Row(children: [
        Icon(Icons.error_outline, color: scheme.onErrorContainer),
        const SizedBox(width: 10),
        Expanded(child: Text(message, style: TextStyle(color: scheme.onErrorContainer))),
      ]),
    );
  }
}
