"""Reads a customer message with word lists. No network, no model, a few milliseconds.

It covers the common replies in English, Hinglish, Hindi and Tamil. When it is not sure it
says so (`Reading.sure`), and only then is Gemini asked.
"""

import re
from datetime import datetime

from app.agent.address import PHONE, read_address
from app.agent.clock import plain_hours, spoken_times
from app.agent.conditions import (
    A_MOMENT,
    HOLD_START,
    IF_NOBODY_IS_HOME,
    ONLY_IF,
    brief_stop,
    is_hedged,
    split_condition,
    split_pause,
    tells_us_then,
)  # fmt: skip
from app.agent.consent import (
    AT_HOME,
    DO_IT,
    ELSEWHERE,
    FAMILY,
    HAVE_CASH,
    SMALL_CHANGE,
    WILL_HAVE_CASH,
    leftovers_of,
    read_answer,
)
from app.agent.reading import Reading
from app.agent.refusal import (
    did_not_order,
    has_time,
    is_plain_refusal,
    read_refusal,
    someone_ordered,
)  # fmt: skip
from app.agent.slots import SUNDAY
from app.agent.stop import CALL_FIRST, DONT_CALL, NEVER_CALLED, wants_silence
from app.agent.text import TAMIL_DONT, WORDS, clauses, clean, language, phrases, tokens
from app.agent.when import dates_with_slash, read_when, split_at_next_day

