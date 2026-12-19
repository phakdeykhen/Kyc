import 'dart:ui' show ImageFilter, PlatformDispatcher;

import 'package:flutter/material.dart';

/// The app's look: white "liquid glass" — frosted translucent panels over a soft light gradient,
/// one blue accent, dark ink text. The layout follows the web's hosted SDK (sdk.css).
class Sdk {
  static const accent = Color(0xFF0A84FF);
  static const page = Color(0xFFF2F5FB);
  static const panel = Color(0x8CFFFFFF); // glass, 55 %
  static const sheet = Color(0xB3FFFFFF); // glass, 70 %
  static const line = Color(0x1A0F172A); // hairline
  static const rim = Color(0xCCFFFFFF); // the bright glass edge
  static const field = Color(0x99FFFFFF);
  static const ink = Color(0xFF0F172A);
  static const muted = Color(0xFF64748B);
  static const soft = Color(0xFF475569);
  static const body = Color(0xFF334155);
  static const label = Color(0xFF1E293B);
  static const faint = Color(0xFF94A3B8);
  static const link = Color(0xFF0A84FF);
  static const tipIcon = Color(0xFF0A84FF);
  static const ok = Color(0xFF16A34A);
  static const warn = Color(0xFFD97706);
  static const errorText = Color(0xFFB91C1C);
  static const sandboxText = Color(0xFFB45309);
  static const camera = Color(0xFF0D1117);

  static const h1 = TextStyle(fontSize: 26, height: 1.2, fontWeight: FontWeight.w700, color: ink, letterSpacing: -0.4);
  static const lead = TextStyle(fontSize: 15, height: 1.55, color: soft);
}

/// The soft background the glass sits on: white with faint blue and lilac light.
class GlassBackground extends StatelessWidget {
  const GlassBackground({super.key, required this.child});
  final Widget child;

  @override
  Widget build(BuildContext context) {
    return DecoratedBox(
      decoration: const BoxDecoration(
        gradient: LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: [Color(0xFFEAF2FF), Color(0xFFF8FAFF), Color(0xFFF1EEFF)],
        ),
      ),
      child: Stack(children: [
        const Positioned(top: -120, left: -80, child: _Glow(color: Color(0x4D7DB7FF), size: 320)),
        const Positioned(bottom: -140, right: -100, child: _Glow(color: Color(0x40B9A6FF), size: 360)),
        Positioned.fill(child: child),
      ]),
    );
  }
}

class _Glow extends StatelessWidget {
  const _Glow({required this.color, required this.size});
  final Color color;
  final double size;

  @override
  Widget build(BuildContext context) => IgnorePointer(
        child: Container(
          width: size,
          height: size,
          decoration: BoxDecoration(shape: BoxShape.circle, gradient: RadialGradient(colors: [color, color.withValues(alpha: 0)])),
        ),
      );
}

/// A frosted glass panel: blurs what is behind it, a translucent white fill, a bright rim and a
/// soft shadow.
class Glass extends StatelessWidget {
  const Glass({super.key, required this.child, this.radius = const BorderRadius.all(Radius.circular(24)), this.fill = Sdk.sheet,
      this.blur = 24, this.padding, this.shadow = true});
  final Widget child;
  final BorderRadius radius;
  final Color fill;
  final double blur;
  final EdgeInsetsGeometry? padding;
  final bool shadow;

  @override
  Widget build(BuildContext context) {
    return DecoratedBox(
      decoration: BoxDecoration(
        borderRadius: radius,
        boxShadow: shadow ? const [BoxShadow(color: Color(0x140F172A), blurRadius: 30, offset: Offset(0, 12))] : null,
      ),
      child: ClipRRect(
        borderRadius: radius,
        child: BackdropFilter(
          filter: ImageFilter.blur(sigmaX: blur, sigmaY: blur),
          child: Container(
            padding: padding,
            decoration: BoxDecoration(
              borderRadius: radius,
              gradient: LinearGradient(
                begin: Alignment.topLeft,
                end: Alignment.bottomRight,
                colors: [fill, Color.lerp(fill, const Color(0x00FFFFFF), .35)!],
              ),
              border: Border.all(color: Sdk.rim, width: 1),
            ),
            child: child,
          ),
        ),
      ),
    );
  }
}

