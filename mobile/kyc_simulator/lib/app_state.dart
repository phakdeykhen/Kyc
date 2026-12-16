import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'api/api_error.dart';
import 'api/kyc_api.dart';

/// Servers the simulator can talk to. "Local" reaches the API on this computer from an emulator.
class ServerPreset {
  const ServerPreset(this.label, this.url);
  final String label;
  final String url;
}

const productionServer = ServerPreset('Production', 'https://kyc.opssolution.tech');
final localServer = ServerPreset('Local',
    defaultTargetPlatform == TargetPlatform.android ? 'http://10.0.2.2:8000' : 'http://127.0.0.1:8000');

/// One verification started from this phone (kept on the device only).
class RunRecord {
  RunRecord({required this.sessionId, required this.level, required this.documentType, required this.createdAt});
  final String sessionId;
  final String level;
  final String documentType;
  final DateTime createdAt;

  Map<String, dynamic> toJson() =>
      {'session_id': sessionId, 'level': level, 'document_type': documentType, 'created_at': createdAt.toIso8601String()};

  static RunRecord fromJson(Map<String, dynamic> json) => RunRecord(
      sessionId: json['session_id'] as String,
      level: json['level'] as String,
      documentType: json['document_type'] as String,
      createdAt: DateTime.parse(json['created_at'] as String));
}

/// The connected sandbox: server, organization and sandbox key, kept in the platform keystore.
class AppState extends ChangeNotifier {
  AppState({FlutterSecureStorage? storage}) : _storage = storage ?? const FlutterSecureStorage();

  final FlutterSecureStorage _storage;
  KycApi? api;
  String organizationName = '';
  List<RunRecord> history = [];
  bool restoring = true;

  bool get connected => api != null;
  String get server => api?.baseUrl ?? productionServer.url;

  Future<void> restore() async {
    final saved = await _storage.read(key: 'connection');
    if (saved != null) {
      try {
        final data = Map<String, dynamic>.from(jsonDecode(saved) as Map);
        api = KycApi(baseUrl: data['server'] as String, organizationId: data['organization_id'] as String,
            apiKey: data['api_key'] as String);
        organizationName = data['organization_name'] as String? ?? '';
        final runs = await _storage.read(key: 'history');
        history = runs == null
            ? []
            : [for (final item in jsonDecode(runs) as List) RunRecord.fromJson(Map<String, dynamic>.from(item as Map))];
      } on Object {
        api = null;
      }
    }
    restoring = false;
    notifyListeners();
  }

  /// Checks the key against the server, then keeps it. Live keys are refused.
  Future<void> connect(String server, String organizationId, String apiKey) async {
    final cleanServer = findServer(server);
    final key = findApiKey(apiKey) ?? '', org = findOrganizationId(organizationId);
    if (cleanServer == null) throw ApiException(0, 'Enter the server address, e.g. https://kyc.opssolution.tech.');
    if (!key.startsWith(sandboxKeyPrefix)) {
      throw ApiException(0, 'Use a sandbox key (it starts with $sandboxKeyPrefix). Live keys must never be put on a phone.');
    }
    if (org == null) {
      throw ApiException(0, 'The Organization ID is the UUID shown on the API keys page (X-Organization-ID).');
    }
    final candidate = KycApi(baseUrl: cleanServer, organizationId: org, apiKey: key);
    final organization = await candidate.organization();
    api = candidate;
    organizationName = organization['name'] as String? ?? '';
    history = [];
    await _storage.write(
        key: 'connection',
        value: jsonEncode({'server': cleanServer, 'organization_id': org, 'api_key': key, 'organization_name': organizationName}));
    await _storage.delete(key: 'history');
    notifyListeners();
  }

  Future<void> disconnect() async {
    api = null;
    history = [];
    await _storage.delete(key: 'connection');
    await _storage.delete(key: 'history');
    notifyListeners();
  }

  Future<void> remember(RunRecord run) async {
    history = [run, ...history.where((item) => item.sessionId != run.sessionId)].take(30).toList();
    await _storage.write(key: 'history', value: jsonEncode([for (final item in history) item.toJson()]));
    notifyListeners();
  }
}
