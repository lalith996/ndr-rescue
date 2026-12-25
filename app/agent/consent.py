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

from app.agent.conditions import IF_NOBODY_IS_HOME, IF_TANGLISH, IF_TO
from app.agent.reading import Reading
from app.agent.refusal import did_not_order
from app.agent.text import TAMIL_DONT, WORDS, clauses, phrases

# Tamil puts the "if" into the ending: கொடுத்தா, வந்தால்.
TAMIL_IF = re.compile(r"(?<= )(?!லேட்டா )[^ |]+(?:ந்தா|த்தா|ட்டா|ச்சா|னால்)(?= )")
# "Do it" sits in the verb: "likh lo", "kar dijiye", பண்ணிடுங்க, "pannidunga".
DO_IT = re.compile(
    r"(?<= )(?:[^ |]+(?:ிடுங்க|ுடுங்க|ிக்கோங்க|ிக்குங்க|ிடுங்கள்|ுவிடுங்கள்|ுங்களேன்)|(?:பண்ணுங்க|பண்ணுங்கள்|பண்ணு|செய்யுங்கள்|செய்ங்க|போடுங்க|போடு)"
    r"|[a-z]+(?:idunga|udunga|ikonga|ikkonga)|pannunga|podunga|seiyunga"
    r"|(?:kar|likh|rakh|bhej|badal|save|book|daal|dal|laga|chadha|karwa|karva|kara|update|note|badha|switch|convert|final|fix)"
    r" (?:do|dijiye|dena|lo|lijiye|lena|karo|kariye|kar do|kardo|kar lo)|(?:aage )?badhao|kardo|k(?:a)?r ?(?:lo|do|dena|dijiye|lijiye)|kar dete h[^ ]*|karte h[^ ]*"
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
BUT = re.compile(
    r"(?<= )(?:but|only|except|first|par|lekin|magar|pehle|pahle|bas|पर|लेकिन|मगर|पहले|बस|aana|aanaal|mattum|ஆனா|ஆனால்|மட்டும்|முதல்ல)(?= )"
)
CHANGE_IT = re.compile(r"(?<= )(?:badal|badl|chang|switch|convert|update|बदल|चेंज|மாத்|மாற்|maath|maatr)")
SMALL_CHANGE = re.compile(  # changing a note, not a plan
    r"(?<= )(?:சில்லறை|chillar[a-z]*|chutta|chhutta|khulla|khulle|छुट्टा|छुट्टे|खुल्ला|खुल्ले)(?= )[^|]*"
)
FINE_NUMBERS = re.compile(  # "I will keep 399 ready", "100% sure"
    r"(?<= )(?:(?:i |il |ill )?(?:keep|have|with|rakh[a-z]*) (?:exact |the |exactly )?(?:rs |rupees )?\d{2,5}(?: (?:rs|rupees|rupaye))?"
    r"|100 ?(?:%|percent))(?= )"
)

# "Bhej do" and "send it" answer "Shall I book this?" as well as a yes does. "Mummy ko de dena" is
# a wish for later.
_SMALL = (
    r"(?:please|ji|sir|madam|bhai|bhaiya|na|yaar|it|now|abhi|ab|theek hai|जी|भाई|भैया|अब|அண்ணா|சார்|ப்ளீஸ்)"
)
GO_AHEAD = re.compile(
    rf"(?: \||  ?{_SMALL})* (?:bhej|deliver kar|bhijwa|la|de|भेज|डिलीवर कर|भिजवा|ला|दे) (?:do|dijiye|dena|दो|दीजिए|दीजिये|देना)(?: {_SMALL})*[ |]*"
    rf"|(?: {_SMALL})* (?:varattum|aane do|let him come|let them come|வரட்டும்|आने दो|bhejo|bhejdo|bhejiye|le aao|le aana|aa jao|aa jana|send|deliver|bring|anuppunga|anuppidunga|kudunga|kondu vaanga|vaanga"
    rf"|भेजो|भेजिए|ले आओ|ले आइए|आ जाओ|आ जाइए|அனுப்புங்க|அனுப்பிடுங்க|அனுப்புங்கள்|கொடுங்க|கொண்டு வாங்க|வாங்க)(?: {_SMALL})*[ |]*"
)

# "Do it", "for sure": a full answer to "Shall I book it?", if it is all they say.
TAMIL_GO_AHEAD = re.compile(r" (?:பண்ணிடுங்க|பண்ணிருங்க|கண்டிப்பா(?:க)?|நிச்சயமா(?:க)?|kandippa)(?: \|)? ")

# "Dekh liya": the checking is over. "Dekh ke batata hu" is still to come.
HAVE_ASKED = re.compile(
    r"(?<= )(?:(?:i |have |just |already )*(?:asked|checked|confirmed|spoke|talked)(?: (?:to|with|my|her|him|them|wife|husband|mom|mother|dad|father|brother|sister|family))*"
    r"|(?:puch|pooch|poochh|dekh|soch|baat kar) (?:liya|li|liye|chuka|chuki)(?: (?:hai|h))?|(?:पूछ|देख|सोच|बात कर) (?:लिया|ली|लिये|चुका|चुकी)(?: है)?"
    r"|(?:kettu|ketu|paathu|pathu|pesi)(?:tten|ten|ttaen)(?:nga)?|(?:கேட்டு|பாத்து|பார்த்து|பேசி)(?:ட்டேன்|ட்டேங்க|விட்டேன்)"
    r"|(?:kettu|ketu|கேட்டு|கேட்டுப்) (?:paa?r?then|பார்த்தேன்|பாத்தேன்))(?= )"
)

MOST_UNKNOWN = 5  # words. Longer than that is a story, not an answer.

# An explanation next to a yes is fine when it is about how they will take the parcel.
REASSURES = re.compile(
    rf"(?<= )(?:home|ghar|veetl[a-z]*|veettul[a-z]*|घर|வீட்[^ |]*|(?:will|ll|can) (?:take|receive|collect|pay|accept|get)|(?:le|ले) (?:leg|leng|lung|लेग|लेंग|लूँग|लूंग)[^ |]*"
    rf"|vaangi[a-z]*|vandhud[a-z]*|kudu(?:th|kk)[a-z]*|katti[a-z]*|irupp[a-z]*|வாங்கி[^ |]*|வந்து[^ |]*|குடுத்து[^ |]*|கொடுத்து[^ |]*|கட்டி[^ |]*|இருப்[^ |]*"
    rf"|(?:kar|de|कर|दे) (?:det[ai]|dung[ai]|denge|देत[ाी]|दूँग[ाी]|दूंग[ाी]|देंगे)|(?:cash|change|chutta|paise|paisa|money|amount|kaasu|panam|कैश|पैसे|காசு|பணம்)(?: [^ |]+)? (?:ready|rakh[a-z]*|hai|hain|de|du|dunga|dungi|denge|tayyar|taiyar|tayar|tayaar|vech[a-z]*|irukku|iruku|kudu[a-z]*|kodu[a-z]*|रख[^ |]*|है|हैं|दे[^ |]*|दूँ[^ |]*|दूं[^ |]*|तैयार|ரெடி[^ |]*|தயார்[^ |]*|இருக்கு[^ |]*|வெச்[^ |]*|வைத்[^ |]*|எடுத்து[^ |]*|குடு[^ |]*|கொடு[^ |]*)|keep[a-z]* (?:the |some )?(?:cash|money|change)|(?:have|got) (?:the |some )?(?:cash|money|change)|{phrases('call_me')}|{phrases('courier_note')})(?= )"
)
# "Tab tak cash bhi nikal lungi", "காசை இன்னைக்கே எடுத்து வெச்சிடறேன்"
WILL_HAVE_CASH = re.compile(
    r"(?<= )(?:(?:aaj|aaj hi|today|innaikke|innikke|आज|आज ही|இன்னைக்கே|இன்னிக்கே|tab tak|tabtak|till then|by then|usse pehle|அதுக்குள்ள|तब तक|उससे पहले) )?(?:(?:i|we|main|mai|hum|मैं|हम|நான்|naan) )?"
    r"(?:(?:will|ill|shall|can) (?:get|withdraw|arrange|keep|have) (?:the |some )?(?:cash|money)(?: (?:ready|today|by then|from atm|from the atm)){0,2}"
    r"|(?:cash|paise|paisa|कैश|पैसे)(?: (?:bhi|main|mai|aaj|hi|atm se|भी|मैं|आज|ही)){0,3} (?:nikal|nikaal|nikalwa|arrange kar|ready kar|ready rakh|taiyar rakh|rakh|निकाल|निकलवा|तैयार रख|रख)(?: ke rakh| kar rakh| के रख| कर रख)? ?(?:lunga|lungi|lenge|dunga|dungi|unga|ungi|enge|लूँगा|लूंगा|लूँगी|लूंगी|लेंगे|दूँगा|दूंगा|दूँगी|दूंगी|ूँगा|ूंगा|ूँगी|ूंगी)"
    r"|(?:காச|பணத்த|பண|கேஷ்)[^ |]*(?: (?:நான்|இன்னைக்கே|இன்னிக்கே|இப்பவே|ரெடியா)){0,3} (?:எடுத்து |ரெடி பண்ணி |ரெடியா )?வெ?ச்சி?[^ |]*(?:றேன்|வேன்)"
    r"|(?:kaas|panath|cash)[a-z]*(?: (?:naan|innaikke|innikke|ippave|readya)){0,3} (?:eduthu |ready panni |readya )?ve?chi?[a-z]*(?:ren|raen|ven))(?= )"
)
# "Got the cash. Book it now", "paise nikal liye": what they were waiting for has happened.
HAVE_CASH = re.compile(
    r"(?<= )(?<!if i )(?<!once i )(?<!when i )(?<!till i )(?<!until i )(?<!after i )(?:(?:got|withdrew|arranged|took out) (?:the |some |my )?(?:cash|money)(?: (?:now|ready|with me|from (?:the )?atm))*(?! back)"
    r"|(?:cash|paise|paisa|कैश|पैसे)(?: (?:bhi|atm se|भी))? (?:mil (?:gaya|gaye|gye)|aa (?:gaya|gaye)|nikal (?:liya|liye)|nikaal (?:liya|liye)|le aay[aie]|मिल (?:गया|गए|गये)|आ (?:गया|गए|गये)|निकाल (?:लिया|लिए|लिये)|ले आय[ाी])(?: (?:hai|hain|है|हैं))?(?! (?:to|toh|तो) )"
    r"|(?:kaasu|panam|cash|காசு|பணம்|கேஷ்) (?:eduthu ?t+en|eduthachu|kid[ai]chudu?chu|ready aayiduchu|vandhudu?chu|எடுத்துட்டேன்|எடுத்தாச்சு|கிடைச்சிடுச்சு|கெடச்சிடுச்சு|வந்துடுச்சு|ரெடி ஆயிடுச்சு))(?= )"
)
FAMILY = (
    r"(?:paiyan|payyan|ponnu|magan|magal|appa|amma|akka|anna|thambi|husband|wife|manaivi|kanavar|beta|bete|beti|bhai|behen|bahan|didi|bhabhi|maa|mummy|papa|mom|dad|son|daughter"
    r"|பையன்|பொண்ணு|மகன்|மகள்|அப்பா|அம்மா|அக்கா|அண்ணா|தம்பி|கணவர்|மனைவி|बेटा|बेटे|बेटी|भाई|बहन|दीदी|भाभी|माँ|मां|मम्मी|पापा|पत्नी|पति)"
)
AT_HOME = re.compile(  # and not "ghar shift kar rahe hai"
    rf"(?<= )(?:(?:my |meri |mere )?(?:i|we|he|she|they|main|mai|mein|hum|मैं|हम|naan|நான்|{FAMILY}) )?"
    r"(?:(?:will|ll|shall|am|is|are|be)(?: be)?(?: there)?(?: at)?(?: my)? home|(?:ghar|घर)(?: (?:pe|par|me|mein|main|पे|पर|में))?(?: (?:hi|ही))? (?:hu|hoon|hun|hai|hain|rah[a-z]*|hong[ai]|honge|hoga|hogi|milung[ai]|हूँ|हूं|है|हैं|रह[^ |]*|होंगे|होंगी|होगा|होगी|हूँगा|हूँगी|मिलूँग[^ |]*)"
    r"|(?:veetla|veetula|veettula|வீட்ல|வீட்டுல|வீட்டில்)(?: ?(?:dhan|dhaan|thaan|தான்|தானே))? (?:irupp[a-z]*|irukk?[a-z]*|இருப்[^ |]*|இருக்[^ |]*))(?= )"
)
NOBODY = re.compile(r"(?<= )(?:nobody|no one|no body|none of us|koi nahi|कोई नहीं|yaarum|யாரும்)(?= )")
# "Yes send it to Mumbai", "haan, sasural bhej do": yes, but not to the address we have.
_OURS = (
    r"(?:me|us|my home|our home|home|my house|our house|house|my place|my flat|my door|door|doorstep|gate|main gate|same|this|that|given|address|security|guard|watchman|reception|her|him|them|someone|anyone"
    r"|(?:my |the )?(?:wife|husband|mother|mom|father|dad|brother|sister|son|daughter|neighbou?r|flatmate|roommate|maid|family|parents)(?! (?:s )?(?:home|house|place|flat|office))s?)"
)
_PLACE_HINDI = r"(?:sasural|maayke|mayke|gaon|gaav|office|dukaan|dukan|shop|hostel|college|factory|godown|ससुराल|मायके|गाँव|गांव|ऑफिस|दफ्तर|दुकान|हॉस्टल|कॉलेज|फैक्ट्री)"
_SEND_HINDI = r"(?:bhej|bhejo|bhejdo|de|do|la|lao|pahucha|pahuncha|deliver|aa|aana|भेज|भेजो|दे|दो|ला|लाओ|पहुँचा|पहुंचा|डिलीवर|आ|आना)"
# "Yes, send the bigger size", "I only have 200 rupees with me": a yes to something we did not offer.
NOT_THE_OFFER = re.compile(
    r"(?<= )(?:(?:bigger|smaller|larger|different|other|another|bada|bade|chota|chhota|doosra|dusra|periya|chinna|vera|बड़ा|बड़े|छोटा|दूसरा|பெரிய|சின்ன|வேற) (?:size|colour|color|piece|one|wala|product|item|saiz|साइज|साइज़|रंग|पीस|वाला|சைஸ்|கலர்|பீஸ்)"
    r"|size (?:xs|s|m|l|xl|xxl|\d+)|(?:two|2|do|three|3|दो|ரெண்டு|rendu) (?:pieces?|pcs|sets?|पीस|பீஸ்)"
    r"|(?:only|just) (?:have|got) (?:rs |rupees )?\d+|(?:have|got) only (?:rs |rupees )?\d+|(?:sirf|bas|सिर्फ|सिर्फ़|बस) \d+ (?:rupaye|rupay|rupees|rs|hi|hai|रुपये|रुपए|ही|है))(?= )"
)
ELSEWHERE = re.compile(
    rf"(?<= )(?:send|deliver|ship|bring|drop|courier|come)(?: (?:it|this|that|the parcel|my parcel|the order))? to (?!(?:the )?{_OURS}(?: |$))[^ |]+(?= )"
    rf"|(?<= )(?:mere |meri |apne |hamare |मेरे |मेरी |अपने |हमारे )?{_PLACE_HINDI}(?: (?:pe|par|me|mein|ko|पे|पर|में|को))? {_SEND_HINDI}(?= )"
    r"|(?<= )(?:naye|naya|new|doosre|dusre|dusra|other|another|puraane|purane|old|pudhu|puthu|vera|नए|नये|दूसरे|पुराने|புது|வேற|பழைய) (?:ghar|address|pata|pate|house|home|place|flat|veedu|veetu[a-z]*|veettu[a-z]*|घर|पते|पता|வீடு|வீட்[^ |]*|அட்ரஸ்[^ |]*)(?= )"
    rf"|(?<= )(?!mere |apne |hamare |मेरे |अपने |हमारे )[^ |]+ (?:ke|के) (?:ghar|yahan|yaha|घर|यहाँ|यहां)(?: (?:pe|par|पे|पर))? {_SEND_HINDI}(?= )"
    r"|(?<= )(?:office|kadai|shop|hostel|college|ooru|ஆபீஸ்|ஆபிஸ்|ஆபீசு|ஆபிசு|ஆஃபீஸ்|கடை|ஹாஸ்டல்|ஊர்)[^ |]*(?: ?(?:ku|kku|la|க்கு|ல))? (?:anuppu|kudu|kodu|kondu|vaa|deliver|அனுப்ப|குடு|கொடு|கொண்டு|வா|டெலிவர்)[^ |]*(?= )"
    r"|(?<= )(?:akka|anna|thambi|thangachi|thangai|friend|amma|appa|maamiyar|maamanar|அக்கா|அண்ணா|அண்ணன்|தம்பி|தங்கச்சி|தங்கை|நண்பர்|ஃப்ரெண்ட்|அம்மா|அப்பா|மாமியார்)[^ |]* (?:veet|veed|வீட்|வீடு)[^ |]*(?: ku| kku)? (?:anuppu|kudu|kodu|deliver|அனுப்ப|குடு|கொடு|டெலிவர்)[^ |]*(?= )"
)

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

    takes_it_back = (
        IF_TO.search(t)
        or (r.lang == "ta" and IF_TANGLISH.search(t))
        or ELSEWHERE.search(when.blank(t))
        or NOT_THE_OFFER.search(t)
        or _adds_to_the_day(t, when)
        or _goes_on(when.blank(t), asked)
    )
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
        or takes_it_back
        or (YES_BUT.search(t) and not WORDS.courier_note.search(t))
        or re.search(r"\d\d", left)
    )
    unknown = left.replace("|", " ").split()
    if not r.doubt and not r.no and unknown and _agrees_twice(t, unknown, asked, bool(when.spans)):
        r.yes = r.clear = True
    else:
        r.clear = not r.doubt and not unknown
    said_it = _ends_with_a_yes(r, t, when, questions) or _opens_with_a_yes(r, t, when)
    if asked == "confirm" and not r.clear and said_it and not takes_it_back:
        r.yes, r.clear, r.no, r.question = True, True, False, False
    # A yes with words we do not know. Gemini may read those.
    r.half_yes = bool(
        asked == "confirm"
        and r.yes
        and not (r.clear or r.no or r.doubt or WORDS.takes_back.search(HAVE_ASKED.sub(" ", t)))
    )


