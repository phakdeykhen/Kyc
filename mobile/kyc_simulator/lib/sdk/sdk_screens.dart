import 'dart:async';

import 'package:flutter/material.dart';

import 'sdk_art.dart';
import 'sdk_shell.dart';
import 'sdk_style.dart';

SdkText _text(BuildContext context) => SdkLangScope.textOf(context);

// ---------------------------------------------------------------------------------------------------
// Welcome: where the person is from, and one tap to agree (document and, when asked, face consent).

class SdkWelcome extends StatefulWidget {
  const SdkWelcome({
    super.key,
    required this.countryFlag,
    required this.countryName,
    required this.documentLabel,
    required this.includesFace,
    required this.busy,
    required this.onAgree,
    this.error,
  });

  final String countryFlag;
  final String countryName;
  final String documentLabel;
  final bool includesFace;
  final bool busy;
  final VoidCallback onAgree;
  final String? error;

  @override
  State<SdkWelcome> createState() => _SdkWelcomeState();
}

class _SdkWelcomeState extends State<SdkWelcome> {
  bool _noticeOpen = false;

  @override
  Widget build(BuildContext context) {
    final t = _text(context);
    return SdkSheet(
      screenKey: 'welcome',
      footer: Column(mainAxisSize: MainAxisSize.min, children: [
        SdkButton(label: t.agree, busy: widget.busy, onPressed: widget.onAgree),
        const SizedBox(height: 14),
        Text(t.guided, textAlign: TextAlign.center, style: const TextStyle(fontSize: 14, color: Sdk.muted)),
      ]),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Text(t.welcomeTitle, textAlign: TextAlign.center, style: Sdk.h1),
        const SizedBox(height: 32),
        _FieldLabel(t.country),
        // Set by the service that created the session, so it is shown but not changed here.
        _Field(
          leading: Text(widget.countryFlag, style: const TextStyle(fontSize: 24, height: 1)),
          label: widget.countryName,
          trailing: Icons.keyboard_arrow_down_rounded,
        ),
        const SizedBox(height: 16),
        _FieldLabel(t.document),
        _Field(
          leading: const Icon(Icons.badge_outlined, size: 24, color: Sdk.tipIcon),
          label: widget.documentLabel,
          trailing: Icons.check_rounded,
        ),
        const SizedBox(height: 28),
        Text(t.byClicking, style: _legal),
        const SizedBox(height: 8),
        Text.rich(TextSpan(style: _legal, children: [
          TextSpan(text: '${t.agreeDocument} '),
          WidgetSpan(
            alignment: PlaceholderAlignment.baseline,
            baseline: TextBaseline.alphabetic,
            child: GestureDetector(
              onTap: () => setState(() => _noticeOpen = !_noticeOpen),
              child: Text(t.notice,
                  style: _legal.copyWith(color: Sdk.link, decoration: TextDecoration.underline, decorationColor: Sdk.link)),
            ),
          ),
          const TextSpan(text: '.'),
        ])),
        if (widget.includesFace) ...[const SizedBox(height: 8), Text(t.agreeFace, style: _legal)],
        if (_noticeOpen) ...[
          const SizedBox(height: 16),
          SdkEnter(
            child: Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(color: Sdk.field, border: Border.all(color: Sdk.rim), borderRadius: BorderRadius.circular(14)),
              child: const Text(
                'We read your document and, if requested, compare your face with its photo, only to verify your identity for the '
                'service that sent you. Images are encrypted at rest, face templates are never shared through the API, and everything '
                'is deleted after the retention period. The service receives the decision and the document details it asked for.',
                style: TextStyle(fontSize: 14, height: 1.6, color: Sdk.body),
              ),
            ),
          ),
        ],
        if (widget.error != null) ...[const SizedBox(height: 16), SdkError(widget.error!)],
      ]),
    );
  }
}

const _legal = TextStyle(fontSize: 15.5, height: 1.6, color: Sdk.body);

