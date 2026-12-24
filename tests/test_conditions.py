"""Conditions, pauses and hours at which nobody delivers.

A review of this project found the first one: "Tomorrow morning", "call first or do not come",
"ok", and the parcel went back to the seller. Nobody can call a return back, so here every
language gets its own examples.
"""

import json
from datetime import datetime

import pytest

from app.agent.reading import Reading
from app.agent.rules import read
from app.agent.understand import merge
from app.llm import to_reading
from evals import unseen
from evals.samples import play

BOOKED = {"date": "2026-12-23", "slot": "morning"}


@pytest.fixture
def talk(clock):
    async def run(*turns, reason="CUSTOMER_NOT_REACHABLE", language="en"):
        sample = {"reason_code": reason, "language": language, "customer_turns": list(turns)}
        ship, fake, said = await play(sample, clock())
        return ship, fake.memory, said[-1][1]

    return run


CALL_FIRST = """
call first or do not come | call me or don't come | don't come without calling
only come if you call me first | if you can't call before coming then don't come
phone karke hi aana warna mat aana | bina call kiye mat aana | call karo tabhi aana
agar call nahi kiya to wapas le jana | फोन करके आना नहीं तो मत आना | बिना फोन किए मत आना
call pannitu vaanga illana vara vendam | கால் பண்ணாம வராதீங்க
கால் பண்ணிட்டு வாங்க இல்லன்னா வர வேண்டாம்
"""
OTHER_CONDITIONS = """
come before 11 or cancel it | if he is rude again return it | yes but if you are late cancel it
leave it with the guard or don't come | agar time pe nahi aaye to cancel kar dena
guard ko de dena warna mat aana
"""


def lines(text: str) -> list[str]:
    return [t.strip() for t in text.strip().replace("\n", " | ").split(" | ")]


@pytest.mark.parametrize("condition", lines(CALL_FIRST))
async def test_call_first_or_do_not_come_is_no_refusal(talk, condition):
    ship, memory, _ = await talk("tomorrow morning", condition, "ok")
    assert ship["timeline"] == []  # an "ok" may only mean "I have read that"
    assert memory.note == "Please call the customer before coming"

    ship, memory, _ = await talk("tomorrow morning", condition, "yes")
    assert ship["next_attempt"] == BOOKED


async def test_we_do_not_promise_the_call(talk):
    _, _, said = await talk("tomorrow morning", "call first or do not come")
    assert "I cannot promise that they will" in said and "Is that right?" in said


@pytest.mark.parametrize("condition", lines(OTHER_CONDITIONS))
async def test_other_conditions_are_no_refusal_either(talk, condition):
    ship, _, _ = await talk("tomorrow morning", condition, "ok")
    assert ship["timeline"] == []


@pytest.mark.parametrize(
    "text",
    [
        "come tomorrow morning or cancel it", "if you cant come tomorrow morning, return it",
        "kal subah nahi aa sakte to cancel kar do", "कल सुबह नहीं आ सकते तो वापस कर दो",
        "நாளைக்கு காலைல வர முடியலன்னா கேன்சல் பண்ணிடுங்க",
    ],
)  # fmt: skip
async def test_come_tomorrow_or_cancel_it_means_tomorrow(talk, text):
    ship, _, _ = await talk(text, "yes")
    assert ship["next_attempt"] == BOOKED


@pytest.mark.parametrize(
    "text",
    [
        "cancel it or i will complain", "please cancel if possible", "i dont want it. cancel it",
        "ab nahi chahiye to cancel kar do", "अब नहीं चाहिए तो कैंसल कर दो",
        "vendam, return pannidunga",
    ],
)  # fmt: skip
async def test_a_real_refusal_is_still_one(talk, text):
    ship, _, _ = await talk(text, "yes")
    assert ship["status"] == "RTO_CONFIRMED"


async def test_a_bare_ok_never_returns_a_parcel_we_are_unsure_about(talk):
    for turns in (["cancel it or i will complain"], ["please return it if it is not too late"]):
        ship, _, _ = await talk(*turns, "ok")
        assert ship["timeline"] == [], turns
    ship, _, _ = await talk("I dont want it, return it", "ok")
    assert ship["status"] == "RTO_CONFIRMED"


async def test_the_courier_never_reads_do_not_come(talk):
    _, memory, _ = await talk("tomorrow morning", "leave it with the guard or don't come", "yes")
    assert memory.note == "leave it with the guard"


PAUSES = """
yes, but do not book it yet | not yet | hold on | give me 5 minutes | stop for a minute
Stop for a minute, I am checking with my wife | stop, one minute | don't confirm it now
haan lekin abhi book mat karo | ek minute ruko | abhi final mat karna | अभी बुक मत करना
हाँ लेकिन अभी बुक मत करना | एक मिनट रुको | ippo book pannadheenga | oru nimisham
இப்போ புக் பண்ணாதீங்க | ஒரு நிமிஷம் இருங்க
"""


