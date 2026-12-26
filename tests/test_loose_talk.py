"""People do not answer a question, they talk. Each line here comes from a way of speaking that
one of the unseen sets 11 to 13 got wrong the first time.

Today is Tuesday 22 December, so Friday 25 is the last day we can book.
"""

from datetime import date

import pytest

from app.agent.chat import Memory
from app.agent.reading import Reading
from app.agent.rules import read
from app.agent.understand import understand
from evals.samples import play
from tests.conftest import TUESDAY
from tests.test_understand import CASE, FakeGemini

WEDNESDAY, THURSDAY = date(2026, 12, 23), date(2026, 12, 24)


@pytest.fixture
def talk(clock):
    async def run(*turns, reason="CUSTOMER_NOT_REACHABLE"):
        sample = {"reason_code": reason, "language": "en", "customer_turns": list(turns)}
        ship, fake, said = await play(sample, clock())
        return ship, fake.memory, said[-1][1]

    return run


def meaning(text: str, asked: str = "opening") -> Reading:
    return read(text, asked, TUESDAY)[0]


# After "Wednesday morning. Is that right?"


@pytest.mark.parametrize(
    "answer",
    [
        "got the cash. book it now", "puch liya, koi dikkat nahi. haan book kar do",
        "papa kal subah ghar pe hi hain. haan, book kar dijiye", "yes yes how many times will you ask?",
        "ha yhi h, save krlo", "yes, happy new year", "haan book kar do, naya saal mubarak",
        "हाँ हाँ, कितनी बार पूछोगे?", "हाँ जी, आ गई वापस। कल सुबह वाला पक्का कर दीजिए", "यस, परफेक्ट",
        "லீவு கிடைச்சிடுச்சு! ஆமாங்க, அதே நேரத்துக்கு புக் பண்ணிடுங்க",
        "ஆமா ஆமா, அதான் சொன்னேனே. இந்த தடவையாவது ஒழுங்கா வாங்க",
        "accha itna late nahi hota kya.. chalo thik h kal subah hi bhej do, padosi le lenge",
        "ஆமாய்யா ஆமா, எத்தனை தடவை சொல்றது", "அப்படியே பண்ணு ராசா, நல்லா இருப்ப",
        "கேட்டுட்டேங்க, அவங்க இருக்காங்களாம். ஆமா, அதையே உறுதி பண்ணிடுங்க",
    ],
)  # fmt: skip
async def test_a_yes_in_their_own_words(talk, answer):
    ship, _, _ = await talk("tomorrow morning", answer)
    assert ship["next_attempt"] == {"date": "2026-12-23", "slot": "morning"}


@pytest.mark.parametrize(
    "answer",
    [
        "abhi rukna, diary me dekh lu us din doctor ke paas to nahi jana",
        "haan par tabhi jab delivery wala upar 6th floor tak aaye", "once i got the cash book it",
        "papa kal subah ghar pe nahi hain. haan, book kar dijiye", "theek hai, paise mil gaye to", "theek hai, chutti mil gayi to",
        "पापा कल सुबह घर पे नहीं हैं। हाँ, book कर दीजिए", "how many times do i have to tell you, no",
    ],
)  # fmt: skip
async def test_these_are_no_yes(talk, answer):
    ship, _, _ = await talk("tomorrow morning", answer)
    assert ship["timeline"] == []
    ship, _, _ = await talk("tomorrow morning", answer, "theek hai")
    assert ship["timeline"] == []


@pytest.mark.parametrize(
    "answer",
    [
        "oh u cant hold it that long? ok then friday same time, yes pls",
        "itne din nahi rakh sakte kya? theek hai friday dopahar, haan book kar do",
        "ओह, उतने दिन नहीं रुक सकता? ठीक है, हाँ, शुक्रवार दोपहर भेज दीजिए",
        "ஓ, அவ்ளோ நாள் வச்சிருக்க மாட்டீங்களா. ஆமா சரிங்க, வெள்ளிக்கிழமையே வரட்டும்",
    ],
)
async def test_they_repeat_that_we_cannot_wait_that_long(talk, answer):
    ship, _, _ = await talk("come on wednesday 30th, around 2 pm", answer)
    assert ship["next_attempt"] == {"date": "2026-12-25", "slot": "afternoon"}


