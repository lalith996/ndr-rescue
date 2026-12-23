"""Does this customer want us to stop messaging them?

Both mistakes are bad. Miss a STOP and we break a promise. Imagine one and the TMS blocks
every later change to the parcel, for good. So this looks for the whole request: a "don't" or
"stop", together with messages, contact or their number. "The courier never contacted me" has
both words and asks for nothing. When it could be either, the answer is "maybe" and we ask.
"""

import re

from app.agent.text import TAMIL_DONT, WORDS, clauses, phrases, tokens

EMOJI = re.compile(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]")
STOP_TYPED = re.compile(r"(?<= )(?:s[ |]*t[ |]*o+[ |]*p+(?: \|)?|stpo|sotp|stp|satop)(?= )")

_MESSAGE = rf"(?:{phrases('message_word')})"
_FORBID = rf"(?:{phrases('forbid')}|{TAMIL_DONT.pattern[len('(?<= )') : -len('(?= )')]})"
_VERB = (
    r"(?:messag(?:e|ing)|text(?:ing)?|msging|sms|whatsapp(?:ing)?|contact(?:ing)?|"
    r"spam(?:ming)?|writ(?:e|ing)(?: to)?|ping(?:ing)?|disturb me)"
)
# Words that may stand between "message" and "mat bhejo".
_BETWEEN = (
    r"(?:ko|aur|ab|abhi|mujhe|hume|bhi|sab|ye|yeh|please|karna|kar|bhejna|bhej|bhejne|aana|karne|"
    r"को|अब|और|मुझे|भी|भेजना|भेज|करना|आना|करने|भेजने|எனக்கு|இனி|இனிமேல்|இனிமே|பண்ண|பண்றத|அனுப்ப[^ |]*|"
    r"anuppa|panna|anupparatha|inimel|inime|enakku|um|edhuvum|எதுவும்|உம்|எந்த|ஒரு|வேற|எல்லாம்)"
)
_THESE = (
    r"(?:ye|yeh|ये|यह|aur|और|mujhe|मुझे|koi|कोई|kuch|कुछ|this|these|the|your|sab|all|such|any|more)"
)


_MY_NUMBER = (
    r"(?:my|mera|mere|this|hamara|en|ennoda|मेरा|मेरे|हमारा|என்|என்னோட|இந்த)(?: phone| mobile| contact)?"
    r" (?:number|nambar|num|no|naam|name|contact|नंबर|नम्बर|नाम|நம்பர[^ |]*|நம்பர்|எண்ண?[^ |]*)"
)
_REMOVE = r"(?:eduthud[^ |]*|eduthuvid[^ |]*|எடுத்துடு[^ |]*|எடுத்துவிடு[^ |]*|remove|delete|hata[^ |]*|nikal[^ |]*|हटा[^ |]*|डिलीट|रिमूव|निकाल[^ |]*|நீக்[^ |]*|டெலிட்|neek[^ |]*)"
_SOON = r"(?: (?:ko|se|ah|a|ai|abhi|please|now|jaldi|turant|yahan|bhi|को|से|अभी|यहाँ|உடனே)){0,3}"
# "mera number apni list se", "en number ah list la irundhu"
_OFF_THE_LIST = (
    r"(?: [^ |]+){0,3} (?:list|database|system|records?|group|contacts|लिस्ट|सूची|सिस्टम|லிஸ்ட்[^ |]*|பட்டியல[^ |]*)"
    r"(?: [^ |]+){0,3}"
)
# "dobara msg kiya to complaint kar dunga", "if you message me again I will complain"
_ANOTHER = r"(?:again|another|more|dobara|phir|fir|aur|ab|aage|दोबारा|दुबारा|फिर|और|अब|आगे|thirumba|marubadi|inimel|திரும்ப|மறுபடி[^ |]*|இனிமேல்)"
_IF_SENT = (
    r"(?:(?:kiya|kiye|kari|bheja|bheje|aaya|aya|aaye|karoge|bhejoge|किया|किए|भेजा|भेजे|आया|आए|करोगे|भेजोगे) (?:na )?(?:to|toh|तो)"
    r"|(?:panna|panninaa?|pannunaa?|anuppinaa?|anuppunaa?|vandhaa?|vanthaa?|பண்ணா|பண்ணினா|பண்ணுனா|அனுப்பினா|அனுப்புனா|வந்தா))"
)
_COMPLAIN = r"(?:block|complain|complaint|police|court|case|legal|report|consumer|cyber|शिकायत|पुलिस|केस|கம்ப்ளைண்ட்|புகார்|போலீஸ்[^ |]*)"
_I_WILL = (
    r"(?:karunga|karungi|karenge|karoonga|dunga|dungi|denge|jaunga|jaungi|करूँगा|करूंगा|करूँगी|करूंगी|करेंगे|दूँगा|दूंगा|दूँगी|दूंगी"
    r"|[a-z]+(?:ven|ppen|pen)|[^ |]*(?:வேன்|பேன்))"
)


