import 'dart:convert';

import 'package:http/http.dart' as http;

import 'api_error.dart';

const sessionCookie = 'kyc_portal';

/// Partner portal API: the developer signs in with their portal account and starts sandbox runs.
/// No API key ever lives on the phone; each run hands back a client token for one session only.
class PortalApi {
  PortalApi(this.baseUrl, {this.cookie, http.Client? client}) : _http = client ?? http.Client();

  final String baseUrl;
  String? cookie;
  final http.Client _http;

  /// Called whenever the session cookie changes (signed in, refreshed, signed out).
  void Function(String? cookie)? onCookie;

  Map<String, String> _headers({bool json = false}) => {
        'Accept': 'application/json',
        'X-Portal-Request': '1',
        if (json) 'Content-Type': 'application/json',
        if (cookie != null) 'Cookie': '$sessionCookie=$cookie',
      };

  Future<dynamic> _send(String method, String path, [Object? body]) => guarded(() async {
        final request = http.Request(method, Uri.parse('$baseUrl$path'))..headers.addAll(_headers(json: body != null));
        if (body != null) request.body = jsonEncode(body);
        final response = await http.Response.fromStream(await _http.send(request).timeout(const Duration(seconds: 30)));
        _keepCookie(response.headers['set-cookie']);
        return decodeResponse(response);
      });

  void _keepCookie(String? header) {
    if (header == null) return;
    final match = RegExp('(?:^|[,;\\s])$sessionCookie=([^;,\\s]*)').firstMatch(header);
    if (match == null) return;
    final value = match.group(1)!.replaceAll('"', '');
    final cleared = value.isEmpty || header.contains('Max-Age=0') || header.contains('1970');
    cookie = cleared ? null : value;
    onCookie?.call(cookie);
  }

  Future<bool> login(String email, String password) async {
    final result = await _send('POST', '/api/partner/auth/login', {'email': email, 'password': password});
    return result['mfa_required'] == true;
  }

  Future<void> verifyMfa(String code) => _send('POST', '/api/partner/auth/mfa', {'code': code});

  Future<Map<String, dynamic>> me() async => Map<String, dynamic>.from(await _send('GET', '/api/partner/auth/me'));

  Future<void> logout() async {
    try {
      await _send('POST', '/api/partner/auth/logout');
    } on ApiException {
      // Signed out locally either way.
    }
    cookie = null;
    onCookie?.call(null);
  }

  Future<Map<String, dynamic>> catalog() async =>
      Map<String, dynamic>.from(await _send('GET', '/api/partner/playground/catalog'));

  /// Starts a real sandbox session. Returns {run, capture: {session_id, organization_id, client_token, expires_at}}.
  Future<Map<String, dynamic>> startRun(String kind, String documentType, String country) async =>
      Map<String, dynamic>.from(await _send('POST', '/api/partner/playground/runs',
          {'kind': kind, 'document_type': documentType, 'country': country}));

  Future<Map<String, dynamic>> run(String id) async =>
      Map<String, dynamic>.from(await _send('GET', '/api/partner/playground/runs/$id'));

  Future<List<Map<String, dynamic>>> runs() async {
    final result = await _send('GET', '/api/partner/playground/runs?limit=30');
    return [for (final item in result['items'] as List) Map<String, dynamic>.from(item as Map)];
  }

  /// A fresh client token for a run that is still in progress (the first one may have expired).
  Future<Map<String, dynamic>> captureToken(String runId) async =>
      Map<String, dynamic>.from(await _send('POST', '/api/partner/playground/runs/$runId/capture-token'));
}