def _ends_with_a_yes(r: Reading, t: str, when, questions: list[bool]) -> bool:
    """ "I asked, she will be at home. Yes, book it." The last words say it outright, so the story
    in front of them only has to be free of doubt."""
    if r.concession or r.closed or r.avoid_slots:
        return False
    if r.avoid_days and (not r.day or r.day in r.avoid_days):
        return False  # an exam next week does not touch a yes for tomorrow
    # "Saturday? Ok yes, do it" may ask back about the day, and about nothing else.
    said = when.blank(t).split("|")
    if any(is_question and c.strip() for c, is_question in zip(said, questions, strict=False)):
        return False
    starts = [m.end() for m in re.finditer(r"\|", t)]
    for start in starts[-3:][::-1]:
        story, last = when.blank(t[:start]), when.blank_from(t, start)
        rest = DO_IT.sub(" ", WORDS.approves.sub(" ", last))
        said_yes = WORDS.firm_yes.search(last)
        if not CHANGE_IT.search(last):  # "Haan, she is coming, kar do confirm"
            said_yes = said_yes or WORDS.firm_yes.search(t.split("|")[0])
        says_do_it = any(w.search(last) for w in (DO_IT, WORDS.approves, WORDS.deliver))
        if not (said_yes and says_do_it) or leftovers_of(rest, "confirm").strip(" |"):
            continue
        doubts = [WORDS.condition, WORDS.takes_back, TAMIL_IF]
        # "You cannot keep it that long.. yes, Friday evening then" may have a "not" in the story.
        if not any(begin >= start for begin, _ in when.spans):
            doubts += [WORDS.no, WORDS.negation]
        return not any(w.search(HAVE_ASKED.sub(" ", story)) for w in doubts)
    return False