def _not_after(words: str) -> str:
    return "".join(rf"(?<! {w})" for w in words.split())


_HAPPENED = r"(?: \S+)? (?:tha|thi|the|gaya|gya|gayi|hua|था|थी|थे|गया|गई|हुआ|இருந்த[^ |]*)"

ASKS_US_TO_STOP = [
    WORDS.opt_out,
    # Only on their own: "Flat 3, B block me" is an address, and "my phone was on DND" a reason.
    re.compile(
        r"(?:^|\|) (?:please |just |ok )?block me(?: please| now| from your [a-z]+)?(?= (?:\||$))"
    ),
    re.compile(
        r"^ (?:please |just )?(?:dnd|do not disturb|dont disturb)(?: me| us)?(?: please| again| anymore)?(?: \|)? $"
    ),
    # "quit messaging me", "don't call or message me", but not "they don't contact me"
    re.compile(
        _not_after("they boys guys rider riders courier couriers people team never wont cant i")
        + r" (?:please |kindly )?(?:stop|quit|cease|dont|do not|never|no need to|need not)"
        r"(?: (?:ever|keep|even|you dare|you dare to|you ever))?(?: (?:call|calling|phone|text|texting)(?: me| us)? (?:or|and|nor))?"
        rf" {_VERB}(?= )"
    ),
    # "stop calling me", but not "stop calling me, message instead"
    re.compile(r"(?<= )(?:stop|quit) (?:calling|phoning|bothering|disturbing)(?: me| us)? \|? ?$"),
    # "don't send me any more messages", "no more texts", "stop these messages"
    re.compile(
        r"(?<= )(?:stop|quit|no more|dont|do not|never|no need of|no need for)"
        r"(?: (?:want|like|need|wish)(?: to)?(?: (?:get|receive|have|see))?)?"
        r"(?: (?:send|sending|giving|give|(?<=stop )(?:getting|receiving)|(?<=quit )(?:getting|receiving)))?"
        r"(?: (?:to|any|more|me|us|these|this|those|your|the|such|all|further|of|with|kind))*"
        rf" {_MESSAGE}(?= )(?! (?:came|received|yet|was|were|has|have|had|got|reached|aaya|aya))"
    ),
    # "no messages please", but not "I got no message" or "no message, no call"
    re.compile(
        _not_after("got had was were there received get saw see koi is") + r" (?:no|not)"
        rf" (?:more |any |further )?{_MESSAGE}(?= (?:\| )?(?:please|thanks|anymore|again|now)|(?: \|)? $)"
    ),
    # "message mat bhejo", "aage se message nahi aana chahiye", "மெசேஜ் அனுப்பாதீங்க"
    re.compile(rf"(?<= ){_MESSAGE}(?: {_BETWEEN})* {_FORBID}(?= )(?! bh[ou]+l)(?!{_HAPPENED})"),
    # "mat bhejo message", "bas karo ye messages"
    re.compile(
        rf"(?<= )(?:(?:mat|na|मत|न|ना) (?:bhej|kar|भेज|कर)[^ |]*|bas kar[^ |]*|बस कर[^ |]*|"
        rf"roko|rok do|रोको|रोक दो|रोक दीजिए|{phrases('stop_word')})(?: {_THESE})* {_MESSAGE}(?= )(?! (?:kar|bhej|do |de |कर|भेज|दो|pann|பண்|அனு))"
    ),
    # "ab aur message nahi"
    re.compile(
        rf"(?<= )(?:ab|aur|aage se|अब|और|आगे से|இனி|இனிமேல்|இனிமே)(?: {_THESE})* {_MESSAGE}"
        r" (?:nahi|नहीं|नही)(?=(?: please| ji)?(?: \|)? $)"
    ),
    # "contact na karo"
    re.compile(
        r"(?<= )(?:contact|sampark|संपर्क|सम्पर्क|कॉन्टैक्ट|தொடர்பு)(?: mujhe| मुझे)? (?:mat|na|मत|न|ना) "
    ),
    # "I don't wish to receive anything from you", "enough msgs, dont send more"
    re.compile(
        r"(?<= )(?:dont|do not|never) (?:want|wish|like|need)(?: to)? (?:get|receive|have|hear) (?:anything|something|stuff) from (?:you|dellivery)(?= )"
    ),
    re.compile(
        rf"(?<= ){_MESSAGE} (?:\| )?(?:please )?(?:dont|do not|stop) (?:send|sending)(?: me| us)?(?: any)? ?(?:more|again|anymore|these|them)(?= )"
    ),
    # "mera number hata do", "remove my number", "என் நம்பரை நீக்குங்க"
    re.compile(
        rf"(?<= ){_MY_NUMBER}(?:{_SOON} {_REMOVE}|{_OFF_THE_LIST} (?:{_REMOVE}|எடுத்து[^ |]*|eduthu[^ |]*))(?= )"
    ),
    re.compile(r"(?<= )நம்பர[^ |]* நீக்[^ |]*"),
    re.compile(
        r"(?:\| |^ )(?:(?:please|just|so|and|ok) )*(?:lose|loose|forget) (?:my|this) (?:number|contact)(?= )"
    ),
    re.compile(
        rf"(?<= )(?:{_ANOTHER}(?: [^ |]+){{0,3}} {_MESSAGE}|{_MESSAGE}(?: [^ |]+){{0,2}} {_ANOTHER})"
        rf"(?: [^ |]+){{0,2}} {_IF_SENT}(?: [^ ]+){{0,3}} {_COMPLAIN}(?:(?: [^ |]+){{0,2}} {_I_WILL}(?= )|(?= (?:\||$)))"
    ),
    re.compile(
        rf"(?<= )(?:(?:if|one)(?: [^ |]+){{0,5}} {_ANOTHER}(?: [^ |]+){{0,2}} (?:{_MESSAGE}|{_VERB})"
        rf"|if(?: [^ |]+){{0,3}} (?:{_MESSAGE}|{_VERB})(?: [^ |]+){{0,3}} {_ANOTHER})"
        rf"(?: [^ ]+){{0,3}} i (?:will|shall|am going to|am gonna|have to)(?: [^ |]+){{0,3}} {_COMPLAIN}(?= )"
    ),
    re.compile(
        r"(?<= )(?:remove|delete|erase|take off)(?: off)? (?:me|us|(?:my|this|mera)(?: phone| mobile| contact)?"
        r" (?:number|name|contact|details|data))(?= )"
    ),
    re.compile(
        r"(?<= )take (?:my|this)(?: phone| mobile| contact)? (?:number|name|contact)(?: off| (?:from|out of) (?:your|the|this) (?:list|database|system|records?))(?= )"
    ),
    # "Message me again and I will report you"
    re.compile(
        rf"(?:^|\|) (?:just )?{_VERB} me {_ANOTHER} (?:\| )?(?:and|then)? ?(?:i|we)(?: [^ |]+){{0,4}} {_COMPLAIN}(?= (?:\||$|(?:you|u|this|to|against|on) ))"
    ),
]
# "Inimel enna contact panna koodathu": you must not.
MUST_NOT = re.compile(
    rf"(?<= )(?:{_MESSAGE}|contact|காண்டாக்ட்|தொடர்பு)(?: (?!call|phone)[^ |]+){{0,2}} ?(?:koodathu|koodadhu|kudathu|kudadhu|kodathu|[^ |]*கூடாது)(?= )"
    rf"|(?<= )block [a-z]+ven (?:\| )?{_MESSAGE} (?:panna|pannina|anuppina)(?= )"
)
ASKS_US_TO_STOP.append(MUST_NOT)
# "Dont message me now im in a meeting": later, not never.
AT_THE_MOMENT = re.compile(
    r"(?<= )(?:now|right now|at the moment|abhi|अभी|ippo|ippa|இப்போ|இப்ப)(?= )"
)
# "Remove my number and add my wife's", "... and use 98765 43210": a change, not a goodbye.
SOMETHING_NEW = re.compile(
    r"^ (?:[^ ]+ ){0,6}(?:add|use|put|save|update|note|call|call on|message|msg) (?:[^ ]+ ){0,2}(?:\d{10}|\d{5} \d{5})(?= )|"
    r"^ (?:[^ ]+ ){0,6}(?:(?:add|use|put|save|update|note) (?:[^ ]+ ){0,4}(?:number|num|no)"
    r"|(?:number|num|no|नंबर) (?:daal|dal|add|likh|rakh|save|डाल|लिख)[^ |]*)(?= )"
)
# "English mein message mat karo" wants another language. "I don't know Hindi" is only a remark.
IN_A_LANGUAGE = re.compile(
    r"(?<= )(?:english|hindi|tamil|angrezi|अंग्रेज़ी|अंग्रेजी|हिंदी|हिन्दी|தமிழ்?|ஆங்கில[^ |]*|இந்தி) ?(?:me|mein|la|in|ல|லே|में|த்தில்|த்துல)?(?= )"
)
KNOWS_IT = re.compile(
    r"(?<= )(?:know|understand|speak|read|aati|aata|samajh[^ |]*|theriy[^ |]*|teriy[^ |]*|puriy[^ |]*|आती|आता|समझ[^ |]*|தெரிய[^ |]*|புரிய[^ |]*) (?:english|hindi|tamil)(?= )"
    r"|(?<= )(?:english|hindi|tamil|हिंदी|हिन्दी|अंग्रेज़ी|अंग्रेजी|தமிழ்|இந்தி|ஆங்கிலம்) (?:nahi |नहीं )?(?:aati|aata|samajh[^ |]*|theriy[^ |]*|teriy[^ |]*|puriy[^ |]*|आती|आता|समझ[^ |]*|தெரிய[^ |]*|புரிய[^ |]*)(?= )"
)
# "Whatsapp pe mat bhejo, sms karo", "dont msg my wife, msg me": somewhere else.
MESSAGE_ME = re.compile(
    r"(?:\| |^ |just |only |please |instead |but )(?:message|text|sms|whatsapp) me(?= )(?! (?:again|anymore|any more))"
)
# "Band karo ye msg bhejna yaar", "not interested in your messages", "whatsapp pe mat bhejo": a
# clause that says no, talks about messages, and about nothing else we do not know.
SAYS_NO = re.compile(
    rf"(?<= )(?:{_FORBID}|{phrases('stop_word')}|{phrases('dont_want')}|not interested|cancel|bas|bas kar[^ |]*|बस|बस कर[^ |]*|enough"
    r"|band|bandh|बंद|बन्द|chodo|chhodo|chod do|chhod do|छोड़ो|block[^ |]*|podhum|pothum|போதும்|varakoo?dathu|varakoo?dadhu"
    r"|vara(?:ve)? koo?dathu|vara(?:ve)? koo?dadhu|வரவே கூடாது)(?= )"
)
SENDING = re.compile(
    r"(?<= )(?:send|sending|getting|receiving|bhejna|bhejne|bhejo|bhej|do|dena|karna|karne|karo|kar|aana|aane|ana|hona|hone|hoga|chahiye"
    r"|भेजना|भेजने|भेजो|भेज|दो|देना|करना|करने|करो|कर|आना|आने|होना|होने|चाहिए|(?:pan|anup)[a-z]*(?:ra|re|ri)[a-z]*|anuppa|panna|varadha?|varradhu"
    r"|பண்[^ |]*|அனுப்[^ |]*|வர்ற[^ |]*|வர|in|on|to|from|of|the|these|this|those|your|any|all|such|more|further|me|us|please|now"
    r"|ye|yeh|ab|aur|mujhe|hume|sab|saare|koi|pe|par|yaar|yar|faltu|bekar|roz|baar|bar|bhi|ji|bhai|tum|aap|apne|apna|आप|ये|यह|अब|और|मुझे|हमें|सब"
    r"|सारे|कोई|पर|पे|यार|फालतू|रोज़?|बार|भी|जी|enakku|inimel|inime|indha|intha|la|ku|எனக்கு|இனிமேல்|இனிமே|இந்த|ல)(?= )"
)
# "Bas message kar dena", "call mat karo, message karo": they want one.
_NOT_ENDED = (
    r"(?! (?:mat|na|nahi|band|bandh|stop|chod|chhod|chodo|chhodo|मत|न|नहीं|बंद|बन्द|छोड़|छोड़ो) )"
)
PLEASE_MESSAGE = re.compile(
    rf"(?<= ){_MESSAGE} (?:karo|kardo|kar do|kar dena|kar dijiye|karke|bhejo|bhej do|bhej dena|करो|कर दो|कर देना|करके|भेजो|भेज दो|भेज देना"
    rf"|pannunga|pannu|pannidunga|anuppunga|பண்ணுங்க|பண்ணு|அனுப்புங்க)(?= ){_NOT_ENDED}"
    rf"|(?<=\| ){_MESSAGE} (?:karna|bhejna|करना|भेजना)(?= ){_NOT_ENDED}"
)
# "Message pe message, bas karo ab": close enough to ask, not to act on.
CLOSE = re.compile(
    rf"(?<= ){_MESSAGE}(?: (?!call|calls|phone|कॉल|फोन|फ़ोन|கால்|போன்)[^ ]+){{0,5}} (?:{_FORBID}|bas kar[^ |]*|बस कर[^ |]*|{phrases('stop_word')}|podhum|pothum|போதும்)(?= )"
)
# "Mera whatsapp band ho gaya tha" says why they were silent.
IT_BROKE = re.compile(
    r"(?<= )(?:band|bandh|block|blocked|बंद|बन्द|ब्लॉक) (?:ho (?:gaya|gya|gayi|raha)|tha|thi|hai|हो (?:गया|गई|रहा)|था|थी|है)(?= )"
)
ABOUT_THE_PARCEL = re.compile(
    r" (?:parcel|order|delivery|package|item|product|courier|पार्सल|ऑर्डर|डिलीवरी|பார்சல்[^ |]*|ஆர்டர்[^ |]*|டெலிவரி[^ |]*) "
)
# "Pareshan mat karo" may be anger at a late parcel, so on its own it only makes us ask.
BOTHER = re.compile(
    rf"(?<= )(?:(?:stop|quit|dont|do not|never) (?:{phrases('bother_word')})(?: me| us)?(?! (?:yourself|mode|my|the|our|others|anyone|neighbours?) )"
    rf"|(?:{phrases('bother_word')})(?: {_BETWEEN})* {_FORBID})(?= )(?! ho | hoiye | हो )"
)
# "Don't come without calling me", "bina call kiye mat aana": a call first, please.
CALL_FIRST = re.compile(
    r"(?<= )(?:dont|do not|never|not) (?:[^ |]+ ){1,4}(?:without|before|unless you|until you) (?:a |any )?(?:call|calling|phone|phoning|ringing)(?: me| us)?(?: first)?(?= )"
    r"|(?<= )(?:bina|without|बिना) (?:(?:mujhe|मुझे) )?(?:call|phone|कॉल|फोन|फ़ोन) (?:(?:kiye|kare|kiya|ke|किए|किये|करे|के) )?(?:mat|na|nahi|मत|न|ना) (?:aana|aao|aaiye|aaiyega|aaye|bhejna|आना|आओ|आइए|आइएगा|भेजना)(?= )"
    r"|(?<= )(?:call|phone|கால்|போன்) (?:pannama|pannaama|pannaamal|pannamal|பண்ணாம|பண்ணாமல்|செய்யாமல்) (?:vara|varadh|varaadh|வரா)[^ |]*(?= )"
)
# "The rider did not call me", "aap log call nahi karte": a complaint, not a wish.
NEVER_CALLED = re.compile(
    r"(?<= )(?:did|does|do|has|have|had|he|she|they|you|u|people|guys|rider|riders|courier|boy|guy|man|agent|team) (?:not|never|dont|didnt|doesnt) (?:even |ever )?(?:call|calls|called|phone|ring)(?: (?:me|us|before|back))?(?= )"
    r"|(?<= )(?:without) (?:even )?(?:calling|phoning|ringing|a call|any call)(?: me| us)?(?= )"
    r"|(?<= )(?:call|phone|कॉल|फोन|फ़ोन) (?:bhi |tak |hi |भी |तक |ही )?(?:nahi|नहीं) (?:kart[ai]|karte|kiya|kiye|kar raha|kar rahe|kar rahi|करता|करते|करती|किया|कर रहा|कर रहे|कर रही)(?: (?:hai|hain|tha|the|है|हैं|था|थे))?(?= )"
)
# "Dont call me", "call me mat karo": the opposite of "call me".
DONT_CALL = re.compile(
    r"(?<= )(?:(?:but|and|par|lekin|just|please|पर|लेकिन|ஆனா) )*(?:dont|do not|never|no need to|not) (?:ever )?(?:call|calling|phone|ring)(?: (?:me|us|again|back|anymore|any more|the bell))*+(?= )(?! (?:or|and|nor|ya|aur) (?:message|messaging|text|sms|whatsapp|contact) )"
    r"|(?<= )(?:(?:par|lekin|aur|bas|mujhe|पर|लेकिन|और|मुझे) )*(?:call|phone|कॉल|फोन|फ़ोन|கால்|போன்)(?: me| ko)? (?:mat|na|nahi|मत|न|ना|नहीं) (?:kar[a-z]*|kijiye[a-z]*|chahiye|कर[^ |]*|कीजिए[^ |]*|चाहिए)(?= )"
    r"|(?<= )(?:call|phone|கால்|போன்) (?:pannadh[^ |]*|pannaadh[^ |]*|vendam|பண்ணாத[^ |]*|வேண்டாம்|வேணாம்)(?= )"
)
# "Dont call or message me" has to keep its "dont".
WITH_CALLS = re.compile(
    rf"(?<= )({_MESSAGE}) (?:ya|aur|or|and|और|या) (?:call|calls|phone|कॉल|फोन|फ़ोन)(?= (?:mat|na|nahi|मत|न|ना|नहीं|pannadh|pannaadh|vendam) )"
)
# "You keep messaging me", "I will report you for spam", "block": fed up, but no STOP.
FED_UP = re.compile(
    r"(?<= )keep (?:on )?(?:messaging|msging|texting|spamming|pinging|bothering|disturbing)(?= )"
    r"|(?<= )report (?:you|this|u)(?: number)? (?:for|as) spam(?= )|^ (?:i will |ill |i am going to )?block(?: you)?(?: \|)? $"
)
DONT_STOP = re.compile(
    r" (?:dont|do not|didnt|did not|never)(?: (?:want|need|wish|mean))?(?: to)? $"
)
NO_MORE = re.compile(r" no more (?=please |\| |$)")
ALL_THIS = re.compile(r"(?<= )(?:rok do|roko|रोक दो|रोको) (?:ye|yeh|ये|यह) (?:sab|सब)(?= )")
# "Stop or I will complain", "please stop, I already told you"
GOES_ON = re.compile(
    r"^(?:or|and|i|please|now|it|this|immediately|already|else|ya|varna|nahi to|seriously|here)$"
)