/// A light Material theme in the glass colours, used across the whole app.
ThemeData sdkTheme() {
  final scheme = ColorScheme.fromSeed(seedColor: Sdk.accent, brightness: Brightness.light).copyWith(
    primary: Sdk.accent,
    onPrimary: Colors.white,
    surface: Colors.white,
    onSurface: Sdk.ink,
    onSurfaceVariant: Sdk.soft,
    outline: Sdk.faint,
    outlineVariant: const Color(0xFFE2E8F0),
    surfaceContainerHighest: const Color(0xFFF1F5F9),
    primaryContainer: const Color(0xFFE0EDFF),
    onPrimaryContainer: const Color(0xFF0B3B8C),
    error: Sdk.errorText,
  );
  final button = RoundedRectangleBorder(borderRadius: BorderRadius.circular(16));
  return ThemeData(
    useMaterial3: true,
    brightness: Brightness.light,
    colorScheme: scheme,
    scaffoldBackgroundColor: Colors.transparent,
    textTheme: ThemeData(brightness: Brightness.light).textTheme.apply(bodyColor: Sdk.ink, displayColor: Sdk.ink),
    appBarTheme: const AppBarTheme(backgroundColor: Colors.transparent, surfaceTintColor: Colors.transparent, foregroundColor: Sdk.ink,
        elevation: 0, scrolledUnderElevation: 0),
    cardTheme: CardThemeData(
      elevation: 0,
      color: const Color(0xB3FFFFFF),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(24), side: const BorderSide(color: Sdk.rim)),
      margin: EdgeInsets.zero,
    ),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: const Color(0x99FFFFFF),
      border: OutlineInputBorder(borderRadius: BorderRadius.circular(14), borderSide: const BorderSide(color: Color(0xFFE2E8F0))),
      enabledBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(14), borderSide: const BorderSide(color: Color(0xFFE2E8F0))),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        backgroundColor: Sdk.accent,
        foregroundColor: Colors.white,
        disabledBackgroundColor: Sdk.accent.withValues(alpha: .45),
        disabledForegroundColor: Colors.white,
        minimumSize: const Size.fromHeight(54),
        shape: button,
        elevation: 0,
        textStyle: const TextStyle(fontSize: 17, fontWeight: FontWeight.w600),
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        foregroundColor: Sdk.ink,
        backgroundColor: const Color(0x99FFFFFF),
        side: const BorderSide(color: Sdk.rim),
        minimumSize: const Size.fromHeight(54),
        shape: button,
      ),
    ),
    iconButtonTheme: IconButtonThemeData(style: IconButton.styleFrom(foregroundColor: Sdk.soft)),
    dialogTheme: const DialogThemeData(backgroundColor: Color(0xF2FFFFFF)),
    popupMenuTheme: const PopupMenuThemeData(color: Color(0xF2FFFFFF)),
  );
}

enum SdkLang { en, km }

/// The chosen language, shared by every SDK screen for the life of the app.
final sdkLang = ValueNotifier<SdkLang>(
    PlatformDispatcher.instance.locale.languageCode == 'km' ? SdkLang.km : SdkLang.en);

/// Copy for the SDK screens, as on the web (sdkText.ts). The camera steps keep their English text.
class SdkText {
  const SdkText._({
    required this.secured,
    required this.sandbox,
    required this.welcomeTitle,
    required this.country,
    required this.document,
    required this.byClicking,
    required this.agreeDocument,
    required this.notice,
    required this.agreeFace,
    required this.agree,
    required this.guided,
    required this.docTitle,
    required this.docSides,
    required this.docTips,
    required this.faceTitle,
    required this.faceText,
    required this.faceTips,
    required this.continueLabel,
    required this.step,
    required this.processingDoc,
    required this.processingFinal,
    required this.processingHint,
    required this.checks,
    required this.slow,
    required this.done,
  });

  final String secured, sandbox, welcomeTitle, country, document, byClicking, agreeDocument, notice, agreeFace, agree, guided;
  final String Function(String doc) docTitle;
  final String Function(int sides) docSides;
  final List<String> docTips;
  final String faceTitle, faceText;
  final List<String> faceTips;
  final String continueLabel;
  final String Function(int i, int n) step;
  final String processingDoc, processingFinal, processingHint;
  final List<String> checks;
  final String slow, done;

  static SdkText of(SdkLang lang) => lang == SdkLang.km ? _km : _en;