LONGEST = 1000  # characters we read. Nobody confirms a delivery in an essay.
SMILES = re.compile(r"[😊🙂😀😃😄😁😅😇🥰😍🤗☺❤💕💐🌹🌸🌷✨🎉🎂\uFE0F]+")
THUMBS = re.compile(r"([👍✅👌🙏👎❌])[\U0001F3FB-\U0001F3FF]?")
POLITE_NA = re.compile(
    r"(?<=\S)(?<! ya)(?<! या) (?:na|naa|ना) (?=\| |$)"
)  # "bhej do na" is a polite yes, not a no
# "300 mein de do", "only 300", "100 kam": a price of their own.
BARGAIN = re.compile(
    r"(?<= )(?:only|sirf|bas|just|सिर्फ|मात्र) \d{3,5}(?= )"
    r"|(?<= )\d{2,5} (?:rs |rupees |rupaye |rupay |rupee |रुपये |रुपए |ரூபாய் |ரூபா )"
    r"(?:only|mein de|me de|में दे)(?= )|(?<= )\d{3,5} (?:only|mein de|me de|में दे)(?= )"
    r"|(?<= )\d{2,5} (?:rs |rupees |rupaye |rupay |rupee |रुपये |रुपए |ரூபாய் |ரூபா )?"
    r"(?:kam|less|off|कम|குறை[^ |]*|கம்மி[^ |]*)(?= )"
    r"|(?<= )(?:rs )?\d{2,5} (?:rs |rupees |rupaye |रुपये |ரூபாய் |ரூபா )?(?:hi |dhan |dhaan |thaan |ही |தான் )"
    r"(?:dunga|dungi|denge|doonga|de sakta|de sakti|tharuven|tharen|kudupen|दूँगा|दूंगा|दूँगी|दूंगी|देंगे|தருவேன்|தரேன்|கொடுப்பேன்|குடுப்பேன்)(?= )"
)
INSTEAD_OF_CASH = re.compile(
    r"(?<= )(?:instead of|rather than|in place of) (?:giving |paying |handing |the |in )*cash(?= )"
    r"|(?<= )(?:cash|कैश|नकद) (?:ke badle|ke bajay[^ ]*|ki jagah|के बदले|के बजाय|की जगह)(?= )"
    r"|(?<= )(?:cash|கேஷ்|கேஷுக்கு|காசுக்கு|பணத்துக்கு)(?: ku| kku)? (?:badhil[^ ]*|bathil[^ ]*|பதிலா[^ ]*)(?= )"
)
# "I want to speak with someone from your office", "no robots please, a real person"
_PERSON = (
    r"(?:someone|somebody|anyone|(?<!delivery )(?<!courier )(?:real |actual )?(?:person|human)|humans?|staff|officer|team|kisi|insaan|vyakti"
    r"|किसी|इंसान|व्यक्ति|आदमी|ஒருவ[^ |]*|ஒருத்த[^ |]*|யாரா[^ |]*|யார்கிட்ட[^ |]*|ஆள[^ |]*|ஆட்க[^ |]*|மனித[^ |]*|மனுஷ[^ |]*|அதிகாரி[^ |]*"
    r"|manushan[^ |]*|yaaraavadhu|yaaravadhu|yaaravathu|oruthar[^ |]*|aal)"
)
_TALK = r"(?:talk|speak|connect|chat|baat|बात|जोड़[^ |]*|பேச[^ |]*|பேசி[^ |]*|இணை[^ |]*|கனெக்ட்[^ |]*|pesa|pesanum|pesuren)"
A_PERSON = re.compile(
    rf"(?<= ){_PERSON} (?:[^ |]+ ){{0,5}}{_TALK}(?= )|(?<= ){_TALK} (?:[^ |]+ ){{0,4}}{_PERSON}(?= )"
)
_BOT = r"(?:bot|bots|robot|robots|automated|रोबोट|बॉट|தானியங்கி|ரோபோ[^ |]*|பாட்|(?:talk(?:ing)? to|chat with|से) (?:a |the )?(?:machine|computer)|machine se|computer se|मशीन से)"
_NO = r"(?:no|not|dont|nahi|नहीं|வேண்டாம்|வேணாம்|வேணா|vendam|இல்ல[^ |]*)"
NO_ROBOTS = re.compile(
    rf"(?<= )(?:{_NO} (?:[^ |]+ ){{0,3}}{_BOT}|{_BOT} (?:[^ |]+ ){{0,3}}{_NO})(?= )"
)
_BOSS = r"(?:senior|manager|supervisor|सीनियर|मैनेजर|மேனேஜர்)"
NOT_ASKED_FOR = re.compile(
    rf"(?<= ){_BOSS} (?:citizens?|secondary|sec|school|kg|living|सिटीजन|सिटिज़न)(?= )"
    rf"|(?<= )(?:(?:building|office|society|hostel|shop) )?{_BOSS} (?:ko|को|kitta|ku|kku|கிட்ட|will|ke paas) (?:de|dena|chhod|chod|rakh|दे|छोड़|kudu[a-z]*|குடு[^ |]*|கொடு[^ |]*|take|receive|collect|accept)(?= )"
    rf"|(?<= )(?:it |parcel )?(?:to|with|for) (?:my|our|the) (?:[a-z]+ )?{_BOSS}(?= )"
)
# "Kal office mein rahunga, wahin bhej do", "I will be in office, deliver there"
SOMEWHERE_ELSE = re.compile(
    r"(?<= )(?:office|work|shop|dukaan|dukan|hostel|college|ऑफिस|दुकान|हॉस्टल|ஆபீஸ்[^ |]*|கடை[^ |]*) (?:[^ ]+ ){0,4}(?:wahin|wahi|wahan|there|वहीं|वहाँ|वहां|அங்க|அங்கே|anga|ange)"
    r" (?:bhej|bhejo|de|la|deliver|aana|aa|भेज|दे|ला|आ|அனுப்பு[^ |]*|வாங்க|குடுங்க|anuppu[a-z]*|vaanga|kudunga)(?= )"
    r"|(?<= )(?:office|work|shop|hostel|college) (?:(?!home|same)[^ ]+ ){0,6}(?:send|deliver|bring|come)(?: it)? there(?= )"
    r"|(?<= )(?:send|deliver|bring|come)(?: it)? to my (?:office|shop|work|hostel)(?= )"
)
# "Meri dukaan ko bhej do" is the customer's shop, "dukaan ko bhej do" the seller's.
MY_PLACE = re.compile(
    r"(?<= )(?:my|meri|mere|mera|hamari|hamare|humari|apni|apne|मेरी|मेरे|हमारी|हमारे|अपनी|अपने|en|enga|ennoda|என்|எங்க|என்னோட)"
    r" (?:dukaan|dukan|shop|company|office|दुकान|कंपनी|ऑफिस|கடை[^ |]*|கம்பெனி[^ |]*|kadai[^ |]*|kadaikku)(?= )"
)
# "Don't change the time", "time change mat karna"
CHANGE_NOTHING = re.compile(
    r"(?<= )(?:dont|do not|no need to|not|never|mat|na|मत|न|vendam|வேண்டாம்|வேணாம்)(?= )"
)
# "Koi baat nahi" is "no problem", whatever comes after it.
NEVER_MIND = re.compile(r"(?<= )(?:koi baat nahi|कोई बात नहीं)(?= )")
# "Mummy ne bola theek hai", after "let me ask my mother": now it is settled.
THEY_SAID_OK = re.compile(
    r"(?<= )(?:[^ |]+ (?:ne|ने) )?(?:bola|boli|kaha|बोला|बोली|कहा|said|says) (?:hai |है |ki |कि |it is |its |thats )?(?:theek|ok|okay|yes|haan|fine|ठीक|हाँ|हां|ओके)(?: hai| है)?(?= )"
    r"|(?<= )(?:ok|okay|seri|sari|சரி|ஓகே)(?: ?nu| ?nnu|ன்னு|னு)? (?!sonna+l? |சொன்னா |சொன்னால் )(?:sonn[a-z]*|solliy?a+[a-z]*|solliten|சொன்ன[^ |]*|சொல்லிட்ட[^ |]*)(?= )"
)
FIRMLY = re.compile(  # "I am telling you for sure" is no "I will tell you"
    r"(?<= )(?:உறுதியா[^ |]*|நிச்சயமா[^ |]*|கண்டிப்பா[^ |]*|urudhiya|nichayama|kandippa|pakka)(?: தான்| dhaan| thaan)? (?:சொல்[^ |]*|solren|solluren|bol raha hoon|bol rahi hoon)(?= )"
)
PERCENT = re.compile(r"(?<!\d)(?!100)\d{1,3} ?(?:%|percent)")  # "100% sure" is not a discount
FIRST_NAME = " [name] "
JUST_OK = re.compile(
    r" (?:(?:ok|okay|okey|okk|okie|okies|k|kk|hm+|mm+|हम्म|हम्|ஹ்ம்|(?:ம்)+|fine|cool|acha|accha|achha|theek|theek hai|theek h|alright|seri|sari|seringa|thanks|thank you|thx|ty|shukriya|nandri|ji|bhai|sir|madam"
    r"|👍|🙏|ठीक|ठीक है|अच्छा|ओके|धन्यवाद|शुक्रिया|जी|சரி|சரிங்க|ஓகே|நன்றி|சார்)(?: \|)? )+"
)
# After "take your time" or "Reply YES to return it" it has to be one of these. Listing every way
# to nod instead ("sure", "great", "noted") would always miss one.
SAYS_YES = re.compile(
    r"(?<= )(?:yes|yeah|yep|yup|yess|yea|y|haan|han|jee haan|aama|aamaa|aamam|aam|correct|confirm|confirmed|हाँ|हां|हाँजी|जी हाँ|जी हां|कन्फर्म|ஆம்|ஆமாம்|ஆமா|ஆமாங்க|உறுதி)(?= )"
)
AN_ORDER = re.compile(
    rf"{DO_IT.pattern}|(?<= )(?:do it|book it|book|confirm it|please do|go ahead|proceed|carry on|return it|cancel it|go for it|kar do|कर दो)(?= )"
)
NODS = re.compile(
    r"(?<= )(?:ok|okay|okey|okk|okie|okies|k|kk|fine|cool|sure|great|perfect|noted|alright|all right|good|nice|got it|understood|bilkul|acha|accha|achha|theek|sahi|ji|thanks|thank you"
    r"|hm+|mm+|हम्म|हम्|ஹ்ம்|(?:ம்)+|seri|sari|seringa|👍|👌|🙏|ठीक|अच्छा|ओके|जी|सही|बिल्कुल|धन्यवाद|शुक्रिया|சரி[^ |]*|ஓகே[^ |]*|நன்றி[^ |]*)(?= )"
)
# "Ruko", "ek min", "give me 5 min": they will be back. "No wait, Friday" is something else.
_MOMENT = A_MOMENT.pattern[len("(?<= )") : -len("(?= )")]
HOLD_ON = re.compile(
    r"(?:(?<=\| )|(?<=^ ))(?:(?:ok|haan|yes|acha|accha|please|bhai|sir|no|nahi|arre|arey|are|just|thoda|zara|konjam|हाँ|हां|अरे|थोड़ा|ज़रा|जरा|கொஞ்சம்|சரி) )*"
    rf"(?:(?:(?:wait|hold on|hang on|give me|gimme|mujhe|मुझे|enakku|எனக்கு) )?{_MOMENT}"
    r"|ruko|rukna|ruk jao|ruk jaiye|rukiye|thehro|thahro|hang on|porunga|रुकना|ठहरो|ठहरिए|பொறுங்க|wait|hold on|(?:just )?(?:one|a|ek|1|2|do|oru) (?:min|mins|minute|minutes|mint|sec|second|moment|nimisham|nimidam)"
    r"|(?:give me |wait )?\d{1,2} (?:min|mins|minutes?)|konjam irunga|irunga|wait pannunga|रुको|रुकिए|रुक जाओ|(?:एक|दो) (?:मिनट|मिनिट|सेकंड)|(?:ஒரு|ரெண்டு) (?:நிமிஷம்|நிமிடம்)|கொஞ்சம் இருங்க|இருங்க|வெயிட் பண்ணுங்க)"
    r"(?: (?:please|ruko|rukna|rukiye|wait|bhai|sir|na|ji|dijiye|do|zara|pannunga|irunga|kudunga|रुको|रुकना|रुकिए|दीजिए|दो|भाई|இருங்க|பொறுங்க|குடுங்க|கொடுங்க|பண்ணுங்க))*(?= (?:\||$))"
)
# "Online la already kattiten", "paise to pehle hi de chuka hoon": money, "already", and it is done.
_BEFORE = r" (?:already|pehle hi|pehle se|pahle hi|munnadiye|erkanave|yerkanave|पहले ही|पहले से|ஏற்கனவே|முன்னாடியே) "
_MONEY = r" (?:pay|paid|payment|paise|paisa|money|amount|online|onlinela|gpay|g pay|upi|phonepe|paytm|panam|kaasu|पैसे|पैसा|पेमेंट|भुगतान|ऑनलाइन|பணம்|பணத்தை|காசு|பேமெண்ட்|ஆன்லைன்[^ |]*|ஜிபே[^ |]*|பே) "
_DONE = (
    r" (?:paid|(?:de|kar|bhej) (?:diya|diye|di|chuk[a-z]*)|katti?t[a-z]*|kattiyach[a-z]*|anup+it[a-z]*|pann?it[a-z]*|pann?iyach[a-z]*|kudu[tdh]+[a-z]*en"
    r"|(?:दे|कर|भेज) (?:दिया|दिए|दिये|दी|चुक[^ |]*)|हो (?:गया|गई|चुक[^ |]*)|கட்டிட்[^ |]*|கட்டியாச்[^ |]*|பண்ணிட்[^ |]*|பண்ணியாச்[^ |]*|அனுப்பிட்[^ |]*|(?:கொடுத்து|குடுத்து)ட்[^ |]*) "
)
PAID_BEFORE = re.compile(rf"^(?=.*{_BEFORE})(?=.*{_MONEY})(?=.*{_DONE})")
JUST_PAID = re.compile(
    r" (?:(?:yes|ok|i|have|just|its|it is|sir|bhai|haan|done|\|) )*(?:paid|payed)(?: (?:it|now|just now|sir|bhai|done|online|today|\|))* "
)
# "Gate no 2" is neither a "no" nor two o'clock.
GATE = re.compile(
    r"(?<= )(?:gate|गेट|கேட்)(?: (?:no|number|num|नंबर|நம்பர்))? (\d{1,2})(?= )(?! (?:baje|bje|am|pm|oclock|o clock|mani|manikku|बजे|மணி[^ |]*) )"
)
# Who takes the parcel, or where they will meet the courier: "en paiyan kitta kudunga",
# "मंदिर के पास आकर कॉल करना".
HAND_OVER = re.compile(
    rf"(?<= ){FAMILY} ?(?:kitta|ku|ko|ke paas|ke hath|கிட்ட|க்கு|को|के पास|के हाथ) (?:[^ |]+ ){{0,2}}(?:kudu|kodu|de |dena|dedo|குடு|கொடு|दे)"
    r"|(?<= )(?:pakkathu|pakathu) (?:veetla|veetula|veettula|veedu)(?= )"
    r"|(?<= )(?:vandhu|vanthu|aakar|aake|aa kar|aa ke|வந்து|आकर|आके|आ कर) (?:call|phone|கால்|போன்|कॉल|फोन|फ़ोन)(?= )"
)
# "I dont have cash", "abhi paise nahi hain", "kaasu illa ippo". Then they may pay online.
NO_CASH = re.compile(
    # "Who keeps cash these days?"
    r"(?<= )(?:who|nobody|no one) (?:even |still )?(?:keeps|carries|uses|has) (?:cash|money)(?= )"
    r"|(?<= )(?:cash|paise|कैश|नकद|पैसे) (?:kaun|कौन|koi nahi|कोई नहीं|yaaru|yaar) (?:rakh|रख|vech|vach)[^ |]*(?: (?:hai|h|है))?(?= )"
    r"|(?<= )(?:கேஷ்|காசு|பணம்) (?:யாரு|யார்)(?:ங்க)? (?:வெச்|வச்|வைச்)[^ |]*(?= )|"
    r"(?<= )(?:dont have|do not have|have no|no|not having|out of|ran out of|without) (?:any |the |enough |that much |much )?(?:cash|money)(?= )(?! (?:back|on|problem|issue))"
    r"|(?<= )(?:cash|paise|paisa|kaasu|kasu|panam|कैश|पैसे|पैसा|नकद|காசு|பணம்|கேஷ்) (?:abhi |ab |ippo |अभी |இப்போ |இப்ப |கையில |kaila )?(?:nahi|illa|illai|khatam|नहीं|नही|இல்ல|இல்லை|இல்லைங்க)"
    r"(?= (?:hai|hain|h|abhi|ippo|now|right now|mere|है|हैं|अभी|मेरे|இப்போ|இப்ப|\||$))"
)
# "No cash that day, but it is ready now". Looked for after NO_CASH is taken out.
CASH_NOW = re.compile(
    r"(?<= )(?:now|ab|abhi|today|aaj|ippo|ippa|अब|अभी|आज|இப்போ|இப்ப|இன்னைக்கு) (?:(?:i|we|it|its|is|the|cash|money|paise|kaasu|mere|paas|कैश|पैसे|காசு|பணம்) )*(?:have|got|ready|arranged|available|hai|hain|iruku|irukku|है|हैं|तैयार|இருக்கு|ரெடி)(?= )"
    r"|(?<= )(?:cash|money|paise|kaasu|कैश|पैसे|காசு|பணம்) (?:is |are |hai |ab |now |இப்போ )?(?:ready|arranged|available|तैयार|ரெடி|iruku|irukku|இருக்கு)(?= )"
)
HOW_TO_PAY = re.compile(
    r"(?<= )(?:how (?:can|do|should|shall|to|will|may) (?:i |we )?pay|kaise pay|payment kaise|(?:cash|cod|online|card|upi) (?:or|ya|या) (?:cash|cod|online|card|upi)|कैसे पे|पेमेंट कैसे|எப்படி பே[^ |]*|epdi pay)(?= )"
)
# The money is with somebody else, or still to come: "mummy ko paise de diye hain", "payment done
# at delivery only", "I paid the last courier".
NOT_PAID_YET = re.compile(
    r" (?:ko|kitta|ke paas|को|के पास|கிட்ட|[^ |]+கிட்ட) (?:[^ |]+ ){0,3}(?:de |di|diy|dey|kudu|kodu|rakh|दे|दि|रख|குடு|கொடு)| (?:left|gave|given|kept) (?:[^ |]+ ){0,4}(?:with|to) "
    r"| (?:jayega|jaega|jayenge|jayegi|jaenge|जाएगा|जायेगा|जाएंगे|जाएगी) | at (?:the )?(?:door|delivery|doorstep|time) | on delivery | (?:last|previous|earlier|pichl[aei]|पिछल[^ |]*) | paid nothing | not paid | jab (?:aa|parcel)| जब "
)
# "I moved my meeting" is about the day, "I moved" about the house.
MOVED_SOMETHING = re.compile(
    r"(?<= )(?:i|we|ive|weve|i have|we have) (?:moved|shifted) (?:it|(?:my|our|the|this|that) (?!house|home|flat|address|place|office|family|room|shop))"
)
# "The phone is broken, take it back", "toota hua aaya hai": then it is the parcel after all.
TAKE_IT_BACK = re.compile(
    r" (?:take it(?= (?:back|away|\||$))|take (?:this|that) (?:back|away)|le jao|le jaiye|le jana|wapas|wapis|return|you sent|u sent|you delivered|received|aaya hai|aaya h|aayi hai|mila hai|bheja hai|बापस|वापस|ले जाओ|ले जाइए|आया है|मिला है|भेजा है|திருப்பி|எடுத்துட்டு போ[^ |]*|அனுப்பின[^ |]*|அனுப்புன[^ |]*) "
)
# "Phone screen is broken, come tomorrow evening" says why they did not answer.
SOMETHING_ELSE_BROKE = re.compile(
    r"(?<= )(?:phone|mobile|screen|lift|elevator|leg|foot|hand|arm|bike|car|scooter|door|doorbell|bell|फोन|फ़ोन|मोबाइल|लिफ्ट|போன்|லிஃப்ட்)"
    r"(?: (?!parcel|product|item|order)[^ |]+){0,3} (?:broken|damage|damaged|kharab|tuta|toota|टूटा|टूटी|डैमेज|உடைஞ்ச[^ |]*)(?= )"
)
# "Last time another brand sent me the wrong size" is not about this parcel.
LAST_TIME = re.compile(
    r"(?<= )(?:last time|(?:some )?other (?:brand|company|app|website)|another (?:brand|company|app)|pichli baar|pichhli baar|dusri company|पिछली बार|दूसरी कंपनी|pona thadava|pona vaati|போன தடவை|போன வாட்டி)(?= )"
)
# "I'm not Kavya, I'm her brother. Send it tomorrow" speaks for her.
RELATIVE = re.compile(
    r"(?<= )(?:(?:her|his|uska|uski|unka|unki|main uska|उसका|उसकी|उनका|उनकी|avanga|avaroda|avaloda|அவங்க|அவரோட|அவளோட) [^ |]+|brother|sister|wife|husband|son|daughter|mother|father|mom|dad)(?= )"
)
# "Naalaiku office la irupen, office address: ...": there they can take it.
AT_OFFICE = re.compile(
    r"(?<= )(?:office la|office mein|office me|in office|at office|at work|in the office|at the office|ऑफिस में|ஆபீஸ்ல|ஆபிஸ்ல)"
    r"(?: (?:irupen|iruppen|irukken|iruken|rahunga|rahungi|hoon|रहूँगा|रहूंगा|रहूँगी|இருப்பேன்|இருக்கேன்))?(?= )(?!.* (?:till|until|tak|तक|varai|வரை) )"
)
SHORT_YES = re.compile(
    r" (?:why not|no problem|no issues?|cool|super|okies|okie|book|s|done|perfect)(?: (?:bro|sir|bhai|book it|do it))?(?: \|)? "
)
# "Ok, I will wait", but not "I will wait for my husband" or "paise aane tak wait karunga"
WAITING_FOR = re.compile(
    r" (?:tak|till|until|तक|varai[a-z]*|வரை[^ |]*) | for (?!it |you |delivery |(?:the |my )?(?:parcel|order|courier|delivery) )"
)
NOT_THE_CUSTOMER = re.compile(
    r" (?:im|am|i am|this is|its|there is|theres) (?:not|no) \[name\] (?!at )| no \[name\] (?:here|lives|at this)"
    r"| \[name\] (?:nahi|नहीं) (?:hoon|bol[^ ]*|हूँ|हूं|हु|बोल[^ ]*) "
    r"| \[name\] (?:ka|का) (?:number )?(?:nahi|नहीं) | (?:naan|நான்) \[name\] (?:illa|illai|இல்ல|இல்லை|இல்லைங்க) "
    r"| (?:number|नंबर) (?:[^ |]+ )?(?:ka|का) (?:nahi|नहीं) "
)

