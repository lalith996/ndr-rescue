"""Is this message a plain yes? Nothing is written to the TMS without one.

A yes counts only when we understand every word next to it. "Yes please, tomorrow evening" is
plain. "Yes, my wife will decide" is not, and neither is anything with a word we do not know.
That costs one more question now and then. Guessing costs a parcel sent back by mistake.
"""

import re

from app.agent.reading import Reading
from app.agent.refusal import did_not_order
from app.agent.text import TAMIL_DONT, WORDS, clauses

# Tamil puts the "if" into the ending: கொடுத்தா, வந்தால்.
TAMIL_IF = re.compile(r"(?<= )[^ |]+(?:ந்தா|த்தா|ட்டா|ச்சா|னால்)(?= )")
FINE_NUMBERS = re.compile(  # "I will keep 399 ready", "100% sure"
    r"(?<= )(?:(?:keep|have|with|rakh[a-z]*) (?:rs |rupees )?\d{2,5}(?: (?:rs|rupees|rupaye))?"
    r"|100 ?(?:%|percent))(?= )"
)

# What may stand next to a yes. A return cannot be taken back, so it has the shortest list.
HARMLESS = {
    "confirm": [WORDS.deliver, WORDS.prepaid, WORDS.cash, WORDS.greeting, WORDS.courtesy],
    "confirm_return": [WORDS.send_back, WORDS.dont_want, WORDS.courtesy_return],
}


def read_answer(r: Reading, t: str, body: str, when, asked: str, questions: list[bool]) -> None:
    """Fill in yes, no, doubt and clear. `questions[i]` says if clause i ended in a "?"."""
    for clause, is_question in zip(body.split("|"), questions, strict=False):
        clause = f" {clause.strip()} "
        # "There will be no extra charge, right?" is a question, not a no.
        if is_question or WORDS.question_word.search(WORDS.courier_note.sub(" ", clause)):
            continue
        r.no = r.no or bool(WORDS.no.search(clause))
        without_yes = WORDS.yes.sub(" ", clause)
        if WORDS.yes.search(WORDS.no.sub(" ", clause)) and not _negates(without_yes):
            r.yes = True
    # "The address is wrong. It is ..." corrects us, it does not answer our question with a no.
    if r.address or r.avoid_days or r.avoid_slots:
        r.no = False

    left = _leftovers(t, when, asked)
    r.only_no = r.no and not r.usable and not WORDS.no.sub(" ", left).strip(" |")
    r.doubt = bool(
        r.question
        or r.concession
        or r.avoid_days
        or r.avoid_slots
        or _negates(left)
        or WORDS.condition.search(left)
        or TAMIL_IF.search(left)
        or re.search(r"\d\d", left)
    )
    r.clear = not r.doubt and not left.strip(" |")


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
