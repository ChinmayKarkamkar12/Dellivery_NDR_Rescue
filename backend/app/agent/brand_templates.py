"""Wording that depends on a brand's settings; everything else comes from `templates`.

Two things change the words: a formal tone (greetings), and a switched-off action, where any
message that lists choices must list only the ones the brand allows.
"""

from app.agent.brand import DEFAULT_RULES, BrandRules
from app.agent.templates import DEFAULT_LANGUAGE, TEMPLATES, Template
from app.db.enums import Action, Language, Tone
from app.tms.dates import MAX_DAYS_AHEAD

EN, HI, HG, TA = Language.EN, Language.HI, Language.HINGLISH, Language.TA

# The words for each choice, listed in this order.
_CHOICES: dict[Language, dict[Action, str]] = {
    EN: {
        Action.REATTEMPT: "another delivery",
        Action.ADDRESS_UPDATE: "a new address",
        Action.PREPAID: "paying online",
        Action.RTO: "a return",
    },
    HI: {
        Action.REATTEMPT: "दोबारा डिलीवरी",
        Action.ADDRESS_UPDATE: "नया पता",
        Action.PREPAID: "ऑनलाइन भुगतान",
        Action.RTO: "ऑर्डर वापसी",
    },
    HG: {
        Action.REATTEMPT: "dobara delivery",
        Action.ADDRESS_UPDATE: "naya address",
        Action.PREPAID: "online payment",
        Action.RTO: "order return",
    },
    TA: {
        Action.REATTEMPT: "மீண்டும் டெலிவரி",
        Action.ADDRESS_UPDATE: "புதிய முகவரி",
        Action.PREPAID: "ஆன்லைனில் பணம் செலுத்துதல்",
        Action.RTO: "ஆர்டரைத் திருப்பி அனுப்புதல்",
    },
}
_GREETING: dict[Tone, dict[Language, str]] = {
    Tone.FRIENDLY: {
        EN: "Hi, this is Dellivery about your {brand} order (cash on delivery, {amount}).",
        HI: "नमस्ते, Dellivery से आपके {brand} ऑर्डर (कैश ऑन डिलीवरी, {amount}) के बारे में संदेश।",
        HG: "Hi, Dellivery se aapke {brand} order (cash on delivery, {amount}) ke baare mein.",
        TA: "வணக்கம், உங்கள் {brand} ஆர்டர் (கேஷ் ஆன் டெலிவரி, {amount}) பற்றி Dellivery-யிலிருந்து.",
    },
    Tone.FORMAL: {
        EN: "Dear customer, this is Dellivery regarding your {brand} order (cash on delivery, {amount}).",  # noqa: E501
        HI: "आदरणीय ग्राहक, आपके {brand} ऑर्डर (कैश ऑन डिलीवरी, {amount}) के संबंध में Dellivery की ओर से संदेश।",  # noqa: E501
        HG: "Aadarniya grahak, aapke {brand} order (cash on delivery, {amount}) ke sambandh mein Dellivery ki taraf se sandesh.",  # noqa: E501
        TA: "அன்புள்ள வாடிக்கையாளரே, உங்கள் {brand} ஆர்டர் (கேஷ் ஆன் டெலிவரி, {amount}) தொடர்பாக Dellivery-யிலிருந்து தெரிவிக்கிறோம்.",  # noqa: E501
    },
}
_OPENERS: dict[Template, dict[Language, str]] = {
    Template.OPEN_NOT_REACHABLE: {
        EN: "Our courier was unable to reach you today. Should you still wish to receive it, kindly tell us a day and a time: morning, afternoon or evening.",  # noqa: E501
        HI: "आज हमारा कूरियर आपसे संपर्क नहीं कर सका। यदि आप इसे प्राप्त करना चाहते हैं, तो कृपया दिन और समय बताइए: सुबह, दोपहर या शाम।",  # noqa: E501
        HG: "Aaj humara courier aapse sampark nahi kar saka. Yadi aap ise lena chahte hain, toh kripya din aur samay bataiye: subah, dopahar ya shaam.",  # noqa: E501
        TA: "இன்று எங்கள் கூரியரால் உங்களைத் தொடர்புகொள்ள இயலவில்லை. இதைப் பெற விரும்பினால், தயவுசெய்து நாளையும் நேரத்தையும் தெரிவிக்கவும்: காலை, மதியம் அல்லது மாலை.",  # noqa: E501
    },
    Template.OPEN_FUTURE: {
        EN: "You had requested delivery on another day. Kindly tell us which day and time suit you: morning, afternoon or evening.",  # noqa: E501
        HI: "आपने किसी अन्य दिन डिलीवरी का अनुरोध किया था। कृपया बताइए कौन सा दिन और समय सुविधाजनक रहेगा: सुबह, दोपहर या शाम।",  # noqa: E501
        HG: "Aapne kisi anya din delivery ka anurodh kiya tha. Kripya bataiye kaunsa din aur samay theek rahega: subah, dopahar ya shaam.",  # noqa: E501
        TA: "வேறு நாளில் டெலிவரி செய்யக் கோரியிருந்தீர்கள். உங்களுக்கு வசதியான நாளையும் நேரத்தையும் தெரிவிக்கவும்: காலை, மதியம் அல்லது மாலை.",  # noqa: E501
    },
    Template.OPEN_REFUSED: {
        EN: "The parcel was not accepted at delivery. Was there a problem? We can deliver it again, you may pay online instead of cash, or we can return it.",  # noqa: E501
        HI: "डिलीवरी के समय पार्सल स्वीकार नहीं किया गया। क्या कोई समस्या थी? हम इसे दोबारा भेज सकते हैं, आप नकद की जगह ऑनलाइन भुगतान कर सकते हैं, या हम इसे वापस भेज सकते हैं।",  # noqa: E501
        HG: "Delivery ke samay parcel sweekar nahi kiya gaya. Kya koi samasya thi? Hum ise dobara bhej sakte hain, aap cash ki jagah online pay kar sakte hain, ya hum ise wapas bhej sakte hain.",  # noqa: E501
        TA: "டெலிவரியின்போது பார்சல் ஏற்கப்படவில்லை. ஏதாவது சிக்கல் இருந்ததா? மீண்டும் டெலிவரி செய்யலாம், பணத்திற்குப் பதிலாக ஆன்லைனில் செலுத்தலாம், அல்லது திருப்பி அனுப்பலாம்.",  # noqa: E501
    },
    Template.OPEN_COD: {
        EN: "The cash was not ready at delivery. You may pay online instead, or we can come again on a day that suits you. Which would you prefer?",  # noqa: E501
        HI: "डिलीवरी के समय नकद तैयार नहीं था। आप ऑनलाइन भुगतान कर सकते हैं, या हम आपकी सुविधा के दिन दोबारा आ सकते हैं। आप क्या पसंद करेंगे?",  # noqa: E501
        HG: "Delivery ke samay cash tayyar nahi tha. Aap online pay kar sakte hain, ya hum aapki suvidha ke din dobara aa sakte hain. Aap kya pasand karenge?",  # noqa: E501
        TA: "டெலிவரியின்போது பணம் தயாராக இருக்கவில்லை. ஆன்லைனில் செலுத்தலாம், அல்லது உங்களுக்கு வசதியான நாளில் மீண்டும் வரலாம். எதை விரும்புகிறீர்கள்?",  # noqa: E501
    },
}
_OPEN_ADDRESS_FORMAL: dict[Language, str] = {
    EN: "Dear customer, this is Dellivery regarding your {brand} order. Our courier was unable to find your address. Kindly send the full address: house or flat number and street, a landmark, and the 6-digit pincode.",  # noqa: E501
    HI: "आदरणीय ग्राहक, आपके {brand} ऑर्डर के संबंध में Dellivery की ओर से संदेश। हमारा कूरियर आपका पता नहीं ढूँढ सका। कृपया पूरा पता भेजिए: मकान या फ्लैट नंबर और गली, कोई लैंडमार्क, और 6 अंकों का पिनकोड।",  # noqa: E501
    HG: "Aadarniya grahak, aapke {brand} order ke sambandh mein Dellivery ki taraf se sandesh. Humara courier aapka address nahi dhoondh saka. Kripya poora address bhejiye: ghar ya flat number aur gali, ek landmark, aur 6 digit ka pincode.",  # noqa: E501
    TA: "அன்புள்ள வாடிக்கையாளரே, உங்கள் {brand} ஆர்டர் தொடர்பாக Dellivery-யிலிருந்து. எங்கள் கூரியரால் உங்கள் முகவரியைக் கண்டறிய இயலவில்லை. தயவுசெய்து முழு முகவரியை அனுப்பவும்: வீடு அல்லது ஃபிளாட் எண் மற்றும் தெரு, ஒரு லேண்ட்மார்க், 6 இலக்க பின்கோடு.",  # noqa: E501
}
# When a choice is switched off: the same message, with the list built from what is left.
_CHOOSE: dict[Language, str] = {
    EN: "You can choose {options}. What would you like?",
    HI: "आप इनमें से चुन सकते हैं: {options}। आप क्या चाहेंगे?",
    HG: "Aap inmein se chun sakte hain: {options}. Aap kya chahenge?",
    TA: "நீங்கள் தேர்வு செய்யலாம்: {options}. எதை விரும்புகிறீர்கள்?",
}
_LEAD: dict[Template, dict[Language, str]] = {
    Template.SAFE_FALLBACK: {
        EN: "I can help with this delivery.",
        HI: "मैं इस डिलीवरी में मदद कर सकता हूँ।",
        HG: "Main is delivery mein madad kar sakta hoon.",
        TA: "இந்த டெலிவரிக்கு நான் உதவ முடியும்.",
    },
    Template.OFF_TOPIC: {
        EN: "I can only help with this delivery.",
        HI: "मैं सिर्फ़ इस डिलीवरी में मदद कर सकता हूँ।",
        HG: "Main sirf is delivery mein madad kar sakta hoon.",
        TA: "இந்த டெலிவரிக்கு மட்டுமே என்னால் உதவ முடியும்.",
    },
    Template.NO_DISCOUNT: {
        EN: "I'm sorry, I can't give a discount and I can't give a refund.",
        HI: "माफ़ कीजिए, मैं छूट या रिफंड नहीं दे सकता।",
        HG: "Sorry, main discount ya refund nahi de sakta.",
        TA: "மன்னிக்கவும், தள்ளுபடி தர முடியாது, பணத்தையும் திருப்பித் தர முடியாது.",
    },
    Template.OPEN_REFUSED: {
        EN: "The parcel was refused at delivery. Was there a problem?",
        HI: "डिलीवरी के समय पार्सल लेने से मना किया गया। क्या कोई दिक्कत थी?",
        HG: "Delivery ke time parcel lene se mana kiya gaya. Kya koi problem thi?",
        TA: "டெலிவரியின்போது பார்சல் மறுக்கப்பட்டது. ஏதாவது பிரச்சனையா?",
    },
    Template.OPEN_COD: {
        EN: "The cash wasn't ready at delivery.",
        HI: "डिलीवरी के समय नकद तैयार नहीं था।",
        HG: "Delivery ke time cash ready nahi tha.",
        TA: "டெலிவரியின்போது பணம் தயாராக இல்லை.",
    },
    Template.NOT_ALLOWED: {
        EN: "Sorry, that isn't available for this order.",
        HI: "माफ़ कीजिए, इस ऑर्डर के लिए यह सुविधा उपलब्ध नहीं है।",
        HG: "Sorry, is order ke liye yeh option available nahi hai.",
        TA: "மன்னிக்கவும், இந்த ஆர்டருக்கு அந்த வசதி இல்லை.",
    },
}
# With fewer bookable days, "up to 3 days ahead" would be wrong.
_BAD_DAY: dict[Language, str] = {
    EN: "Sorry, we can't deliver on that day. You can choose {days}.",
    HI: "माफ़ कीजिए, उस दिन डिलीवरी नहीं हो सकती। आप {days} चुन सकते हैं।",
    HG: "Sorry, us din delivery nahi ho sakti. Aap {days} chun sakte hain.",
    TA: "மன்னிக்கவும், அந்த நாளில் டெலிவரி செய்ய முடியாது. {days} தேர்வு செய்யலாம்.",
}
# For a brand with returns switched off.
_NOT_SERVICEABLE_NO_RETURN: dict[Language, str] = {
    EN: "Sorry, our couriers don't deliver to pincode {pincode}. Could you check it, or share another address?",  # noqa: E501
    HI: "माफ़ कीजिए, हमारे कूरियर पिनकोड {pincode} पर डिलीवर नहीं करते। कृपया इसे जाँचिए या कोई दूसरा पता दीजिए।",  # noqa: E501
    HG: "Sorry, humare courier pincode {pincode} par deliver nahi karte. Please ise check kariye ya koi doosra address dijiye.",  # noqa: E501
    TA: "மன்னிக்கவும், பின்கோடு {pincode}-க்கு எங்கள் கூரியர்கள் டெலிவரி செய்வதில்லை. சரிபார்க்கவும், அல்லது வேறு முகவரி தரவும்.",  # noqa: E501
}
_OR = {EN: "or", HI: "या", HG: "ya", TA: "அல்லது"}


