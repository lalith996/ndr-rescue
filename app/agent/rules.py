"""Reads a customer message with word lists. No network, no model, a few milliseconds.

It covers the common replies in English, Hinglish, Hindi and Tamil. When it is not sure it
says so (`Reading.sure`), and only then is Gemini asked.
"""

import re
from datetime import datetime

from app.agent.address import PHONE, read_address
from app.agent.clock import plain_hours, spoken_times
from app.agent.consent import read_answer
from app.agent.reading import Reading
from app.agent.refusal import did_not_order, has_time, read_refusal, someone_ordered
from app.agent.stop import CALL_FIRST, DONT_CALL, NEVER_CALLED, wants_silence
from app.agent.text import TAMIL_DONT, WORDS, clauses, clean, language, tokens
from app.agent.when import dates_with_slash, read_when, split_at_next_day

LONGEST = 1000  # characters we read. Nobody confirms a delivery in an essay.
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
    r"|(?<= )(?:ok|okay|seri|sari|சரி|ஓகே)(?: ?nu| ?nnu|ன்னு|னு)? (?:sonn[a-z]*|solliy?a+[a-z]*|solliten|சொன்ன[^ |]*|சொல்லிட்ட[^ |]*)(?= )"
)
FIRMLY = re.compile(  # "I am telling you for sure" is no "I will tell you"
    r"(?<= )(?:உறுதியா[^ |]*|நிச்சயமா[^ |]*|கண்டிப்பா[^ |]*|urudhiya|nichayama|kandippa|pakka)(?: தான்| dhaan| thaan)? (?:சொல்[^ |]*|solren|solluren|bol raha hoon|bol rahi hoon)(?= )"
)
PERCENT = re.compile(r"(?<!\d)(?!100)\d{1,3} ?(?:%|percent)")  # "100% sure" is not a discount
FIRST_NAME = " [name] "
JUST_OK = re.compile(
    r" (?:(?:ok|okay|okey|okk|okie|okies|k|kk|hm+|fine|cool|acha|accha|achha|theek|theek hai|theek h|alright|seri|sari|seringa|thanks|thank you|thx|ty|shukriya|nandri|ji|bhai|sir|madam"
    r"|👍|🙏|ठीक|ठीक है|अच्छा|ओके|धन्यवाद|शुक्रिया|जी|சரி|சரிங்க|ஓகே|நன்றி|சார்)(?: \|)? )+"
)
# "Ruko", "ek min", "give me 5 min": they will be back. "No wait, Friday" is something else.
HOLD_ON = re.compile(
    r"(?:(?<=\| )|(?<=^ ))(?:(?:ok|haan|acha|accha|please|bhai|sir|no|nahi) )*(?:ruko|ruk jao|ruk jaiye|rukiye|wait|hold on|(?:just )?(?:one|a|ek|1|2|do|oru) (?:min|mins|minute|minutes|mint|sec|second|moment|nimisham|nimidam)"
    r"|(?:give me |wait )?\d{1,2} (?:min|mins|minutes?)|konjam irunga|irunga|wait pannunga|रुको|रुकिए|रुक जाओ|(?:एक|दो) (?:मिनट|मिनिट|सेकंड)|(?:ஒரு|ரெண்டு) (?:நிமிஷம்|நிமிடம்)|கொஞ்சம் இருங்க|இருங்க|வெயிட் பண்ணுங்க)"
    r"(?: (?:please|ruko|rukiye|wait|bhai|sir|na|ji|dijiye|do|zara|रुको|रुकिए|दीजिए|भाई|இருங்க))*(?= (?:\||$))"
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
_FAMILY = (
    r"(?:paiyan|payyan|ponnu|magan|magal|appa|amma|akka|anna|thambi|husband|wife|manaivi|kanavar|beta|bete|beti|bhai|behen|bahan|mummy|papa|son|daughter"
    r"|பையன்|பொண்ணு|மகன்|மகள்|அப்பா|அம்மா|அக்கா|அண்ணா|தம்பி|கணவர்|மனைவி|बेटे|बेटी|भाई|बहन|मम्मी|पापा|पत्नी|पति)"
)
HAND_OVER = re.compile(
    rf"(?<= ){_FAMILY} ?(?:kitta|ku|ko|ke paas|ke hath|கிட்ட|க்கு|को|के पास|के हाथ) (?:[^ |]+ ){{0,2}}(?:kudu|kodu|de |dena|dedo|குடு|கொடு|दे)"
    r"|(?<= )(?:pakkathu|pakathu) (?:veetla|veetula|veettula|veedu)(?= )"
    r"|(?<= )(?:vandhu|vanthu|aakar|aake|aa kar|aa ke|வந்து|आकर|आके|आ कर) (?:call|phone|கால்|போன்|कॉल|फोन|फ़ोन)(?= )"
)
# "I dont have cash", "abhi paise nahi hain", "kaasu illa ippo". Then they may pay online.
NO_CASH = re.compile(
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


def read(
    text: str, asked: str, now: datetime, agreed_slot: str | None = None, name: str = ""
) -> tuple[Reading, str]:
    """Return what the message means, and a copy without the address and phone numbers."""
    text = clean(text)[:LONGEST]
    lang = language(text)
    silence, rest = wants_silence(text, asked)
    if silence == "yes" and not _asks_for_something(rest, now):
        return Reading(lang=lang, opt_out=True), ""

    own_name = set(tokens(name).split())

    def is_other_talk(chunk: str) -> bool:
        t = tokens(chunk)
        if t.strip() and set(t.split()) <= own_name:  # their own name, in front of the address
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
    t = GATE.sub(" gate pe ", split_at_next_day(tokens(THUMBS.sub(r" \1 ", raw))))
    t = plain_hours(spoken_times(t), lambda words: read_when(words, "", now).day)
    call_first = CALL_FIRST.search(t)
    t = NEVER_CALLED.sub(" nobody called ", CALL_FIRST.sub(" ", t))
    no_calls = DONT_CALL.search(t)
    t = DONT_CALL.sub(" ", t)
    only_ok = bool(JUST_OK.fullmatch(t))
    if not WAITING_FOR.search(t):
        t = WORDS.will_wait.sub("ok", t)
    if asked == "confirm":
        t = " ok " if SHORT_YES.fullmatch(t) else THEY_SAID_OK.sub("ok", t)
    if address.get("line1"):
        t = AT_OFFICE.sub(" ", t)
    t = "|".join(" " if _keeps_the_time(c, now) else c for c in t.split("|"))
    t = WORDS.grumble.sub(" ", POLITE_NA.sub(" ", FIRMLY.sub(" ", t)))
    when = read_when(t, raw, now, agreed_slot, asked)

    r = Reading(lang=lang, address=address, maybe_stop=bool(silence))
    r.swap = swap if swap[0] else None
    r.only_ok = only_ok
    r.day, r.slot, r.any_time = when.day, when.slot, when.any_time
    r.avoid_days, r.avoid_slots, r.clock = when.avoid_days, when.avoid_slots, when.clock
    r.abuse = bool(WORDS.abuse.search(t))
    r.concession = _wants_money(t, raw)
    r.question = "?" in raw or bool(WORDS.question_word.search(WORDS.courier_note.sub(" ", t)))
    r.note = _courier_note(masked)
    if call_first:
        r.note = r.note or "Please call the customer before coming"
    elif no_calls:
        r.note = r.note or "Please do not call the customer"

    # A refund demand ("mera paisa wapas karo") is not a request to return the parcel.
    body = WORDS.concession.sub("refund", WORDS.no_problem.sub(" ", WORDS.filler.sub(" ", t)))
    _read_wants(r, t, body, now, asked)
    if PHONE.search(text):
        r.wants.add("new_phone")
    first_name = f" {tokens(name).split()[0]} " if name.strip() else None
    if first_name and NOT_THE_CUSTOMER.search(t.replace(first_name, FIRST_NAME)):
        if not (RELATIVE.search(t) and (r.day or r.slot or "deliver" in r.wants)):
            r.wants.add("wrong_number")
    read_answer(r, t, body, when, asked, _questions(raw))
    r.clear = r.clear and not silence  # "Yes yes whatever, just stop"
    r.sure = _is_sure(r, t, when, asked)
    return r, masked


def _asks_for_something(rest: str, now: datetime) -> bool:
    """ "Stop messaging me and just deliver tomorrow": that needs a question, not an opt-out."""
    rest = DONT_CALL.sub(" ", rest)
    when = read_when(rest, "", now)
    wish = re.search(r" i want (?!you|no more|to +\|)", rest)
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
    if HOLD_ON.search(t) and not (r.day or r.slot or r.address):
        r.wants.add("later")
    if "what_time" in r.wants and not r.question:
        r.wants.discard("what_time")
    if "to_sender" in r.wants and MY_PLACE.search(t):
        r.wants = r.wants - {"to_sender", "refuse"} | {"wrong_address"}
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
    if (says_wrong or SOMEWHERE_ELSE.search(t)) and not r.address:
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
    for clause in clauses(INSTEAD_OF_CASH.sub(" ", WORDS.ordered_online.sub(" ", t))):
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
    if "prepaid" in r.wants:
        r.wants.discard("cash")


def _courier_note(masked: str) -> str | None:
    """Things the courier should know, in the customer's words: "call before coming"."""
    notes = [
        clause.strip()
        for clause in re.split(r"[,.!?।;\n]+", masked)
        if "[" not in clause and _is_for_the_courier(tokens(clause))
    ]
    return "; ".join(notes)[:160] or None


def _is_for_the_courier(clause: str) -> bool:
    return any(p.search(clause) for p in (WORDS.courier_note, GATE, HAND_OVER))


def _is_sure(r: Reading, t: str, when, asked: str) -> bool:
    if r.yes and r.no:
        return False
    if {"deliver", "refuse"} <= r.wants or (
        r.wants & {"refuse", "not_ordered"} and (r.day or r.slot)
    ):
        return False
    understood = (
        r.usable or r.yes or r.no or r.abuse or r.concession or r.wants or when.avoid_days
        or when.avoid_slots
    )  # fmt: skip
    if not understood:
        return False
    left = when.blank(t)
    for words in MEANINGFUL:
        left = words.sub(" ", left)
    unknown = [w for w in left.replace("|", " ").split() if not w.isdigit()]
    if asked.startswith("confirm") and r.yes and unknown:
        return False
    return len(unknown) <= (1 if len(t.split()) <= 4 else 3)