def _only_about_messages(clause: str) -> bool:
    if not re.search(rf"(?<= ){_MESSAGE}(?= )", clause) or not SAYS_NO.search(clause):
        return False
    if PLEASE_MESSAGE.search(clause) or ABOUT_THE_PARCEL.search(clause):
        return False
    if re.search(r" (?:call|calls|phone|कॉल|फोन|फ़ोन|கால்|போன்) ", clause):
        return False  # "message ki zaroorat nahi, call karo"
    if re.search(r" (?:mat|dont|not|na|मत|न) ", clause) and re.search(
        r" (?:stop|band|bandh|बंद) ", clause
    ):
        return False  # "message band mat karo": keep them coming
    if IT_BROKE.search(clause):
        return False
    rest = re.sub(rf"(?<= ){_MESSAGE}(?= )", " ", clause)
    return not _unknown(SENDING.sub(" ", SAYS_NO.sub(" ", rest).replace("  ", " ")))


def wants_silence(text: str, asked: str) -> tuple[str | None, str]:
    """Return "yes", "maybe" or None, and whatever else the message says."""
    t = STOP_TYPED.sub("stop", tokens(EMOJI.sub(" ", text)))
    t = NEVER_CALLED.sub(" ", CALL_FIRST.sub(" ", t))
    t = DONT_CALL.sub(" | ", WITH_CALLS.sub(r"\1", t))
    for pattern in ASKS_US_TO_STOP:
        if m := pattern.search(t):
            if _means_not_here_or_not_now(t, m):
                return "maybe", t
            return "yes", WORDS.from_now.sub(" ", f"{t[: m.start()]} | {t[m.end() :]} ")
    for clause in clauses(t):
        if _only_about_messages(WORDS.from_now.sub(" ", clause)):
            rest = t.replace(clause.strip(), "|", 1)
            return ("maybe", t) if _wants_them_elsewhere(rest) else ("yes", rest)
    return _says_stop(t, asked)


