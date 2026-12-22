"""Does this customer want us to stop messaging them?

Both mistakes are bad. Miss a STOP and we break a promise. Imagine one and the TMS blocks
every later change to the parcel, for good. So this looks for the whole request: a "don't" or
"stop", together with messages, contact or their number. "The courier never contacted me" has
both words and asks for nothing. When it could be either, the answer is "maybe" and we ask.
"""

import re

from app.agent.text import TAMIL_DONT, WORDS, clauses, phrases, tokens

EMOJI = re.compile(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]")
SPELLINGS = re.compile(
    r"(?<= )(?:s(?: \| ?)?t(?: \| ?)?o+(?: \| ?)?p+(?: \|)?|stpo|sotp|stp|satop)(?= )"
)

_MESSAGE = rf"(?:{phrases('message_word')})"
_FORBID = rf"(?:{phrases('forbid')}|{TAMIL_DONT.pattern[len('(?<= )') : -len('(?= )')]})"
_VERB = (
    r"(?:messag(?:e|ing)|text(?:ing)?|msg(?:ing)?|sms|whatsapp(?:ing)?|contact(?:ing)?|"
    r"spam(?:ming)?|writ(?:e|ing)(?: to)?|ping(?:ing)?|disturb me)"
)
# Words that may stand between "message" and "mat bhejo".
_BETWEEN = (
    r"(?:ko|aur|ab|abhi|mujhe|hume|bhi|sab|ye|yeh|please|plz|pls|karna|kar|bhejna|bhej|bhejne|aana|karne|"
    r"को|अब|और|मुझे|भी|भेजना|भेज|करना|आना|करने|भेजने|எனக்கு|இனி|இனிமேல்|இனிமே|பண்ண|பண்றத|அனுப்ப[^ |]*|"
    r"anuppa|panna|anupparatha|inimel|inime|enakku|enaku|um|edhuvum|எதுவும்|உம்|எந்த|ஒரு|வேற|எல்லாம்)"
)
_THESE = (
    r"(?:ye|yeh|ये|यह|aur|और|mujhe|मुझे|koi|कोई|kuch|कुछ|this|these|the|your|sab|all|such|any|more)"
)


# "take my number [off your list]"
_LIST_WORDS = (
    r"(?: (?!ghar|house|flat|door|street|address|pata|pin|courier|rider|घर|मकान|வீட்டு)[^ |]+){0,5}"
)


def _not_after(words: str) -> str:
    return "".join(rf"(?<! {w})" for w in words.split())


_HAPPENED = r"(?: \S+)? (?:tha|thi|the|gaya|gya|gayi|hua|था|थी|थे|गया|गई|हुआ|இருந்த[^ |]*)"

