import 'dart:ui' show PlatformDispatcher;

import 'package:flutter/material.dart';

/// The hosted-SDK look of the web verification page (Frontend/src/pages/verify/sdk/sdk.css):
/// slate panels, one accent colour, full-width rounded buttons.
class Sdk {
  static const accent = Color(0xFF2B86E0);
  static const page = Color(0xFF171B21);
  static const panel = Color(0xFF1D2229);
  static const sheet = Color(0xFF232931);
  static const line = Color(0xFF2F3640);
  static const field = Color(0xFF2B323B);
  static const muted = Color(0xFF8B95A3);
  static const soft = Color(0xFFA8B1BD);
  static const body = Color(0xFFD4DAE1);
  static const label = Color(0xFFE5E9EE);
  static const faint = Color(0xFF6B7480);
  static const link = Color(0xFF4EA1F3);
  static const tipIcon = Color(0xFF6DB3F8);
  static const ok = Color(0xFF22C55E);
  static const warn = Color(0xFFF59E0B);
  static const errorText = Color(0xFFFCA5A5);
  static const sandboxText = Color(0xFFFCD34D);
  static const camera = Color(0xFF0D1117);

  static const h1 = TextStyle(fontSize: 26, height: 1.2, fontWeight: FontWeight.w700, color: Colors.white, letterSpacing: -0.4);
  static const lead = TextStyle(fontSize: 15, height: 1.55, color: soft);
}

/// A dark Material theme in the SDK colours, so the camera steps and dialogs match the sheet.
ThemeData sdkTheme() {
  final scheme = ColorScheme.fromSeed(seedColor: Sdk.accent, brightness: Brightness.dark).copyWith(
    primary: Sdk.accent,
    onPrimary: Colors.white,
    surface: Sdk.sheet,
    onSurface: const Color(0xFFE8ECF1),
    onSurfaceVariant: Sdk.soft,
    outline: Sdk.muted,
    outlineVariant: Sdk.line,
    surfaceContainerHighest: Sdk.field,
    error: Sdk.errorText,
  );
  final button = RoundedRectangleBorder(borderRadius: BorderRadius.circular(12));
  return ThemeData(
    useMaterial3: true,
    brightness: Brightness.dark,
    colorScheme: scheme,
    scaffoldBackgroundColor: Sdk.page,
    textTheme: ThemeData(brightness: Brightness.dark).textTheme.apply(bodyColor: const Color(0xFFE8ECF1), displayColor: Colors.white),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        backgroundColor: Sdk.accent,
        foregroundColor: Colors.white,
        disabledBackgroundColor: Sdk.accent.withValues(alpha: .55),
        disabledForegroundColor: Colors.white70,
        minimumSize: const Size.fromHeight(54),
        shape: button,
        textStyle: const TextStyle(fontSize: 17, fontWeight: FontWeight.w500),
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        foregroundColor: Sdk.soft,
        side: const BorderSide(color: Sdk.line),
        minimumSize: const Size.fromHeight(54),
        shape: button,
      ),
    ),
    iconButtonTheme: IconButtonThemeData(style: IconButton.styleFrom(foregroundColor: Sdk.soft)),
    dialogTheme: const DialogThemeData(backgroundColor: Sdk.sheet),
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