# Anything outside these lists counts as a word we did not understand.
MEANINGFUL = [
    getattr(WORDS, name)
    for name in (
        "yes no filler no_problem deliver send_back dont_come dont_want other_things not_return "
        "keep_it not_ordered changed_mind order_word never_did never_came not_refused received "
        "wrong_number wrong_address right_address unavailable prepaid cash pay_word pay_later human "
        "call_me courier_note rider_number about_order bad_item where charges concession "
        "not_concession abuse opt_out off_topic later greeting thanks small_talk courtesy is_bot "
        "reschedule to_sender open_box already_paid payment_trouble what_time what_address right_now"
    ).split()
]
ABOUT_DELIVERY = [
    getattr(WORDS, name)
    for name in "deliver order_word send_back prepaid cash where charges morning afternoon evening".split()
]
# Chunks of text about these things are never part of an address.
OTHER_TALK = [
    getattr(WORDS, name)
    for name in (
        "yes deliver send_back dont_come dont_want not_ordered never_came prepaid cash human call_me "
        "courier_note about_order where charges concession abuse opt_out off_topic greeting thanks"
    ).split()
]


# "What about today?", "who is coming today?", "aaj kitne baje tak aaoge?"
ABOUT_COMING = re.compile(
    r"(?<= )(?:what about|how about|coming|baje|aaoge|aaenge|aayenge|aayega|aaega|aa rahe|time|बजे|आओगे|आएँगे|आएंगे|आएगा|varuv[a-z]*|varu[a-z]*|வருவ[^ |]*|வர்ற[^ |]*|மணி[^ |]*)(?= )"
)