class _FieldLabel extends StatelessWidget {
  const _FieldLabel(this.text);
  final String text;

  @override
  Widget build(BuildContext context) =>
      Padding(padding: const EdgeInsets.only(bottom: 8), child: Text(text, style: const TextStyle(fontSize: 16, color: Sdk.label)));
}

class _Field extends StatelessWidget {
  const _Field({required this.leading, required this.label, required this.trailing});
  final Widget leading;
  final String label;
  final IconData trailing;

  @override
  Widget build(BuildContext context) {
    return Container(
      constraints: const BoxConstraints(minHeight: 54),
      padding: const EdgeInsets.symmetric(horizontal: 16),
      decoration: BoxDecoration(color: Sdk.field, border: Border.all(color: Sdk.rim), borderRadius: BorderRadius.circular(14)),
      child: Row(children: [
        leading,
        const SizedBox(width: 12),
        Expanded(child: Text(label, style: const TextStyle(color: Sdk.ink, fontSize: 17))),
        Icon(trailing, color: Sdk.muted, size: 22),
      ]),
    );
  }
}

// ---------------------------------------------------------------------------------------------------
// Intros shown once before the camera opens.

const _docTipIcons = [Icons.wb_sunny_outlined, Icons.contrast_rounded, Icons.crop_free_rounded, Icons.flashlight_off_outlined];
const _faceTipIcons = [Icons.lightbulb_outline_rounded, Icons.visibility_off_outlined, Icons.smartphone_rounded, Icons.person_outline_rounded];

class SdkIntro extends StatelessWidget {
  const SdkIntro.document({super.key, required String this.documentLabel, required this.sideCount, required this.onContinue}) : face = false;
  const SdkIntro.face({super.key, required this.onContinue})
      : face = true,
        documentLabel = null,
        sideCount = 0;

  final bool face;
  final String? documentLabel;
  final int sideCount;
  final VoidCallback onContinue;

  @override
  Widget build(BuildContext context) {
    final t = _text(context);
    final tips = face ? t.faceTips : t.docTips;
    final icons = face ? _faceTipIcons : _docTipIcons;
    return SdkSheet(
      screenKey: face ? 'intro-face' : 'intro-document',
      footer: SdkButton(label: t.continueLabel, trailing: Icons.arrow_forward_rounded, onPressed: onContinue),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        const SizedBox(height: 6),
        if (face) const FaceArt() else const DocumentArt(),
        const SizedBox(height: 28),
        Text(face ? t.faceTitle : t.docTitle(documentLabel!), textAlign: TextAlign.center, style: Sdk.h1),
        const SizedBox(height: 10),
        Text(face ? t.faceText : t.docSides(sideCount), textAlign: TextAlign.center, style: Sdk.lead),
        const SizedBox(height: 22),
        LayoutBuilder(builder: (context, box) {
          final two = box.maxWidth >= 420;
          final width = two ? (box.maxWidth - 10) / 2 : box.maxWidth;
          return Wrap(spacing: 10, runSpacing: 10, children: [
            for (var i = 0; i < tips.length; i++)
              SizedBox(
                width: width,
                child: SdkEnter(delay: Duration(milliseconds: 120 + i * 70), child: _Tip(icon: icons[i], text: tips[i])),
              ),
          ]);
        }),
      ]),
    );
  }
}

class _Tip extends StatelessWidget {
  const _Tip({required this.icon, required this.text});
  final IconData icon;
  final String text;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(color: Sdk.field, border: Border.all(color: Sdk.rim), borderRadius: BorderRadius.circular(14)),
      child: Row(children: [
        Container(
          width: 30,
          height: 30,
          decoration: BoxDecoration(color: Sdk.accent.withValues(alpha: .16), borderRadius: BorderRadius.circular(9)),
          child: Icon(icon, size: 16, color: Sdk.tipIcon),
        ),
        const SizedBox(width: 10),
        Expanded(child: Text(text, style: const TextStyle(fontSize: 14, color: Sdk.body))),
      ]),
    );
  }
}