def _opens_with_a_yes(r: Reading, t: str, when) -> bool:
    """ "Alright yes book it. My roommate will take it if I am out." The order is given. What
    follows may explain, but not take it back."""
    if r.no or r.question or r.concession or r.closed or r.avoid_days or r.avoid_slots:
        return False
    for m in re.finditer(r"\|", t):
        order, story = when.blank(t[: m.start()] + " "), when.blank_from(t, m.start())
        if leftovers_of(DO_IT.sub(" ", WORDS.approves.sub(" ", order)), "confirm").strip(" |"):
            return False
        if WORDS.firm_yes.search(order) and any(
            w.search(order) for w in (DO_IT, WORDS.approves, WORDS.deliver)
        ):
            story = SMALL_CHANGE.sub(" ", IF_NOBODY_IS_HOME.sub(" ", story))
            doubts = (WORDS.condition, WORDS.takes_back, WORDS.negation, TAMIL_IF, BUT, TAMIL_DONT)
            return not any(w.search(story) for w in doubts)
    return False


def _adds_to_the_day(t: str, when) -> bool:
    """ "Yes book it. Tomorrow evening the gate stays locked." A sentence of its own about the day,
    with words we do not know in it. It may well say that nobody will be there."""
    start = 0
    for clause in t.split("|"):
        end = start + len(clause)
        if any(start <= begin < end for begin, _ in when.spans):
            said = "".join(
                " " if any(b <= i < e for b, e in when.spans) else t[i] for i in range(start, end)
            )
            said = AT_HOME.sub(" ", f" {' '.join(said.split())} ")
            agrees = any(w.search(said) for w in (WORDS.yes, WORDS.approves, WORDS.deliver, DO_IT))
            if not agrees and leftovers_of(said, "confirm").strip(" |"):
                return True
        start = end + 1
    return False