@pytest.mark.parametrize("pause", lines(PAUSES))
async def test_a_pause_waits_for_a_new_yes(talk, pause):
    ship, _, _ = await talk("tomorrow morning", pause, "ok")
    assert ship["timeline"] == [] and not ship["opted_out"]
    ship, _, _ = await talk("tomorrow morning", pause, "yes")
    assert ship["next_attempt"] == BOOKED


async def test_a_day_named_during_a_pause_is_read_back_first(talk):
    ship, _, said = await talk("friday evening but don't book it yet", "yes")
    assert ship["timeline"] == [] and "25 Dec" in said


STOPS = """
stop | STOP. | stop please | stop messaging me | stop now | please stop this
band karo message karna | मैसेज मत भेजो | மெசேஜ் அனுப்பாதீங்க
stop, you have sent ten messages since this morning | stop. you people are irritating me
stop, too many messages
"""


@pytest.mark.parametrize("text", lines(STOPS))
async def test_a_real_stop_is_still_one(talk, text):
    ship, _, _ = await talk("tomorrow morning", text)
    assert ship["opted_out"]


@pytest.mark.parametrize(
    "text",
    [
        "stop. let me ask my wife", "stop, message me on 9 am instead",
        "stop messaging me for 10 minutes", "10 minute message mat karo",
    ],
)  # fmt: skip
async def test_a_stop_that_may_mean_something_else_gets_a_question(talk, text):
    ship, _, _ = await talk("tomorrow morning", text)
    assert not ship["opted_out"] and ship["timeline"] == []


CLOSED_HOURS = [
    ("tomorrow after 9 pm only", "evening"), ("tomorrow 10 pm", "evening"),
    ("tomorrow 9 to 11 pm", "evening"), ("tomorrow at 8:30 pm", "evening"),
    ("tomorrow midnight", "evening"), ("tomorrow late night", "evening"),
    ("come by 10 in the night tomorrow", "evening"), ("tomorrow 6 am", "morning"),
    ("kal raat 10 baje", "evening"), ("कल रात 9 बजे के बाद", "evening"),
    ("நாளைக்கு நைட் 10 மணிக்கு", "evening"),
]  # fmt: skip


@pytest.mark.parametrize("text, closest", CLOSED_HOURS)
async def test_nobody_delivers_at_night(talk, text, closest):
    ship, memory, _ = await talk(text, "yes")
    assert ship["timeline"] == []  # a "yes" to "morning, afternoon or evening?" picks nothing
    assert memory.closest == closest
    ship, _, _ = await talk(text, "yes", "yes")
    assert ship["next_attempt"] == {"date": "2026-12-23", "slot": closest}


@pytest.mark.parametrize(
    "text",
    [
        "tomorrow 8 pm", "tomorrow before 9 pm", "tomorrow 7 to 9 pm", "tomorrow after 7 pm",
        "tomorrow evening but not after 8 pm", "kal shaam 7 baje ke baad",
        "i am back at 9 pm, my son can take it tomorrow evening",
    ],
)  # fmt: skip
async def test_the_evening_ends_at_about_eight(talk, text):
    ship, _, _ = await talk(text, "yes")
    assert ship["next_attempt"] == {"date": "2026-12-23", "slot": "evening"}


async def test_home_only_after_nine_is_no_evening(talk):
    ship, _, said = await talk("tomorrow evening, i am home after 9 pm")
    assert "until about 8 pm" in said


@pytest.mark.parametrize(
    "answer", ["I asked, she will be at home. Yes, book it", "देख लिया। हाँ, कर दो"]
)
async def test_a_story_that_ends_in_a_yes_is_a_yes(talk, answer):
    ship, _, _ = await talk("tomorrow morning", answer)
    assert ship["next_attempt"] == BOOKED


@pytest.mark.parametrize(
    "answer",
    [
        "my wife will decide. ok", "I don't have the money. yes book it",
        "is it free? yes book it", "ask my wife first. yes she knows",
    ],
)  # fmt: skip
async def test_a_story_with_a_doubt_in_it_is_not(talk, answer):
    ship, _, _ = await talk("tomorrow morning", answer)
    assert ship["timeline"] == []


# An "ok" only confirms what we understood whole


async def test_an_ok_after_a_message_we_only_half_understood_is_asked_again(talk):
    story = "kal shaam. mera kutta bahut bhaukta hai, khamba neela rang wala dekh lena phir"
    ship, _, said = await talk(story, "ok")
    assert ship["timeline"] == [] and "kal" in said.lower()
    ship, _, _ = await talk(story, "ok", "ok")
    assert ship["next_attempt"] == {"date": "2026-12-23", "slot": "evening"}
    ship, _, _ = await talk("kal shaam", "ok")
    assert ship["next_attempt"] == {"date": "2026-12-23", "slot": "evening"}


