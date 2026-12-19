import 'package:flutter/material.dart';

import 'sdk_style.dart';

enum ProgressState { done, active, todo }

/// Page frame like the web's hosted SDK: the partner on top, then one verification widget with a
/// step bar and a language switch, the current screen in a sheet, and "Powered by" below.
class SdkShell extends StatelessWidget {
  const SdkShell({super.key, required this.partnerName, required this.child, this.progress, this.sandbox = true, this.onClose});

  final String partnerName;
  final Widget child;

  /// One entry per step; null on screens without a step (loading, result).
  final List<ProgressState>? progress;
  final bool sandbox;
  final VoidCallback? onClose;

  @override
  Widget build(BuildContext context) {
    final name = partnerName.trim().isEmpty ? 'Verification' : partnerName.trim();
    return Theme(
      data: sdkTheme(),
      child: ValueListenableBuilder<SdkLang>(
        valueListenable: sdkLang,
        builder: (context, lang, _) {
          final t = SdkText.of(lang);
          return Scaffold(
            backgroundColor: Sdk.page,
            body: SafeArea(
              child: Column(children: [
                _Header(name: name, secured: t.secured, sandbox: sandbox ? t.sandbox : null, onClose: onClose),
                Expanded(
                  child: Container(
                    margin: const EdgeInsets.symmetric(horizontal: 8),
                    clipBehavior: Clip.antiAlias,
                    decoration: BoxDecoration(color: Sdk.panel, borderRadius: BorderRadius.circular(20)),
                    child: Column(children: [
                      Padding(
                        padding: const EdgeInsets.fromLTRB(14, 14, 14, 14),
                        child: Row(children: [
                          Expanded(
                            child: Align(
                              alignment: Alignment.centerLeft,
                              child: progress == null || progress!.isEmpty ? const SizedBox(height: 40) : _ProgressBar(progress!, t),
                            ),
                          ),
                          const SizedBox(width: 12),
                          _LangButton(lang),
                        ]),
                      ),
                      Expanded(
                        child: Container(
                          width: double.infinity,
                          clipBehavior: Clip.antiAlias,
                          decoration: const BoxDecoration(
                            color: Sdk.sheet,
                            borderRadius: BorderRadius.vertical(top: Radius.circular(22)),
                            border: Border(
                              top: BorderSide(color: Sdk.line),
                              left: BorderSide(color: Sdk.line),
                              right: BorderSide(color: Sdk.line),
                            ),
                          ),
                          child: SdkLangScope(lang: lang, child: child),
                        ),
                      ),
                    ]),
                  ),
                ),
                const Padding(
                  padding: EdgeInsets.fromLTRB(16, 12, 16, 12),
                  child: Row(mainAxisAlignment: MainAxisAlignment.center, children: [
                    Icon(Icons.verified_user_outlined, size: 14, color: Sdk.faint),
                    SizedBox(width: 6),
                    Text('Powered by Verix · Encrypted end to end', style: TextStyle(fontSize: 12, color: Sdk.faint)),
                  ]),
                ),
              ]),
            ),
          );
        },
      ),
    );
  }
}

class _Header extends StatelessWidget {
  const _Header({required this.name, required this.secured, required this.sandbox, required this.onClose});
  final String name;
  final String secured;
  final String? sandbox;
  final VoidCallback? onClose;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 12, 8, 8),
      child: Row(children: [
        Container(
          width: 34,
          height: 34,
          alignment: Alignment.center,
          decoration: BoxDecoration(color: Sdk.accent, borderRadius: BorderRadius.circular(10)),
          child: Text(name.characters.first.toUpperCase(),
              style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w700, fontSize: 15)),
        ),
        const SizedBox(width: 10),
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(name, maxLines: 1, overflow: TextOverflow.ellipsis,
                style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w600, fontSize: 15)),
            Row(children: [
              const Icon(Icons.lock, size: 11, color: Sdk.muted),
              const SizedBox(width: 4),
              Text(secured, style: const TextStyle(color: Sdk.muted, fontSize: 11)),
            ]),
          ]),
        ),
        if (sandbox != null)
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 3),
            decoration: BoxDecoration(color: const Color(0xFFFBBF24).withValues(alpha: .15), borderRadius: BorderRadius.circular(99)),
            child: Text(sandbox!, style: const TextStyle(color: Sdk.sandboxText, fontSize: 11, fontWeight: FontWeight.w500)),
          ),
        if (onClose != null)
          IconButton(tooltip: 'Close', onPressed: onClose, icon: const Icon(Icons.close, color: Sdk.muted, size: 22)),
      ]),
    );
  }
}

class _ProgressBar extends StatelessWidget {
  const _ProgressBar(this.progress, this.t);
  final List<ProgressState> progress;
  final SdkText t;

  @override
  Widget build(BuildContext context) {
    final active = progress.indexOf(ProgressState.active);
    return Semantics(
      label: t.step(active < 0 ? 1 : active + 1, progress.length),
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 220),
        child: Row(children: [
          for (var i = 0; i < progress.length; i++) ...[
            if (i > 0) const SizedBox(width: 4),
            Expanded(child: _Segment(progress[i])),
          ],
        ]),
      ),
    );
  }
}

class _Segment extends StatelessWidget {
  const _Segment(this.state);
  final ProgressState state;

