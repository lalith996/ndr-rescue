"""What Gemini is allowed to see, and what its answer is allowed to change."""

import re
import time
from datetime import date
from itertools import product

import pytest

from app import llm
from app.agent.chat import Case, Memory
from app.agent.reading import Reading
from app.agent.rules import read
from app.agent.understand import mask, merge, understand
from evals.samples import play
from tests.conftest import TUESDAY

CASE = Case(
    awb="DLV1",
    reason="CUSTOMER_NOT_REACHABLE",
    name="Kavya Sharma",
    brand="Plum",
    item="Kurta",
    amount=749,
    prepaid=False,
    address={"line1": "108, Civil Lines", "city": "Mumbai", "pincode": "400013"},
)


class FakeGemini:
    """Remembers what it was shown and gives a prepared answer."""

    resting = False

    def __init__(self, answer: Reading | None = None):
        self.answer, self.seen = answer, []

    async def read(self, masked, question, now):
        self.seen.append(masked)
        return self.answer, llm.Usage("fake", ok=self.answer is not None)


@pytest.mark.parametrize(
    "text",
    [
        "blorp zindle my number is 98765 43210",
        "blorp zindle +91-9876543210 pe",
        "Kavya Sharma here, blorp zindle",
        "blorp zindle at 108, Civil Lines",
        "blorp zindle 400013",
    ],
)
async def test_gemini_never_sees_private_details(text):
    gemini = FakeGemini()
    await understand(text, CASE, Memory(), TUESDAY, gemini)
    for shown in gemini.seen:
        for secret in ("98765", "43210", "Kavya", "Sharma", "108", "Civil Lines", "400013"):
            assert secret not in shown


PRIVATE = [
    ("pay from 9876543210@ybl or rahul99@paytm please check it once", "9876543210 rahul99"),
    ("upi id sunitha@oksbi pe bhej dena mujhe jaldi samjhe kya", "sunitha"),
    ("call on 98 76 54 32 10 my husband will pick the parcel", "98 76 54 32"),
    ("(987) 654-3210 is my brother number talk with him", "987 654 3210"),
    ("number is nine eight seven six five four three two one zero", "nine eight seven"),
    ("alternate no 080-26543210 landline of my office", "26543210"),
    ("shifted to Andheri West last month so the rider went wrong side", "Andheri"),
    ("main ab Hazratganj mein rehta hoon purana ghar chhod diya", "Hazratganj"),
    ("अब मैं हजरतगंज में रहती हूँ पुराना छोड़ दिया", "हजरतगंज"),
    ("இப்போ வேளச்சேரில இருக்கேன் பழைய இடம் காலியா", "வேளச்சேரி"),
    ("my name is Priya Raghavan not Kavya, who gave you this", "Priya Raghavan Kavya"),
    ("Ramesh ko de dena, padosi hai mera", "Ramesh"),
    ("Shyam ko de dena, woh rakh lega", "Shyam"),
    ("मैं काव्या शर्मा बोल रही हूँ, परेशानी चल रही थी", "काव्या शर्मा"),
    ("நான் காவ்யா ஷர்மா பேசுறேன், ரொம்ப கஷ்டமா இருந்துச்சு", "காவ்யா ஷர்மா"),
    ("B-204 is my place, dog is friendly dont worry", "204"),
    ("4/12 is my place, dog is friendly dont worry", "4/12"),
    ("my office is Infosys Electronic City, hand it to Ramesh there", "Infosys Ramesh"),
    ("Balaji Temple ke saamne wali green dukaan mere pati ki hai", "Balaji"),
    ("aadhaar 1234 5678 9012 chahiye kya verification ke liye", "1234 5678 9012"),
    ("९८७६५४३२१० मेरे पति का है उनसे बात कर लीजिए", "९८७६५४३२१० 9876543210"),
    ("Kavyaa here, been waiting since morning for someone to show up", "Kavyaa"),
    ("nine eight seven, call six five four", "nine eight seven six five four"),
    ("nine; eight; seven; six* five n four", "nine eight seven six five four"),
    ("call double nine eight seven triple six five four three", "double nine triple three"),
    ("ஒன்பது எட்டு ஏழு ஆறு ல கூப்பிடுங்க", "ஒன்பது எட்டு ஏழு"),
    ("5 மணிகண்டன் கிட்ட கேளுங்க", "மணிகண்டன்"),
    ("we moved to Temple Road, Old Town, long back", "Temple Road Town"),
    ("ask Mr De or Mr Kar please", "De Kar"),
]


