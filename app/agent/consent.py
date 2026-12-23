"""Is this message a plain yes? Nothing is written to the TMS without one.

"Yes please, tomorrow evening" is plain: we know every word in it. People also add words we do
not know. "Haan bhai, likh lo" still counts, because it agrees twice: "haan", and "likh lo".
"Yes, my wife will decide" and "haan, salary aane do" agree once and then say something else.
There Gemini may settle it (understand.py), and without Gemini we ask again. One more question
costs a few paise. Guessing costs a wasted trip.

A return cannot be undone, so there the second sign has to be about the return, and Gemini
has no say.
"""

import re

from app.agent.reading import Reading
from app.agent.refusal import did_not_order
from app.agent.text import TAMIL_DONT, WORDS, clauses, phrases

# Tamil puts the "if" into the ending: கொடுத்தா, வந்தால்.
TAMIL_IF = re.compile(r"(?<= )[^ |]+(?:ந்தா|த்தா|ட்டா|ச்சா|னால்)(?= )")
# "Do it" sits in the verb: "likh lo", "kar dijiye", பண்ணிடுங்க, "pannidunga".
DO_IT = re.compile(
    r"(?<= )(?:[^ |]+(?:ிடுங்க|ுடுங்க|ிக்கோங்க|ிக்குங்க|ிடுங்கள்|ுவிடுங்கள்|ுங்களேன்)|(?:பண்ணுங்க|பண்ணுங்கள்|செய்யுங்கள்|செய்ங்க|போடுங்க)"
    r"|[a-z]+(?:idunga|udunga|ikonga|ikkonga)|pannunga|podunga|seiyunga"
    r"|(?:kar|kr|likh|rakh|bhej|badal|save|book|daal|dal|laga|chadha|karwa|karva|kara|update|note|badha|switch|convert|final|fix)"
    r" (?:do|dijiye|dijie|dijiyega|dena|lo|lijiye|lijie|lena|karo|kariye|kar do|krdo|kar lo)|(?:aage )?badhao|krdo|kardo|kar dete h[^ ]*|karte h[^ ]*"
    r"|(?:कर|लिख|रख|भेज|बदल|सेव|बुक|डाल|लगा|चढ़ा|करवा|करा|बढ़ा|नोट कर|अपडेट कर|दर्ज कर)"
    r" (?:दो|दीजिए|दीजिये|दीजिएगा|दें|देना|लो|लीजिए|लीजिये|लें|लेना)|करते हैं)(?= )"
)
# "Cash nahi, online karo" agrees to pay online.
NO_CASH = re.compile(
    r"(?<= )(?:(?:no|not|dont want|dont have) (?:any )?(?:cash|cod)|(?:cash|cod|कैश|नकद|கேஷ்|காசு|பணம்)"
    r" (?:nahi|vendam|illa|नहीं|வேணாம்|வேண்டாம்|இல்ல[^ |]*)(?: (?:hai|chahiye|है|चाहिए))?)(?= )"
)
# "Haan par ek dikkat hai", "aama aana oru doubt": a yes with a "but" is no yes.
YES_BUT = re.compile(
    rf"(?<= )(?:{phrases('firm_yes')}|sahi hai|सही है)(?: \|)? (?:but|par|lekin|magar|पर|लेकिन|मगर|किंतु|ஆனா|ஆனால்) (?=[^ |])"
    r"|(?<= )(?:aama|aamaa|aamam|seri|sari)(?: \|)? (?:aana|aanaal|aanal) (?=[^ |])"
)
FINE_NUMBERS = re.compile(  # "I will keep 399 ready", "100% sure"
    r"(?<= )(?:(?:keep|have|with|rakh[a-z]*) (?:rs |rupees )?\d{2,5}(?: (?:rs|rupees|rupaye))?"
    r"|100 ?(?:%|percent))(?= )"
)

# "Bhej do" and "send it" answer "Shall I book this?" as well as a yes does. "Mummy ko de dena" is
# a wish for later.
_SMALL = (
    r"(?:please|ji|sir|madam|bhai|bhaiya|na|yaar|it|now|abhi|ab|theek hai|जी|भाई|भैया|अब|அண்ணா|சார்|ப்ளீஸ்)"
)
GO_AHEAD = re.compile(
    rf"(?: \||  ?{_SMALL})* (?:bhej|deliver kar|bhijwa|la|de|भेज|डिलीवर कर|भिजवा|ला|दे) (?:do|dijiye|dena|दो|दीजिए|दीजिये|देना)(?: {_SMALL})*[ |]*"
    rf"|(?: {_SMALL})* (?:bhejo|bhejdo|bhejiye|le aao|le aana|aa jao|aa jana|send|deliver|bring|anuppunga|anuppidunga|kudunga|kondu vaanga|vaanga"
    rf"|भेजो|भेजिए|ले आओ|ले आइए|आ जाओ|आ जाइए|அனுப்புங்க|அனுப்பிடுங்க|அனுப்புங்கள்|கொடுங்க|கொண்டு வாங்க|வாங்க)(?: {_SMALL})*[ |]*"
)