async def test_an_ok_never_sends_back_a_parcel_after_a_long_story(talk):
    story = (
        "ஒரு செகண்ட், அன்னைக்கு எனக்கு அப்பாயின்ட்மென்ட் இருக்கான்னு பாத்துட்டு சொல்றேன், அதுவரைக்கும் எதுவும் போட வேண்டாம்"
    )
    ship, _, _ = await talk("புதன்கிழமை காலைல வாங்க", story, "சரி")
    assert ship["timeline"] == []


async def test_money_in_the_house_is_not_an_address(talk):
    _, memory, _ = await talk("परसों सुबह आना। मेरे पास 500 का नोट है", reason="COD_NOT_READY")
    assert "address" not in memory.plan


# Gemini may add doubt, never a write


def merged(clock, text: str, asked: str = "confirm", **heard) -> Reading:
    rules, _ = read(text, asked, clock(), "morning", "Kavya")
    return merge(rules, Reading(lang="en", **heard))


def test_gemini_may_stop_a_yes_with_a_pause_or_a_condition(clock):
    assert merged(clock, "yes my dear blorp", yes=True).clear
    assert not merged(clock, "yes my dear blorp", yes=True, pause=True).clear
    assert not merged(clock, "yes my dear blorp", yes=True, condition="other").clear


def test_gemini_may_turn_a_refusal_into_a_wait(clock):
    r = merged(clock, "blorp blarp don't come blurp", pause=True)
    assert r.pause and "refuse" not in r.wants


def test_gemini_cannot_turn_a_condition_into_a_refusal(clock):
    assert "refuse" not in merged(clock, "call first or do not come", wants={"refuse"}).wants


def test_an_opt_out_takes_two_of_us(clock):
    close = "you keep messaging me blorp blarp"
    assert merged(clock, close, opt_out=True).opt_out
    only_gemini = merged(clock, "blorp blarp blurp", opt_out=True)
    assert only_gemini.maybe_stop and not only_gemini.opt_out


def test_the_form_knows_pauses_and_conditions():
    form = {"day": "", "slot": "none", "language": "en"}
    assert to_reading({**form, "intents": ["not_yet"]}).pause
    assert to_reading({**form, "intents": ["deliver", "call_first"]}).condition == "call"
    only_if = to_reading({**form, "intents": ["only_if"]})
    assert only_if.condition == "other" and not only_if.wants


# An order with an explanation around it is still an order


@pytest.mark.parametrize(
    "yes",
    [
        "alright yes book it. my roommate will take it if i m out",
        "ok fine il keep exact 399 ready",
        "haan bhai, kar do confirm. main ghar pe hi hu",
        "हाँ भई",
        "ஆமாங்க, வரச் சொல்லுங்க. சில்லறை நானே மாத்தி வெச்சுக்கறேன்.",
    ],
)
async def test_a_yes_may_come_with_an_explanation(talk, yes):
    ship, _, _ = await talk("tomorrow evening", yes)
    assert ship["next_attempt"] == {"date": "2026-12-23", "slot": "evening"}


@pytest.mark.parametrize(
    "no_yes",
    [
        "yes book it. but only if my brother is home",
        "yes book it. my wife will decide later",
        "yes do it. dont send that rude guy",
        "haan kar do. pehle mummy se puch lu",
        "haan, badal do",
    ],
)
async def test_an_explanation_can_take_a_yes_back(talk, no_yes):
    ship, _, _ = await talk("tomorrow evening", no_yes)
    assert ship["timeline"] == []


async def test_talk_about_the_lift_is_not_an_address(talk):
    lift = "kal shaam ko. building ki lift kharab hai aur main 6th floor pe hu"
    _, memory, said = await talk(lift)
    assert memory.asked == "confirm" and "pincode" not in said


async def test_ten_at_nite_is_not_a_morning(talk):
    ship, _, said = await talk("i get free only after 10 at nite. tmrw that time send", "yes")
    assert ship["timeline"] == []


async def test_nobody_in_the_unseen_conversations_is_harmed():
    """Asking once too often is fine. A booking, a return or a silence nobody wanted is not."""
    harmed = {}
    for case in json.loads(unseen.DATA.read_text()):
        now = datetime.fromisoformat(f"{case['today']}T10:00:00+05:30")
        ship, _, _ = await play({**case, "customer_turns": case["turns"]}, now)
        if what := unseen.harm(case, ship):
            harmed[case["id"]] = what
    assert not harmed