  static final _en = SdkText._(
    secured: 'Secured by Verix',
    sandbox: 'Sandbox test',
    welcomeTitle: "Tell us where you're from",
    country: 'Country of residence',
    document: 'Document',
    byClicking: 'By clicking “Agree and continue”:',
    agreeDocument:
        'I acknowledge that my identity document will be photographed and its details read to verify my identity, as described in the',
    notice: 'Verix Notice of Personal Data Processing',
    agreeFace:
        'I agree that a selfie and a short face scan are compared with the photo on my document. Face data is encrypted and deleted after the retention period.',
    agree: 'Agree and continue',
    guided: 'Automatic checks may guide you during verification.',
    docTitle: (doc) => 'Get ready to scan your $doc',
    docSides: (n) => n > 1 ? 'You will photograph the front, then the back.' : 'You will photograph the photo page.',
    docTips: const ['Use good, even light', 'Place it on a plain, dark surface', 'Keep all four corners in the frame', 'Avoid glare and reflections'],
    faceTitle: 'Get ready for a face scan',
    faceText: 'We will take a selfie, then ask you to turn your head slowly. It takes about 20 seconds.',
    faceTips: const ['Face the light, not a window behind you', 'Remove glasses, hats and masks', 'Hold the phone at eye level', 'Only your face in view'],
    continueLabel: 'Continue',
    step: (i, n) => 'Step $i of $n',
    processingDoc: 'Checking your document',
    processingFinal: 'Verifying your identity',
    processingHint: 'This usually takes under a minute. Keep this page open.',
    checks: const ['Document quality', 'Data and security features', 'Face match and liveness', 'Final decision'],
    slow: 'Taking longer than usual? Check again',
    done: 'Done',
  );

  static final _km = SdkText._(
    secured: 'ការពារដោយ Verix',
    sandbox: 'ការសាកល្បង',
    welcomeTitle: 'ប្រាប់យើងថាអ្នកមកពីណា',
    country: 'ប្រទេសដែលអ្នករស់នៅ',
    document: 'ឯកសារ',
    byClicking: 'ដោយចុច “យល់ព្រម និងបន្ត”៖',
    agreeDocument:
        'ខ្ញុំទទួលស្គាល់ថា ឯកសារអត្តសញ្ញាណរបស់ខ្ញុំនឹងត្រូវថត ហើយព័ត៌មានត្រូវបានអាន ដើម្បីផ្ទៀងផ្ទាត់អត្តសញ្ញាណ ដូចមានចែងក្នុង',
    notice: 'សេចក្តីជូនដំណឹងរបស់ Verix ស្តីពីការដំណើរការទិន្នន័យផ្ទាល់ខ្លួន',
    agreeFace:
        'ខ្ញុំយល់ព្រមឱ្យប្រៀបធៀបរូបថតខ្លួនឯង និងការស្កេនមុខខ្លី ជាមួយរូបថតលើឯកសាររបស់ខ្ញុំ។ ទិន្នន័យមុខត្រូវបានអ៊ិនគ្រីប ហើយលុបចោលបន្ទាប់ពីរយៈពេលរក្សាទុក។',
    agree: 'យល់ព្រម និងបន្ត',
    guided: 'ការត្រួតពិនិត្យស្វ័យប្រវត្តិអាចណែនាំអ្នកពេលផ្ទៀងផ្ទាត់។',
    docTitle: (doc) => 'ត្រៀមស្កេន $doc របស់អ្នក',
    docSides: (n) => n > 1 ? 'អ្នកនឹងថតផ្នែកខាងមុខ បន្ទាប់មកខាងក្រោយ។' : 'អ្នកនឹងថតទំព័ររូបថត។',
    docTips: const ['ប្រើពន្លឺល្អ និងស្មើ', 'ដាក់លើផ្ទៃពណ៌ងងឹត', 'ឱ្យឃើញជ្រុងទាំងបួន', 'ជៀសវាងការចាំងពន្លឺ'],
    faceTitle: 'ត្រៀមស្កេនមុខ',
    faceText: 'យើងនឹងថតរូបខ្លួនឯង បន្ទាប់មកសុំឱ្យអ្នកបង្វិលក្បាលយឺតៗ។ ប្រហែល ២០ វិនាទី។',
    faceTips: const ['បែរមុខទៅរកពន្លឺ', 'ដោះវ៉ែនតា មួក និងម៉ាស់', 'កាន់ទូរសព្ទត្រឹមកម្រិតភ្នែក', 'មានតែមុខអ្នកប៉ុណ្ណោះ'],
    continueLabel: 'បន្ត',
    step: (i, n) => 'ជំហាន $i នៃ $n',
    processingDoc: 'កំពុងពិនិត្យឯកសាររបស់អ្នក',
    processingFinal: 'កំពុងផ្ទៀងផ្ទាត់អត្តសញ្ញាណ',
    processingHint: 'ជាធម្មតាចំណាយពេលតិចជាងមួយនាទី។ សូមកុំបិទទំព័រនេះ។',
    checks: const ['គុណភាពឯកសារ', 'ទិន្នន័យ និងលក្ខណៈសុវត្ថិភាព', 'ការផ្គូផ្គងមុខ', 'ការសម្រេចចុងក្រោយ'],
    slow: 'យូរជាងធម្មតា? ពិនិត្យម្តងទៀត',
    done: 'រួចរាល់',
  );
}
