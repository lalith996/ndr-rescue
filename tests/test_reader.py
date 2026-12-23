import tomllib
from datetime import date
from pathlib import Path

import pytest

from app.agent import text as reader
from app.agent.rules import read
from app.agent.slots import nearest, problem

TODAY, WED, THU, FRI = (date(2026, 12, d) for d in (22, 23, 24, 25))


@pytest.fixture
def hear(clock):
    return lambda text, asked="opening": read(text, asked, clock())[0]


@pytest.mark.parametrize(
    "text, day, slot",
    [
        ("tomorrow evening please", WED, "evening"),
        ("Kal nahi, parso subah bhejo", THU, "morning"),
        ("kal phone band tha, parso shaam ko aana", THU, "evening"),
        ("Main kal bahar hoon. Friday dopahar theek hai", FRI, "afternoon"),
        ("परसों सुबह 9 बजे", THU, "morning"),
        ("நாளை மறுநாள் மாலை வாருங்கள்", THU, "evening"),
        ("24 dec after 6 pm", THU, "evening"),
        ("good morning, send it tomorrow afternoon", WED, "afternoon"),
        ("not in the morning, come in the evening tomorrow", WED, "evening"),
        ("in 3 days, afternoon", FRI, "afternoon"),
    ],
)
def test_day_and_slot(hear, text, day, slot):
    r = hear(text)
    assert (r.day, r.slot) == (day, slot)


@pytest.mark.parametrize(
    "text",
    ["STOP", "stop.", "please stop", "message mat bhejo", "मैसेज मत भेजो", "Unsubscribe me",
     "மெசேஜ் அனுப்பாதீங்க", "enakku inimel msg anuppa vendam"],
)  # fmt: skip
def test_opt_out(hear, text):
    assert hear(text).opt_out


@pytest.mark.parametrize(
    "text",
    ["stop wasting my time", "near the bus stop, tomorrow evening", "don't stop the delivery",
     "baar baar message kyun", "परेशान मत करो"],
)  # fmt: skip
def test_not_an_opt_out(hear, text):
    assert not hear(text).opt_out


def test_do_not_cancel_is_not_a_refusal(hear):
    assert "refuse" not in hear("cancel mat karo, mujhe chahiye").wants
    assert "refuse" not in hear("please don't cancel it").wants
    assert "refuse" in hear("cancel karo").wants


def test_bewakoof_is_a_brand_here(hear):
    assert not hear("mera Bewakoof order kal bhejo").abuse


def test_address_is_split_from_the_rest_of_the_message(hear):
    r = hear("Kal shaam ko bhej do. Flat 302, Shanti Apartments, near bus stop, 400021", "address")
    assert r.address == {
        "line1": "Flat 302, Shanti Apartments",
        "landmark": "bus stop",
        "pincode": "400021",
    }
    assert (r.day, r.slot) == (WED, "evening")


def test_masked_copy_has_no_private_data(clock):
    text = "I am at Flat 302, Shanti Apartments, near SBI ATM, 400021. Call 98765 43210 tomorrow"
    _, masked = read(text, "address", clock())
    for private in ("302", "Shanti", "SBI", "400021", "98765", "43210"):
        assert private not in masked
    assert "tomorrow" in masked


def test_sunday_and_far_dates_move_to_the_nearest_open_day(clock):
    saturday = clock().replace(day=26)
    sunday = date(2026, 12, 27)
    assert problem(sunday, "morning", saturday) == "sunday"
    assert nearest(sunday, "morning", saturday) == date(2026, 12, 28)
    assert problem(date(2026, 12, 30), "evening", clock()) == "too_far"
    assert nearest(date(2026, 12, 30), "evening", clock()) == FRI


def test_every_phrase_is_listed_once():
    groups = tomllib.loads(Path(reader.__file__).with_name("phrases.toml").read_text())
    for name, words in groups.items():
        listed = [reader.spell(" ".join(w.split())) for w in words.split(",") if w.strip()]
        assert sorted(listed) == sorted(set(listed)), name