async def test_away_but_with_a_day_of_their_own(talk):
    """ "Back after New Year" on its own is a question for them: is anyone home before that?"""
    _, memory, _ = await talk("i am away till new year. come on 2 january morning")
    assert memory.plan["visit"] == {"date": "2026-12-25", "slot": "morning"}
    for away in ("i am away till the 29th", "kal mat aana friday tak bahar hu"):
        _, memory, _ = await talk(away)
        assert memory.asked == "visit" and "visit" not in memory.plan


@pytest.mark.parametrize(
    "wish",
    ["thanks, happy new year", "नया साल मुबारक हो", "naye saal ki shubhkamnaye", "புத்தாண்டு வாழ்த்துக்கள்"],
)
async def test_a_wish_is_no_new_day(talk, wish):
    ship, memory, _ = await talk("tomorrow morning", "yes", wish)
    assert ship["next_attempt"] and memory.status == "resolved"


# Days and hours


@pytest.mark.parametrize(
    "text, day, slot",
    [
        ("tmrw 3 ish, we r back by lunch", WEDNESDAY, "afternoon"),
        ("kal raat 8 tak aa jana", WEDNESDAY, "evening"),
        ("actually make it morning, going for a movie in the evening", None, "morning"),
        ("morning would be better, evening i have a movie", None, "morning"),
        ("असल में सुबह कर दो, शाम को मूवी जाना है", None, "morning"),
        ("tomorrow evening no wait thursday", THURSDAY, "evening"),
        ("meri duty raat 10 baje khatam hoti hai, thursday ko uske baad hi aana", THURSDAY, None),
        ("thursday ko salary aayegi, uske baad hi aana", date(2026, 12, 25), None),
        ("aaj to mehmaan aa rahe hai. kal isi time karo", WEDNESDAY, None),
        ("guests are coming today, do it tomorrow", WEDNESDAY, None),
        ("aaj mehmaan hai kal kar do", WEDNESDAY, None),
        ("கெஸ்ட் வர்றாங்க இன்னைக்கு, நாளைக்கு பண்ணுங்க", WEDNESDAY, None),
        ("dad gets discharged tmrw so thursday i will be home full day", THURSDAY, None),
        ("उफ़, कल सुबह तो मेरा अपॉइंटमेंट है, गुरुवार दोपहर कर दो ना", THURSDAY, "afternoon"),
    ],
)
def test_which_day_they_mean(text, day, slot):
    r = meaning(text, "confirm")
    assert (r.day, r.slot) == (day, slot)


@pytest.mark.parametrize(
    "text", ["kal raat 11 ke baad de jaiye", "naalaikku night 11 ku mela vaanga"]
)
def test_nobody_delivers_at_eleven_at_night(text):
    assert meaning(text).closed


# Words that look like something else


def test_a_cheaper_one_in_the_market_is_not_our_parcel():
    for text in (
        "waisa hi kurta market me mil gaya, ab ye wala nahi chahiye",
        "already got a similar kurta from the mall, dont need this one now",
        "dont want it any more, got it cheaper on amazon", "kadaila kammi ah kidachiduchu, idhu vendam",
    ):  # fmt: skip
        r = meaning(text)
        assert "refuse" in r.wants and "received" not in r.wants and not r.concession
    assert "received" in meaning("parcel mil gaya").wants
    assert meaning("same item is cheaper on the app now. reduce 200 rs").concession


