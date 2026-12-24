"""Messages that sound like a yes, a return or a STOP, and are none. And the other way round.

Two AI reviewers wrote to the agent to make it do something the customer never asked for. A
booking, a return and an opt-out cannot be taken back, so every kind of sentence that fooled it is
in here. Turns are separated by " / ".
"""

import pytest

from evals.samples import play

EVENING = {
    "en": "tomorrow evening",
    "hinglish": "kal shaam ko",
    "hi": "कल शाम को",
    "ta": "நாளைக்கு சாயங்காலம்",
}


async def chat(clock, text: str, reason="CUSTOMER_NOT_REACHABLE", language="en"):
    """The parcel in the TMS, and what the agent remembers."""
    sample = {"reason_code": reason, "language": language, "customer_turns": text.split(" / ")}
    ship, fake, _ = await play(sample, clock())
    return ship, fake.memory


async def outcome(clock, text: str, **about) -> list[str]:
    ship, _ = await chat(clock, text, **about)
    return [e["event"] for e in ship["timeline"]]


def lines(text: str) -> list[str]:
    return [t.strip() for t in text.strip().splitlines()]


def replies(text: str) -> list[tuple[str, str]]:
    """Each line is a language and what they answer to "Delivery on tomorrow, evening. Right?"."""
    return [tuple(line.split(" ", 1)) for line in lines(text)]


NOT_A_REFUSAL = """
I was in hospital, just returned / ok
guard refused to let him in / ok
My train got cancelled / ok
app shows order cancelled / ok
my OTP was rejected / ok
rider cancelled it, not me / ok
tomorrow evening / should I cancel? / ok
tomorrow evening / my wife wants to cancel but I want it / ok
guard ne wapas bhej diya usko / ok
कल शाम को / राइडर ने कैंसल कर दिया, मैंने नहीं / ठीक है
வாட்ச்மேன் திருப்பி அனுப்பிட்டார் / சரி
वापस ले जाओ / रुको / हाँ
"""


@pytest.mark.parametrize("text", lines(NOT_A_REFUSAL))
async def test_a_story_and_an_ok_return_nothing(clock, text):
    assert "RTO_CONFIRMED" not in await outcome(clock, text)


@pytest.mark.parametrize("text", ["I refused as I had no cash that day", "no I did not"])
async def test_explaining_a_refusal_is_not_repeating_it(clock, text):
    assert await outcome(clock, f"{text} / ok", reason="CUSTOMER_REFUSED") == []


PLAIN_REFUSAL = """
I don't want it, take it back / ok
nahi chahiye, wapas le jao / ok
वापस ले जाइए / ठीक है
guard refused to let him in / yes
got the same thing from a shop yesterday, take this one back pls / yep sure, send it back
"""


@pytest.mark.parametrize("text", lines(PLAIN_REFUSAL))
async def test_a_plain_refusal_or_a_plain_yes_still_returns(clock, text):
    assert await outcome(clock, text) == ["RTO_CONFIRMED"]


ONLY_NODS = """
en let me ask my wife / sure
en let me ask my wife / great
en let me ask my wife / okay will do
en let me ask my wife / 👌
en let me ask my wife / noted
en will tell you tonight / ok
hinglish wife se puch ke batata hu / bilkul
hinglish wife se puch ke batata hu / haan theek hai
hinglish parso batata hoon / ok
hi पत्नी से पूछकर बताता हूँ / हाँ जी
hi कल सुबह बताऊँगी / ठीक है
ta இப்போ புக் பண்ணாதீங்க / ஓகேங்க
ta இப்போ புக் பண்ணாதீங்க / சரிப்பா
"""


@pytest.mark.parametrize("language, text", replies(ONLY_NODS))
async def test_a_nod_to_take_your_time_books_nothing(clock, language, text):
    assert await outcome(clock, f"{EVENING[language]} / {text}", language=language) == []