# "Tell him to come" and "I said yes, didn't I": plain words for what they mean.
SEND_HIM = re.compile(
    r"(?<= )(?:(?:tell|ask) (?:him|them|the (?:guy|boy|courier|rider)) to come|aane ko (?:bol|bol do|bolo|kaho|keh do)|आने को (?:बोलो|बोल दो|कहो|कह दो)"
    r"|vara ?s?c?h?ollunga|வரச்? சொல்லு[^ |]*)(?= )"
)
# "Aane do" is a yes if it is about the courier. "Mummy ko aane do" is a wait.
LET_HIM = re.compile(
    r"(?<= )(?:aane do|aane dijiye|let (?:him|them|it|(?:the |your |my )?(?:parcel|courier|rider|order|package|delivery(?: boy| guy| man)?)) come|varattum|आने दो|आने दीजिए|வரட்டும்)(?= )"
)
WAITS_FOR = re.compile(  # "let my husband come first"
    r"(?<= )let (?!us |it |(?:the |your |my )?(?:parcel|courier|rider|order|package|delivery) )(?:(?:my|the) )?[^ |]+ (?:come|reach|return|arrive|finish|decide|check|ask|think|see|get back|get home|wake)(?= )"
)
COURIER = re.compile(
    r"(?<= )(?:(?:the |my )?(?:delivery|courier|rider|parcel|order|डिलीवरी|कूरियर|पार्सल|டெலிவரி|கூரியர்|பார்சல்)(?: (?:boy|guy|wale?|wala|wale bhaiya|bhaiya|man|anna|बॉय|वाले?|वाला|பாய்|அண்ணா))?"
    r"|usko|use|unko|unhe|उसको|उसे|उनको|उन्हें|avara|avarai|avana|அவர|அவரை|அவன)(?: (?:ko|को))?(?= )"
)
VOCATIVE = re.compile(
    r"(?<= )(?:please|ji|sir|madam|bhaiya|bhai(?! ko)|yaar|na|hi|itself|then|to|on|at|by|ab|now|pa|da|bro|जी|सर|भैया|भाई(?! को)|यार|ना|तो|अब|ही|பா|டா|சார்|ங்க)(?= )"
)
# "Papa office me hai, usko aane do": then "usko" is papa, and not the courier.
SOMEBODY = re.compile(
    rf"(?<= )(?:{FAMILY}|pati|patni|maa|didi|bhabhi|father|mother|mom|dad|brother|sister|माँ|मां|बेटा|दीदी|भाभी)(?= )"
)
TAKES_IT = re.compile(  # and not "I will take leave" or "collect it from the hub"
    r"(?<= )(?:(?:will|ll|can) (?:receive|collect|take|accept) (?:it|the parcel|the delivery|the order)(?! from)"
    r"|(?:le|ले) (?:leg|leng|lung|लेग|लेंग|लूँग|लूंग)[^ |]*|vaangi[a-z]*|வாங்கி[^ |]*)(?= )"
)
THAT_DAY = re.compile(
    r"(?<= )(?:(?:on )?that (?:day|time)|us (?:din|time|samay)|उस (?:दिन|टाइम|समय)|andha (?:naal|neram)|அந்த (?:நாள்|நேரம்)|ann?ikku|annaikk?u|அன்னிக்கு|அன்னைக்கு|அன்று)(?: (?:ko|pe|को|पे))?(?= )"
)
_WILL = (  # the verb after "online nahi". Anything else, like a day or "cancel", is the next wish
    r"(?:kar|karta|karti|karte|karna|karni|karunga|karungi|karenge|karo|karwana|ho|hoga|hogi|hota|hoti|hai|hain|chalta|chalega|chalegi|chahiye|aata|aati|ata|ati"
    r"|dunga|dungi|denge|deta|deti|dena|de|sakta|sakti|sakte|payega|paayega|raha|rahi|rahe|pata|pati|paunga|paungi|rakhta|rakhti|use|samajh"
    r"|कर|करता|करती|करते|करना|करनी|करूँगा|करूंगा|करूँगी|करूंगी|करेंगे|हो|होगा|होगी|होता|होती|है|हैं|चलता|चलेगा|चाहिए|आता|आती|दूँगा|दूंगा|दूँगी|दूंगी|देंगे|देता|देती|देना|दे|सकता|सकती|सकते|पाता|पाती|पाएगा|पाऊँगी|पाऊंगी|पाऊँगा|पाऊंगा|रहा|रही|रहे)"
)
# "No, not online": a no to the link, not to the visit.
NOT_ONLINE = re.compile(
    r"(?<= )(?:no|nahi|नहीं|illa|இல்ல|இல்லை) (?:\| )?(?:online|link|ऑनलाइन|ஆன்லைன்)(?: payment)? (?:no|nahi|नहीं|vendam|வேண்டாம்|வேணாம்)(?= )"
    r"|(?<= )(?:no|not) online(?: payment)?(?= (?:please )?(?:\||$))"
    r"|(?<= )(?:online|upi|gpay|ऑनलाइन)(?: (?:payment|pay|wagera|wagaira|vagera|vagaira|etc|wala|pe|se|main|mai|me|mein|mujhe|hum|वगैरह|पेमेंट|मैं|मुझे|हम|से|में)){0,3}"
    rf" (?:nahi|nai|नहीं|नही)(?: {_WILL}){{0,3}}(?: (?:mujhse|humse|mere paas|hamare paas|मुझसे|हमसे|मेरे पास))?(?= )"
    r"|(?<= )(?:online|upi|gpay|link|ஆன்லைன்|லிங்க்)(?: payment)? (?:vendam|வேண்டாம்|வேணாம்)(?= )"
)
# "Cash hi dungi": cash. "Online me paisa atak gaya tha" next to it is no wish to pay online.
CASH_ONLY = re.compile(
    r"(?<= )(?:(?:cash|cod|कैश|नकद) (?:hi|only|ही)|(?:only|sirf|सिर्फ|सिर्फ़) (?:cash|cod|कैश|नकद)|(?:cash|kaasu|கேஷ்|காசு) (?:dhan|dhaan|than|thaan|தான்))(?= )(?! (?:to |toh |तो )?(?:nahi|nai|khatam|kam|illa|illai|नहीं|खत्म|कम|இல்ல[^ |]*) )"
)
_WISH = (  # a promise or a request, and not "online karna risky hai" or "tried to pay online"
    r"(?:(?:will|ll|ill|shall|can|can i|could i|want to|wanna|would like to|like to|prefer to|going to|gonna|let me|should) pay|(?:send|share|give)(?: me)?(?: the| a)?(?: payment| upi)? (?:link|qr)|send"
    r"|(?:kar|pay|pay kar|de|bhej) ?(?:dunga|dungi|denge|du|doon|deta hu|deti hu)|karunga|karungi|karenge|karu|karoon|dunga|dungi|denge|kar(?:na|ni) (?:hai|he|h|chaht[a-z]*|chahung[ai]|padega)|kar sakt[a-z]*|chahiye"
    r"|(?:bhej|de) (?:do|dijiye|dena)|bhejo|bhejdo|bhejiye|dedo|link|qr|option"
    r"|(?:कर|पे कर|दे) ?(?:दूँग[^ |]*|दूंग[^ |]*|देंगे|दूँ|दूं)|करूँग[^ |]*|करूंग[^ |]*|करेंगे|दूँग[^ |]*|दूंग[^ |]*|देंगे|कर(?:ना|नी) (?:है|चाहत[^ |]*)|(?:भेज|दे) (?:दो|दीजिए|देना)|भेजो|भेजिए|लिंक|चाहिए"
    r"|(?:pan|katt|kudu)[a-z]*(?:ren|raen|ven)|pannalam|anuppunga|anuppu"
    r"|பண்[^ |]*(?:றேன்|வேன்|லாம்)|கட்[^ |]*(?:றேன்|வேன்)|குடுக்[^ |]*(?:றேன்|வேன்)|அனுப்பு(?:ங்க)?)"
)
ONLINE_WISH = re.compile(
    rf"(?<= ){_WISH}(?= )(?! (?:to|toh|तो) (?!chal|theek|thik|चल|ठीक))"
)  # "karungi to fraud hoga"
NOW_ONLINE = re.compile(  # "cash dena tha par ab online kar dunga"
    r"(?<= )(?:but|par|lekin|magar|पर|लेकिन|मगर|aana|ஆனா) (?:(?P<now>ab|now|abhi|अब|अभी|ippo|இப்போ) )?(?:i |we |main |hum |मैं |हम |naan |நான் )?(?:(?:will|ill|want to) )?(?:pay )?(?:online|upi|gpay|ऑनलाइन|ஆன்லைன்[^ |]*)(?= )"
)
NOT_ONLINE_NOW = re.compile(
    r" (?:mat|na|nahi|not|cant|rehne|chodo|chhodo|मत|ना|नहीं|रहने|छोड़ो|vendam|venam|வேண்டாம்|வேணாம்) "
)
DO_THAT = re.compile(  # and not "par ab online rehne do" or "but now gpay is blocked"
    rf" (?:(?:payment|pay|se|pe|hi|main|mai|mein|naan|la|से|पे|ही|मैं|பேமெண்ட்|நான்) ){{0,3}}(?:{_WISH}|please|is (?:ok|okay|fine|better|easier)|\||$)"
)
# "Kal ki jagah guruwar", "நாளைக்கு பதிலா வியாழன்": the day in front is the one they do not want.
# "Kal papa ki jagah mummy lengi" swaps the people, and "naalaiku badhil solren" is an answer.
INSTEAD = re.compile(
    r"((?<= )(?:[^ |]+ ){1,4}?)(?:(?:ki|के|की) (?:jagah|जगह)|(?:ke|के) (?:badle|bajay[^ |]*|बदले|बजाय)|(?:ku |kku )?(?:badh?ila|bathila|padh?ila)(?:ga|aga)?|பதிலா(?:க|வே)?)(?= )"
)
COMING = re.compile(  # "kal aane ki jagah", "நாளைக்கு வர்றதுக்கு பதிலா"
    r"(?<= )(?:me|mein|ko|wali|wale|wala|में|को|वाली|वाले|वाला|aane|bhejne|bhijwane|laane|lane|dene|karne|delivery|deliver|parcel|आने|भेजने|लाने|देने|करने|डिलीवरी|पार्सल|var[a-z]*(?:thu|dhu|du)k?ku|anupp[a-z]*(?:thu|dhu|du)k?ku|வர[^ |]*துக்கு|அனுப்ப?[^ |]*துக்கு|டெலிவரி)(?= )"
)
# "Kal mat aana parso aana", without a comma
DONT_THEN = re.compile(
    rf"(?<= )(?:(?:mat|nahi|na|मत|नहीं|ना) (?:aana|aao|aaiye|aaiyega|aaye|bhejo|bhejna|bhejiye|karo|karna|laana|lana|आना|आओ|आइए|भेजो|भेजना|भेजिए|करो|करना|लाना)|vara vendam|varavendam|வர வேண்டாம்|வர வேணாம்|{TAMIL_DONT.pattern[len('(?<= )') : -len('(?= )')]})(?= )"
)
# "How many times will you ask?" next to a yes is no question.
HOW_OFTEN = re.compile(
    r"(?<= )(?:how many times|how often|kitni (?:baar|bar|dafa)|कितनी (?:बार|दफ़ा|दफा)|(?:evlo|evalo|evvalavu|eth?ana|eththana|ethanai) (?:thadav|thadhav|dhadav|vaati|vatti|murai)[a-z]*"
    r"|(?:எத்தனை|எத்தன|எவ்வளவு|எவ்ளோ) (?:தடவ[^ |]*|முறை|வாட்டி))(?: [^ |]+){0,4}?"
    r" (?:ask|asking|say|saying|tell|telling|repeat|confirm|pu[cC]h[a-z]*|poo[cC]h[a-z]*|bol[a-z]*|bat[a]+[a-z]*|kah[a-z]*|पूछ[^ |]*|बोल[^ |]*|बता[^ |]*|कह[^ |]*|kek[a-z]*|kepp[a-z]*|kep[a-z]*|sol[a-z]*|கேக்[^ |]*|கேட்[^ |]*|கேப்[^ |]*|சொல்[^ |]*)[^|]*"
)
# "Oh, you can't hold it that long? Ok, Monday then": that is what we have just told them.
TOO_LONG = re.compile(
    r"(?<= )(?:(?:u|you|it|they|cant you|cant u) )(?:cant|cannot|can not|wont|dont|not)? ?(?:hold|keep|wait|store|do)(?: (?:it|this|that|the parcel|the order|on))? (?:till then|until then|(?:for )?(?:that|so) (?:long|late|far|many days))(?= )"
    r"|(?<= )(?:utne|itne|उतने|इतने) (?:din|दिन)(?: (?:tak|तक))? (?:nahi|नहीं) (?:ruk|rakh|rok|hold|रुक|रख|रोक)[^ |]*(?: (?:kar|कर))?(?: (?:sak|pa|सक|पा)[^ |]*)?(?: (?:hai|ho|kya|है|हो|क्या))?(?= )"
    r"|(?<= )(?:itna|itni|utna|इतना|इतनी|उतना) (?:late|der|लेट|देर) (?:nahi|नहीं) (?:hota|hoti|होता|होती)(?: (?:hai|kya|है|क्या))*(?= )"
    r"|(?<= )(?:avlo|avalo|avvalavu|ivlo|அவ்ளோ|அவ்வளவு|இவ்ளோ) (?:naal|days|நாள்)(?: [^ |]+){0,2} (?:mudiyadha|mudiyatha|mudiyaadha|maa?t+ee?ngala|maa?t+aa?ngala|முடியாதா|மாட்டீங்களா|மாட்டாங்களா)(?= )"
)
# "Yes, happy new year", "naya saal mubarak": a wish, and not a day we should come on.
_FEAST = r"(?:new ?year|x-?mas|christmas|diwali|deepavali|pongal|holi|eid|lohri|sankranti|holidays|कि?रिसमस|दिवाली|दीपावली|होली|ईद)"
WISHES = re.compile(
    rf"(?:\bwish(?:ing)? (?:you|u)(?: (?:all|and (?:your|ur) family))?(?: (?:a|very))* )?\b(?:(?:happy|hapy|hpy|merry|mery|advance|very) )+{_FEAST}\b(?:[ ,]*(?:in advance|to (?:you|u)(?: (?:too|all|also))?|wishes|20\d\d))*"
    rf"|\b(?:(?:naya|naye|nav) (?:saal|sal|varsh)|{_FEAST})(?: (?:ki|ke))?(?: (?:bahut|dher saari|hardik|aapko))* (?:mubarak\w*|shubh\w*|badhai\w*|wishes)(?: ho)?\b"
    rf"|(?:(?:नया|नए|नये|नव) ?(?:साल|वर्ष)|{_FEAST})(?: (?:की|के))?(?: (?:बहुत|ढेर|सारी|हार्दिक|आपको))* (?:मुबारक|शुभ|बधाई)[^\s,.!]*(?: हो)?"
    r"|\b(?:iniya )?(?:put+h?aa?ndu|pudhu varusha\w*|new year|pongal|deepavali) (?:nal)?(?:vaa?zh?th?u|vaa?lth?u)\w*"
    r"|(?:இனிய )?(?:புத்தாண்டு|புது ?வருஷ[^\s]*|நியூ இயர்|பொங்கல்|கிறிஸ்துமஸ்|தீபாவளி) (?:நல்)?வாழ்த்து[^\s,.!]*",
    re.IGNORECASE,
)
# "Usne phone pe gaali di": on the phone, and not PhonePe.
ON_THE_PHONE = re.compile(
    r"(?<= )(?:phone|फोन|फ़ोन) (?:pe|पे)(?= (?:[^ |]+ ){0,2}(?:chill?a|baat|bola|boli|bol raha|bol rahi|gaa?li|badtameez|batameez|rude|shout|scream|yell|argu|abus|keh|kah|jhagd|ladai|dhamk|चिल्ला|बात|बोला|बोली|बोल रह|गाली|बदतमीज़|बदतमीज|कह|झगड़|धमक))"
)
# "Market me sasta mil gaya", "got it cheaper in a shop": neither our parcel nor a discount.
_SHOP = (
    r"(?:market|bazaa?r|dukaa?n|shop|store|mall|amazon|flipkart|meesho|myntra|ajio|elsewhere|somewhere else|locally|(?:kahin|kahi) aur|(?:dusri|doosri) jagah"
    r"|मार्केट|बाज़ार|बाजार|दुकान|मॉल|कहीं और|दूसरी जगह|kadai[a-z]*|vera (?:edath|idath)[a-z]*|கடை[^ |]*|மார்க்கெட்[^ |]*|வேற இடத்[^ |]*|வேற எடத்[^ |]*)"
)
_FOR_LESS = r"(?:cheaper|for less|sasta|saste|sasti|(?:kam|less) (?:price|daam|rate|paise)|सस्ता|सस्ते|सस्ती|कम (?:दाम|रेट|पैसे|कीमत)|kammi[a-z]*|cheap ah|கம்மி[^ |]*|குறைஞ்ச[^ |]*|சீப்[^ |]*)"
_BOUGHT = (
    r"(?:le (?:liya|li)|(?:khareed|kharid) (?:liya|li)|ले (?:लिया|ली)|(?:खरीद|ख़रीद) (?:लिया|ली)"
    r"|vaang[a-z]*t[a-z]*|வாங்கி?ட்ட[^ |]*)"
)
_GOT_IT = rf"(?:{_BOUGHT}|mil (?:gaya|gayi|gya|gai|raha|rahi)|मिल (?:गया|गई|गयी|रहा|रही)|kid[ai][a-z]*|கிடைச்[^ |]*|கெடச்[^ |]*|கிடைக்[^ |]*)"
_THE_SAME = r"(?:it|one|mine|this|another(?: one)?|(?:a )?similar(?: one)?|(?:the )?(?:very )?same(?: one| thing| item| product)?)"
FOUND_ELSEWHERE = re.compile(
    rf"(?<= )(?:{_FOR_LESS} (?:[^ |]+ ){{0,4}}?{_GOT_IT}|{_SHOP} (?:[^ |]+ ){{0,3}}?{_BOUGHT})(?= )"
    rf"|(?<= )(?:waisa|vaisa|aisa|wahi|same|वैसा|ऐसा|वही|सेम|adhe|athe|அதே) (?:hi |ही |maadhiri |mathiri |மாதிரி )?(?:[^ |]+ ){{0,5}}?{_GOT_IT}(?= )"
    rf"|(?<= )(?:got|found|bought|getting) {_THE_SAME} (?:(?!deliver|to )[^ |]+ ){{0,3}}?"
    rf"(?:{_FOR_LESS}|{_SHOP})(?: (?:in|on|at|from) (?:[^ |]+ ){{0,2}}?{_SHOP})?(?= )"
)
# "Acha, Sunday band rehta hai": they repeat what we have just said, and do not ask for Sunday.
NOT_THAT_DAY = re.compile(
    r"(?<= )(?:band|closed|off|holiday|chutti|leave|no delivery|not possible|not available|nahi aate|nahi hota|nahi hoti|delivery nahi|बंद|छुट्टी|नहीं आते|नहीं होता|नहीं होती|varamaat[^ |]*|varamat[^ |]*|வர மாட்ட[^ |]*|வரமாட்ட[^ |]*|லீவ[^ |]*|delivery (?:illa|kidaiya|kidaya)[^ |]*|டெலிவரி (?:இல்ல|கிடையா)[^ |]*)(?= )"
)
IM_BACK = re.compile(
    r"(?<= )(?:(?:i|we|main|mai|mein|hum|मैं|हम) )?(?:(?:am|im|are|m) back(?: (?:now|home))?"
    r"|(?<! if i )(?:got|get) (?:the |my )?leave|(?:leave|chutti|छुट्टी|लीव) (?:mil|मिल) (?:gayi|gai|gaya|गई|गयी|गया)"
    r"|(?:leave|லீவு|லீவ்) (?:kid[ai][cC]?h[a-z]*u|கிடைச்சிடுச்சு|கெடச்சிடுச்சு|கிடைச்சாச்சு)"
    r"|(?:(?:wapas|vapas|वापस) )?(?:aa|laut|आ|लौट) (?:gaya|gayi|gaye|gai|गया|गयी|गई|गए|गये)(?: (?:hu|hoon|hun|hain|हूँ|हूं|हैं))?(?: (?:wapas|vapas|वापस))?"
    r"|(?:thirumbi |திரும்பி )?(?:vandhuten|vandhutten|vanthutten|வந்துட்டேன்|வந்தாச்சு))(?= (?:\||$))"
)
A_PARCEL = re.compile(
    r"(?<= )(?:parcel|order|item|courier|delivery|rider|saman|saamaan|पार्सल|ऑर्डर|सामान|कूरियर|डिलीवरी|பார்சல்|ஆர்டர்|கூரியர்)(?= )"
)
MINE = re.compile(  # "Sunday ko meri chutti hai": that is why they want it
    r"(?<= )(?:my|i|im|me|we|our|mera|meri|mere|mujhe|hamara|hamari|hum|main|मेरा|मेरी|मेरे|मुझे|हमारी|हम|मैं|enaku|enakku|engaluku|naan|எனக்கு|எங்களுக்கு|நான்)(?= )"
)
# "The day you said is fine", "jo din aapne bola", "நீங்க சொன்ன நாளே"
AS_YOU_SAID = re.compile(
    r"(?<= )(?:(?:the |that |whatever |whichever )?(?:day|time|slot|date) (?:that )?(?:you|u) (?:said|suggested|mentioned|offered|told|gave)"
    r"|(?:aap ?ne )?jo (?:din|time|samay|day) (?:aap ?ne )?(?:bola|bataya|kaha|diya)(?: hai| tha)?|aapka (?:bataya|bola)(?: hua)? (?:din|time)"
    r"|(?:आपने )?जो (?:दिन|टाइम|समय) (?:आपने )?(?:बोला|बताया|कहा|दिया)(?: है| था)?|(?:neenga )?sonna (?:naal|neram|time|date|day)[a-z]*|(?:நீங்க |நீங்கள் )?சொன்ன (?:நாள|நேர|டைம|தேதி)[^ |]*)(?= )"
    r"|(?<= )(?:usi din|that same day|same day itself|that day itself|annaikke|annikke|उसी दिन|அன்னைக்கே|அன்னிக்கே|அதே நாள்)(?= )"
)
SMALL_WORDS = re.compile(r"(?<= )(?:on|at|is|ko|pe|par|hi|itself|only|then|को|पे|पर|ही|la|ku)(?= )")
SAID_SO = re.compile(
    r"(?<=haan )(?:bola|bol diya|kaha|keh diya) na(?= )|(?<=हाँ )(?:बोला|कहा|बोल दिया|कह दिया) ना?(?= )"
)