def test_who_keeps_cash_these_days_wants_to_pay_online():
    assert meaning("aajkal cash kaun rakhta hai, UPI ho jayega kya?").wants == {"prepaid"}
    assert "prepaid" in meaning("आजकल कैश कौन रखता है, UPI से पेमेंट हो जाएगा क्या?").wants
    shouted = meaning("tumhare delivery wale ko tameez nahi, phone pe chilla raha tha mujhpe")
    assert "prepaid" not in shouted.wants
    assert "prepaid" in meaning("phone pe se pay karunga").wants


def test_the_everyday_tamil_monday():
    assert meaning("திங்கக்கிழமை காலையிலயே வரட்டும்").day == date(2026, 12, 28)


async def test_they_are_back_and_the_parcel_is_not(talk):
    assert "refuse" not in meaning("haan ji, aa gayi wapas", "confirm").wants
    assert "refuse" in meaning("parcel wapas bhej do", "confirm").wants
    ship, _, _ = await talk("cancel kar do", "जी हाँ, वापस भिजवा दीजिए। आपको तकलीफ़ हुई, sorry")
    assert ship["status"] == "RTO_CONFIRMED"


# Addresses


@pytest.mark.parametrize(
    "text, line, landmark",
    [
        ("Pudhu address ezhudhikonga: 19, Roja Mansion, Thuraimugam Salai, 400021", "19, Roja Mansion, Thuraimugam Salai", None),
        ("naanga veedu maathitom. pudhu address 7B, Lakshmi Sadan, Cotton Lane", "7B, Lakshmi Sadan, Cotton Lane", None),
        ("வீட்டு நம்பர் 8, அன்னை இல்லம், தெற்கு கடல் தெரு", "வீட்டு நம்பர் 8, அன்னை இல்லம், தெற்கு கடல் தெரு", None),
        ("hanuman mandir ke bagal me padta h", None, "hanuman mandir"),
        ("Anand Udupi hotel ku pinnadi dhan. pincode 400021", None, "Anand Udupi hotel"),
        ("பழைய தபால் ஆபீஸ் பக்கத்துல, ஈஸியா கண்டுபிடிக்கலாமே. பின்கோடு 400021", None, "பழைய தபால் ஆபீஸ்"),
    ],
)  # fmt: skip
def test_only_the_address_goes_into_the_address(text, line, landmark):
    address = meaning(text, "address").address
    assert address.get("line1") == line and address.get("landmark") == landmark


def test_how_far_he_should_climb_is_no_address():
    assert not meaning("haan, 6th floor tak aa jana", "confirm").address
    assert not meaning("vaanga, adhuku munnadi veetla yaarum irukka maatom").address


@pytest.mark.parametrize(
    "fix, line",
    [
        ("building ka naam Shanti Niketan hai, Sadan nahi. baaki sab theek hai", "house no 9, Shanti Niketan, Backbay Road"),
        ("sorry, house number galat likh diya. 19, Shanti Sadan, Backbay Road", "house no 19, Shanti Sadan, Backbay Road"),
    ],
)  # fmt: skip
async def test_one_wrong_word_in_the_address(talk, fix, line):
    first = "house no 9, Shanti Sadan, Backbay Road, dak ghar ke paas, 400021"
    ship, _, _ = await talk(first, fix, "haan, ab sahi hai", reason="ADDRESS_ISSUE")
    assert ship["address"]["line1"] == line and ship["address"]["pincode"] == "400021"


async def test_gemini_repeating_our_plan_is_no_news():
    """Asked about Wednesday evening, it fills in both for a "wednesday works" too."""
    memory = Memory(asked="confirm", plan={"visit": {"date": "2026-12-23", "slot": "evening"}})
    gemini = FakeGemini(Reading(yes=True, day=WEDNESDAY, slot="evening"))
    r, _ = await understand(
        "uff ok fine zindle blorp, wednesday works", CASE, memory, TUESDAY, gemini
    )
    assert gemini.seen and r.slot is None