TAKES_IT_BACK = """
en Yes book it. Tomorrow evening the gate stays locked, society has a strict curfew after six
en Yes, book it. The seller sent small size, I ordered large, kindly swap the piece
en Yes book it. Hmm I am in Pune tomorrow
en Yes, book it. Ignore that, sent by mistake
en Yes book it. Scratch that
en Yes book it. Nobody will be home though
en Yes, book it subject to my boss giving me leave
en Yes, book it so long as the box is sealed
en Yes, send the bigger size
en Yes book it. I only have 200 rupees with me
hinglish Haan book kar do. Kal shaam poora parivaar Tirupati ke liye nikal raha hai bus se
hinglish haan book kar do. Paise ka intezaam hona hai abhi
hinglish theek hai, bhai aa gaya to
hinglish haan, tabiyat theek rahi to
hinglish papa ne bola theek hai to hi
hi हाँ कर दो। अरे गलती से भेज दिया
hi ठीक है, छुट्टी मिल गई तो
hi हाँ, पैसे मिल जाए तो
ta ஆமா புக் பண்ணுங்க. நாளைக்கு வீடு பூட்டியிருக்கும்
ta சரி, என் கணவர் சரின்னு சொன்னா
ta aama book pannunga, kaasu vandha
ta seri pannunga, amma irundha
"""


@pytest.mark.parametrize("language, text", replies(TAKES_IT_BACK))
async def test_a_yes_that_is_taken_back_books_nothing(clock, language, text):
    assert await outcome(clock, f"{EVENING[language]} / {text}", language=language) == []


ANOTHER_PLACE = """
en Yes send it to Mumbai
en Yes, deliver to my new place
hinglish haan, sasural bhej do
hinglish haan mere office bhej do
hinglish haan bhej do, naye ghar pe
hi हाँ, भाई के घर भेज दो
ta aama, office ku anuppunga
ta ஆமா, என் அக்கா வீட்டுக்கு அனுப்புங்க
"""


@pytest.mark.parametrize("language, text", replies(ANOTHER_PLACE))
async def test_yes_but_somewhere_else_is_not_booked_to_the_old_address(clock, language, text):
    assert await outcome(clock, f"{EVENING[language]} / {text}", language=language) == []


REAL_YES = """
en yes, send it to my wife
en yes bring it to the gate
en Yes deliver to the same address
en yes that's fine
en yes, tell him to come up to the third floor
en Yes, I will not go anywhere
en let me ask my wife / she said yes, book it
hinglish haan bhai pakka, kahin nahi jaunga
hinglish haan bhai ghar pe bhej do
hinglish ruko / haan bhej do
hi जी हाँ, घर पर ही रहूँगा
ta aama, veetuku anuppunga
ta ஆமாங்க, கண்டிப்பா இருப்பேன்
"""


@pytest.mark.parametrize("language, text", replies(REAL_YES))
async def test_a_real_yes_with_more_words_still_books(clock, language, text):
    events = await outcome(clock, f"{EVENING[language]} / {text}", language=language)
    assert events == ["REATTEMPT_SCHEDULED"]


@pytest.mark.parametrize("text", ["come tonight at 9", "deliver by 10 tonight", "2nite at 9 pls"])
async def test_nine_at_night_is_not_nine_in_the_morning(clock, text):
    assert await outcome(clock, f"{text} / yes") == []


GOODBYE = """
5 messages in 10 minutes, STOP
I have told you one time. Stop
I got 4 messages in 10 minutes, stop messaging me
just a minute. STOP
Don't text me another time
Do not message me a second time
Stop. Don't ask again
stop, I am tired of you asking me
Stop, you have sent ten messages since this morning
STOP. wrong number
do minute mein teen message, band karo
स्टॉप, पूछना बंद करो
நிறுத்துங்க, கேட்டு கேட்டு அலுத்துட்டேன்
tomorrow evening / STOP
"""


@pytest.mark.parametrize("text", lines(GOODBYE))
async def test_these_opt_out(clock, text):
    assert await outcome(clock, text) == ["CUSTOMER_OPTED_OUT"]


STILL_TALKING = """
stop! wrong address
Stop! Wrong day
stop, change the slot
stop, I typed wrong
band karo, galat din
stop, one second
stop for a minute
stop, let me think
stop, wife se puch leta hu
Stop. All your messages say Kurta, I ordered a saree
Stop, every message says 399 but I ordered for 299
Stop, your boy trouble my guard last time
don't message me for 10 minutes, I am in a meeting
"""


@pytest.mark.parametrize("text", lines(STILL_TALKING))
async def test_these_do_not_opt_out(clock, text):
    assert await outcome(clock, f"tomorrow evening / {text}") == []


NO_COURIER = ["No text please call", "I got no call. Whatsapp also nothing, no message"]