def read(
    text: str,
    asked: str,
    now: datetime,
    agreed_slot: str | None = None,
    name: str = "",
    *,
    said_no_sunday: bool = False,
) -> tuple[Reading, str]:
    """Return what the message means, and a copy without the address and phone numbers."""
    text = clean(text)[:LONGEST]
    lang = language(text)
    text, wished = WISHES.subn(", ", text)
    silence, rest = wants_silence(text, asked)
    if silence == "yes" and not _asks_for_something(rest, now):
        return Reading(lang=lang, opt_out=True), ""

    own_name = set(tokens(name).split())

    def is_other_talk(chunk: str) -> bool:
        t = tokens(chunk)
        if t.strip() and set(t.split()) <= own_name:  # their own name, in front of the address
            return True
        if ONLY_IF.search(t) or SMALL_CHANGE.search(
            t
        ):  # "tabhi jab ladke ke paas 500 ke khulle ho"
            return True
        when = read_when(t, clean(chunk), now)
        about_time = (
            when.day or when.slot or when.any_time or when.avoid_days or when.avoid_slots
            or WORDS.reschedule.search(t)
        )  # fmt: skip
        return bool(about_time) or any(p.search(t) for p in OTHER_TALK)

    address, masked = read_address(text, asked, is_other_talk)
    swap = (address.pop("wrong", None), address.pop("right", None))
    raw = dates_with_slash(re.sub(r"\[(?:ADDRESS|NUMBER)\]", " ", masked), now)
    # Subha is a name, and in "give it to Subha" it cannot be the morning.
    raw = re.sub(r"(?<=\bgive it to )subha\b", "her", raw, flags=re.IGNORECASE)
    raw = ASKED.sub(lambda m: _no_real_question(m[0], now, said_no_sunday), raw)
    t = brief_stop(tokens(THUMBS.sub(r" \1 ", SMILES.sub(" ", raw))))
    t = STAYS_IN.sub("i will be home", HOW_OFTEN.sub(" ", ON_THE_PHONE.sub("phone par", t)))
    t = NO_WAIT.sub("| no wait |", _not_from_us(t))
    if TOO_LONG.sub(" ", t).strip(" |"):
        t = TOO_LONG.sub(" ", t)
    t = NOT_ONLINE.sub("cash", SAID_SO.sub("haan", SEND_HIM.sub("bhej do", t)))
    t = WILL_HAVE_CASH.sub("cash", INSTEAD.sub(lambda m: _not_that_time(m, now), t))
    t = _im_back(HAVE_CASH.sub("cash", t))
    t = _split_after_dont(t, now)
    t = _let_him_come(t, now)
    against_it = bool(LET_HIM.search(t) or WAITS_FOR.search(t))
    if said_no_sunday:
        t = "|".join(" " if _repeats_our_no(c, now) else c for c in t.split("|"))
    if asked == "confirm":
        t, against_that_day = _as_you_said(t, now)
        against_it = against_it or against_that_day
    if _is_for_the_courier(t):
        t = IF_NOBODY_IS_HOME.sub(" ", t)
    t = GATE.sub(" gate pe ", split_at_next_day(t))
    t = plain_hours(spoken_times(t), lambda words: read_when(words, "", now).day)
    call_first = CALL_FIRST.search(t)
    t = NEVER_CALLED.sub(" nobody called ", CALL_FIRST.sub(" ", t))
    no_calls = DONT_CALL.search(t)
    t = DONT_CALL.sub(" ", t)
    hedged = is_hedged(t)
    t, pause = split_pause(t)
    pause = pause or bool(silence and A_MOMENT.search(t))  # "don't message me for 10 minutes"
    t, condition = split_condition(t)
    only_ok = bool(JUST_OK.fullmatch(t)) and not re.search(r" (?:ji ji|जी जी) ", t)
    if not WAITING_FOR.search(t):
        t = WORDS.will_wait.sub("ok", t)
    orders = bool(AN_ORDER.search(t) or THEY_SAID_OK.search(t))
    says_yes = orders or bool(SAYS_YES.search(t))
    nods = bool(NODS.search(t)) and not orders
    if asked == "confirm":
        t = " ok " if SHORT_YES.fullmatch(t) else THEY_SAID_OK.sub("ok", t)
    if address.get("line1"):
        t = AT_OFFICE.sub(" ", t)
    t = "|".join(" " if _keeps_the_time(c, now) else c for c in t.split("|"))
    then = [c for c in t.split("|") if tells_us_then(c) and _names_a_time(c, now)]
    if then:  # "kal subah bataungi"
        t, pause = "|".join(" " if c in then else c for c in t.split("|")), True
    t = WORDS.grumble.sub(" ", POLITE_NA.sub(" ", FIRMLY.sub(" ", t)))
    when = read_when(t, raw, now, agreed_slot, asked)

    r = Reading(lang=lang, address=address, maybe_stop=bool(silence))
    r.swap = swap if swap[0] else None
    r.only_ok = only_ok
    r.says_yes = bool(says_yes or when.day or when.slot)
    r.nods = nods and not (when.day or when.slot)
    r.day, r.slot, r.any_time = when.day, when.slot, when.any_time
    r.day_after = when.day_after
    r.avoid_days, r.avoid_slots, r.clock = when.avoid_days, when.avoid_slots, when.clock
    r.closed, r.pause = when.closed, pause
    r.hold = bool(HOLD_START.search(t))
    if condition == "other" and (r.day or r.slot) and not (r.clock or ONLY_IF.search(t)):
        condition = None  # "come tomorrow or cancel it": then we come tomorrow
    r.condition = "call" if call_first else condition
    r.abuse = bool(WORDS.abuse.search(t))
    r.concession = _wants_money(t, raw)
    r.question = "?" in raw or bool(WORDS.question_word.search(WORDS.courier_note.sub(" ", t)))
    r.note = _courier_note(masked)
    if r.condition == "call":
        r.note = "Please call the customer before coming"
    elif no_calls:
        r.note = r.note or "Please do not call the customer"

    # A refund demand ("mera paisa wapas karo") is not a request to return the parcel.
    body = WORDS.concession.sub("refund", WORDS.no_problem.sub(" ", WORDS.filler.sub(" ", t)))
    _read_wants(r, t, body, now, asked)
    if PHONE.search(text):
        r.wants.add("new_phone")
    if wished:
        r.wants.add("greeting")
    first_name = f" {tokens(name).split()[0]} " if name.strip() else None
    if first_name and NOT_THE_CUSTOMER.search(t.replace(first_name, FIRST_NAME)):
        if not (RELATIVE.search(t) and (r.day or r.slot or "deliver" in r.wants)):
            r.wants.add("wrong_number")
    read_answer(r, t, body, when, asked, _questions(raw))
    # "Yes yes whatever, just stop", "yes, but not yet", "yes, only if you call"
    r.clear = r.clear and not (silence or pause or r.condition or r.closed or against_it)
    r.half_yes = r.half_yes and not (pause or r.condition or r.closed or against_it)
    unknown = _unknown_words(t, when)
    r.sure = _is_sure(r, t, when, asked, unknown)
    r.vague = len(unknown) >= VAGUE
    r.hedged = hedged or r.question or not is_plain_refusal(t)
    return r, masked