# "Do it", "for sure": a full answer to "Shall I book it?", if it is all they say.
TAMIL_GO_AHEAD = re.compile(r" (?:பண்ணிடுங்க|பண்ணிருங்க|கண்டிப்பா(?:க)?|நிச்சயமா(?:க)?|kandippa)(?: \|)? ")

MOST_UNKNOWN = 5  # words. Longer than that is a story, not an answer.

# What may stand next to a yes. A return cannot be taken back, so it has the shortest list.
HARMLESS = {
    "confirm": [WORDS.deliver, WORDS.prepaid, WORDS.cash, WORDS.greeting, WORDS.courtesy],
    "confirm_return": [WORDS.send_back, WORDS.dont_want, WORDS.courtesy_return, WORDS.approves],
}


def read_answer(r: Reading, t: str, body: str, when, asked: str, questions: list[bool]) -> None:
    """Fill in yes, no, doubt and clear. `questions[i]` says if clause i ended in a "?"."""
    for clause, is_question in zip(body.split("|"), questions, strict=False):
        clause = f" {clause.strip()} "
        # "There will be no extra charge, right?" is a question, not a no.
        if is_question or WORDS.question_word.search(WORDS.courier_note.sub(" ", clause)):
            continue
        clause = WORDS.call_me.sub(" ", clause)  # கால் பண்ணுங்க is no "do it"
        r.no = r.no or bool(WORDS.no.search(clause))
        without_yes = WORDS.yes.sub(" ", clause)
        if WORDS.yes.search(WORDS.no.sub(" ", clause)) and not _negates(without_yes):
            r.yes = True
    if asked == "confirm" and (GO_AHEAD.fullmatch(t) or TAMIL_GO_AHEAD.fullmatch(t)):
        r.yes = True
    # "The address is wrong. It is ..." corrects us, it does not answer our question with a no.
    if r.address or r.avoid_days or r.avoid_slots:
        r.no = False

    left = _leftovers(NO_CASH.sub(" ", t) if "prepaid" in r.wants else t, when, asked)
    r.only_no = r.no and not r.usable and not WORDS.no.sub(" ", left).strip(" |")
    r.doubt = bool(
        r.question
        or r.concession
        or r.avoid_days
        or r.avoid_slots
        or _negates(left)
        or WORDS.condition.search(left)
        or TAMIL_IF.search(left)
        or (YES_BUT.search(t) and not WORDS.courier_note.search(t))
        or re.search(r"\d\d", left)
    )
    unknown = left.replace("|", " ").split()
    if not r.doubt and not r.no and unknown and _agrees_twice(t, unknown, asked):
        r.yes = r.clear = True
    else:
        r.clear = not r.doubt and not unknown
    # A yes with words we do not know. Gemini may read those.
    r.half_yes = bool(
        asked == "confirm"
        and r.yes
        and not (r.clear or r.no or r.doubt or WORDS.takes_back.search(t))
    )


def _agrees_twice(t: str, unknown: list[str], asked: str) -> bool:
    """Two signs of agreement, in any order, and nothing that takes them back."""
    t = WORDS.no_problem.sub(" ", t)
    if len(unknown) > MOST_UNKNOWN or WORDS.takes_back.search(t):
        return False
    t = WORDS.call_me.sub(" ", WORDS.courier_note.sub(" ", t))  # "call pannunga" is no "do it"
    t = WORDS.greeting.sub(" ", WORDS.time_greeting.sub(" ", t))
    signs = {m.group() for p in (WORDS.approves, DO_IT) for m in p.finditer(t)}
    signs |= {m.group() for m in WORDS.yes.finditer(DO_IT.sub(" ", WORDS.approves.sub(" ", t)))}
    if asked == "confirm_return":
        about_it = WORDS.send_back.search(t) or WORDS.dont_want.search(t)
        return bool(about_it and signs) and not WORDS.keep_it.search(t)
    plan = any(w.search(DO_IT.sub(" ", t)) for w in (WORDS.deliver, WORDS.prepaid))
    return len(signs) + plan >= 2


def _negates(t: str) -> bool:
    return bool(WORDS.negation.search(t) or TAMIL_DONT.search(t))


def _leftovers(t: str, when, asked: str) -> str:
    """The part of a message that a plain yes would not have."""
    returning = asked == "confirm_return"
    kept = []
    for clause in clauses(WORDS.no_problem.sub(" ", when.blank(t))):
        if returning and did_not_order(clause):
            continue
        # "Yes. Please call me before coming."
        if not returning and WORDS.courier_note.search(clause) and not re.search(r"\d{3}", clause):
            continue
        kept.append(clause.strip())
    left = f" {' | '.join(kept)} "
    if WORDS.condition.search(WORDS.firm_yes.sub(" ", left)):
        return left  # "confirm karke batata hu": the "confirm" in it is no answer
    left = FINE_NUMBERS.sub(" ", left)
    for words in (WORDS.yes, WORDS.thanks, *HARMLESS["confirm_return" if returning else "confirm"]):
        left = words.sub(" ", left)
    return left
