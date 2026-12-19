import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

import 'api_error.dart';

/// The capture API, called the way a partner's mobile SDK would: with a short-lived session
/// client token (kst_…) that only works for this one session's capture endpoints.
class CaptureApi {
  CaptureApi({required this.baseUrl, required this.sessionId, required this.organizationId, required this.token,
      http.Client? client})
      : _http = client ?? http.Client();

  final String baseUrl;
  final String sessionId;
  final String organizationId;
  String token;
  final http.Client _http;

  Map<String, String> get _headers =>
      {'Accept': 'application/json', 'Authorization': 'Bearer $token', 'X-Organization-ID': organizationId};

  String get _base => '$baseUrl/v1/kyc/$sessionId';

  Future<Map<String, dynamic>> _json(String method, String path, [Object? body]) => guarded(() async {
        final request = http.Request(method, Uri.parse('$_base$path'))..headers.addAll(_headers);
        if (body != null) {
          request.headers['Content-Type'] = 'application/json';
          request.body = jsonEncode(body);
        }
        final response = await http.Response.fromStream(await _http.send(request).timeout(const Duration(seconds: 30)));
        return Map<String, dynamic>.from(decodeResponse(response) as Map);
      });

  Future<Map<String, dynamic>> _multipart(String path, Map<String, String> fields, List<http.MultipartFile> files,
          {Duration timeout = const Duration(seconds: 60)}) =>
      guarded(() async {
        final request = http.MultipartRequest('POST', Uri.parse('$_base$path'))
          ..headers.addAll(_headers)
          ..fields.addAll(fields)
          ..files.addAll(files);
        final response = await http.Response.fromStream(await _http.send(request).timeout(timeout));
        return Map<String, dynamic>.from(decodeResponse(response) as Map);
      });

  static http.MultipartFile _jpeg(String field, Uint8List bytes, String name) =>
      http.MultipartFile.fromBytes(field, bytes, filename: name);

  /// Session status, including `document_capture` (which sides are still required).
  Future<Map<String, dynamic>> session() => _json('GET', '');

  Future<void> consentToDocuments() => _json('POST', '/consent', {'scope': 'DOCUMENT_PROCESSING', 'granted': true});

  /// side: DATA_PAGE (passports) or FRONT / BACK (cards).
  Future<Map<String, dynamic>> uploadDocument(String side, Uint8List jpeg) =>
      _multipart('/documents', {'side': side}, [_jpeg('file', jpeg, 'capture.jpg')]);

  /// Live framing feedback for auto-capture: `ready` when a whole card is in view, sharp and big enough.
  /// Advisory: nothing is stored and no attempt is used.
  Future<Map<String, dynamic>> documentGuide(String side, Uint8List frame) =>
      _multipart('/documents/guide', {'side': side}, [_jpeg('frame', frame, 'frame.jpg')],
          timeout: const Duration(seconds: 15));

  Future<Map<String, dynamic>> uploadSelfie(Uint8List jpeg) =>
      _multipart('/selfie', {'biometric_consent': 'true'}, [_jpeg('file', jpeg, 'selfie.jpg')]);

  /// A single-use, randomly ordered head-movement challenge.
  Future<Map<String, dynamic>> livenessChallenge() => _json('POST', '/liveness/challenge', {});

  /// Advisory live feedback for one frame of an open challenge. Uses nothing up and stores nothing.
  Future<Map<String, dynamic>> livenessGuide({required String challengeId, required String nonce, required int step,
      required Uint8List frame, Uint8List? baseline, List<Uint8List> baselineExtra = const [], bool holding = false}) {
    // `holding` lets the server keep a held movement through a small wobble (advisory hysteresis, never evidence).
    return _multipart('/liveness/guide', {'challenge_id': challengeId, 'nonce': nonce, 'step': '$step', 'holding': '$holding'}, [
      _jpeg('frame', frame, 'frame.jpg'),
      if (baseline != null) _jpeg('baseline', baseline, 'baseline.jpg'),
      for (var i = 0; i < baselineExtra.length; i++) _jpeg('baseline_extra', baselineExtra[i], 'baseline-${i + 1}.jpg'),
    ], timeout: const Duration(seconds: 15));
  }

  /// Submits the frames; the server judges the whole challenge again from them.
  Future<Map<String, dynamic>> submitLiveness(
      {required String challengeId, required String nonce, required List<Uint8List> frames, required List<int> steps}) {
    return _multipart('/liveness', {'challenge_id': challengeId, 'nonce': nonce, 'frame_steps': steps.join(',')},
        [for (var i = 0; i < frames.length; i++) _jpeg('frames', frames[i], 'frame-$i.jpg')]);
  }
}