# "Yes, I will not go anywhere": a promise to be there, not a no.
STAYS_IN = re.compile(
    r"(?<= )(?:(?:i|we) )?(?:(?:will not|wont|am not|are not|not) (?:go|going|be going|step out|stepping out)(?: (?:anywhere|out))?|(?:kahin|kahi|kahee|bahar) (?:nahi|nhi|nai) (?:ja|jaa)[a-z]*(?: (?:hu|hoon|rha|raha|rahi))*"
    r"|(?:कहीं|बाहर) नहीं जा[^ |]*(?: (?:रहा|रही|हूँ|हूं))*|(?:engayum|veliya) po(?:gala|galla|ga maten|gamaten|ga matten)|(?:எங்கேயும்|எங்கயும்|வெளிய) (?:போகல|போகமாட்டேன்|போக மாட்டேன்)[^ |]*)(?= )"
)
COMPLAINS = re.compile(
    rf"(?<= )(?:{phrases('message_word')}|{phrases('bother_word')}|(?:roz|rozana|daily|every day|everyday|baar baar|bar bar|रोज़|रोज|बार बार)(?: [^ |]+)? (?:call|calls|calling|phone|कॉल|फोन|फ़ोन)|since|(?:subah|shaam|raat|सुबह|शाम|रात) (?:se|से)|(?:காலை|நேத்து)[^ |]* (?:இருந்து|லேர்ந்து))(?= )"
)


