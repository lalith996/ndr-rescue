"""Does this customer want us to stop messaging them?

Both mistakes are bad. Miss a STOP and we break a promise. Imagine one and the TMS blocks
every later change to the parcel, for good. So single words do not decide here: "stop" has
to be the point of the message, and "message ... band" has to be about sending messages.
"""

import re

from app.agent.text import WORDS, clauses, phrases, tokens

EMOJI = re.compile(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]")
SPELLINGS = re.compile(r"(?<= )s(?: \| ?)?t(?: \| ?)?o+(?: \| ?)?p+(?: \|)?(?= )")

# "don't send me any more messages", "no more texts", "stop these messages"
_MESSAGE = rf"(?:{phrases('message_word')})"
NO_MESSAGES = re.compile(
    r"(?<= )(?:stop|quit|no more|no|dont|do not|never)"
    r"(?: (?:want|like|need|wish)(?: to)?(?: (?:get|receive|have|see))?)?"
    r"(?: (?:send|sending|giving|give))?"
    r"(?: (?:to|any|more|me|us|these|this|those|your|the|such|all|further|of|with))*"
    rf" {_MESSAGE}(?= )(?! (?:came|received|yet|was|were|has|have|had|got|reached|aaya|aya))"
)
# "message mat bhejo", "aage se message nahi aana chahiye", "மெசேஜ் அனுப்பாதீங்க"
MESSAGES_NO = re.compile(
    rf"(?<= ){_MESSAGE}"
    r"(?: (?:ko|aur|ab|abhi|mujhe|hume|bhi|sab|ye|please|plz|pls|karna|kar|bhejna|bhej|bhejne|aana"
    r"|को|अब|और|मुझे|भी|भेजना|करना|आना|எனக்கு|இனி|இனிமேல்|அனுப்ப|பண்ண|அனுப்புவதை|அனுப்பறத"
    r"|anuppa|panna|anupparatha|inimel|enakku|um|edhuvum|எதுவும்))*"
    rf" (?:{phrases('forbid')})(?= )(?! bh[ou]+l)"
)
# "stop this message", "band karo ye message"
STOP_MESSAGES = re.compile(
    rf"(?<= )(?:{phrases('stop_word')})(?: (?:ye|yeh|ये|यह|this|these|the|your|sab|all))* {_MESSAGE}(?= )"
)


def wants_silence(text: str, asked: str) -> tuple[bool, str]:
    """Whether the message asks us to stop, and what else it says."""
    t = tokens(EMOJI.sub(" ", text))
    t = SPELLINGS.sub("stop", t)
    for pattern in (WORDS.opt_out, NO_MESSAGES, MESSAGES_NO, STOP_MESSAGES):
        if m := pattern.search(t):
            return True, t[: m.start()] + " | " + t[m.end() :]
    return _says_stop(t, asked)


def _says_stop(t: str, asked: str) -> tuple[bool, str]:
    for clause in clauses(t):
        for m in WORDS.stop_word.finditer(clause):
            before, after = clause[: m.start()].split(), clause[m.end() :].split()
            nearby = f" {' '.join(before[-2:])} | {' '.join(after[:3])} "
            if WORDS.stop_something_else.search(nearby):
                continue
            rest = _unknown(" ".join(before + after))
            # At the landmark question "Aarey stop" is a place. "stop yar" still is not.
            if rest and asked in ("landmark", "address"):
                continue
            if len(rest) <= 2 and len(after) <= 3:
                return True, t.replace(clause.strip(), "|", 1)
    return False, t


def _unknown(words: str) -> list[str]:
    left = f" {words} "
    for known in (WORDS.thanks, WORDS.abuse, WORDS.yes, WORDS.no, WORDS.courtesy, WORDS.small_talk):
        left = known.sub(" ", left)
    return left.split()