def _means_not_here_or_not_now(t: str, m: re.Match) -> bool:
    before, after = t[: m.start()].rsplit("|", 1)[-1] + " ", m.group() + t[m.end() :].split("|")[0]
    if any(IN_A_LANGUAGE.search(KNOWS_IT.sub(" ", part)) for part in (before, after)):
        return True
    if SOMETHING_NEW.match(t[m.end() :]):
        return True
    if " stop " in t:
        return False
    rest = f"{t[: m.start()]} | {t[m.end() :]}"
    busy = AT_THE_MOMENT.search(t[max(m.start() - 10, 0) : m.end() + 14]) and (
        WORDS.unavailable.search(t) or re.search(r" (?:driving|sleeping|working|asleep) ", t)
    )
    return bool(busy or _wants_them_elsewhere(rest))


def _wants_them_elsewhere(rest: str) -> bool:
    return bool(PLEASE_MESSAGE.search(rest) or MESSAGE_ME.search(rest))


def _says_stop(t: str, asked: str) -> tuple[str | None, str]:
    close = CLOSE.search(t) and not ABOUT_THE_PARCEL.search(t)
    close = close or any(p.search(t) for p in (NO_MORE, BOTHER, ALL_THIS, FED_UP))
    maybe = "maybe" if close else None
    for clause in clauses(t):
        for m in WORDS.stop_word.finditer(clause):
            before, after = clause[: m.start()].split(), clause[m.end() :].split()
            if DONT_STOP.search(f" {' '.join(before)} "):
                continue
            nearby = f" {' '.join(before[-2:])} | {' '.join(after[:3])} "
            if WORDS.stop_something_else.search(nearby):
                continue
            if before and _unknown(before[-1]):
                continue  # "Shivaji Stop" is a place
            rest = _unknown(" ".join(before + after))
            if after and GOES_ON.match(after[0]) and not _unknown(" ".join(before)):
                rest = []
            # At the landmark question "stop number 5" is a place too. "Stop yar" still is not.
            if rest and asked in ("landmark", "address"):
                continue
            if len(rest) <= 2 and (not rest or len(after) <= 3):
                return "yes", t.replace(clause.strip(), f"{' '.join(after)} |", 1)
            maybe = "maybe"
    return maybe, t


def _unknown(words: str) -> list[str]:
    left = f" {words} "
    for known in (WORDS.thanks, WORDS.abuse, WORDS.yes, WORDS.no, WORDS.courtesy, WORDS.small_talk):
        left = known.sub(" ", left)
    return left.split()
