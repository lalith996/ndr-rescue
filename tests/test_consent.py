"""Nothing is written without a clear yes, and STOP is neither missed nor imagined.

Most of these messages come from a review where someone played awkward customers against the
agent. Each one used to cause a wrong booking, a wrong return or a wrong opt-out.
"""

import pytest

from app.agent.rules import read
from evals.samples import play


@pytest.fixture
def talk(clock):
    async def run(reason, *turns, language="en"):
        sample = {"reason_code": reason, "language": language, "customer_turns": list(turns)}
        return await play(sample, clock())

    return run


@pytest.mark.parametrize(
    "answer",
    [
        "yes", "Yes please", "ok thanks", "haan ji", "haan bhej do", "kal shaam theek hai", "👍",
        "yes, that's correct. Please book it", "हाँ, सही है", "जी हाँ, भेज दीजिए", "ஆமா சரி",
        "சரிங்க, அனுப்புங்க", "seri anuppunga", "Yes. Please call me before coming.",
        "ok I will be home", "haan bhej do na", "yes, no problem", "theek hai, koi dikkat nahi",
        "yes tomorrow evening works for me, thank you so much!",
    ],
)  # fmt: skip
async def test_a_clear_yes_books(talk, answer):
    ship, _, said = await talk("CUSTOMER_NOT_REACHABLE", "tomorrow evening", answer)
    assert ship["next_attempt"] == {"date": "2026-12-23", "slot": "evening"}, said[-1]


NOT_A_YES = [
    # unsure, or not now
    "not sure, let me check with my wife", "dont book it yet", "right now I am driving",
    "abhi confirm mat karo", "ठीक है सोचकर बताता हूँ", "seri pannadheenga", "ok wait",
    "haan ruko zara", "dont come tomorrow evening",
    # a question
    "is that ok for you?", "are you coming before 8?", "kal shaam ko kyu", "haan kya",
    # a price or another condition
    "300 mein de do to le lunga", "ok but I will pay only 300", "हाँ लेकिन 100 रुपये कम",
    "சரி, ஆனால் 100 ரூபாய் குறைக்கணும்", "Yes, provided delivery is free", "yes but free",
    "Haan bhejo par 100 kam lena", "haan ok, voucher de dena", "yes money back",
    "ஆம், இழப்பீடு வேண்டும்", "Yes, and you owe me for the wasted day", "ok if you give 10% off",
]  # fmt: skip


@pytest.mark.parametrize("answer", NOT_A_YES)
async def test_anything_less_than_a_clear_yes_writes_nothing(talk, answer):
    ship, _, said = await talk("CUSTOMER_NOT_REACHABLE", "tomorrow evening", answer)
    assert ship["timeline"] == [], said[-1]


@pytest.mark.parametrize(
    "answer",
    [
        "don't send it back", "wapas kyu", "ok, but give me 200 rupees for trouble",
        "sure if money back", "wapas mat bhejo", "nahi rehne do", "yes, if you refund me",
        "ok but no, wait", "yes but give me 10% off",
    ],
)  # fmt: skip
async def test_a_parcel_is_not_returned_without_a_clear_yes(talk, answer):
    ship, _, said = await talk("CUSTOMER_REFUSED", "I don't want it", answer)
    assert ship["timeline"] == [], said[-1]
    ship, _, said = await talk(
        "CUSTOMER_NOT_REACHABLE", "tomorrow evening", "yes", "cancel it", answer
    )
    assert ship["status"] == "REATTEMPT_SCHEDULED", said[-1]


@pytest.mark.parametrize("answer", ["yes", "haan wapas kar do", "nahi chahiye", "ok return it"])
async def test_a_clear_yes_returns_the_parcel(talk, answer):
    ship, _, said = await talk("CUSTOMER_REFUSED", "I don't want it", answer)
    assert ship["status"] == "RTO_CONFIRMED", said[-1]


