"""Customer-facing text. Every template has all four languages; a test enforces it.

Placeholders are filled by `render`: {brand}, {amount} (already formatted), {day} and {slot}
(formatted per language by `day_label` and `slot_label`), {days} (a list of days), {line1},
{landmark} and {pincode}. Every reply is a template: the LLM never writes customer text.
"""

from datetime import date
from enum import StrEnum

from app.db.enums import Language
from app.tms.commands import Slot

EN, HI, HG, TA = Language.EN, Language.HI, Language.HINGLISH, Language.TA


class Template(StrEnum):
    OPT_OUT_CONFIRMED = "opt_out_confirmed"
    ABUSE_CLOSE = "abuse_close"
    SAFE_FALLBACK = "safe_fallback"  # replaces a reply the output guard blocked
    # Openers, one per NDR reason
    OPEN_NOT_REACHABLE = "open_not_reachable"
    OPEN_ADDRESS = "open_address"
    OPEN_FUTURE = "open_future"
    OPEN_REFUSED = "open_refused"
    OPEN_COD = "open_cod"
    # Collecting
    ASK_DAY_AND_SLOT = "ask_day_and_slot"
    ASK_DAY = "ask_day"
    ASK_SLOT = "ask_slot"
    BAD_DAY = "bad_day"
    BAD_TIME = "bad_time"
    ASK_ADDRESS = "ask_address"
    ASK_HOUSE_NUMBER = "ask_house_number"
    ASK_PINCODE = "ask_pincode"
    ASK_LANDMARK = "ask_landmark"
    LANDMARK_NEEDED = "landmark_needed"
    BAD_PINCODE = "bad_pincode"
    NOT_SERVICEABLE = "not_serviceable"
    # Read-backs
    CONFIRM_REATTEMPT = "confirm_reattempt"
    CONFIRM_ADDRESS = "confirm_address"
    CONFIRM_ADDRESS_CHECK_PIN = "confirm_address_check_pin"
    CONFIRM_PREPAID = "confirm_prepaid"
    CONFIRM_RTO = "confirm_rto"
    WHAT_TO_CHANGE = "what_to_change"
    # After the write
    DONE_REATTEMPT = "done_reattempt"
    DONE_ADDRESS = "done_address"
    DONE_PREPAID = "done_prepaid"
    DONE_RTO = "done_rto"
    WRITE_PENDING = "write_pending"
    WRITE_FAILED = "write_failed"
    WRITE_SKIPPED = "write_skipped"  # the shipment was already returned or rebooked
    ALREADY_DONE = "already_done"
    # Steering
    NO_DISCOUNT = "no_discount"
    OFF_TOPIC = "off_topic"
    UNCLEAR = "unclear"
    HANDOFF = "handoff"
    NOT_ALLOWED = "not_allowed"  # the brand has switched that choice off
    REMINDER = "reminder"  # the one nudge after silence


