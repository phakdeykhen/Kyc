import 'package:flutter/material.dart';

const brandGreen = Color(0xFF7AC143);
const brandBlue = Color(0xFF0B57D0);

/// The KYC badge: a green tick hexagon-ish mark beside the "KYC" word.
class KycBadge extends StatelessWidget {
  const KycBadge({super.key, this.height = 36});
  final double height;

  @override
  Widget build(BuildContext context) {
    return Container(
      height: height,
      padding: EdgeInsets.symmetric(horizontal: height * .28),
      decoration: BoxDecoration(color: brandGreen, borderRadius: BorderRadius.circular(height / 2)),
      child: Row(mainAxisSize: MainAxisSize.min, children: [
        Icon(Icons.verified, color: Colors.white, size: height * .62),
        SizedBox(width: height * .14),
        Text('KYC', style: TextStyle(color: Colors.white, fontWeight: FontWeight.w800, fontSize: height * .46, letterSpacing: 1)),
      ]),
    );
  }
}

/// PASS / REVIEW / FAIL style chip.
class StatusChip extends StatelessWidget {
  const StatusChip(this.label, {super.key});
  final String label;

  @override
  Widget build(BuildContext context) {
    final upper = label.toUpperCase();
    final color = switch (upper) {
      'PASS' || 'VERIFIED' || 'COMPLETED' || 'ACCEPTED' || 'LIVE' || 'MATCH' => const Color(0xFF1E8E3E),
      'FAIL' || 'REJECTED' || 'FAILED' || 'SPOOF' || 'NO_MATCH' => const Color(0xFFD93025),
      'IN_PROGRESS' || 'PROCESSING' => brandBlue,
      _ => const Color(0xFFE37400),
    };
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(color: color.withValues(alpha: .14), borderRadius: BorderRadius.circular(99)),
      child: Text(humanize(label), style: TextStyle(color: color, fontWeight: FontWeight.w600, fontSize: 12)),
    );
  }
}

String humanize(String value) {
  final words = value.replaceAll('_', ' ').toLowerCase().trim();
  return words.isEmpty ? value : words[0].toUpperCase() + words.substring(1);
}