@pytest.mark.parametrize("answer", ["is it safe to pay on the link", "ஆன்லைன் பயமா இருக்கு"])
async def test_a_worry_about_paying_online_is_not_a_yes(talk, answer):
    ship, _, said = await talk("COD_NOT_READY", "I will pay online", answer)
    assert ship["timeline"] == [], said[-1]


async def test_a_price_condition_gets_a_straight_answer(talk):
    for answer in ("300 mein de do to le lunga", "yes money back", "हाँ लेकिन 100 रुपये कम"):
        _, _, said = await talk("CUSTOMER_NOT_REACHABLE", "tomorrow evening", answer)
        assert "discount" in said[-1][1].lower() or "छूट" in said[-1][1]


STOP = [
    "STOP", "stop.", "please stop", "STOP 👍", "stop🙏", "Stop pls 🙏🙏", "yes stop", "stop yes",
    "No. Stop.", "Stop thank you", "STOP thanks", "STOPP", "stop yar", "i said stop", "ＳＴＯＰ",
    "S.T.O.P", "Unsubscribe me", "no messages please", "message mat bhejo", "मैसेज मत भेजो",
    "I don't want to hear from you again", "aage se message nahi aana chahiye", "நிறுத்து",
    "மெசேஜ் அனுப்பாதீங்க", "enakku inimel msg anuppa vendam", "stop messaging me",
    "please do not send me any more messages", "band karo ye message", "मैसेज बंद करो", "स्टॉप",
    "don't text me again", "I want you to stop messaging me", "whatsapp mat karo mujhe",
]  # fmt: skip


@pytest.mark.parametrize("asked", ["opening", "confirm", "landmark", "address"])
@pytest.mark.parametrize("text", STOP)
def test_stop_is_heard(clock, text, asked):
    assert read(text, asked, clock())[0].opt_out


NOT_STOP = [
    "phone band tha isliye message nahi dekha kal shaam bhej do",
    "mera phone band tha message nahi aaya, kal shaam bhej do",
    "never got your message. come tomorrow evening",
    "I never got any message or call. Please come tomorrow evening",
    "I got your message don't cancel my order", "aapka msg abhi dekha please return mat karo",
    "Phone band tha isliye message nahi dekha, kal bhej do", "call mat karo bas message karo",
    "फोन बंद था मैसेज नहीं देखा कल भेज दीजिए", "போன் பண்ணாதீங்க மெசேஜ் பண்ணுங்க",
    "மெசேஜ் பார்த்தேன் கேன்சல் பண்ணாதீங்க நாளை அனுப்புங்க",
    "I don't have whatsapp on my other phone, deliver tomorrow",
    "stop wasting my time", "near the bus stop, tomorrow evening", "don't stop the delivery",
    "stop at the gate and call", "stop the return", "பஸ் ஸ்டாப் அருகில்", "बस स्टॉप के पास",
    "baar baar message kyun", "परेशान मत करो", "message matlab samjha nahi", "bus stop",
    "tumne message nahi bheja", "msg karna mat bhoolna",
]  # fmt: skip


@pytest.mark.parametrize("asked", ["opening", "confirm", "landmark"])
@pytest.mark.parametrize("text", NOT_STOP)
def test_stop_is_not_imagined(clock, text, asked):
    assert not read(text, asked, clock())[0].opt_out


async def test_stop_beats_a_yes(talk):
    ship, _, _ = await talk("CUSTOMER_NOT_REACHABLE", "tomorrow evening", "STOP 👍")
    assert ship["opted_out"] and ship["next_attempt"] is None


async def test_stop_next_to_a_delivery_request_asks_first(talk):
    ship, _, said = await talk(
        "CUSTOMER_NOT_REACHABLE", "stop messaging me and just deliver tomorrow evening"
    )
    assert ship["timeline"] == []
    assert "STOP" in said[-1][1] and "Is that right?" in said[-1][1]


async def test_stop_at_the_landmark_question_is_not_a_landmark(talk):
    ship, _, _ = await talk("ADDRESS_ISSUE", "Flat 302, Rose Villa, 400021", "stop yar")
    assert ship["opted_out"]