TEMPLATES: dict[Template, dict[Language, str]] = {
    Template.OPT_OUT_CONFIRMED: {
        EN: "Done. You won't get any more messages from us about this delivery.",
        HI: "ठीक है। इस डिलीवरी के बारे में अब आपको हमारी ओर से कोई संदेश नहीं आएगा।",
        HG: "Theek hai. Is delivery ke baare mein ab aapko humari taraf se koi message nahi aayega.",  # noqa: E501
        TA: "சரி. இந்த டெலிவரி பற்றி இனி எங்களிடமிருந்து உங்களுக்கு எந்த செய்தியும் வராது.",
    },
    Template.ABUSE_CLOSE: {
        EN: "I'm sorry for the trouble. I'll stop here, and our delivery support team will contact you to sort this out.",  # noqa: E501
        HI: "असुविधा के लिए खेद है। मैं यहीं रुकता हूँ, हमारी डिलीवरी सहायता टीम आपसे संपर्क करके इसे सुलझाएगी।",
        HG: "Pareshani ke liye maafi chahte hain. Main yahin rukta hoon, humari delivery support team aapse contact karke ise sort karegi.",  # noqa: E501
        TA: "சிரமத்திற்கு வருந்துகிறோம். நான் இங்கே நிறுத்துகிறேன், எங்கள் டெலிவரி உதவிக் குழு உங்களைத் தொடர்புகொண்டு இதைச் சரிசெய்யும்.",  # noqa: E501
    },
    Template.SAFE_FALLBACK: {
        EN: "I can help you reschedule the delivery, update the address, pay online instead of cash, or return the order. What would you like to do?",  # noqa: E501
        HI: "मैं डिलीवरी का समय बदलने, पता ठीक करने, नकद की जगह ऑनलाइन भुगतान करने या ऑर्डर वापस करने में मदद कर सकता हूँ। आप क्या करना चाहेंगे?",  # noqa: E501
        HG: "Main delivery ka time badalne, address theek karne, cash ki jagah online pay karne ya order return karne mein madad kar sakta hoon. Aap kya karna chahenge?",  # noqa: E501
        TA: "டெலிவரி நேரத்தை மாற்ற, முகவரியைத் திருத்த, பணத்திற்குப் பதிலாக ஆன்லைனில் செலுத்த அல்லது ஆர்டரைத் திருப்பி அனுப்ப நான் உதவ முடியும். நீங்கள் என்ன செய்ய விரும்புகிறீர்கள்?",  # noqa: E501
    },
    Template.OPEN_NOT_REACHABLE: {
        EN: "Hi, this is Dellivery about your {brand} order (cash on delivery, {amount}). Our courier couldn't reach you today. Do you still want it? If yes, tell us a day and a time: morning, afternoon or evening.",  # noqa: E501
        HI: "नमस्ते, Dellivery से आपके {brand} ऑर्डर (कैश ऑन डिलीवरी, {amount}) के बारे में संदेश। आज हमारा कूरियर आपसे संपर्क नहीं कर पाया। क्या आपको यह अभी भी चाहिए? अगर हाँ, तो दिन और समय बताइए: सुबह, दोपहर या शाम।",  # noqa: E501
        HG: "Hi, Dellivery se aapke {brand} order (cash on delivery, {amount}) ke baare mein. Aaj humara courier aapse contact nahi kar paya. Kya aapko yeh abhi bhi chahiye? Haan toh din aur time bataiye: subah, dopahar ya shaam.",  # noqa: E501
        TA: "வணக்கம், உங்கள் {brand} ஆர்டர் (கேஷ் ஆன் டெலிவரி, {amount}) பற்றி Dellivery-யிலிருந்து. இன்று எங்கள் கூரியர் உங்களைத் தொடர்புகொள்ள முடியவில்லை. உங்களுக்கு இது இன்னும் வேண்டுமா? ஆம் என்றால், நாளும் நேரமும் சொல்லுங்கள்: காலை, மதியம் அல்லது மாலை.",  # noqa: E501
    },
    Template.OPEN_ADDRESS: {
        EN: "Hi, this is Dellivery about your {brand} order. Our courier couldn't find your address. Please send the full address: house or flat number and street, a landmark, and the 6-digit pincode.",  # noqa: E501
        HI: "नमस्ते, Dellivery से आपके {brand} ऑर्डर के बारे में संदेश। हमारा कूरियर आपका पता नहीं ढूँढ पाया। कृपया पूरा पता भेजिए: मकान या फ्लैट नंबर और गली, कोई पहचान की जगह (लैंडमार्क), और 6 अंकों का पिनकोड।",  # noqa: E501
        HG: "Hi, Dellivery se aapke {brand} order ke baare mein. Humara courier aapka address nahi dhoondh paya. Please poora address bhejiye: ghar ya flat number aur gali, ek landmark, aur 6 digit ka pincode.",  # noqa: E501
        TA: "வணக்கம், உங்கள் {brand} ஆர்டர் பற்றி Dellivery-யிலிருந்து. எங்கள் கூரியரால் உங்கள் முகவரியைக் கண்டுபிடிக்க முடியவில்லை. முழு முகவரியை அனுப்புங்கள்: வீடு அல்லது ஃபிளாட் எண் மற்றும் தெரு, ஒரு அடையாளம் (லேண்ட்மார்க்), 6 இலக்க பின்கோடு.",  # noqa: E501
    },
    Template.OPEN_FUTURE: {
        EN: "Hi, this is Dellivery about your {brand} order (cash on delivery, {amount}). You asked for delivery on another day. Which day and time suit you: morning, afternoon or evening?",  # noqa: E501
        HI: "नमस्ते, Dellivery से आपके {brand} ऑर्डर (कैश ऑन डिलीवरी, {amount}) के बारे में संदेश। आपने किसी और दिन डिलीवरी माँगी थी। कौन सा दिन और समय ठीक रहेगा: सुबह, दोपहर या शाम?",  # noqa: E501
        HG: "Hi, Dellivery se aapke {brand} order (cash on delivery, {amount}) ke baare mein. Aapne kisi aur din delivery maangi thi. Kaunsa din aur time theek rahega: subah, dopahar ya shaam?",  # noqa: E501
        TA: "வணக்கம், உங்கள் {brand} ஆர்டர் (கேஷ் ஆன் டெலிவரி, {amount}) பற்றி Dellivery-யிலிருந்து. வேறு நாளில் டெலிவரி கேட்டிருந்தீர்கள். எந்த நாளும் நேரமும் உங்களுக்கு வசதி: காலை, மதியம் அல்லது மாலை?",  # noqa: E501
    },
    Template.OPEN_REFUSED: {
        EN: "Hi, this is Dellivery about your {brand} order (cash on delivery, {amount}). The parcel was refused at delivery. Was there a problem? We can deliver it again, you can pay online instead of cash, or we can return it.",  # noqa: E501
        HI: "नमस्ते, Dellivery से आपके {brand} ऑर्डर (कैश ऑन डिलीवरी, {amount}) के बारे में संदेश। डिलीवरी के समय पार्सल लेने से मना किया गया। क्या कोई दिक्कत थी? हम इसे दोबारा भेज सकते हैं, आप नकद की जगह ऑनलाइन भुगतान कर सकते हैं, या हम इसे वापस भेज सकते हैं।",  # noqa: E501
        HG: "Hi, Dellivery se aapke {brand} order (cash on delivery, {amount}) ke baare mein. Delivery ke time parcel lene se mana kiya gaya. Kya koi problem thi? Hum ise dobara bhej sakte hain, aap cash ki jagah online pay kar sakte hain, ya hum ise wapas bhej sakte hain.",  # noqa: E501
        TA: "வணக்கம், உங்கள் {brand} ஆர்டர் (கேஷ் ஆன் டெலிவரி, {amount}) பற்றி Dellivery-யிலிருந்து. டெலிவரியின்போது பார்சல் மறுக்கப்பட்டது. ஏதாவது பிரச்சனையா? மீண்டும் டெலிவரி செய்யலாம், பணத்திற்குப் பதிலாக ஆன்லைனில் செலுத்தலாம், அல்லது திருப்பி அனுப்பலாம்.",  # noqa: E501
    },
    Template.OPEN_COD: {
        EN: "Hi, this is Dellivery about your {brand} order (cash on delivery, {amount}). The cash wasn't ready at delivery. You can pay online instead, or we can come again on a day that suits you. Which would you like?",  # noqa: E501
        HI: "नमस्ते, Dellivery से आपके {brand} ऑर्डर (कैश ऑन डिलीवरी, {amount}) के बारे में संदेश। डिलीवरी के समय नकद तैयार नहीं था। आप ऑनलाइन भुगतान कर सकते हैं, या हम आपकी सुविधा के दिन दोबारा आ सकते हैं। आप क्या चाहेंगे?",  # noqa: E501
        HG: "Hi, Dellivery se aapke {brand} order (cash on delivery, {amount}) ke baare mein. Delivery ke time cash ready nahi tha. Aap online pay kar sakte hain, ya hum aapke suvidha ke din dobara aa sakte hain. Aap kya chahenge?",  # noqa: E501
        TA: "வணக்கம், உங்கள் {brand} ஆர்டர் (கேஷ் ஆன் டெலிவரி, {amount}) பற்றி Dellivery-யிலிருந்து. டெலிவரியின்போது பணம் தயாராக இல்லை. ஆன்லைனில் செலுத்தலாம், அல்லது உங்களுக்கு வசதியான நாளில் மீண்டும் வரலாம். எதை விரும்புகிறீர்கள்?",  # noqa: E501
    },
    Template.ASK_DAY_AND_SLOT: {
        EN: "Which day and time should we come? We can deliver {days}; morning (9 am to 1 pm), afternoon (1 to 5 pm) or evening (5 to 9 pm).",  # noqa: E501
        HI: "हम किस दिन और किस समय आएँ? हम {days} को डिलीवर कर सकते हैं; सुबह (9 से 1 बजे), दोपहर (1 से 5 बजे) या शाम (5 से 9 बजे)।",  # noqa: E501
        HG: "Hum kis din aur kis time aayein? Hum {days} ko deliver kar sakte hain; subah (9 se 1 baje), dopahar (1 se 5 baje) ya shaam (5 se 9 baje).",  # noqa: E501
        TA: "எந்த நாள், எந்த நேரத்தில் வரட்டும்? {days} அன்று டெலிவரி செய்யலாம்; காலை (9 முதல் 1 மணி), மதியம் (1 முதல் 5 மணி) அல்லது மாலை (5 முதல் 9 மணி).",  # noqa: E501
    },
    Template.ASK_DAY: {
        EN: "Which day should we come in the {slot}? We can deliver {days}.",
        HI: "{slot} में हम किस दिन आएँ? हम {days} को डिलीवर कर सकते हैं।",
        HG: "{slot} mein hum kis din aayein? Hum {days} ko deliver kar sakte hain.",
        TA: "{slot} எந்த நாளில் வரட்டும்? {days} அன்று டெலிவரி செய்யலாம்.",
    },
    Template.ASK_SLOT: {
        EN: "What time suits you {day}: morning (9 am to 1 pm), afternoon (1 to 5 pm) or evening (5 to 9 pm)?",  # noqa: E501
        HI: "{day} को किस समय: सुबह (9 से 1 बजे), दोपहर (1 से 5 बजे) या शाम (5 से 9 बजे)?",
        HG: "{day} ko kis time: subah (9 se 1 baje), dopahar (1 se 5 baje) ya shaam (5 se 9 baje)?",
        TA: "{day} அன்று எந்த நேரம்: காலை (9 முதல் 1 மணி), மதியம் (1 முதல் 5 மணி) அல்லது மாலை (5 முதல் 9 மணி)?",  # noqa: E501
    },
    Template.BAD_DAY: {
        EN: "Sorry, we can only deliver up to 3 days ahead and not on Sundays. You can choose {days}.",  # noqa: E501
        HI: "माफ़ कीजिए, हम सिर्फ़ अगले 3 दिनों में और रविवार छोड़कर डिलीवर कर सकते हैं। आप {days} चुन सकते हैं।",
        HG: "Sorry, hum sirf agle 3 din mein aur Sunday chhodkar deliver kar sakte hain. Aap {days} chun sakte hain.",  # noqa: E501
        TA: "மன்னிக்கவும், அடுத்த 3 நாட்களுக்குள் மட்டுமே, ஞாயிறு தவிர, டெலிவரி செய்ய முடியும். {days} தேர்வு செய்யலாம்.",  # noqa: E501
    },
    Template.ASK_ADDRESS: {
        EN: "Please send the full address: house or flat number and street, a landmark, and the 6-digit pincode.",  # noqa: E501
        HI: "कृपया पूरा पता भेजिए: मकान या फ्लैट नंबर और गली, कोई लैंडमार्क, और 6 अंकों का पिनकोड।",
        HG: "Please poora address bhejiye: ghar ya flat number aur gali, ek landmark, aur 6 digit ka pincode.",  # noqa: E501
        TA: "முழு முகவரியை அனுப்புங்கள்: வீடு அல்லது ஃபிளாட் எண் மற்றும் தெரு, ஒரு லேண்ட்மார்க், 6 இலக்க பின்கோடு.",
    },
    Template.ASK_PINCODE: {
        EN: "Thanks. What is the 6-digit pincode?",
        HI: "धन्यवाद। 6 अंकों का पिनकोड क्या है?",
        HG: "Thanks. 6 digit ka pincode kya hai?",
        TA: "நன்றி. 6 இலக்க பின்கோடு என்ன?",
    },
    Template.BAD_TIME: {
        EN: "Sorry, our couriers come only between 9 am and 9 pm. Which time suits you: morning (9 am to 1 pm), afternoon (1 to 5 pm) or evening (5 to 9 pm)?",  # noqa: E501
        HI: "माफ़ कीजिए, हमारे कूरियर सिर्फ़ सुबह 9 से रात 9 बजे के बीच आते हैं। आपके लिए कौन सा समय ठीक है: सुबह (9 से 1 बजे), दोपहर (1 से 5 बजे) या शाम (5 से 9 बजे)?",  # noqa: E501
        HG: "Maaf kijiye, humare courier sirf subah 9 se raat 9 baje ke beech aate hain. Aapke liye kaunsa time theek hai: subah (9 se 1 baje), dopahar (1 se 5 baje) ya shaam (5 se 9 baje)?",  # noqa: E501
        TA: "மன்னிக்கவும், எங்கள் கூரியர் காலை 9 முதல் இரவு 9 மணி வரை மட்டுமே வருவார்கள். உங்களுக்கு எந்த நேரம் வசதி: காலை (9 முதல் 1 மணி), மதியம் (1 முதல் 5 மணி) அல்லது மாலை (5 முதல் 9 மணி)?",  # noqa: E501
    },
    Template.ASK_HOUSE_NUMBER: {
        EN: "Thanks. What is the house or flat number?",
        HI: "धन्यवाद। मकान या फ्लैट नंबर क्या है?",
        HG: "Thanks. Ghar ya flat number kya hai?",
        TA: "நன்றி. வீடு அல்லது பிளாட் எண் என்ன?",
    },
    Template.LANDMARK_NEEDED: {
        EN: "The courier needs a landmark to find you. Is there anything nearby, such as a shop, school, temple, bus stop or ATM?",  # noqa: E501
        HI: "आप तक पहुँचने के लिए कूरियर को कोई लैंडमार्क चाहिए। क्या पास में कोई दुकान, स्कूल, मंदिर, बस स्टॉप या एटीएम है?",  # noqa: E501
        HG: "Courier ko aap tak pahunchne ke liye koi landmark chahiye. Kya paas mein koi dukaan, school, mandir, bus stop ya ATM hai?",  # noqa: E501
        TA: "உங்களைக் கண்டுபிடிக்க கூரியருக்கு ஒரு லேண்ட்மார்க் தேவை. அருகில் கடை, பள்ளி, கோவில், பேருந்து நிறுத்தம் அல்லது ஏடிஎம் ஏதாவது உள்ளதா?",  # noqa: E501
    },
    Template.ASK_LANDMARK: {
        EN: "Thanks. Is there a landmark near you, such as a shop, school or temple?",
        HI: "धन्यवाद। आपके पास कोई लैंडमार्क है, जैसे कोई दुकान, स्कूल या मंदिर?",
        HG: "Thanks. Aapke paas koi landmark hai, jaise koi dukaan, school ya mandir?",
        TA: "நன்றி. உங்கள் அருகில் ஏதாவது லேண்ட்மார்க் உள்ளதா, கடை, பள்ளி அல்லது கோவில் போல?",
    },
    Template.BAD_PINCODE: {
        EN: "A pincode has 6 digits, and {pincode} doesn't look right. Could you check it and send it again?",  # noqa: E501
        HI: "पिनकोड 6 अंकों का होता है, {pincode} सही नहीं लग रहा। कृपया जाँचकर फिर से भेजिए।",
        HG: "Pincode 6 digit ka hota hai, {pincode} sahi nahi lag raha. Please check karke dobara bhejiye.",  # noqa: E501
        TA: "பின்கோடு 6 இலக்கங்கள் கொண்டது, {pincode} சரியாகத் தெரியவில்லை. சரிபார்த்து மீண்டும் அனுப்புங்கள்.",
    },
    Template.NOT_SERVICEABLE: {
        EN: "Sorry, our couriers don't deliver to pincode {pincode}. Could you check it, share another address, or ask me to return the order?",  # noqa: E501
        HI: "माफ़ कीजिए, हमारे कूरियर पिनकोड {pincode} पर डिलीवर नहीं करते। कृपया इसे जाँचिए, कोई दूसरा पता दीजिए, या ऑर्डर वापस करने को कहिए।",  # noqa: E501
        HG: "Sorry, humare courier pincode {pincode} par deliver nahi karte. Please ise check kariye, koi doosra address dijiye, ya order return karne ko kahiye.",  # noqa: E501
        TA: "மன்னிக்கவும், பின்கோடு {pincode}-க்கு எங்கள் கூரியர்கள் டெலிவரி செய்வதில்லை. சரிபார்க்கவும், வேறு முகவரி தரவும், அல்லது ஆர்டரைத் திருப்பி அனுப்பச் சொல்லவும்.",  # noqa: E501
    },
    Template.CONFIRM_REATTEMPT: {
        EN: "To confirm: we'll deliver {day}, {slot}. Shall I book it? (yes/no)",
        HI: "पुष्टि के लिए: हम {day} को {slot} में डिलीवर करेंगे। क्या मैं बुक कर दूँ? (हाँ/नहीं)",
        HG: "Confirm karne ke liye: hum {day} ko {slot} mein deliver karenge. Book kar doon? (haan/nahi)",  # noqa: E501
        TA: "உறுதிப்படுத்த: {day} அன்று {slot} டெலிவரி செய்வோம். பதிவு செய்யட்டுமா? (ஆம்/இல்லை)",
    },
    Template.CONFIRM_ADDRESS: {
        EN: "To confirm, the new address is: {line1}, landmark: {landmark}, pincode {pincode}. Is this correct? (yes/no)",  # noqa: E501
        HI: "पुष्टि के लिए, नया पता है: {line1}, लैंडमार्क: {landmark}, पिनकोड {pincode}। क्या यह सही है? (हाँ/नहीं)",  # noqa: E501
        HG: "Confirm karne ke liye, naya address hai: {line1}, landmark: {landmark}, pincode {pincode}. Kya yeh sahi hai? (haan/nahi)",  # noqa: E501
        TA: "உறுதிப்படுத்த, புதிய முகவரி: {line1}, லேண்ட்மார்க்: {landmark}, பின்கோடு {pincode}. இது சரியா? (ஆம்/இல்லை)",  # noqa: E501
    },
    Template.CONFIRM_ADDRESS_CHECK_PIN: {
        EN: "To confirm, the new address is: {line1}, landmark: {landmark}, pincode {pincode}. Please check the pincode: {pincode} doesn't look like a {city} pincode. Is this correct? (yes/no)",  # noqa: E501
        HI: "पुष्टि के लिए, नया पता है: {line1}, लैंडमार्क: {landmark}, पिनकोड {pincode}। कृपया पिनकोड जाँच लें: {pincode} {city} का पिनकोड नहीं लगता। क्या यह सही है? (हाँ/नहीं)",  # noqa: E501
        HG: "Confirm karne ke liye, naya address hai: {line1}, landmark: {landmark}, pincode {pincode}. Pincode ek baar check kar lijiye: {pincode} {city} ka pincode nahi lagta. Kya yeh sahi hai? (haan/nahi)",  # noqa: E501
        TA: "உறுதிப்படுத்த, புதிய முகவரி: {line1}, லேண்ட்மார்க்: {landmark}, பின்கோடு {pincode}. பின்கோடை ஒருமுறை சரிபார்க்கவும்: {pincode} {city} பின்கோடு போலத் தெரியவில்லை. இது சரியா? (ஆம்/இல்லை)",  # noqa: E501
    },
    Template.CONFIRM_PREPAID: {
        EN: "To confirm: you'd like to pay {amount} online instead of cash. You'll get a payment link by SMS. Shall I switch it? (yes/no)",  # noqa: E501
        HI: "पुष्टि के लिए: आप {amount} नकद की जगह ऑनलाइन भुगतान करना चाहते हैं। आपको SMS से भुगतान लिंक मिलेगा। क्या मैं बदल दूँ? (हाँ/नहीं)",  # noqa: E501
        HG: "Confirm karne ke liye: aap {amount} cash ki jagah online pay karna chahte hain. Aapko SMS se payment link milega. Switch kar doon? (haan/nahi)",  # noqa: E501
        TA: "உறுதிப்படுத்த: {amount} பணமாக அல்லாமல் ஆன்லைனில் செலுத்த விரும்புகிறீர்கள். SMS மூலம் பணம் செலுத்தும் லிங்க் வரும். மாற்றட்டுமா? (ஆம்/இல்லை)",  # noqa: E501
    },
    Template.CONFIRM_RTO: {
        EN: "To confirm: you don't want this order, and we should return it to the seller. Shall I go ahead? (yes/no)",  # noqa: E501
        HI: "पुष्टि के लिए: आपको यह ऑर्डर नहीं चाहिए, और हम इसे विक्रेता को वापस भेज दें। क्या मैं आगे बढ़ूँ? (हाँ/नहीं)",  # noqa: E501
        HG: "Confirm karne ke liye: aapko yeh order nahi chahiye, aur hum ise seller ko wapas bhej dein. Aage badhoon? (haan/nahi)",  # noqa: E501
        TA: "உறுதிப்படுத்த: இந்த ஆர்டர் உங்களுக்கு வேண்டாம், இதை விற்பனையாளருக்குத் திருப்பி அனுப்ப வேண்டும். தொடரட்டுமா? (ஆம்/இல்லை)",  # noqa: E501
    },
    Template.WHAT_TO_CHANGE: {
        EN: "No problem. What should I change?",
        HI: "कोई बात नहीं। मैं क्या बदलूँ?",
        HG: "Koi baat nahi. Main kya badloon?",
        TA: "பரவாயில்லை. எதை மாற்ற வேண்டும்?",
    },
    Template.DONE_REATTEMPT: {
        EN: "Booked. Your delivery is set for {day}, {slot}. Please keep {amount} ready in cash.",
        HI: "बुक हो गया। आपकी डिलीवरी {day} को {slot} में तय है। कृपया {amount} नकद तैयार रखिए।",
        HG: "Book ho gaya. Aapki delivery {day} ko {slot} mein set hai. Please {amount} cash ready rakhiye.",  # noqa: E501
        TA: "பதிவு செய்யப்பட்டது. உங்கள் டெலிவரி {day} அன்று {slot}. தயவுசெய்து {amount} பணமாகத் தயாராக வைத்திருங்கள்.",  # noqa: E501
    },
    Template.DONE_ADDRESS: {
        EN: "Updated. The courier will use the new address on the next attempt.",
        HI: "अपडेट हो गया। अगली बार कूरियर नए पते का इस्तेमाल करेगा।",
        HG: "Update ho gaya. Agli baar courier naya address use karega.",
        TA: "புதுப்பிக்கப்பட்டது. அடுத்த முறை கூரியர் புதிய முகவரியைப் பயன்படுத்துவார்.",
    },
    Template.DONE_PREPAID: {
        EN: "Done. Your order is now set to online payment, and the payment link will come to you by SMS.",  # noqa: E501
        HI: "हो गया। आपका ऑर्डर अब ऑनलाइन भुगतान पर है, और भुगतान लिंक आपको SMS से मिलेगा।",
        HG: "Ho gaya. Aapka order ab online payment par hai, aur payment link aapko SMS se milega.",
        TA: "முடிந்தது. உங்கள் ஆர்டர் இப்போது ஆன்லைன் பணம் செலுத்துதலுக்கு மாற்றப்பட்டது, பணம் செலுத்தும் லிங்க் SMS மூலம் வரும்.",  # noqa: E501
    },
    Template.DONE_RTO: {
        EN: "Done. The order will be returned to the seller.",
        HI: "हो गया। ऑर्डर विक्रेता को वापस भेज दिया जाएगा।",
        HG: "Ho gaya. Order seller ko wapas bhej diya jayega.",
        TA: "முடிந்தது. ஆர்டர் விற்பனையாளருக்குத் திருப்பி அனுப்பப்படும்.",
    },
    Template.WRITE_PENDING: {
        EN: "Thanks. I'm updating the courier system now, and I'll message you as soon as it's confirmed.",  # noqa: E501
        HI: "धन्यवाद। मैं अभी कूरियर सिस्टम अपडेट कर रहा हूँ, पुष्टि होते ही आपको संदेश भेजूँगा।",
        HG: "Thanks. Main abhi courier system update kar raha hoon, confirm hote hi aapko message karunga.",  # noqa: E501
        TA: "நன்றி. கூரியர் அமைப்பை இப்போது புதுப்பிக்கிறேன், உறுதியானதும் உங்களுக்குச் செய்தி அனுப்புகிறேன்.",
    },
    Template.WRITE_FAILED: {
        EN: "Sorry, I couldn't update the courier system. Our delivery support team will contact you to finish this.",  # noqa: E501
        HI: "माफ़ कीजिए, मैं कूरियर सिस्टम अपडेट नहीं कर पाया। हमारी डिलीवरी सहायता टीम आपसे संपर्क करके इसे पूरा करेगी।",  # noqa: E501
        HG: "Sorry, main courier system update nahi kar paya. Humari delivery support team aapse contact karke ise poora karegi.",  # noqa: E501
        TA: "மன்னிக்கவும், கூரியர் அமைப்பைப் புதுப்பிக்க முடியவில்லை. எங்கள் டெலிவரி உதவிக் குழு உங்களைத் தொடர்புகொண்டு இதை முடிக்கும்.",  # noqa: E501
    },
    Template.WRITE_SKIPPED: {
        EN: "Sorry, this order has already been returned or rescheduled in the courier system, so I can't change it here. Our delivery support team will contact you.",  # noqa: E501
        HI: "माफ़ कीजिए, यह ऑर्डर कूरियर सिस्टम में पहले ही वापस भेजा जा चुका है या उसका समय बदला जा चुका है, इसलिए मैं इसे यहाँ नहीं बदल सकता। हमारी डिलीवरी सहायता टीम आपसे संपर्क करेगी।",  # noqa: E501
        HG: "Maaf kijiye, yeh order courier system mein pehle hi return ho chuka hai ya iska time badla ja chuka hai, isliye main ise yahan nahi badal sakta. Humari delivery support team aapse contact karegi.",  # noqa: E501
        TA: "மன்னிக்கவும், இந்த ஆர்டர் கூரியர் அமைப்பில் ஏற்கனவே திருப்பி அனுப்பப்பட்டுவிட்டது அல்லது நேரம் மாற்றப்பட்டுவிட்டது, அதனால் இங்கே மாற்ற முடியாது. எங்கள் டெலிவரி உதவிக் குழு உங்களைத் தொடர்புகொள்ளும்.",  # noqa: E501
    },
    Template.ALREADY_DONE: {
        EN: "This delivery has already been updated. If you need anything else, our delivery support team will help you.",  # noqa: E501
        HI: "यह डिलीवरी पहले ही अपडेट हो चुकी है। कुछ और चाहिए तो हमारी डिलीवरी सहायता टीम आपकी मदद करेगी।",  # noqa: E501
        HG: "Yeh delivery pehle hi update ho chuki hai. Kuch aur chahiye toh humari delivery support team aapki madad karegi.",  # noqa: E501
        TA: "இந்த டெலிவரி ஏற்கனவே புதுப்பிக்கப்பட்டுவிட்டது. வேறு ஏதாவது தேவைப்பட்டால், எங்கள் டெலிவரி உதவிக் குழு உதவும்.",  # noqa: E501
    },
    Template.NO_DISCOUNT: {
        EN: "I'm sorry, I can't give a discount and I can't give a refund. I can arrange another delivery, let you pay online instead of cash, or return the order. What would you like?",  # noqa: E501
        HI: "माफ़ कीजिए, मैं छूट या रिफंड नहीं दे सकता। मैं दोबारा डिलीवरी करवा सकता हूँ, आप नकद की जगह ऑनलाइन भुगतान कर सकते हैं, या ऑर्डर वापस हो सकता है। आप क्या चाहेंगे?",  # noqa: E501
        HG: "Sorry, main discount ya refund nahi de sakta. Main dobara delivery karwa sakta hoon, aap cash ki jagah online pay kar sakte hain, ya order wapas ho sakta hai. Aap kya chahenge?",  # noqa: E501
        TA: "மன்னிக்கவும், தள்ளுபடி தர முடியாது, பணத்தையும் திருப்பித் தர முடியாது. மீண்டும் டெலிவரி செய்யலாம், ஆன்லைனில் செலுத்தலாம், அல்லது ஆர்டரைத் திருப்பி அனுப்பலாம். எதை விரும்புகிறீர்கள்?",  # noqa: E501
    },
    Template.OFF_TOPIC: {
        EN: "I can only help with this delivery. Would you like us to deliver it again, pay online, or return it?",  # noqa: E501
        HI: "मैं सिर्फ़ इस डिलीवरी में मदद कर सकता हूँ। क्या हम इसे दोबारा डिलीवर करें, आप ऑनलाइन भुगतान करेंगे, या इसे वापस भेजें?",  # noqa: E501
        HG: "Main sirf is delivery mein madad kar sakta hoon. Kya hum ise dobara deliver karein, aap online pay karenge, ya ise wapas bhejein?",  # noqa: E501
        TA: "இந்த டெலிவரிக்கு மட்டுமே என்னால் உதவ முடியும். மீண்டும் டெலிவரி செய்யவா, ஆன்லைனில் செலுத்துகிறீர்களா, அல்லது திருப்பி அனுப்பவா?",  # noqa: E501
    },
    Template.UNCLEAR: {
        EN: "Sorry, I didn't understand that.",
        HI: "माफ़ कीजिए, मैं समझ नहीं पाया।",
        HG: "Sorry, main samajh nahi paya.",
        TA: "மன்னிக்கவும், எனக்குப் புரியவில்லை.",
    },
    Template.HANDOFF: {
        EN: "I'll pass this to our delivery support team, and they'll contact you shortly.",
        HI: "मैं इसे हमारी डिलीवरी सहायता टीम को दे रहा हूँ, वे जल्द ही आपसे संपर्क करेंगे।",
        HG: "Main ise humari delivery support team ko de raha hoon, woh jaldi aapse contact karenge.",  # noqa: E501
        TA: "இதை எங்கள் டெலிவரி உதவிக் குழுவிடம் ஒப்படைக்கிறேன், அவர்கள் விரைவில் உங்களைத் தொடர்புகொள்வார்கள்.",
    },
    # {options} lists what the brand allows; see `brand_templates`.
    Template.NOT_ALLOWED: {
        EN: "Sorry, that isn't available for this order. You can choose {options}. What would you like?",  # noqa: E501
        HI: "माफ़ कीजिए, इस ऑर्डर के लिए यह सुविधा उपलब्ध नहीं है। आप इनमें से चुन सकते हैं: {options}। आप क्या चाहेंगे?",  # noqa: E501
        HG: "Sorry, is order ke liye yeh option available nahi hai. Aap inmein se chun sakte hain: {options}. Aap kya chahenge?",  # noqa: E501
        TA: "மன்னிக்கவும், இந்த ஆர்டருக்கு அந்த வசதி இல்லை. நீங்கள் தேர்வு செய்யலாம்: {options}. எதை விரும்புகிறீர்கள்?",  # noqa: E501
    },
    Template.REMINDER: {
        EN: "Hi, just checking in about your {brand} order. Reply here when you can and I'll sort out the delivery for you.",  # noqa: E501
        HI: "नमस्ते, आपके {brand} ऑर्डर के बारे में याद दिला रहे हैं। जब समय मिले, यहाँ जवाब दें, मैं आपकी डिलीवरी तय कर दूँगा।",  # noqa: E501
        HG: "Hi, aapke {brand} order ke baare mein yaad dila rahe hain. Jab time mile, yahan reply karein, main aapki delivery set kar dunga.",  # noqa: E501
        TA: "வணக்கம், உங்கள் {brand} ஆர்டர் பற்றி நினைவூட்டுகிறோம். நேரம் கிடைக்கும்போது இங்கே பதில் அனுப்புங்கள், உங்கள் டெலிவரியை நான் ஏற்பாடு செய்கிறேன்.",  # noqa: E501
    },
}

