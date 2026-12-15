import { createContext, useContext } from "react";

// Copy for the partner (hosted SDK) screens. The capture stages keep their own English text.

export type SdkLang = "en" | "km";

const TEXT = {
  en: {
    secured: "Secured by Verix",
    requestedBy: "Verification for",
    sandbox: "Sandbox test",
    welcomeTitle: "Tell us where you're from",
    country: "Country of residence",
    document: "Document",
    byClicking: "By clicking “Agree and continue”:",
    agreeDocument: "I acknowledge that my identity document will be photographed and its details read to verify my identity, as described in the",
    notice: "Verix Notice of Personal Data Processing",
    agreeFace: "I agree that a selfie and a short face scan are compared with the photo on my document. Face data is encrypted and deleted after the retention period.",
    agree: "Agree and continue",
    guided: "Automatic checks may guide you during verification.",
    docTitle: (doc: string) => `Get ready to scan your ${doc}`,
    docSides: (n: number) => (n > 1 ? "You will photograph the front, then the back." : "You will photograph the photo page."),
    docTips: ["Use good, even light", "Place it on a plain, dark surface", "Keep all four corners in the frame", "Avoid glare and reflections"],
    faceTitle: "Get ready for a face scan",
    faceText: "We will take a selfie, then ask you to turn your head slowly. It takes about 20 seconds.",
    faceTips: ["Face the light, not a window behind you", "Remove glasses, hats and masks", "Hold the phone at eye level", "Only your face in view"],
    continue: "Continue",
    step: (i: number, n: number) => `Step ${i} of ${n}`,
    processingDoc: "Checking your document",
    processingFinal: "Verifying your identity",
    processingHint: "This usually takes under a minute. Keep this page open.",
    checks: ["Document quality", "Data and security features", "Face match and liveness", "Final decision"],
    slow: "Taking longer than usual? Check again",
    returnTo: (name: string) => `Return to ${name}`,
  },
  km: {
    secured: "ការពារដោយ Verix",
    requestedBy: "ការផ្ទៀងផ្ទាត់សម្រាប់",
    sandbox: "ការសាកល្បង",
    welcomeTitle: "ប្រាប់យើងថាអ្នកមកពីណា",
    country: "ប្រទេសដែលអ្នករស់នៅ",
    document: "ឯកសារ",
    byClicking: "ដោយចុច “យល់ព្រម និងបន្ត”៖",
    agreeDocument: "ខ្ញុំទទួលស្គាល់ថា ឯកសារអត្តសញ្ញាណរបស់ខ្ញុំនឹងត្រូវថត ហើយព័ត៌មានត្រូវបានអាន ដើម្បីផ្ទៀងផ្ទាត់អត្តសញ្ញាណ ដូចមានចែងក្នុង",
    notice: "សេចក្តីជូនដំណឹងរបស់ Verix ស្តីពីការដំណើរការទិន្នន័យផ្ទាល់ខ្លួន",
    agreeFace: "ខ្ញុំយល់ព្រមឱ្យប្រៀបធៀបរូបថតខ្លួនឯង និងការស្កេនមុខខ្លី ជាមួយរូបថតលើឯកសាររបស់ខ្ញុំ។ ទិន្នន័យមុខត្រូវបានអ៊ិនគ្រីប ហើយលុបចោលបន្ទាប់ពីរយៈពេលរក្សាទុក។",
    agree: "យល់ព្រម និងបន្ត",
    guided: "ការត្រួតពិនិត្យស្វ័យប្រវត្តិអាចណែនាំអ្នកពេលផ្ទៀងផ្ទាត់។",
    docTitle: (doc: string) => `ត្រៀមស្កេន ${doc} របស់អ្នក`,
    docSides: (n: number) => (n > 1 ? "អ្នកនឹងថតផ្នែកខាងមុខ បន្ទាប់មកខាងក្រោយ។" : "អ្នកនឹងថតទំព័ររូបថត។"),
    docTips: ["ប្រើពន្លឺល្អ និងស្មើ", "ដាក់លើផ្ទៃពណ៌ងងឹត", "ឱ្យឃើញជ្រុងទាំងបួន", "ជៀសវាងការចាំងពន្លឺ"],
    faceTitle: "ត្រៀមស្កេនមុខ",
    faceText: "យើងនឹងថតរូបខ្លួនឯង បន្ទាប់មកសុំឱ្យអ្នកបង្វិលក្បាលយឺតៗ។ ប្រហែល ២០ វិនាទី។",
    faceTips: ["បែរមុខទៅរកពន្លឺ", "ដោះវ៉ែនតា មួក និងម៉ាស់", "កាន់ទូរសព្ទត្រឹមកម្រិតភ្នែក", "មានតែមុខអ្នកប៉ុណ្ណោះ"],
    continue: "បន្ត",
    step: (i: number, n: number) => `ជំហាន ${i} នៃ ${n}`,
    processingDoc: "កំពុងពិនិត្យឯកសាររបស់អ្នក",
    processingFinal: "កំពុងផ្ទៀងផ្ទាត់អត្តសញ្ញាណ",
    processingHint: "ជាធម្មតាចំណាយពេលតិចជាងមួយនាទី។ សូមកុំបិទទំព័រនេះ។",
    checks: ["គុណភាពឯកសារ", "ទិន្នន័យ និងលក្ខណៈសុវត្ថិភាព", "ការផ្គូផ្គងមុខ", "ការសម្រេចចុងក្រោយ"],
    slow: "យូរជាងធម្មតា? ពិនិត្យម្តងទៀត",
    returnTo: (name: string) => `ត្រឡប់ទៅ ${name}`,
  },
} as const;

export type SdkText = (typeof TEXT)["en"];

export function sdkText(lang: SdkLang): SdkText {
  return TEXT[lang] as unknown as SdkText;
}

export const SdkLangContext = createContext<SdkLang>("en");

export function useSdkText(): SdkText {
  return sdkText(useContext(SdkLangContext));
}

const LANG_KEY = "kyc-sdk-lang";

export function savedLang(): SdkLang {
  try {
    const saved = localStorage.getItem(LANG_KEY);
    if (saved === "en" || saved === "km") return saved;
  } catch {
    // storage blocked
  }
  return typeof navigator !== "undefined" && navigator.language?.toLowerCase().startsWith("km") ? "km" : "en";
}

export function saveLang(lang: SdkLang): void {
  try {
    localStorage.setItem(LANG_KEY, lang);
  } catch {
    // storage blocked
  }
}