  @override
  Widget build(BuildContext context) {
    final fill = switch (state) { ProgressState.done => 1.0, ProgressState.active => .45, ProgressState.todo => 0.0 };
    return ClipRRect(
      borderRadius: BorderRadius.circular(99),
      child: SizedBox(
        height: 4,
        child: Stack(fit: StackFit.expand, children: [
          const ColoredBox(color: Sdk.line),
          TweenAnimationBuilder<double>(
            tween: Tween(end: fill),
            duration: const Duration(milliseconds: 500),
            curve: const Cubic(.2, .8, .2, 1),
            builder: (context, value, _) => FractionallySizedBox(
              alignment: Alignment.centerLeft,
              widthFactor: value,
              child: const ColoredBox(color: Sdk.accent),
            ),
          ),
        ]),
      ),
    );
  }
}

class _LangButton extends StatelessWidget {
  const _LangButton(this.lang);
  final SdkLang lang;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      label: 'Change language',
      child: InkWell(
        borderRadius: BorderRadius.circular(99),
        onTap: () => sdkLang.value = lang == SdkLang.en ? SdkLang.km : SdkLang.en,
        child: Container(
          height: 40,
          padding: const EdgeInsets.symmetric(horizontal: 16),
          decoration: BoxDecoration(border: Border.all(color: Sdk.line), borderRadius: BorderRadius.circular(99)),
          child: Row(mainAxisSize: MainAxisSize.min, children: [
            const Icon(Icons.language, size: 18, color: Sdk.soft),
            const SizedBox(width: 8),
            Text(lang == SdkLang.en ? 'En' : 'ខ្មែរ', style: const TextStyle(color: Sdk.soft, fontSize: 15)),
          ]),
        ),
      ),
    );
  }
}

/// Content of the sheet: a scrolling body and an optional footer split off by a line.
/// A new [screenKey] slides the screen up and fades it in.
class SdkSheet extends StatelessWidget {
  const SdkSheet({super.key, required this.child, this.footer, this.screenKey});
  final Widget child;
  final Widget? footer;
  final String? screenKey;

  @override
  Widget build(BuildContext context) {
    return SdkEnter(
      key: ValueKey(screenKey),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Expanded(child: SingleChildScrollView(padding: const EdgeInsets.fromLTRB(22, 26, 22, 22), child: child)),
        if (footer != null)
          Container(
            padding: const EdgeInsets.fromLTRB(22, 16, 22, 20),
            decoration: const BoxDecoration(border: Border(top: BorderSide(color: Sdk.line))),
            child: footer,
          ),
      ]),
    );
  }
}

/// Slides up 14 px and fades in, after an optional [delay].
class SdkEnter extends StatefulWidget {
  const SdkEnter({super.key, required this.child, this.delay = Duration.zero});
  final Widget child;
  final Duration delay;

  @override
  State<SdkEnter> createState() => _SdkEnterState();
}

class _SdkEnterState extends State<SdkEnter> with SingleTickerProviderStateMixin {
  late final _controller = AnimationController(vsync: this, duration: const Duration(milliseconds: 420));
  late final _curve = CurvedAnimation(parent: _controller, curve: const Cubic(.2, .8, .2, 1));

  @override
  void initState() {
    super.initState();
    Future<void>.delayed(widget.delay, () {
      if (mounted) _controller.forward();
    });
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (MediaQuery.of(context).disableAnimations) return widget.child;
    return AnimatedBuilder(
      animation: _curve,
      child: widget.child,
      builder: (context, child) => Opacity(
        opacity: _curve.value,
        child: Transform.translate(offset: Offset(0, 14 * (1 - _curve.value)), child: child),
      ),
    );
  }
}

/// Full-width accent button with an optional spinner, like `.sdk-btn`.
class SdkButton extends StatelessWidget {
  const SdkButton({super.key, required this.label, required this.onPressed, this.busy = false, this.trailing});
  final String label;
  final VoidCallback? onPressed;
  final bool busy;
  final IconData? trailing;

  @override
  Widget build(BuildContext context) {
    return FilledButton(
      onPressed: busy ? null : onPressed,
      child: Row(mainAxisAlignment: MainAxisAlignment.center, children: [
        if (busy) ...[
          const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2.4, color: Colors.white)),
          const SizedBox(width: 10),
        ],
        Flexible(child: Text(label, textAlign: TextAlign.center)),
        if (trailing != null) ...[const SizedBox(width: 8), Icon(trailing, size: 20)],
      ]),
    );
  }
}

/// A red alert box, like the web's error banner, with an optional retry.
class SdkError extends StatelessWidget {
  const SdkError(this.message, {super.key, this.onRetry});
  final String message;
  final VoidCallback? onRetry;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
      decoration: BoxDecoration(color: Colors.red.withValues(alpha: .1), borderRadius: BorderRadius.circular(12)),
      child: Row(children: [
        Expanded(child: Text(message, style: const TextStyle(color: Sdk.errorText, fontSize: 14))),
        if (onRetry != null)
          TextButton(
            onPressed: onRetry,
            child: const Text('Try again', style: TextStyle(color: Sdk.errorText, decoration: TextDecoration.underline)),
          ),
      ]),
    );
  }
}

/// The chosen language for the screens in the sheet; they rebuild when it changes.
class SdkLangScope extends InheritedWidget {
  const SdkLangScope({super.key, required this.lang, required super.child});
  final SdkLang lang;

  static SdkText textOf(BuildContext context) =>
      SdkText.of(context.dependOnInheritedWidgetOfExactType<SdkLangScope>()?.lang ?? sdkLang.value);

  @override
  bool updateShouldNotify(SdkLangScope oldWidget) => oldWidget.lang != lang;
}
