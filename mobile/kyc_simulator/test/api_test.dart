import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:kyc_simulator/api/api_error.dart';
import 'package:kyc_simulator/api/capture_api.dart';
import 'package:kyc_simulator/api/kyc_api.dart';
import 'package:kyc_simulator/countries.dart';

void main() {
  test('key calls carry the key and organization; a session gets an idempotency key', () async {
    final seen = <http.Request>[];
    final api = KycApi(baseUrl: 'https://kyc.test', organizationId: 'o1', apiKey: 'kyc_test_abc',
        client: MockClient((request) async {
      seen.add(request);
      return http.Response(jsonEncode({'session_id': 's1', 'client_token': 'kst_1'}), 200);
    }));
    await api.createSession(userId: 'u1', country: 'KH', documentType: 'KH_NATIONAL_ID', level: 'DOCUMENT_FACE');
    expect(seen.last.headers['X-API-Key'], 'kyc_test_abc');
    expect(seen.last.headers['X-Organization-ID'], 'o1');
    expect(seen.last.headers['Idempotency-Key'], startsWith('sim-'));
    expect(jsonDecode(seen.last.body)['verification_level'], 'DOCUMENT_FACE');
    expect(await api.clientToken('s1'), 'kst_1');
    expect(seen.last.url.path, '/v1/kyc/s1/client-token');
  });

  test('server detail becomes the error message', () async {
    final api = KycApi(baseUrl: 'https://kyc.test', organizationId: 'o1', apiKey: 'kyc_test_x',
        client: MockClient((_) async => http.Response(jsonEncode({'detail': 'Invalid API key.'}), 401)));
    expect(api.organization, throwsA(isA<ApiException>().having((e) => e.message, 'message', 'Invalid API key.')));
  });

  test('connect QR code', () {
    final code = parseConnectCode(jsonEncode(
        {'kyc_simulator': 1, 'server': 'https://kyc.test', 'organization_id': 'o1', 'api_key': 'kyc_test_1'}));
    expect(code?.apiKey, 'kyc_test_1');
    expect(parseConnectCode('https://example.com'), isNull);
    expect(parseConnectCode(jsonEncode({'kyc_simulator': 2})), isNull);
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

  test('document guide sends the side and one preview frame', () async {
    late http.BaseRequest seen;
    final api = CaptureApi(baseUrl: 'https://kyc.test', sessionId: 's1', organizationId: 'o1', token: 'kst_1',
        client: MockClient((request) async {
      seen = request;
      return http.Response(jsonEncode({'ready': true, 'detected': true, 'instructions': []}), 200);
    }));
    final answer = await api.documentGuide('FRONT', Uint8List.fromList([0xff, 0xd8, 0xff]));
    expect(answer['ready'], isTrue);
    expect(seen.url.toString(), 'https://kyc.test/v1/kyc/s1/documents/guide');
    final body = latin1.decode((seen as http.Request).bodyBytes);
    expect(body, contains('name="side"'));
    expect(body, contains('FRONT'));
    expect(body, contains('name="frame"; filename="frame.jpg"'));
  });

  test('finds key, organization and server in pasted text', () {
    const pasted = 'KYC testing\n\nKey: kyc_test_abc_DEF-123\n\nAPI base URL: https://kyc.opssolution.tech/v1\n'
        'X-Organization-ID: \u200be6b6ac3a-9295-4412-a079-e88431ce3280\u00a0';
    expect(findApiKey(pasted), 'kyc_test_abc_DEF-123');
    expect(findOrganizationId(pasted), 'e6b6ac3a-9295-4412-a079-e88431ce3280');
    expect(findServer(pasted), 'https://kyc.opssolution.tech');
    expect(findServer('http://10.0.2.2:8000/'), 'http://10.0.2.2:8000');
    expect(findOrganizationId('b6ac3a-9295'), isNull);
  });

  test('flags', () => expect(flag('KH'), '🇰🇭'));
}