def _asks_for_something(rest: str, now: datetime) -> bool:
    """ "Stop messaging me and just deliver tomorrow": that needs a question, not an opt-out."""
    rest = DONT_CALL.sub(" ", rest)
    # "You have sent ten messages since this morning" names a time, but asks for nothing.
    clauses_left = [c for c in clauses(rest) if not COMPLAINS.search(c)]
    rest = f" {' | '.join(c.strip() for c in clauses_left)} "
    when = read_when(rest, "", now)
    wish = re.search(r" i want (?!you|no more|to +(?:\||$))", rest)
    return bool(when.day or when.slot or WORDS.call_me.search(rest) or wish)


def _wants_money(t: str, raw: str) -> bool:
    asks = "|".join(  # "I don't want a refund, I want my product"
        c
        for c in t.split("|")
        if not (WORDS.dont_want.search(f" {c} ") and WORDS.deliver.search(t.replace(c, " ")))
    )
    asks = WORDS.not_concession.sub(" ", asks)
    return bool(WORDS.concession.search(asks) or BARGAIN.search(asks) or PERCENT.search(raw))


def _read_wants(r: Reading, t: str, body: str, now: datetime, asked: str) -> None:
    refuses, keeps = read_refusal(WORDS.not_return.sub(" ", body), now, asked)
    if did_not_order(body):
        r.wants.add("not_ordered")
    elif refuses:
        r.wants.add("refuse")
    wishes = body
    for words in (WORDS.keep_it, WORDS.send_back, WORDS.dont_come, WORDS.dont_want):
        wishes = words.sub(" ", wishes)
    # "Delivery nahi chahiye" names the delivery, but does not ask for one.
    wishes = "|".join(
        w
        for w, whole in zip(wishes.split("|"), body.split("|"), strict=False)
        if not (refuses and WORDS.dont_want.search(f" {whole} ") and not has_time(whole, now))
    )
    if keeps or WORDS.deliver.search(wishes) or (asked == "confirm_return" and someone_ordered(t)):
        r.wants.add("deliver")
    _read_payment(r, WORDS.payment_trouble.sub(" ", body))
    if NO_CASH.search(t) and CASH_NOW.search(NO_CASH.sub(" ", t)):
        r.wants = r.wants - {"prepaid"} | {"cash"}
    elif HOW_TO_PAY.search(t) and WORDS.cash.search(t) and (r.question or not r.day):
        r.wants = r.wants - {"prepaid", "cash"} | {"about_order"}
    elif NO_CASH.search(t):
        if not (r.day or r.slot or refuses):
            r.wants = r.wants - {"cash"} | {"prepaid"}
        elif not WORDS.cash.search(NO_CASH.sub(" ", t)):
            r.wants.discard("cash")

    for name in (
        "wrong_number never_came not_refused right_address human about_order where charges later "
        "bad_item rider_number changed_mind to_sender open_box already_paid greeting thanks is_bot reschedule "
        "payment_trouble what_time what_address"
    ).split():
        if getattr(WORDS, name).search(t):
            r.wants.add(name)
    if not r.question and (any(map(PAID_BEFORE.search, clauses(t))) or JUST_PAID.fullmatch(t)):
        r.wants.add("already_paid")
    if "already_paid" in r.wants and NOT_PAID_YET.search(t):
        r.wants = r.wants - {"already_paid", "prepaid"} | {"cash"}
    if r.pause or (HOLD_ON.search(t) and not (r.day or r.slot or r.address)):
        r.wants.add("later")
    if "what_time" in r.wants and not r.question:
        r.wants.discard("what_time")
    if "to_sender" in r.wants and MY_PLACE.search(t):
        r.wants = r.wants - {"to_sender", "refuse"} | {"wrong_address"}
    if "bad_item" in r.wants and LAST_TIME.search(t):
        r.wants.discard("bad_item")
    if "bad_item" in r.wants and (r.day or r.slot):
        if not WORDS.bad_item.search(SOMETHING_ELSE_BROKE.sub(" ", t)) and not TAKE_IT_BACK.search(
            t
        ):
            r.wants.discard("bad_item")
    # "Are you human?" asks who we are. "Give it to my senior" asks for no person either.
    if "human" in r.wants and not WORDS.human.search(
        NOT_ASKED_FOR.sub(" ", WORDS.is_bot.sub(" ", t))
    ):
        r.wants.discard("human")
    if A_PERSON.search(NEVER_MIND.sub(" ", t)) or NO_ROBOTS.search(t):
        r.wants.add("human")
    if r.question and "charges" in r.wants and not (r.day or r.slot):
        r.wants.discard("deliver")  # "Is there a charge for the redelivery?"
    says_wrong = (
        WORDS.wrong_address.search(MOVED_SOMETHING.sub(" ", t)) and "right_address" not in r.wants
    )
    elsewhere = asked == "confirm" and ELSEWHERE.search(t)
    if (says_wrong or elsewhere or SOMEWHERE_ELSE.search(t)) and not r.address:
        r.wants.add("wrong_address")
    if not (r.day or r.slot) and _has_the_parcel(t):
        r.wants.add("received")
    # "Call me" on its own asks for a person. "Come at 6 and call me" is a note for the courier.
    if WORDS.call_me.search(WORDS.courier_note.sub(" ", t)) and not r.note:
        if r.day or r.slot or r.address or "deliver" in r.wants or asked in ("landmark", "confirm"):
            r.note = "Customer asked for a call"
        else:
            r.wants.add("human")

    # "What is the gold rate today?" mentions a day but is not asking for a delivery.
    if r.question and r.day == now.date() and _is_small_question(t):
        r.wants.add("off_topic")
        r.day, r.avoid_days, r.avoid_slots = None, set(), set()
    wants_us = r.wants & {"deliver", "prepaid", "refuse"} or r.address or r.slot
    if WORDS.off_topic.search(t) and not wants_us and not (r.day and not r.question):
        r.wants.add("off_topic")
        r.day, r.avoid_days, r.avoid_slots = None, set(), set()


def _keeps_the_time(clause: str, now: datetime) -> bool:
    """ "Time mat badlo" agrees with the plan, although it has a "mat" in it."""
    clause = f" {clause.strip()} "
    change = WORDS.reschedule.search(clause)
    if not change or read_when(clause, "", now).spans:
        return False
    if WORDS.send_back.search(clause, change.end() - 1):  # "don't change the date, just cancel it"
        return False
    return bool(CHANGE_NOTHING.search(clause) or TAMIL_DONT.search(clause))


def _not_that_time(m: re.Match, now: datetime) -> str:
    """Only if the words right in front name a time, and nothing else: "kal shaam ki jagah"."""
    words = m[1].split()
    for start in range(len(words)):
        named = COMING.sub(" ", f" {' '.join(words[start:])} ")
        when = read_when(named, "", now)
        if when.spans and not when.blank(named).strip():
            return f"{' '.join(words[:start])} {named.strip()} nahi |".lstrip()
    return m[0]


def _split_after_dont(t: str, now: datetime) -> str:
    """ "Kal mat aana parso aana" is two sentences: not tomorrow, but the day after."""
    parts = []
    for clause in t.split("|"):
        m = DONT_THEN.search(clause)
        if m and _names_a_time(clause[: m.start()], now) and _names_a_time(clause[m.end() :], now):
            clause = f"{clause[: m.end()]} |{clause[m.end() :]}"
        parts.append(clause)
    return "|".join(parts)


def _only_agrees(clause: str, now: datetime) -> bool:
    """Nothing in it but a yes, "send it" and a time."""
    clause = f" {clause.strip()} "
    said = SMALL_WORDS.sub(" ", read_when(clause, "", now).blank(clause))
    said = DO_IT.sub(" ", WORDS.approves.sub(" ", f" {' '.join(said.split())} "))
    return not leftovers_of(said, "confirm").strip(" |")