def choices(language: Language, rules: BrandRules) -> str:
    words = [word for action, word in _CHOICES[language].items() if action in rules.allowed]
    return f"{', '.join(words[:-1])} {_OR[language]} {words[-1]}"


def _wording(template: Template, language: Language, rules: BrandRules) -> str:
    lead = _LEAD.get(template)
    if lead is not None and (template is Template.NOT_ALLOWED or rules.restricted):
        parts = [lead[language], _CHOOSE[language]]
        if template in _OPENERS:
            parts.insert(0, _GREETING[rules.tone][language])
        return " ".join(parts)
    if rules.tone is Tone.FORMAL:
        if template in _OPENERS:
            return f"{_GREETING[rules.tone][language]} {_OPENERS[template][language]}"
        if template is Template.OPEN_ADDRESS:
            return _OPEN_ADDRESS_FORMAL[language]
    if template is Template.NOT_SERVICEABLE and Action.RTO not in rules.allowed:
        return _NOT_SERVICEABLE_NO_RETURN[language]
    if template is Template.BAD_DAY and rules.max_days < MAX_DAYS_AHEAD:
        return _BAD_DAY[language]
    return TEMPLATES[template][language]


def render_for(
    template: Template,
    language: Language | None,
    rules: BrandRules = DEFAULT_RULES,
    **params: str,
) -> str:
    language = language or DEFAULT_LANGUAGE
    params.setdefault("options", choices(language, rules))
    return _wording(template, language, rules).format(**params)