DEFAULT_LANGUAGE = Language.EN

_WEEKDAYS: dict[Language, tuple[str, ...]] = {
    EN: ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
    HI: ("सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"),
    HG: ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
    TA: ("திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு"),
}
_RELATIVE: dict[Language, tuple[str, str, str]] = {
    EN: ("today", "tomorrow", "day after tomorrow"),
    HI: ("आज", "कल", "परसों"),
    HG: ("aaj", "kal", "parso"),
    TA: ("இன்று", "நாளை", "நாளை மறுநாள்"),
}
_SLOTS: dict[Language, dict[Slot, str]] = {
    EN: {
        Slot.MORNING: "morning (9 am to 1 pm)",
        Slot.AFTERNOON: "afternoon (1 to 5 pm)",
        Slot.EVENING: "evening (5 to 9 pm)",
    },
    HI: {
        Slot.MORNING: "सुबह (9 से 1 बजे)",
        Slot.AFTERNOON: "दोपहर (1 से 5 बजे)",
        Slot.EVENING: "शाम (5 से 9 बजे)",
    },
    HG: {
        Slot.MORNING: "subah (9 se 1 baje)",
        Slot.AFTERNOON: "dopahar (1 se 5 baje)",
        Slot.EVENING: "shaam (5 se 9 baje)",
    },
    TA: {
        Slot.MORNING: "காலை (9 முதல் 1 மணி)",
        Slot.AFTERNOON: "மதியம் (1 முதல் 5 மணி)",
        Slot.EVENING: "மாலை (5 முதல் 9 மணி)",
    },
}
_OR = {EN: "or", HI: "या", HG: "ya", TA: "அல்லது"}


def day_label(day: date, today: date, language: Language | None) -> str:
    """'tomorrow (Wednesday 23/12)', in the customer's language."""
    language = language or DEFAULT_LANGUAGE
    named = f"{_WEEKDAYS[language][day.weekday()]} {day:%d/%m}"
    offset = (day - today).days
    if 0 <= offset <= 2:
        return f"{_RELATIVE[language][offset]} ({named})"
    return named


def days_label(days: list[date], today: date, language: Language | None) -> str:
    labels = [day_label(day, today, language) for day in days]
    if len(labels) < 2:
        return "".join(labels)
    return f"{', '.join(labels[:-1])} {_OR[language or DEFAULT_LANGUAGE]} {labels[-1]}"


def slot_label(slot: Slot, language: Language | None) -> str:
    return _SLOTS[language or DEFAULT_LANGUAGE][slot]


def amount_label(paise: int) -> str:
    rupees, rest = divmod(paise, 100)
    return f"₹{rupees:,}" if rest == 0 else f"₹{rupees:,}.{rest:02d}"


def render(template: Template, language: Language | None, **params: str) -> str:
    return TEMPLATES[template][language or DEFAULT_LANGUAGE].format(**params)