def _let_him_come(t: str, now: datetime) -> str:
    done = []
    for clause in t.split("|"):
        done.append(clause if any(map(_is_out, done)) else _courier_may_come(clause, now))
    return "|".join(done)


def _is_out(clause: str) -> bool:
    """ "Papa office me hai". But "theek hai bhai" and "பரவாயில்ல தம்பி" only talk to us."""
    if not SOMEBODY.search(clause) or AT_HOME.search(clause):
        return False
    return bool(leftovers_of(clause, "confirm").strip(" |"))


def _courier_may_come(clause: str, now: datetime) -> str:
    if not LET_HIM.search(clause):
        return clause
    rest = AT_HOME.sub(" ", COURIER.sub(" ", LET_HIM.sub(" ", clause)))
    left = AS_YOU_SAID.sub(" ", read_when(rest, "", now).blank(rest))
    for words in (WORDS.approves, WORDS.yes, WORDS.deliver, VOCATIVE):  # no word for a person
        left = words.sub(" ", left)
    if left.strip():
        return clause
    return f" {' '.join(COURIER.sub(' ', LET_HIM.sub('bhejo', clause)).split())} "


def _as_you_said(t: str, now: datetime) -> tuple[str, bool]:
    """ "The day you said is fine" agrees. "The day you said is a holiday" speaks against it, and
    then an "ok" next to it is not enough. Returns the text, and if something speaks against it."""
    parts = t.split("|")
    rests = [AS_YOU_SAID.sub(" ", c) for c in parts]
    agrees = [_only_agrees(rest, now) for rest in rests]
    against = False
    for n, (clause, rest) in enumerate(zip(parts, rests, strict=True)):
        if rest == clause:
            continue
        if agrees[n] and (rest.strip() or all(agrees)):
            parts[n] = AS_YOU_SAID.sub("ok", clause)
        elif AT_HOME.search(rest) or TAKES_IT.search(rest):
            parts[n] = f" {' '.join(THAT_DAY.sub(' ', rest).split())} "
        else:
            against = True
    return "|".join(parts), against


def _repeats_our_no(clause: str, now: datetime) -> bool:
    clause = f" {clause.strip()} "
    when = read_when(clause, "", now)
    days = {when.day} if when.day else when.avoid_days
    sunday = {d.weekday() for d in days} == {SUNDAY} if days else THAT_DAY.search(clause)
    theirs = MINE.search(clause) or WORDS.why.search(clause)
    return bool(sunday and NOT_THAT_DAY.search(clause) and not theirs)


# "Tomorrow evening no wait monday", without a comma
NO_WAIT = re.compile(r"(?<= )(?:no|nahi|arre|नहीं) (?:wait|ruko|rukiye|रुको)(?= )")
ASKED = re.compile(r"[^,.!?।;:\n()]+\?")


def _no_real_question(said: str, now: datetime, said_no_sunday: bool) -> str:
    """ "How many times will you ask?" and "Oh, no delivery on Sunday?" wait for no answer."""
    t = tokens(said)
    if TOO_LONG.search(t):
        return ","  # and the "hold it" in it is no wish to wait
    empty = HOW_OFTEN.search(t) or (said_no_sunday and _repeats_our_no(t.strip(" |"), now))
    return f"{said[:-1]}," if empty else said


def _not_from_us(t: str) -> str:
    """ "I got it cheaper in a shop" on its own says that they do not need ours any more."""
    if not FOUND_ELSEWHERE.search(t):
        return t
    rest = FOUND_ELSEWHERE.sub(" ", t)
    if WORDS.concession.search(rest) or BARGAIN.search(rest):  # "can you match that price?"
        return t
    decided = (WORDS.deliver, WORDS.dont_want, WORDS.send_back, WORDS.dont_come)
    return rest if any(w.search(rest) for w in decided) else f"{rest}| already have one "


def _im_back(t: str) -> str:
    """ "Haan ji, aa gayi wapas" is the customer, and says nothing about sending a parcel back."""
    return "|".join(c if A_PARCEL.search(c) else IM_BACK.sub(" ", c) for c in t.split("|"))


def _names_a_time(clause: str, now: datetime) -> bool:
    return bool(read_when(f" {clause.strip()} ", "", now).spans)


def _is_small_question(t: str) -> bool:
    """Asks what, who or how much about something that is not on any of our lists."""
    if ABOUT_COMING.search(t):
        return False
    left = WORDS.today.sub(" ", t)
    asks = WORDS.asks_what.search(left)
    if not asks or any(p.search(left) for p in ABOUT_DELIVERY):
        return False
    for words in (WORDS.asks_what, WORDS.question_word, WORDS.small_talk, WORDS.courtesy):
        left = words.sub(" ", left)
    return bool(left.strip(" |"))


def _has_the_parcel(t: str) -> bool:
    # "Aapka message mil gaya": they received our message, not the parcel.
    something_else = re.compile(r" (?:missed )?(?:call|phone|link|otp) ")
    return any(
        WORDS.received.search(c) and not (WORDS.message_word.search(c) or something_else.search(c))
        for c in clauses(t)
    )


def _questions(raw: str) -> list[bool]:
    """For each clause of the message, whether it ended in a question mark."""
    ends = re.findall(r"[,.!?।;:\n()\-–—…/]+", re.sub(r"(?<=\d)[:.\-](?=\w)", "", raw))
    return [("?" in e) for e in ends] + [False] * (raw.count(" ") + 2)


def _read_payment(r: Reading, t: str) -> None:
    wished = False  # to pay online. "Online me paisa atak gaya" only mentions it
    for clause in clauses(INSTEAD_OF_CASH.sub(" ", WORDS.ordered_online.sub(" ", t))):
        now_online = NOW_ONLINE.search(clause)
        if now_online:
            if ONLINE_WISH.search(now_online[0] + " ") or DO_THAT.match(clause, now_online.end()):
                r.wants.add("prepaid")
                wished = True
                continue
            if now_online["now"]:
                if WORDS.cash.search(clause) or NOT_ONLINE_NOW.search(clause, now_online.end()):
                    r.wants.add("cash")
                continue
        if WORDS.cash.search(clause) or (
            WORDS.pay_later.search(clause) and WORDS.pay_word.search(clause)
        ):
            r.wants.add("cash")  # "cash pay karunga", "delivery ke time pay karunga"
            continue
        for m in WORDS.prepaid.finditer(clause):
            after = clause[m.end() :].split()[:3]
            before = clause[: m.start()].split()[-3:]
            follows = f" {' '.join(after)} "
            negated = (
                WORDS.not_after.search(follows)
                or TAMIL_DONT.search(follows)
                or re.search(r" (?:not|dont|cant|no|without|didnt) ", f" {' '.join(before)} ")
            )
            r.wants.add("cash" if negated else "prepaid")
            wished = wished or not negated and bool(ONLINE_WISH.search(clause))
    if CASH_ONLY.search(t) and not wished:
        r.wants = r.wants - {"prepaid"} | {"cash"}
    if "prepaid" in r.wants:
        r.wants.discard("cash")


def _courier_note(masked: str) -> str | None:
    """Things the courier should know, in the customer's words: "call before coming"."""
    notes = []
    for clause in re.split(r"[,.!?।;\n]+", masked):
        said = tokens(clause)
        if "[" in clause or not _is_for_the_courier(said):
            continue
        # The courier must not read "leave it with the guard or don't come" and stay away.
        kept = split_condition(said)[0]
        notes.append(clause.strip() if kept == said else " ".join(kept.replace("|", " ").split()))
    return "; ".join(filter(None, notes))[:160] or None


def _is_for_the_courier(clause: str) -> bool:
    return any(p.search(clause) for p in (WORDS.courier_note, GATE, HAND_OVER))


VAGUE = 3  # words we do not know. From here on we may have missed the point


# "Too early ah", "itni subah koi nahi aata?": they repeat that nobody delivers at that hour.
TOO_EARLY = re.compile(
    r"(?<= )(?:too (?:early|late)(?: ah)?"
    r"|(?:itni|इतनी)\s+(?:(?:jaldi|der|जल्दी|देर) )?(?:(?:koi|कोई) )?(?:nahi|नहीं) (?:aata|aate|आता|आते)"
    r"|(?:avlo|ivlo|அவ்ளோ|இவ்ளோ|அவ்வளவு) (?:seekirama?|சீக்கிரம்|சீக்கிரமா|சீக்கிரமாவா))(?= )"
)


def _unknown_words(t: str, when) -> list[str]:
    left = TOO_EARLY.sub(" ", when.blank(t))
    for words in MEANINGFUL:
        left = words.sub(" ", left)
    return [w for w in left.replace("|", " ").split() if not w.isdigit()]


def _is_sure(r: Reading, t: str, when, asked: str, unknown: list[str]) -> bool:
    if r.yes and r.no:
        return False
    if {"deliver", "refuse"} <= r.wants or (
        r.wants & {"refuse", "not_ordered"} and (r.day or r.slot)
    ):
        return False
    understood = (
        r.usable or r.yes or r.no or r.abuse or r.concession or r.wants or when.avoid_days
        or when.avoid_slots or r.closed or r.condition
    )  # fmt: skip
    if not understood:
        return False
    if asked.startswith("confirm") and r.yes and unknown:
        return False
    return len(unknown) <= (1 if len(t.split()) <= 4 else 3)