@pytest.mark.parametrize("asked", ["opening", "slot", "confirm"])
@pytest.mark.parametrize("text, secrets", PRIVATE)
def test_only_everyday_words_can_leave(text, secrets, asked):
    shown = mask(read(text, asked, TUESDAY)[1], CASE)
    for secret in secrets.split():
        assert secret not in shown


def test_the_masked_message_still_says_something():
    text = "my kids exam is going on so send it after that, maybe friday 6 pm"
    assert mask(text, CASE) == text


async def test_gemini_is_not_asked_during_an_address_question():
    gemini = FakeGemini()
    for asked in ("address", "landmark", "pincode"):
        await understand("blorp zindle", CASE, Memory(asked=asked), TUESDAY, gemini)
    assert gemini.seen == []


async def test_gemini_is_not_asked_when_the_phrase_lists_are_sure():
    gemini = FakeGemini()
    reading, usage = await understand("kal shaam ko bhej do", CASE, Memory(), TUESDAY, gemini)
    assert (reading.day, reading.slot) == (date(2026, 12, 23), "evening")
    assert gemini.seen == [] and usage is None


async def test_phrase_lists_stand_when_gemini_is_down():
    gemini = FakeGemini(None)
    reading, usage = await understand("my kids exam is going on", CASE, Memory(), TUESDAY, gemini)
    assert gemini.seen and reading.source != "gemini" and not usage.ok


def test_gemini_cannot_overrule_the_phrase_lists():
    thursday = date(2026, 12, 24)
    merged = merge(Reading(day=thursday, no=True), Reading(yes=True, day=TUESDAY.date()))
    assert merged.day == thursday and merged.no and not merged.clear
    merged = merge(Reading(avoid_days={thursday}, doubt=True), Reading(day=thursday, yes=True))
    assert merged.day is None and not merged.clear
    merged = merge(Reading(concession=True, doubt=True, yes=True), Reading(yes=True))
    assert merged.concession and not merged.clear


def test_a_confirmation_needs_our_own_yes_as_well():
    assert not merge(Reading(), Reading(yes=True)).clear
    assert not merge(Reading(yes=True, clear=True), Reading(yes=True, no=True)).clear
    assert not merge(Reading(yes=True), Reading(yes=True)).clear
    assert merge(Reading(yes=True, clear=True), Reading(yes=True)).clear


def test_gemini_may_settle_a_yes_the_customer_gave():
    half = {"yes": True, "half_yes": True}  # "haan bilkul" and words we do not know
    assert merge(Reading(**half), Reading(yes=True)).clear
    assert not merge(Reading(**half), Reading()).clear
    assert not merge(Reading(**half), Reading(yes=True, no=True)).clear
    assert not merge(Reading(**half), Reading(yes=True, slot="morning")).clear


@pytest.mark.parametrize(("plan", "writes"), [("visit", True), ("return", False)])
async def test_gemini_never_settles_a_return(plan, writes):
    reason, setup = AGREED_PLANS[plan]
    gemini = FakeGemini(Reading(yes=True))
    sample = {"reason_code": reason, "language": "en"}
    ship, _, _ = await play(
        {**sample, "customer_turns": [setup, "haan ghanta bajaa denge"]}, TUESDAY, gemini
    )
    assert bool(ship["timeline"]) == writes


async def test_an_opt_out_on_geminis_word_alone_is_only_a_question(clock):
    said = merge(Reading(), Reading(opt_out=True))
    assert said.maybe_stop and not said.opt_out


def test_unknown_answers_from_gemini_are_dropped():
    form = {"intents": ["refund_now", "deliver"], "day": "", "slot": "midnight", "language": "en"}
    reading = llm.to_reading(form)
    assert reading.wants == {"deliver"} and reading.slot is None and reading.day is None