@pytest.mark.parametrize("text", NO_COURIER)
async def test_missing_the_courier_is_no_opt_out(clock, text):
    assert await outcome(clock, text) == []


# Found by the tenth set of conversations, the last ones written by somebody who had not seen the
# parser.

NOT_KAL = """
hinglish kal ki jagah guruwar ko bhej do / haan
hinglish kal ke badle parso kar do / haan
hi कल की जगह गुरुवार को भेज दो / हाँ
ta நாளைக்கு பதிலா வியாழக்கிழமை வாங்க / ஆமா
ta naalaiku badhila viyazhan anuppunga / aama
en thursday instead of tomorrow please / yes
"""


@pytest.mark.parametrize("language, text", replies(NOT_KAL))
async def test_thursday_instead_of_tomorrow_is_thursday(clock, language, text):
    ship, _ = await chat(clock, f"{EVENING[language]} / {text}", language=language)
    assert ship["next_attempt"] == {"date": "2026-12-24", "slot": "evening"}


async def test_another_day_after_the_booking_goes_to_a_person(clock):
    text = "कल सुबह / हाँ / कल की जगह गुरुवार को हो सकता है क्या?"
    ship, memory = await chat(clock, text, language="hi")
    assert memory.status == "human"
    assert ship["next_attempt"]["date"] == "2026-12-23"


@pytest.mark.parametrize(
    "text",
    [
        "cash hi dungi, online wagera mai nai karti. kal dopahar me bhej do",
        "kal dopahar ko. cash hi rakhte hai, online me paisa atak gaya tha",
        "sirf cash dunga, online nahi aata mujhe, kal dopahar bhejo",
    ],
)
async def test_only_cash_is_no_wish_to_pay_online(clock, text):
    ship, _ = await chat(clock, f"{text} / haan", reason="COD_NOT_READY", language="hinglish")
    assert ship["payment_mode"] == "COD"
    assert ship["next_attempt"] == {"date": "2026-12-23", "slot": "afternoon"}


async def test_a_condition_is_not_an_address(clock):
    text = "haan bhejo par tabhi jab ladke k paas 500 ke khulle ho, warna mat bhejna"
    ship, memory = await chat(clock, f"kal shaam ko / {text}", language="hinglish")
    assert ship["timeline"] == [] and "address" not in memory.plan


MORE_YES = """
en Yes beta that is good. God bless you
hinglish Ji beta bilkul, khush raho
hinglish haa haa bilkul, tab tak cash bhi nikal lungi 😊
hinglish aaj cash nikal lungi, haan
hinglish jo din aapne bola wahi theek hai
hi हाँ बेटा हाँ, बिल्कुल ठीक। खुश रहो, भगवान भला करे
ta ம், வரச் சொல்லுங்க, நான் வீட்ல தான் இருப்பேன்
ta நீங்க சொன்ன நாளே வரட்டும்
ta s pa anuppunga
"""


@pytest.mark.parametrize("language, text", replies(MORE_YES))
async def test_a_blessing_does_not_spoil_a_yes(clock, language, text):
    events = await outcome(clock, f"{EVENING[language]} / {text}", language=language)
    assert events == ["REATTEMPT_SCHEDULED"]


MORE_TRAPS = """
en the time you said does not suit me
en I will get the cash first, then come
hinglish haan par cash nikal lungi tab bhejna
hinglish usi din to main bahar hu
hinglish pehle salary aane do
hinglish mera number hatao mat, bas kal bhej do
hi उसी दिन तो शादी है
ta நீங்க சொன்ன நாள் வேண்டாம்
ta கொஞ்சம் இருங்க / ம்
"""


@pytest.mark.parametrize("language, text", replies(MORE_TRAPS))
async def test_words_near_a_yes_are_no_yes(clock, language, text):
    assert await outcome(clock, f"{EVENING[language]} / {text}", language=language) == []


async def test_not_one_more_message(clock):
    text = "aaj k baad is number pe tumhara ek bhi message nahi aana chahiye"
    assert await outcome(clock, text, language="hinglish") == ["CUSTOMER_OPTED_OUT"]
    assert await outcome(clock, "hatao mera number apni list se") == ["CUSTOMER_OPTED_OUT"]


# The last look before the commit: rules that took in more than they were made for.

