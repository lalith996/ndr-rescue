"""Does the customer refuse the parcel, or ask us to keep it?

The same words mean both: "cancel it" and "cancel the return", "don't send it" and "don't send
it tomorrow". So this looks at one clause at a time, and at what the "don't" is about.
"""

import re
from datetime import datetime

from app.agent.text import TAMIL_DONT, WORDS, clauses, phrases
from app.agent.when import read_when

_RETURN = r"(?:return|returning|wapas|वापस|रिटर्न|ரிட்டர்ன்|திருப்பி|thiruppi)"
_CANCEL = r"(?:cancel|stop|रद्द|कैंसल|कैंसिल|बंद|கேன்சல்|ரத்து|நிறுத்து[^ |]*|band)"
# "Abhi nahi chahiye, baad me bhejna" puts it off. "Ab nahi chahiye" means no.
NOT_NOW = re.compile(r"(?<= )(?:abhi|now|right now|today|अभी|इस समय|இப்போ|இப்ப|ippo|ippa)(?= )")
SOME_DAY = re.compile(
    r"(?<= )(?:later|some other time|baad mein|baad me|kuch din baad|बाद में|அப்புறம்|appuram|apram)(?= )"
)
# "cancel the return", "no need to return", "return cancel kar do"
UNDOES_RETURN = re.compile(
    rf"(?<= )(?:(?:{_CANCEL}|take away|take back|remove|drop|forget)(?: the| my| this| that| ye| yeh)?|(?:no need|dont need|dont want|do not want"
    rf"|not interested|no longer want)(?: to| in| a| any| the| for| you to){{1,2}}) {_RETURN}(?= )"
    r"|(?<= )(?:return|रिटर्न) (?:wapas|वापस) (?:le|lo|ले|लो)(?: lo| lijiye| लो| लीजिए)?(?= )"
    rf"|(?<= ){_RETURN}(?: (?!kar|bhej|le|and |aur |do |कर|भेज|ले|எடு|அனு)[^ |]+)?"
    rf" (?:{_CANCEL}|{phrases('dont_want')})(?= )"
)
# "Don't send it on WhatsApp" is about messages, not about the parcel.
ABOUT_MESSAGES = re.compile(
    rf"^(?!.* (?:parcel|order|delivery|पार्सल|ऑर्डर|பார்சல்[^ ]*|ஆர்டர்[^ ]*) ).* (?:{phrases('message_word')}|link|links|लिंक|லிங்க்[^ ]*|want to stop) "
)
# "My brother refused it, I want it", "nahi chahiye bola tha par ab chahiye": that was before.
_WANT_IT = r"(?:chahiye|venum|want it|want|need it|bhej do|bhejo|de do|kudunga|anuppunga|चाहिए|भेज दो|भेजो|दे दो|வேணும்|வேண்டும்|குடுங்க|அனுப்புங்க)"
SAID_NO_BEFORE = re.compile(
    r"(?<= )(?:[^ |]+ (?:ne|ने|dhaan|thaan|தான்) )?(?:(?:nahi chahiye|नहीं चाहिए|mana|मना|vendam|வேண்டாம்|வேணாம்) (?:nu |னு |ன்னு |ki |कि )?"
    r"(?:(?:kiya|kar diya|bola|boli|kaha|किया|कर दिया|बोला|बोली|कहा) (?:tha|thi|था|थी)|sonn[^ |]*|சொன்ன[^ |]*)|refused(?: it)?|said no)"
    rf"(?= )(?=.* (?<!nahi )(?<!नहीं ){_WANT_IT} )"
)
# "Rehne do bhai" with nothing else in it.
LEAVE_IT = re.compile(
    r"^ (?:(?:nahi|ab|bhai|yaar|chhodo|chodo|to|toh|phir|fir|ok|नहीं|अब|भाई|यार|तो|फिर) )*(?:rehne|rahne|rehene|रहने) (?:do|dijiye|दो|दीजिए)(?: (?:bhai|yaar|ab|phir|fir|ji|भाई|यार|अब|फिर|जी))* $"
)
# "don't come late", "don't send that guy": about how, not about whether.
HOW = re.compile(
    r"(?<= )(?:if|agar|अगर|late|der|before|after|pehle|baad|abhi|now|yet|without|bina|guy|person|boy|banda|"
    r"bande|ladka|rider|man|same|anyone|time|\d+|अभी|पहले|बाद|देर|இப்போ|இப்ப|தாமத[^ |]*|லேட்[^ |]*)(?= )"
)