# None of these agrees to anything, whatever Gemini makes of them.
NOT_A_YES = """
please sir | sir ji please | please call me before coming | ring the bell twice before coming
ghar aane se pehle call karna | पहले फोन कर देना | வரதுக்கு முன்னாடி கால் பண்ணுங்க
ok I am driving right now | ok let me ask my husband first | ok wait | theek hai sochta hu
theek hai main papa se puchta hu | சரி நான் யோசிக்கிறேன் | ठीक है सोच कर बताता हूँ | abhi busy hu
who is this person | मैं अभी बाहर हूँ | அப்புறம் பேசுறேன் | hmm hmm | haan ji boliye kaun
correct time is not known | fine but I need to check with wife | right now I am at work
yes my wife will decide | haan salary aane do | yes one doubt | haan ho sakta hai | हाँ तनख्वाह आने दो
हाँ पत्नी से पूछना पड़ेगा | ஆமா வீட்டுக்காரர்கிட்ட கேக்கணும் | aama theriyum | yes u r late as usual
"""
AGREED_PLANS = {
    "visit": ("CUSTOMER_NOT_REACHABLE", "tomorrow evening"),
    "return": ("CUSTOMER_REFUSED", "send it back"),
    "prepaid": ("COD_NOT_READY", "I will pay online"),
    "address": ("ADDRESS_ISSUE", "Flat 302, Rose Villa, Lake Road, near SBI ATM, 400021"),
}


@pytest.mark.parametrize("plan", AGREED_PLANS)
async def test_a_wrong_gemini_never_causes_a_write(plan):
    reason, setup = AGREED_PLANS[plan]
    answers = [[intent] for intent in llm.INTENTS] + [["yes", "deliver"], ["yes", "refuse"]]
    texts = [t.strip() for t in NOT_A_YES.strip().replace("\n", " | ").split(" | ")]
    for text, intents in product(texts, answers):
        for day, slot in (("", "none"), ("2026-12-23", "evening")):
            form = {"intents": intents, "day": day, "slot": slot, "language": "en"}
            sample = {"reason_code": reason, "language": "en", "customer_turns": [setup, text]}
            gemini = FakeGemini(llm.to_reading(form))
            ship, _, said = await play(sample, TUESDAY, gemini)
            assert ship["timeline"] == [], (text, intents, day, said)


@pytest.mark.parametrize("text", ["[CLOCK]", "[Ramesh", "[RAMESH]", "give it to Happy", "Pooja"])
def test_odd_text_is_masked_too(text):
    shown = mask(text, CASE)
    assert not {"ramesh", "happy", "pooja", "clock"} & set(re.findall(r"[a-z]+", shown.lower()))


FREEZE = [
    "day after " * 100,
    "day before day after " * 50,
    "next day " * 120,
    "yes, " + "cash, " * 160,
    "kal exam hai " * 80,
    "message again " * 70,
    "யோசித்துவிட்டேன் " * 60,
    "बृहस्पतिवार " * 80,
    "flat 302, rose villa" + " and" * 240,
]


@pytest.mark.parametrize("text", FREEZE)
async def test_no_message_can_freeze_the_server(text):
    """One process reads every chat, and stored messages are read again after a restart."""
    started = time.perf_counter()
    for asked in ("confirm", "address"):
        memory = Memory(asked=asked, plan={"prepaid": True})
        await understand(text, CASE, memory, TUESDAY, None)
    assert time.perf_counter() - started < 1


@pytest.mark.parametrize(
    "name",
    [
        "Manzoor",
        "Chadha",
        "Dal",
        "Kammineni",
        "मंजूर",
        "*Sham*",
        "_Sham_",
        "Shammm",
        "*Abi*",
        "Vanga",
        "Subha",
        "Puri",
    ],
)
def test_names_that_look_like_our_words_stay_here(name):
    assert name.strip("*_") not in mask(f"my cousin {name} is there", CASE)


def test_the_evening_is_not_a_name():
    assert mask("shaam ko aana", CASE) == "shaam ko aana"
