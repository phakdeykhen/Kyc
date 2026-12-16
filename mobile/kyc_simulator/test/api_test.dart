import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:kyc_simulator/api/api_error.dart';
import 'package:kyc_simulator/api/capture_api.dart';
import 'package:kyc_simulator/api/portal_api.dart';
import 'package:kyc_simulator/countries.dart';

void main() {
  test('sign-in keeps the portal cookie and sends the CSRF header', () async {
    final seen = <http.Request>[];
    final api = PortalApi('https://kyc.test', client: MockClient((request) async {
      seen.add(request);
      if (request.url.path == '/api/partner/auth/login') {
        return http.Response(jsonEncode({'mfa_required': false}), 200,
            headers: {'set-cookie': 'kyc_portal=abc123; HttpOnly; Path=/api; SameSite=strict'});
      }
      return http.Response(jsonEncode({'user': {}}), 200);
    }));
    String? saved;
    api.onCookie = (value) => saved = value;
    expect(await api.login('a@b.co', 'pw'), isFalse);
    expect(api.cookie, 'abc123');
    expect(saved, 'abc123');
    await api.me();
    expect(seen.last.headers['Cookie'], 'kyc_portal=abc123');
    expect(seen.first.headers['X-Portal-Request'], '1');
  });

  test('a cleared cookie signs out locally', () async {
    final api = PortalApi('https://kyc.test', cookie: 'abc', client: MockClient((_) async =>
        http.Response('{}', 200, headers: {'set-cookie': 'kyc_portal=""; Max-Age=0; Path=/api'})));
    await api.logout();
    expect(api.cookie, isNull);
  });

  test('server detail becomes the error message', () async {
    final api = PortalApi('https://kyc.test', client: MockClient((_) async =>
        http.Response(jsonEncode({'detail': 'Email or password is incorrect.'}), 401)));
    expect(() => api.login('a@b.co', 'x'),
        throwsA(isA<ApiException>().having((e) => e.message, 'message', 'Email or password is incorrect.')));
  });

  test('capture calls carry the client token and organization', () async {
    late http.BaseRequest seen;
    final api = CaptureApi(baseUrl: 'https://kyc.test', sessionId: 's1', organizationId: 'o1', token: 'kst_1',
        client: MockClient((request) async {
      seen = request;
      return http.Response(jsonEncode({'status': 'DOCUMENT_REQUIRED'}), 200);
    }));
    await api.session();
    expect(seen.url.toString(), 'https://kyc.test/v1/kyc/s1');
    expect(seen.headers['Authorization'], 'Bearer kst_1');
    expect(seen.headers['X-Organization-ID'], 'o1');
  });

  test('flags', () => expect(flag('KH'), '🇰🇭'));
}