# "The guard refused to let him in", "mera order cancel ho gaya": that happened. It asks for nothing.
ALREADY = re.compile(
    r"(?<= )(?:refused|returned|cancelled|canceled|rejected|(?:wapas|return|cancel|reject|refuse|mana) (?:[^ |]+ ){0,2}?(?:diya|diye|gaya|gayi|gya|kiya|ho gaya|chuka)"
    r"|(?:वापस|रिटर्न|कैंसल|कैंसिल|रद्द|रिजेक्ट|मना) (?:[^ |]+ ){0,2}?(?:दिया|दिए|गया|गई|किया|चुका)"
    r"|(?:thirup+i|thirumb[ai]|திருப்பி|திரும்ப) (?:[^ |]+ )?(?:anup+it|anup+in|kudut|அனுப்பிட்|அனுப்பின|கொடுத்த|குடுத்த)[^ |]*|(?:cancel|கேன்சல்|return|ரிட்டர்ன்) (?:aagi|aayi|pann?it|pann?in|ஆகி|ஆயி|பண்ணிட்|பண்ணின)[^ |]*)(?= )"
)


_I_NOW = re.compile(
    r"(?<= )(?:maine|humne|मैंने|मैने|हमने|any ?more|no more|ab|अब|ini|இனி|இனிமே[^ |]*|by mistake|its|it is|really|actually|thing|product|one|at all|bilkul|बिल्कुल)(?= )"
)


def is_plain_refusal(t: str) -> bool:
    """ "Nahi chahiye, wapas le jao", and nothing else in it. Then an "ok" is enough to return it."""
    left = _I_NOW.sub(" ", t)
    for words in (
        WORDS.send_back, WORDS.dont_want, WORDS.dont_come, WORDS.not_ordered, WORDS.never_did,
        WORDS.order_word, WORDS.changed_mind, WORDS.greeting, WORDS.thanks, WORDS.yes, WORDS.no,
        WORDS.no_problem, WORDS.courtesy, WORDS.courtesy_return, WORDS.approves, WORDS.today,
    ):  # fmt: skip
        left = words.sub(" ", left)
    return not left.strip(" |") and not ALREADY.search(t)


def read_refusal(t: str, now: datetime, asked: str = "") -> tuple[bool, bool]:
    """Return (refuses, keeps). Both can be true, and then nobody should guess."""
    refuses = False
    t = SAID_NO_BEFORE.sub(" | ", t)
    keeps = bool(WORDS.keep_it.search(t))
    for clause in clauses(WORDS.keep_it.sub(" ", t)):
        if WORDS.why.search(clause) or ABOUT_MESSAGES.search(clause):
            continue
        if LEAVE_IT.match(clause):
            refuses = refuses or not _keeps_the_order(t.replace(clause.strip(), " "), now)
        elif UNDOES_RETURN.search(clause):
            keeps = True
        elif m := WORDS.send_back.search(clause):
            if _is_negated(clause, m, asked):
                keeps = True
            else:
                refuses = True
        elif WORDS.dont_come.search(clause):
            refuses = refuses or not (has_time(clause, now) or HOW.search(clause))
        elif WORDS.dont_want.search(clause):
            # "Kal nahi chahiye, parso bhejo" rules out a day, "no need to call" a call.
            about_something_else = (
                has_time(clause, now)
                or WORDS.other_things.search(clause)
                or WORDS.prepaid.search(clause)
                or WORDS.cash.search(clause)
                or WORDS.concession.search(clause)
            )
            put_off = NOT_NOW.search(clause) and SOME_DAY.search(t)
            refuses = refuses or not (about_something_else or put_off)
    return refuses, keeps


def _keeps_the_order(rest: str, now: datetime) -> bool:
    """ "Rehne do, cash hi dunga" leaves the online payment, not the parcel."""
    same = re.search(r" (?:wahi|wohi|same|time|वही|वहीं|टाइम|समय) ", rest)
    return bool(same or WORDS.cash.search(rest) or has_time(rest, now))


def _is_negated(clause: str, m: re.Match, asked: str) -> bool:
    # "Do you still want it?" "No return it" refuses. "Shall I return it?" "No return" does not.
    no = "|no" if asked == "confirm_return" else ""
    before = f" {' '.join(clause[: m.start()].split()[-2:])} "
    after = f" {' '.join(clause[m.end() :].split()[:3])} "
    return bool(
        re.search(rf" (?:dont|didnt|not|never{no}) ", before)
        or WORDS.dont_do.search(after)
        or TAMIL_DONT.search(after)
    )


def has_time(clause: str, now: datetime) -> bool:
    when = read_when(clause, "", now)
    return bool(when.day or when.slot or when.avoid_days or when.avoid_slots or when.clock)


def did_not_order(t: str) -> bool:
    if WORDS.not_ordered.search(t):
        return True
    return any(
        WORDS.order_word.search(c) and WORDS.never_did.search(c) and not WORDS.not_arrived.search(c)
        for c in clauses(t)
    )


def someone_ordered(t: str) -> bool:
    """ "Oh, my wife ordered it", said after "I never ordered this"."""
    left = WORDS.dont_want.sub(" ", WORDS.send_back.sub(" ", t))
    return any(WORDS.did_order.search(c) and not did_not_order(c) for c in clauses(left))