// ---------------------------------------------------------------------------------------------------
// Waiting while the server works. The checklist is a reassurance timeline, not real per-check status.

const _slowAfter = Duration(seconds: 90);

class SdkProcessing extends StatefulWidget {
  const SdkProcessing({super.key, required this.readingDocument, required this.onRefresh});
  final bool readingDocument;
  final VoidCallback onRefresh;

  @override
  State<SdkProcessing> createState() => _SdkProcessingState();
}

class _SdkProcessingState extends State<SdkProcessing> {
  int _tick = 0;
  bool _slow = false;
  Timer? _step;
  Timer? _late;

  @override
  void initState() {
    super.initState();
    _step = Timer.periodic(const Duration(milliseconds: 1600), (_) => setState(() => _tick++));
    _late = Timer(_slowAfter, () => setState(() => _slow = true));
  }

  @override
  void dispose() {
    _step?.cancel();
    _late?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final t = _text(context);
    final reading = widget.readingDocument;
    final items = reading ? t.checks.take(2).toList() : t.checks;
    // The last item keeps spinning until the server moves the session on.
    final active = _tick.clamp(0, items.length - 1);
    return SdkSheet(
      screenKey: reading ? 'processing-doc' : 'processing-final',
      child: Semantics(
        liveRegion: true,
        child: Column(children: [
          const SizedBox(height: 16),
          ProcessingArt(icon: reading ? Icons.badge_outlined : Icons.admin_panel_settings_outlined),
          const SizedBox(height: 28),
          Text(reading ? t.processingDoc : t.processingFinal, textAlign: TextAlign.center, style: Sdk.h1),
          const SizedBox(height: 10),
          Text(t.processingHint, textAlign: TextAlign.center, style: Sdk.lead),
          const SizedBox(height: 24),
          ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 330),
            child: Column(children: [
              for (var i = 0; i < items.length; i++)
                Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: _Check(items[i], i < active ? ProgressState.done : i == active ? ProgressState.active : ProgressState.todo),
                ),
            ]),
          ),
          if (_slow) ...[
            const SizedBox(height: 14),
            TextButton.icon(
              onPressed: widget.onRefresh,
              icon: const Icon(Icons.refresh, size: 16, color: Sdk.tipIcon),
              label: Text(t.slow, style: const TextStyle(fontSize: 14, color: Sdk.tipIcon)),
            ),
          ],
        ]),
      ),
    );
  }
}

class _Check extends StatelessWidget {
  const _Check(this.label, this.state);
  final String label;
  final ProgressState state;

  @override
  Widget build(BuildContext context) {
    final color = switch (state) { ProgressState.active => Sdk.label, ProgressState.done => Sdk.body, ProgressState.todo => Sdk.faint };
    final Widget mark = switch (state) {
      ProgressState.active => const CheckSpinner(),
      ProgressState.done => Container(
          width: 24,
          height: 24,
          decoration: const BoxDecoration(shape: BoxShape.circle, color: Sdk.ok),
          child: const Icon(Icons.check_rounded, size: 15, color: Colors.white),
        ),
      ProgressState.todo => Container(
          width: 24,
          height: 24,
          decoration: BoxDecoration(shape: BoxShape.circle, border: Border.all(color: const Color(0xFFCBD5E1), width: 2)),
        ),
    };
    return Row(children: [
      AnimatedSwitcher(duration: const Duration(milliseconds: 300), child: KeyedSubtree(key: ValueKey(state), child: mark)),
      const SizedBox(width: 12),
      Expanded(
        child: AnimatedDefaultTextStyle(
          duration: const Duration(milliseconds: 300),
          style: TextStyle(fontSize: 15, color: color),
          child: Text(label),
        ),
      ),
    ]);
  }
}
