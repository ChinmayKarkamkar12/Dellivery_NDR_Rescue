"""Customer-facing text. Every template has all four languages; a test enforces it."""

from enum import StrEnum

from app.db.enums import Language


class Template(StrEnum):
    OPT_OUT_CONFIRMED = "opt_out_confirmed"
    ABUSE_CLOSE = "abuse_close"
    SAFE_FALLBACK = "safe_fallback"  # replaces a reply the output guard blocked


TEMPLATES: dict[Template, dict[Language, str]] = {
    Template.OPT_OUT_CONFIRMED: {
        Language.EN: "Done. You won't get any more messages from us about this delivery.",
        Language.HI: "ठीक है। इस डिलीवरी के बारे में अब आपको हमारी ओर से कोई संदेश नहीं आएगा।",
        Language.HINGLISH: "Theek hai. Is delivery ke baare mein ab aapko humari taraf se koi message nahi aayega.",  # noqa: E501
        Language.TA: "சரி. இந்த டெலிவரி பற்றி இனி எங்களிடமிருந்து உங்களுக்கு எந்த செய்தியும் வராது.",
    },
    Template.ABUSE_CLOSE: {
        Language.EN: "I'm sorry for the trouble. I'll stop here, and our delivery support team will contact you to sort this out.",  # noqa: E501
        Language.HI: "असुविधा के लिए खेद है। मैं यहीं रुकता हूँ, हमारी डिलीवरी सहायता टीम आपसे संपर्क करके इसे सुलझाएगी।",  # noqa: E501
        Language.HINGLISH: "Pareshani ke liye maafi chahte hain. Main yahin rukta hoon, humari delivery support team aapse contact karke ise sort karegi.",  # noqa: E501
        Language.TA: "சிரமத்திற்கு வருந்துகிறோம். நான் இங்கே நிறுத்துகிறேன், எங்கள் டெலிவரி உதவிக் குழு உங்களைத் தொடர்புகொண்டு இதைச் சரிசெய்யும்.",  # noqa: E501
    },
    Template.SAFE_FALLBACK: {
        Language.EN: "I can help you reschedule the delivery, update the address, pay online instead of cash, or return the order. What would you like to do?",  # noqa: E501
        Language.HI: "मैं डिलीवरी का समय बदलने, पता ठीक करने, नकद की जगह ऑनलाइन भुगतान करने या ऑर्डर वापस करने में मदद कर सकता हूँ। आप क्या करना चाहेंगे?",  # noqa: E501
        Language.HINGLISH: "Main delivery ka time badalne, address theek karne, cash ki jagah online pay karne ya order return karne mein madad kar sakta hoon. Aap kya karna chahenge?",  # noqa: E501
        Language.TA: "டெலிவரி நேரத்தை மாற்ற, முகவரியைத் திருத்த, பணத்திற்குப் பதிலாக ஆன்லைனில் செலுத்த அல்லது ஆர்டரைத் திருப்பி அனுப்ப நான் உதவ முடியும். நீங்கள் என்ன செய்ய விரும்புகிறீர்கள்?",  # noqa: E501
    },
}

DEFAULT_LANGUAGE = Language.EN


def render(template: Template, language: Language | None) -> str:
    return TEMPLATES[template][language or DEFAULT_LANGUAGE]
