import 'dart:convert';
import 'dart:math';

import 'package:http/http.dart' as http;

import 'api_error.dart';

/// Only sandbox keys may live on a phone. Live keys stay on the partner's servers.
const sandboxKeyPrefix = 'kyc_test_';

/// The partner API, called with a sandbox key, the way the partner's backend would call it.
class KycApi {
  KycApi({required this.baseUrl, required this.organizationId, required this.apiKey, http.Client? client})
      : _http = client ?? http.Client();

  final String baseUrl;
  final String organizationId;
  final String apiKey;
  final http.Client _http;

  Map<String, String> get _headers =>
      {'Accept': 'application/json', 'X-API-Key': apiKey, 'X-Organization-ID': organizationId};

  Future<Map<String, dynamic>> _send(String method, String path, {Object? body, Map<String, String>? headers}) =>
      guarded(() async {
        final request = http.Request(method, Uri.parse('$baseUrl$path'))
          ..headers.addAll(_headers)
          ..headers.addAll(headers ?? const {});
        if (body != null) {
          request.headers['Content-Type'] = 'application/json';
          request.body = jsonEncode(body);
        }
        final response = await http.Response.fromStream(await _http.send(request).timeout(const Duration(seconds: 30)));
        return Map<String, dynamic>.from(decodeResponse(response) as Map);
      });

  /// The organization the key belongs to; also proves the key works.
  Future<Map<String, dynamic>> organization() => _send('GET', '/v1/organization');

  Future<Map<String, dynamic>> createSession(
      {required String userId, required String country, required String documentType, required String level}) {
    final idempotency = 'sim-${DateTime.now().microsecondsSinceEpoch}-${Random.secure().nextInt(1 << 32)}';
    return _send('POST', '/v1/kyc/sessions',
        body: {'user_id': userId, 'country': country, 'expected_document_type': documentType, 'verification_level': level},
        headers: {'Idempotency-Key': idempotency});
  }

  /// A short-lived token for the device, valid for this one session's capture endpoints only.
  Future<String> clientToken(String sessionId) async =>
      (await _send('POST', '/v1/kyc/$sessionId/client-token'))['client_token'] as String;

  Future<Map<String, dynamic>> result(String sessionId) => _send('GET', '/v1/kyc/$sessionId/result');
}

/// Reads the QR code the partner portal shows after creating a sandbox key.
/// Payload: {"kyc_simulator":1,"server":"https://…","organization_id":"…","api_key":"kyc_test_…"}
({String server, String organizationId, String apiKey})? parseConnectCode(String raw) {
  try {
    final data = jsonDecode(raw);
    if (data is! Map || data['kyc_simulator'] != 1) return null;
    final server = data['server'], org = data['organization_id'], key = data['api_key'];
    if (server is! String || org is! String || key is! String) return null;
    return (server: server, organizationId: org, apiKey: key);
  } on FormatException {
    return null;
  }
}

final _uuid = RegExp(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}');
final _key = RegExp(r'kyc_(?:test|live)_[A-Za-z0-9_-]+');
final _url = RegExp(r'https?://[^\s/]+(?::\d+)?');

/// The Organization ID inside pasted text (labels, spaces and invisible characters ignored).
String? findOrganizationId(String text) => _uuid.firstMatch(text)?.group(0)?.toLowerCase();

/// The API key inside pasted text.
String? findApiKey(String text) => _key.firstMatch(text)?.group(0);

/// The server origin inside pasted text; "https://host/v1" becomes "https://host".
String? findServer(String text) => _url.firstMatch(text)?.group(0);