ASKS_US_TO_STOP = [
    WORDS.opt_out,
    # "quit messaging me", "don't call or message me", but not "they don't contact me"
    re.compile(
        _not_after("they boys guys rider riders courier couriers people team never wont cant i")
        + r" (?:please |pls |plz |kindly )?(?:stop|quit|cease|dont|do not|never|no need to|need not)"
        r"(?: (?:ever|keep|even))?(?: (?:call|calling|phone|text|texting) (?:or|and|nor))?"
        rf" {_VERB}(?= )"
    ),
    # "stop calling me", but not "stop calling me, message instead"
    re.compile(r"(?<= )(?:stop|quit) (?:calling|phoning|bothering|disturbing)(?: me| us)? \|? ?$"),
    # "don't send me any more messages", "no more texts", "stop these messages"
    re.compile(
        r"(?<= )(?:stop|quit|no more|dont|do not|never|no need of|no need for)"
        r"(?: (?:want|like|need|wish)(?: to)?(?: (?:get|receive|have|see))?)?"
        r"(?: (?:send|sending|giving|give))?"
        r"(?: (?:to|any|more|me|us|these|this|those|your|the|such|all|further|of|with|kind))*"
        rf" {_MESSAGE}(?= )(?! (?:came|received|yet|was|were|has|have|had|got|reached|aaya|aya))"
    ),
    # "no messages please", but not "I got no message" or "no message, no call"
    re.compile(
        _not_after("got had was were there received get saw see koi is") + r" (?:no|not)"
        rf" (?:more |any |further )?{_MESSAGE}(?= (?:\| )?(?:please|pls|plz|thanks|anymore|again|now)|(?: \|)? $)"
    ),
    # "message mat bhejo", "aage se message nahi aana chahiye", "மெசேஜ் அனுப்பாதீங்க"
    re.compile(rf"(?<= ){_MESSAGE}(?: {_BETWEEN})* {_FORBID}(?= )(?! bh[ou]+l)(?!{_HAPPENED})"),
    # "mat bhejo message", "bas karo ye messages"
    re.compile(
        rf"(?<= )(?:(?:mat|na|मत|न|ना) (?:bhej|kar|kr|भेज|कर)[^ |]*|bas kar[^ |]*|bas kro|बस कर[^ |]*|"
        rf"{phrases('stop_word')})(?: {_THESE})* {_MESSAGE}(?= )(?! (?:kar|kr|bhej|do |de |कर|भेज|दो|pann|பண்|அனு))"
    ),
    # "ab aur message nahi"
    re.compile(
        rf"(?<= )(?:ab|aur|aage se|अब|और|आगे से|இனி|இனிமேல்|இனிமே)(?: {_THESE})* {_MESSAGE}"
        r" (?:nahi|nhi|nahin|नहीं|नही)(?=(?: please| plz| pls| ji)?(?: \|)? $)"
    ),
    # "contact na karo"
    re.compile(
        r"(?<= )(?:contact|sampark|संपर्क|सम्पर्क|कॉन्टैक्ट|தொடர்பு)(?: mujhe| मुझे)? (?:mat|na|मत|न|ना) "
    ),
    # "I don't wish to receive anything from you", "enough msgs, dont send more"
    re.compile(
        r"(?<= )(?:dont|do not|never) (?:want|wish|like|need)(?: to)? (?:get|receive|have|hear) (?:anything|something|stuff) from (?:you|u|dellivery)(?= )"
    ),
    re.compile(
        rf"(?<= ){_MESSAGE} (?:\| )?(?:please |pls |plz )?(?:dont|do not|stop) (?:send|sending)(?: me| us)?(?: any)? ?(?:more|again|anymore|these|them)(?= )"
    ),
    # "mera number hata do", "remove my number", "என் நம்பரை நீக்குங்க"
    re.compile(
        r"(?<= )(?:my|mera|mere|this|hamara|en|ennoda|मेरा|मेरे|हमारा|என்|என்னோட|இந்த)(?: phone| mobile| contact)?"
        r" (?:number|nambar|num|no|naam|name|contact|नंबर|नम्बर|नाम|நம்பர[^ |]*|நம்பர்|எண்ண?[^ |]*)"
        rf"{_LIST_WORDS}"
        r" (?:remove|delete|hata[^ |]*|nikal[^ |]*|हटा[^ |]*|डिलीट|रिमूव|निकाल[^ |]*|நீக்[^ |]*|எடுத்து[^ |]*|டெலிட்|eduthu[^ |]*|neek[^ |]*)"
    ),
    re.compile(
        r"(?<= )(?:remove|delete|erase|take)(?: off)? (?:me|us|(?:my|this|mera)(?: phone| mobile| contact)?"
        r" (?:number|name|contact|details|data))(?= )"
    ),
]
# "Message pe message, bas karo ab": close enough to ask, not to act on.
CLOSE = re.compile(
    rf"(?<= ){_MESSAGE}(?: [^ ]+){{0,5}} (?:{_FORBID}|bas kar[^ |]*|bas kro|बस कर[^ |]*|{phrases('stop_word')}|podhum|pothum|போதும்)(?= )"
)
ABOUT_THE_PARCEL = re.compile(
    r" (?:parcel|order|delivery|package|item|product|courier|पार्सल|ऑर्डर|डिलीवरी|பார்சல்[^ |]*|ஆர்டர்[^ |]*|டெலிவரி[^ |]*) "
)
# "Pareshan mat karo" may be anger at a late parcel, so on its own it only makes us ask.
BOTHER = re.compile(
    rf"(?<= )(?:(?:stop|quit|dont|do not|never) (?:{phrases('bother_word')})(?: me| us)?"
    rf"|(?:{phrases('bother_word')})(?: {_BETWEEN})* {_FORBID})(?= )"
)
NO_MORE = re.compile(r" no more (?=please |pls |plz |\| |$)")
# "Stop or I will complain", "please stop, I already told you"
GOES_ON = re.compile(
    r"^(?:or|and|i|please|pls|plz|now|it|this|immediately|already|else|ya|varna|nahi to|seriously|here)$"
)


def wants_silence(text: str, asked: str) -> tuple[str | None, str]:
    """Return "yes", "maybe" or None, and whatever else the message says."""
    t = SPELLINGS.sub("stop", tokens(EMOJI.sub(" ", text)))
    for pattern in ASKS_US_TO_STOP:
        if m := pattern.search(t):
            return "yes", WORDS.from_now.sub(" ", f"{t[: m.start()]} | {t[m.end() :]} ")
    return _says_stop(t, asked)


def _says_stop(t: str, asked: str) -> tuple[str | None, str]:
    close = CLOSE.search(t) and not ABOUT_THE_PARCEL.search(t)
    maybe = "maybe" if close or NO_MORE.search(t) or BOTHER.search(t) else None
    for clause in clauses(t):
        for m in WORDS.stop_word.finditer(clause):
            before, after = clause[: m.start()].split(), clause[m.end() :].split()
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
