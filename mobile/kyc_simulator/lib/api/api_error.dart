import 'dart:convert';

import 'package:http/http.dart' as http;

/// A failed call, with a message that is safe to show to the person using the app.
class ApiException implements Exception {
  ApiException(this.status, this.message, {this.reasonCode});

  final int status;
  final String message;
  final String? reasonCode;

  @override
  String toString() => message;
}

/// Decodes a JSON response, or throws [ApiException] with the server's `detail`.
dynamic decodeResponse(http.Response response) {
  dynamic body;
  try {
    body = response.body.isEmpty ? null : jsonDecode(utf8.decode(response.bodyBytes));
  } on FormatException {
    body = null;
  }
  if (response.statusCode >= 200 && response.statusCode < 300) return body;
  throw ApiException(response.statusCode, _message(response.statusCode, body),
      reasonCode: body is Map ? body['reason_code'] as String? : null);
}

String _message(int status, dynamic body) {
  final detail = body is Map ? body['detail'] : null;
  if (detail is String && detail.isNotEmpty) return detail;
  if (detail is List && detail.isNotEmpty) {
    final first = detail.first;
    if (first is Map && first['msg'] is String) return first['msg'] as String;
  }
  return switch (status) {
    401 => 'Please sign in again.',
    403 => 'You do not have permission for this.',
    404 => 'Not found.',
    409 => 'This step is no longer open. Refresh and try again.',
    413 => 'The photo is too large.',
    429 => 'Too many attempts. Wait a minute and try again.',
    >= 500 => 'The server is unavailable. Try again shortly.',
    _ => 'Something went wrong ($status).',
  };
}

/// Network failures (no connection, DNS, TLS) as an [ApiException].
Future<T> guarded<T>(Future<T> Function() call) async {
  try {
    return await call();
  } on ApiException {
    rethrow;
  } on Exception {
    throw ApiException(0, 'Cannot reach the server. Check the connection and the server address.');
  }
}