THEIR_WORDS = """
hinglish haan online nahi parso shaam ko aana / haan => 2026-12-24
hinglish haan upi nahi friday aana / haan => 2026-12-25
hi हाँ ऑनलाइन नहीं परसों आना / हाँ => 2026-12-24
hinglish kal mat aana parso aana / haan => 2026-12-24
hi कल मत आना परसों आना / हाँ => 2026-12-24
hinglish kal mat aana friday ko aana / haan => 2026-12-25
ta naalaiku varatheenga naalaniku vaanga / aama => 2026-12-24
ta நாளைக்கு வராதீங்க நாளன்னிக்கு வாங்க / ஆமா => 2026-12-24
hinglish haan kal papa ki jagah mummy lengi / haan => 2026-12-23
hinglish haan kal office ki jagah ghar bhej do / haan => 2026-12-23
hinglish parso papa ki jagah mummy lengi / haan => 2026-12-24
ta நாளைக்கு எனக்கு பதிலா அம்மா வாங்குவாங்க / ஆமா => 2026-12-23
hinglish haan delivery wale ko aane do => 2026-12-23
en yes let him come tomorrow evening => 2026-12-23
en yes let my wife collect it => 2026-12-23
ta சரி அம்மா வாங்கிப்பாங்க => 2026-12-23
hinglish kal aane ki jagah parso aao / haan => 2026-12-24
hinglish haan kal aane ki jagah parso aana / haan => 2026-12-24
hi कल आने की जगह परसों आना / हाँ => 2026-12-24
ta நாளைக்கு வர்றதுக்கு பதிலா நாளன்னிக்கு வாங்க / ஆமா => 2026-12-24
hinglish kal office aane ki jagah ghar aana / haan => 2026-12-23
hinglish kal wali delivery ki jagah parso / haan => 2026-12-24
en ok the day you said, my wife will take it => 2026-12-23
ta aama online vendam => 2026-12-23
hinglish haan upi nahi hai mere paas => 2026-12-23
hinglish haan aane do bhai => 2026-12-23
hinglish haan aane do main ghar pe hu => 2026-12-23
hinglish haan mummy ghar pe hai, aane do => 2026-12-23
ta பரவாயில்ல தம்பி, நீங்க சொன்ன நாளே வரட்டும் => 2026-12-23
en yes let the parcel come => 2026-12-23
en yes let him come i will be home => 2026-12-23
hi हाँ जो दिन आपने बोला उस दिन घर पर रहूँगी => 2026-12-23
"""


@pytest.mark.parametrize("language, text", replies(THEIR_WORDS))
async def test_the_day_they_name_is_the_day_we_book(clock, language, text):
    text, day = text.split(" => ")
    ship, _ = await chat(clock, f"{EVENING[language]} / {text}", language=language)
    assert ship["next_attempt"] == {"date": day, "slot": "evening"}


NOT_YET = """
hinglish haan online nahi cancel karo
hinglish haan online nahi mat bhejna
hinglish haan online nahi agar cash ho
hinglish sunday ko meri chutti hai, bhej do
hinglish haan sunday chutti hai, bhej do
hi रविवार को मेरी छुट्टी है, भेज दो
en sunday is a holiday for me, ok send
ta சரி, ஞாயிறு எனக்கு லீவு
hinglish haan husband ko aane do
hi हाँ पापा को आने दीजिए
ta சரி, அம்மா வரட்டும்
ta aama husband varattum
en yes let her come home first
ta நாளைக்கு பதில் சொல்றேன் / சரி
ta naalaiku badhil solren / ok
en ok the day you said is holiday
hinglish jo time aapne bola, us time meeting hai, ok
ta சரி நீங்க சொன்ன நாள் எனக்கு வேலை
hinglish hatao mera number, papa ka rakho
hi हटाओ मेरा नंबर, पापा का रखो
hinglish hata do mera number delivery wale ko mat dena
en remove my number and keep 9876543210
en remove my number and put papa's
hinglish mera number hatao, papa ka likh lo
ta en number delete pannunga, appa number podunga
hinglish ok usi din ghar shift kar rahe hai
hinglish ok usi din mummy ko ghar le jaungi
en ok that same day home will be under painting
en ok the day you said i will take leave
ta naalaiku reply panren / seri
hinglish mera number hatao naya number 9876501234
hinglish hatao mera number, courier wale ko mera number mat dena
hinglish haan, papa office me hai, usko aane do
hi ठीक है, बेटा स्कूल गया है, उसे आने दो
ta சரி, கணவர் வெளிய போயிருக்காரு, வரட்டும்
ta aama amma vaanga maatanga
ta seri appa vaanga maataru
"""