def _agrees_twice(t: str, unknown: list[str], asked: str, names_a_time: bool) -> bool:
    """Two signs of agreement, in any order, and nothing that takes them back."""
    t = WORDS.no_problem.sub(" ", HAVE_ASKED.sub(" ", t))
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
    if len(unknown) == 1:  # "haan bhai haan", "yes, Thursday it is"
        plan += len(WORDS.firm_yes.findall(t)) > 1 or names_a_time
    return len(signs) + plan >= 2


def _goes_on(t: str, asked: str) -> bool:
    """ "Yes book it. Scratch that." What follows the yes does not agree, has words we do not know,
    and does not say how they will take the parcel."""
    for clause in clauses(IF_NOBODY_IS_HOME.sub(" ", t))[::-1]:
        if asked == "confirm" and (NOBODY.search(clause) or WORDS.unavailable.search(clause)):
            return True
        if any(w.search(clause) for w in (WORDS.yes, WORDS.approves, WORDS.deliver, DO_IT)):
            return False
        if not REASSURES.search(clause) and leftovers_of(clause, asked).strip(" |"):
            return True
    return False


def _negates(t: str) -> bool:
    return bool(WORDS.negation.search(t) or TAMIL_DONT.search(t))


def _leftovers(t: str, when, asked: str) -> str:
    """The part of a message that a plain yes would not have."""
    return leftovers_of(when.blank(t), asked)


def leftovers_of(t: str, asked: str) -> str:
    returning = asked == "confirm_return"
    kept = []
    for clause in clauses(WORDS.no_problem.sub(" ", HAVE_ASKED.sub(" ", t))):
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
