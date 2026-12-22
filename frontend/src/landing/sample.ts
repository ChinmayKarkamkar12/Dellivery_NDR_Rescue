import type { Language } from "../chat/api";

/** The landing page's sample conversation. Bot lines are the bot's real templates
 * (backend/app/agent/templates.py), filled the same way, so the sample can't drift into
 * promises the bot would never make. */

export interface Line {
  from: "bot" | "customer";
  text: string;
}

const WEEKDAYS: Record<Language, readonly string[]> = {
  en: ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"],
  hinglish: ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"],
  hi: ["रविवार", "सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार"],
  ta: ["ஞாயிறு", "திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி"],
};
const RELATIVE: Record<Language, readonly [string, string]> = {
  en: ["tomorrow", "day after tomorrow"],
  hinglish: ["kal", "parso"],
  hi: ["कल", "परसों"],
  ta: ["நாளை", "நாளை மறுநாள்"],
};
const EVENING: Record<Language, string> = {
  en: "evening (5 to 9 pm)",
  hinglish: "shaam (5 se 9 baje)",
  hi: "शाम (5 से 9 बजे)",
  ta: "மாலை (5 முதல் 9 மணி)",
};
const BRAND = "Neem & Co.";
const AMOUNT = "₹499";

/** Tomorrow, or the day after when tomorrow is a Sunday (no deliveries): the word the
 * customer uses, and the bot's label for it, e.g. "tomorrow (Wednesday 23/12)". */
export function sampleDay(today: Date, language: Language): { word: string; label: string } {
  const after = (days: number) => new Date(today.getFullYear(), today.getMonth(), today.getDate() + days);
  const offset = after(1).getDay() === 0 ? 2 : 1;
  const day = after(offset);
  const dd = String(day.getDate()).padStart(2, "0");
  const mm = String(day.getMonth() + 1).padStart(2, "0");
  const word = RELATIVE[language][offset - 1] ?? "";
  return { word, label: `${word} (${WEEKDAYS[language][day.getDay()]} ${dd}/${mm})` };
}

export function sampleChat(language: Language, today: Date): Line[] {
  const { word, label: day } = sampleDay(today, language);
  const slot = EVENING[language];
  const bot = (text: string): Line => ({ from: "bot", text });
  const customer = (text: string): Line => ({ from: "customer", text });
  switch (language) {
    case "hi":
      return [
        bot(
          `नमस्ते, Dellivery से आपके ${BRAND} ऑर्डर (कैश ऑन डिलीवरी, ${AMOUNT}) के बारे में संदेश। आज हमारा कूरियर आपसे संपर्क नहीं कर पाया। क्या आपको यह अभी भी चाहिए? अगर हाँ, तो दिन और समय बताइए: सुबह, दोपहर या शाम।`,
        ),
        customer(`हाँ चाहिए, ${word} शाम को भेज दो`),
        bot(`पुष्टि के लिए: हम ${day} को ${slot} में डिलीवर करेंगे। क्या मैं बुक कर दूँ? (हाँ/नहीं)`),
        customer("हाँ"),
        bot(`बुक हो गया। आपकी डिलीवरी ${day} को ${slot} में तय है। कृपया ${AMOUNT} नकद तैयार रखिए।`),
      ];
    case "hinglish":
      return [
        bot(
          `Hi, Dellivery se aapke ${BRAND} order (cash on delivery, ${AMOUNT}) ke baare mein. Aaj humara courier aapse contact nahi kar paya. Kya aapko yeh abhi bhi chahiye? Haan toh din aur time bataiye: subah, dopahar ya shaam.`,
        ),
        customer(`haan chahiye, ${word} shaam ko bhej do`),
        bot(`Confirm karne ke liye: hum ${day} ko ${slot} mein deliver karenge. Book kar doon? (haan/nahi)`),
        customer("haan"),
        bot(`Book ho gaya. Aapki delivery ${day} ko ${slot} mein set hai. Please ${AMOUNT} cash ready rakhiye.`),
      ];
    case "ta":
      return [
        bot(
          `வணக்கம், உங்கள் ${BRAND} ஆர்டர் (கேஷ் ஆன் டெலிவரி, ${AMOUNT}) பற்றி Dellivery-யிலிருந்து. இன்று எங்கள் கூரியர் உங்களைத் தொடர்புகொள்ள முடியவில்லை. உங்களுக்கு இது இன்னும் வேண்டுமா? ஆம் என்றால், நாளும் நேரமும் சொல்லுங்கள்: காலை, மதியம் அல்லது மாலை.`,
        ),
        customer(`ஆம் வேண்டும், ${word} மாலை அனுப்புங்கள்`),
        bot(`உறுதிப்படுத்த: ${day} அன்று ${slot} டெலிவரி செய்வோம். பதிவு செய்யட்டுமா? (ஆம்/இல்லை)`),
        customer("ஆம்"),
        bot(
          `பதிவு செய்யப்பட்டது. உங்கள் டெலிவரி ${day} அன்று ${slot}. தயவுசெய்து ${AMOUNT} பணமாகத் தயாராக வைத்திருங்கள்.`,
        ),
      ];
    default:
      return [
        bot(
          `Hi, this is Dellivery about your ${BRAND} order (cash on delivery, ${AMOUNT}). Our courier couldn't reach you today. Do you still want it? If yes, tell us a day and a time: morning, afternoon or evening.`,
        ),
        customer(`yes please, ${word} evening works`),
        bot(`To confirm: we'll deliver on ${day}, ${slot}. Shall I book it? (yes/no)`),
        customer("yes"),
        bot(`Booked. Your delivery is set for ${day}, ${slot}. Please keep ${AMOUNT} ready in cash.`),
      ];
  }
}

export const SAMPLE = { brand: BRAND, amount: AMOUNT, awb: "7741 0293 5810" };