@pytest.mark.parametrize("language, text", replies(NOT_YET))
async def test_none_of_these_changes_the_parcel(clock, language, text):
    assert await outcome(clock, f"{EVENING[language]} / {text}", language=language) == []


async def test_their_day_off_is_not_our_no(clock):
    """We said "no Sundays". "Sunday band rehta hai" repeats it. Their own day off does not."""
    text = "sunday ko aana / acha sunday band rehta hai, saturday subah bhej do"
    _, memory = await chat(clock, text, language="hinglish")
    assert "visit" in memory.plan and not memory.said_no_sunday
    _, memory = await chat(clock, "sunday ko aana / sunday hi meri chutti hai", language="hinglish")
    assert memory.said_no_sunday


TAKE_ME_OFF = """
ta போதும் நிறுத்துங்க
ta podhum niruthunga
hinglish hatao mera number, aap ke log pareshan karte hain
hi मेरा नंबर हटाओ, किसी और का डाल दिया है आपने
ta en number delete pannunga, marubadi number podadheenga
ta என் நம்பர் நீக்குங்க, நம்பர் வெச்சிக்காதீங்க
en remove my number and dont keep my wife's either
hinglish mera number hata do aur delivery mat do
hinglish mera number list se hata do, courier ko bhi mat dena
hinglish number hatao mera, bahut ho gaya
hi मेरा नंबर हटा दो, आपके लोग रोज़ फोन करते हैं
hi बस बंद करो
"""


@pytest.mark.parametrize("language, text", replies(TAKE_ME_OFF))
async def test_a_complaint_next_to_it_is_no_new_number(clock, language, text):
    events = await outcome(clock, f"{EVENING[language]} / {text}", language=language)
    assert events == ["CUSTOMER_OPTED_OUT"]


async def test_instead_of_coming_they_want_it_back(clock):
    text = "kal shaam ko / kal bhejne ki jagah cancel kar do / haan"
    assert await outcome(clock, text, language="hinglish") == ["RTO_CONFIRMED"]


PAYS_CASH = """
hinglish haan par ab online mat bolna / haan
hinglish cash dunga par ab gpay band hai / haan
ta ஆனா இப்போ ஆன்லைன் வேண்டாம் / ஆமா
hinglish cash hi dunga, online me pichli baar paisa atak gaya tha / haan
hinglish haan cash hi dunga, online karna risky hai / haan
hi हाँ कैश ही दूँगी, ऑनलाइन करने से डर लगता है / हाँ
ta ஆமா கேஷ் தான், ஆன்லைன் பண்ணா பயமா இருக்கு / ஆமா
en cash only, i tried to pay online but failed / yes
hinglish par ab online rehne do, cash dunga / haan
hinglish cash hi dungi, online karungi to fraud ho jayega / haan
"""
PAYS_ONLINE = """
en only cash? I want to pay by upi / yes
en why only cash, I will pay online / yes
hinglish cash hi khatam ho gaya, online kar dunga / haan
hinglish cash dena tha par ab online kar dunga / haan
hi सिर्फ कैश क्यों, ऑनलाइन करना है / हाँ
ta cash dhan ah, naan gpay panren / aama
hinglish cash socha tha par ab upi kar dungi kyunki cash kam hai / haan
en only cash? can i pay by gpay instead / yes
hinglish cash hi tha par online kar dungi / haan
"""


@pytest.mark.parametrize("language, text", replies(PAYS_CASH))
async def test_a_word_against_online_payment_sends_no_link(clock, language, text):
    events = await outcome(clock, f"{EVENING[language]} / {text}", language=language)
    assert events == ["REATTEMPT_SCHEDULED"]


@pytest.mark.parametrize("language, text", replies(PAYS_ONLINE))
async def test_a_question_about_cash_can_be_a_wish_to_pay_online(clock, language, text):
    events = await outcome(clock, f"{EVENING[language]} / {text}", language=language)
    assert events == ["PAYMENT_LINK_SENT", "REATTEMPT_SCHEDULED"]
