import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'api/api_error.dart';
import 'api/portal_api.dart';

/// Servers the simulator can talk to. "Local" reaches the API on this computer from an emulator.
class ServerPreset {
  const ServerPreset(this.label, this.url);
  final String label;
  final String url;
}

const productionServer = ServerPreset('Production', 'https://kyc.opssolution.tech');
final localServer = ServerPreset('Local',
    defaultTargetPlatform == TargetPlatform.android ? 'http://10.0.2.2:8000' : 'http://127.0.0.1:8000');

/// Who is signed in, and where. The portal session cookie is kept in the platform keystore.
class AppState extends ChangeNotifier {
  AppState({FlutterSecureStorage? storage}) : _storage = storage ?? const FlutterSecureStorage();

  final FlutterSecureStorage _storage;
  String server = productionServer.url;
  PortalApi? _api;
  Map<String, dynamic>? me;
  bool restoring = true;

  PortalApi get api => _api ??= _newApi(null);
  bool get signedIn => me != null;
  String get companyName => (me?['partner'] as Map?)?['company_name'] as String? ?? '';
  String get userName => (me?['user'] as Map?)?['full_name'] as String? ?? '';

  PortalApi _newApi(String? cookie) =>
      PortalApi(server, cookie: cookie)..onCookie = (value) => value == null ? _storage.delete(key: 'cookie') : _storage.write(key: 'cookie', value: value);

  /// Reopen the last session, if the server still accepts it.
  Future<void> restore() async {
    server = await _storage.read(key: 'server') ?? productionServer.url;
    final cookie = await _storage.read(key: 'cookie');
    _api = _newApi(cookie);
    if (cookie != null) {
      try {
        me = await api.me();
      } on ApiException {
        me = null;
      }
    }
    restoring = false;
    notifyListeners();
  }

  Future<void> useServer(String url) async {
    final clean = url.trim().replaceAll(RegExp(r'/+$'), '');
    if (clean == server) return;
    server = clean;
    _api = _newApi(null);
    me = null;
    await _storage.write(key: 'server', value: clean);
    await _storage.delete(key: 'cookie');
    notifyListeners();
  }

  /// Returns true when the account needs its two-factor code next.
  Future<bool> signIn(String email, String password) async {
    final needsCode = await api.login(email, password);
    if (!needsCode) await _loadMe();
    return needsCode;
  }

  Future<void> verifyCode(String code) async {
    await api.verifyMfa(code);
    await _loadMe();
  }

  Future<void> _loadMe() async {
    me = await api.me();
    notifyListeners();
  }

  Future<void> signOut() async {
    await api.logout();
    me = null;
    notifyListeners();
  }
}
