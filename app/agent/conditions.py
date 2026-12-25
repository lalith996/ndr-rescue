"""Conditions and pauses: answers that sound like a no, a yes or a STOP and are none of them.

"Call me first or don't come" wants the parcel, and a phone call. We once read only the second
half, offered a return, took the next "ok" for a yes and sent the parcel back. That cannot be
undone. So the half that only counts "or else" is taken out here, before anything looks for a
refusal, and the chat asks again.

"Yes, but don't book it yet" and "stop for a minute, I am asking my wife" want us to wait.
"""

import re

from app.agent.text import WORDS, phrases

# "Please cancel it if possible" is only polite.
POLITE_IF = re.compile(
    r"(?<= )(?:agar |अगर )?(?:possible ho|possible hai|possible h|ho sake|ho sakta hai|ho sakta h|हो सके|हो सकता है|संभव हो) (?:to|toh|तो)(?= )"
    r"|(?<= )(?:agar ho sake|अगर हो सके|mudinja|mudinjaa|mudinjal|mudinjaal|முடிஞ்சா|முடிஞ்சால்|முடிந்தால்)(?= )"
    r"|(?<= )if (?:its |it is |thats |that is )?(?:possible|ok|okay|fine|allowed|not a problem)(?: with you| for you)?(?= )"
    r"|(?<= )if (?:you|we|i) (?:can|could|may|dont mind|want|like)(?= (?:please|cancel|return|take it back|send it back|\||$))"
)
_REFUSAL = rf"(?:{phrases('dont_come')}|{phrases('send_back')}|{phrases('dont_want')})"
REFUSAL = re.compile(rf"(?<= ){_REFUSAL}(?= )")
OR_ELSE = re.compile(
    r"(?<= )(?:or else|or|otherwise|else|if not|warna|varna|wrna|vrna|verna|nahi to|nahi toh|anyatha|ya phir|ya fir|ya to|ya"
    r"|वरना|वर्ना|नहीं तो|नही तो|अन्यथा|या फिर|या तो|या"
    r"|illana|illanna|illaina|illainna|illena|illenna|illati|illatti|illaati|illaatti|illangatti|allathu|alladhu"
    r"|இல்லன்னா|இல்லனா|இல்லைன்னா|இல்லைனா|இல்லேன்னா|இல்லேனா|இல்லாட்டி|இல்லாட்டா|இல்லாவிட்டால்|இல்லையென்றால்|இல்லையெனில்|அல்லது)(?= )"
)
_SOFT_OR = ("ya", "या")  # at the start of an English message "ya" is a yes
OR_REFUSED = re.compile(rf"{OR_ELSE.pattern} (?:\| )?(?:[^ |]+ ){{0,4}}?{_REFUSAL}(?= )[^|]*")

# "If", and the endings that say it in Hindi and Tamil: "nahi kiya to", வரலன்னா, "pannalana".
_IF_ENDING = (
    r"(?:nahi|नहीं|नही|na|ना|न) (?:[^ |]+ ){1,3}(?:to|toh|तो)"
    r"|[^ |]+(?:லன்னா|லனா|லைன்னா|லைனா|லேன்னா|லேனா|ாட்டி|ாட்டா|ாவிட்டால்|துன்னா|துனா)|(?:முடியவில்லை|வரவில்லை|இல்லை) என்றால்"
    r"|[a-z]{3,}(?:lana|lanna|laina|lainna|lena|lenna|aatti|aati|dhuna|dhunna|thuna|thunna)"
)
IF = re.compile(rf"(?<= )(?:if|unless|agar|yadi|अगर|यदि|{_IF_ENDING})(?= )")
# Tamil "if" without a "not": வந்தா, "pannaa". Alone it is too weak, next to a refusal it is not.
IF_TAMIL = re.compile(
    r"(?<= )(?!அண்ணா |அப்பா |அம்மா )[^ |]+(?:ந்தா|த்தா|ட்டா|ச்சா|ண்ணா|ினா|னால்|ந்தால்|த்தால்|ட்டால்|ச்சால்)(?= )"
)
# "Until he has talked to me on the phone, do not send anyone"
UNTIL = re.compile(
    r"(?<= )(?:until|till|unless|jab tak|jabtak|जब तक)(?= )|(?<= )[^ |]+(?:varaikkum|varaikum|வரைக்கும்)(?= )"
)
# "By the time I came back your courier had left": a story, not an "until"
WENT_AWAY = re.compile(
    r"(?<= )(?:jab tak|jabtak|जब तक)(?= )[^|]*(?<= )(?:chuka|chala gaya|nikal gaya|chale gaye|चुका|चले गए|चला गया|निकल गया)(?: (?:tha|the|था|थे))?(?= )"
)
# "Theek hai, chhutti mil gayi to": fine, if I get leave. The "agar" is often left out.
IF_TO = re.compile(
    r"(?<= )(?:gaya|gayi|gaye|gya|gyi|aaya|aayi|aaye|aye|mila|mili|mile|raha|rahi|rahe|hua|hui|hue|diya|diye|kiya|kiye|liya|bola|boli|jaye|jaaye|jaae|jae|ho|hoga|hogi|rahega|rahegi|milega|milegi|jayega|jayegi"
    r"|गया|गई|गयी|गए|आया|आई|आए|आये|आएँ|आएं|मिला|मिली|मिले|मिलें|रहा|रही|रहे|हुआ|हुई|हुए|दिया|दिए|किया|किए|लिया|बोला|बोली|जाए|जाये|जाएँ|जाएं|जायें|हों|हो|होगा|होगी|रहेगा|रहेगी|मिलेगा|मिलेगी|जाएगा|जाएगी)"
    r"(?: hai| है)? (?:to|toh|तो)(?= )(?! (?:tha|thi|the|hai|था|थी|थे|है) )"
    r"|(?<= )(?:to|toh|तो) (?:hi|ही)(?= (?:\||$))"
)
# The same in Tamil typed in English letters: "kaasu vandha", "avar ok sonna". Hindi has words with
# these endings too ("accha"), so ask only when the message is in Tamil.
IF_TANGLISH = re.compile(
    r"(?<= )(?:[a-z]+(?:ndha|ndhaa|ntha|nthaa|ndhal|ndhaal|nthal|nthaal|tta|ttaa|ttal|ttaal|cha|chaa|chal|chaal)|(?:sonn|pann|panni|kudu|anupp|anuppi)(?:n?aa?l?))(?= (?:\||$|pannunga|pannu|podunga|anuppunga|vaanga|kudunga|book|confirm|mattum|dhaan|dhan|thaan) ?)"
)
ONLY_IF = re.compile(
    r"(?<= )(?:only if|only when|only (?:come|deliver|send|bring|book)(?: it)? (?:if|when)|unless|provided|as long as|on (?:the |one )?condition"
    r"|(?:tabhi|tab hi|तभी|तब ही) (?:hi )?(?:jab|जब|aana|aao|aaiye|aaiyega|bhejna|bhejo|bhejiye|lana|laana|lao|dena|lunga|lungi|lenge|book|confirm|आना|आओ|आइए|आइएगा|भेजना|भेजो|भेजिए|लाना|लाओ|देना|लूँगा|लूंगा|लूँगी|लूंगी|लेंगे|बुक)"
    r"|(?:aana|bhejna|lana|laana|book karna|आना|भेजना|लाना|बुक करना) (?:tabhi|तभी)"
    r"|[^ |]+(?:ந்தா|த்தா|ட்டா|ச்சா|ண்ணா|ினா|ந்தால்|த்தால்)(?: தான்| மட்டும்)+|[a-z]{3,}(?:naa|dhaa|thaa|ttaa|na|dha|tha|tta) (?:mattum|dhan|dhaan|than|thaan))(?= )"
)

# "If you can't come tomorrow, cancel it": then tomorrow is what they want.
_COME = r"(?:come|coming|deliver|delivered|delivering|send|sent|bring|reach|make it|get here|get it here|arrive|here)"
CANT_COME = re.compile(
    rf"(?<= )(?:if|unless) (?:(?:you|u|they|he|it|we|the|your|courier|rider|delivery|parcel|guys|people|nobody|no one|still) ){{1,3}}"
    rf"(?:cant|cannot|can not|dont|doesnt|do not|does not|wont|will not|arent|isnt|is not|are not|not|can|could|unable to|able to|be able to) ?(?:able to |be able to )?(?:be )?{_COME}(?: it)?(?= )"
    rf"|(?<= )unless (?:you|u|they|it|the courier) (?:{_COME}|comes|arrives|reaches)(?= )"
)
CANT_COME_HINDI = re.compile(
    r"(?<= )(?:nahi|नहीं|नही|na|ना|न) (?:(?:aa|bhej|de|la|pahuch|pahunch|deliver|आ|भेज|दे|ला|पहुँच|पहुंच|डिलीवर)[^ |]*)(?: [^ |]+){0,3} (?:to|toh|तो)(?= )"
    r"|(?<= )(?:nahi|नहीं|नही) (?:aaye|aaya|aaoge|aate|aayega|आए|आये|आया|आओगे|आते|आएगा) (?:to|toh|तो)(?= )"
)
# "Return kar do agar kal nahi aa sakte" has no "to" at the end, only the "agar" in front.
CANT_COME_AGAR = re.compile(
    r"(?<= )(?:nahi|नहीं|नही|na|ना|न) (?:aa|bhej|de|la|pahuch|pahunch|आ|भेज|दे|ला|पहुँच|पहुंच)[^ |]*"
    r"(?: (?:sak|pa|सक|पा)[^ |]*)?(?: (?:ho|hai|हो|है|हैं))?(?= )"
)
AGAR = re.compile(r"(?<= )(?:agar|yadi|अगर|यदि)(?= )")
# "If no one is home, give it to the neighbour" is a note for the courier, nothing more.
IF_NOBODY_IS_HOME = re.compile(
    r"(?<= )(?:if (?:no one|nobody|no body|i am not|im not|i m not|i am|im|i m|we are not|i wont be|we wont be)(?: (?:is|will be|not))?(?: (?:at|in|there))?(?: (?:home|there|around|out|away|busy))?"
    r"|(?:agar |अगर )?(?:(?:main |mai |मैं )?(?:ghar (?:pe|par)|घर (?:पे|पर)) )?(?:koi |कोई )?(?:(?:ghar (?:pe|par)|घर (?:पे|पर)) )?(?:nahi|na|नहीं|ना|न) (?:ho|hua|hue|mile|mila|hoga|raha|rahe|rahu|हो|हुआ|मिले|मिला|होगा|रहा|रहे|रहूँ|रहूं) (?:to|toh|तो)"
    r"|(?:(?:veetla|veettula|வீட்ல|வீட்டுல|வீட்டில்) )?(?:(?:yaarum|naan|nan|யாரும்|நான்) )(?:(?:veetla|veettula|வீட்ல|வீட்டுல|வீட்டில்) )?(?:illana|illanna|illaina|இல்லன்னா|இல்லனா|இல்லைன்னா|இல்லாட்டி|இல்லை என்றால்))(?= )"
)
CANT_COME_TAMIL = re.compile(
    r"(?<= )(?:[^ |]+ )?(?:முடியலன்னா|முடியலனா|முடியலைன்னா|முடியலைனா|முடியாட்டி|முடியாதுன்னா|முடியாவிட்டால்|முடியவில்லை என்றால்"
    r"|mudiyalana|mudiyalanna|mudiyalaina|mudiyalena|mudiyatti|mudiyaatti|mudiyadhuna|mudiyathuna)(?= )"
    r"|(?<= )(?:வரலன்னா|வரலனா|வரலைன்னா|வரலைனா|வராட்டி|வராவிட்டால்|varalana|varalanna|varalaina|varalena|varaatti|varatti)(?= )"
)
CANT_COMES = (
    (CANT_COME, " come "),
    (CANT_COME_HINDI, " aana "),
    (CANT_COME_AGAR, " aana "),
    (CANT_COME_TAMIL, " vaanga "),
)

CALLS = re.compile(
    r"(?<= )(?:call|calls|calling|called|phone|phoning|phones|ring|rings|fone|कॉल|फोन|फ़ोन|கால்|போன்|ஃபோன்)(?= )"
)
# "Call me if you cannot find the house" helps the courier. It sets no condition.
CALL_IF = re.compile(
    r"(?<= )(?:call|phone|ring|message)(?: me| us)? (?:if|when|in case)(?= )|(?<= )(?:if|agar|अगर) (?:any|there is|there are|you have|koi|कोई) [^|]*(?<= )(?:call|phone|ring|कॉल|फोन|फ़ोन)(?= )"
)

# "Don't come until I tell you", "don't book it yet": wait for a word from them.
_BOOK = r"(?:book|confirm|fix|finali[sz]e|final|schedule|lock|place|proceed|arrange|go ahead)"
_BOOK_HINDI = r"(?:book|booking|confirm|final|finalise|pakka|fix|lock|schedule|बुक|बुकिंग|कन्फर्म|कंफर्म|कन्फ़र्म|फाइनल|फ़ाइनल|पक्का|फिक्स|फ़िक्स|लॉक|शेड्यूल)"
_BOOK_TAMIL = r"(?:book|booking|confirm|fix|final|புக்|புக்கிங்|பதிவு|கன்ஃபார்ம்|கன்பார்ம்|கன்ஃபர்ம்|உறுதி|ஃபிக்ஸ்|பிக்ஸ்|ஃபைனல்|பைனல்)"
_DONT_HINDI = r"(?:mat|na|nahi|मत|न|ना|नहीं) (?:kar[a-z]*|kij[a-z]*|kar do|कर[^ |]*|कीज[^ |]*)"
_DONT_TAMIL = r"(?:[^ |]*(?:ாதீ|ாத)[^ |]*|[a-z]+a[dt]h(?:ee|i|e|a|inga|eenga|enga)[a-z]*|panna vendam|pannavendam|பண்ண வேண்டாம்|பண்ண வேணாம்|செய்ய வேண்டாம்)"
_I_TELL = r"(?:call|tell|say|confirm|message|msg|text|let you know|reply|inform|ask|give|write)"
NOT_YET = re.compile(
    rf"(?<= )not yet(?= )|(?<= )(?:dont|do not|never|please dont) (?:actually |really )?{_BOOK}(?= )"
    r"|(?<= )(?:hold (?:it|this|that|the booking|the delivery|the parcel|everything)|(?:keep|put) (?:it|this|that|the booking|the delivery|the parcel) (?:on hold|pending|aside))(?= )"
    rf"|(?<= )(?:hold off|on hold)(?= )"
    rf"|(?<= )(?:until|till|unless|before) i {_I_TELL}(?= )"
    rf"|(?<= ){_BOOK_HINDI}(?: (?:abhi|अभी|mein|kuch|bhi|भी))? {_DONT_HINDI}(?= )"
    rf"|(?<= )(?:abhi|अभी)(?: (?:kuch|kuchh|कुछ|{_BOOK_HINDI[3:-1]}|ke liye|के लिए))?(?: (?:bhi|भी))? {_DONT_HINDI}(?= )"
    r"|(?<= )(?:hold|होल्ड) (?:karo|kar do|kariye|kijiye|pe rakho|par rakho|rakho|करो|कर दो|कीजिए|पे रखो|पर रखो|पर रखिए)(?= )"
    r"|(?<= )(?:jab tak|jabtak|जब तक)(?: [^ |]+){0,2} (?:na|nahi|ना|न|नहीं) (?:bol|kah|keh|bata|confirm|bolu|बोल|कह|बता|कन्फर्म)[^ |]*(?= )"
    r"|(?<= )(?:mere|मेरे) (?:bolne|batane|kehne|kahne|confirm karne|call|phone|message|msg|बोलने|बताने|कहने) (?:tak|ke baad|तक|के बाद)(?= )"
    rf"|(?<= )(?:dont|do not) do anything(?= )|(?<= )(?:kuch|kuchh|कुछ)(?: (?:bhi|भी))? {_DONT_HINDI}(?= )"
    rf"|(?<= )(?:edhuvum|ethuvum|onnum|எதுவும்|ஒண்ணும்)(?: [^ |]+)? (?:{_DONT_TAMIL[3:-1]}|vendam|வேண்டாம்|வேணாம்)(?= )"
    rf"|(?<= ){_BOOK_TAMIL}(?: [^ |]+)? {_DONT_TAMIL}(?= )"
    rf"|(?<= )(?:ippo|ippa|ippothaikku|ippodhaikku|ippothiku|இப்போ|இப்ப|இப்போதைக்கு|இப்போதைக்கி)(?: [^ |]+){{0,2}} {_DONT_TAMIL}(?= )"
    r"|(?<= )(?:naan |nan |நான் )?(?:solra|sollura|solrathu|solradhu|sollum|solluven|சொல்ற|சொல்லுற|சொல்றது|சொல்லும்)[^ |]* ?(?:varaikkum|varaikum|varai|வரைக்கும்|வரை)(?= )"
)
# "Stop for a minute", "ek minute band karo". A STOP for good has no such end.
_A_MOMENT = (
    r"(?:(?:for|just) )*(?:a|an|one|1|2|two|3|5|five|10|ten|few|some|another|couple of|ek|do|aur|innum|oru|rendu|zara|thoda|konjam|एक|दो|और|ज़रा|जरा|थोड़ा|இன்னும்|இன்னொரு|ஒரு|ரெண்டு|கொஞ்சம்)"
    r"(?: (?:few|couple of|more|hi|ही|do|ek|दो|एक|ஒரு|ரெண்டு|oru|rendu))? ?(?:sec|secs|second|seconds|min|mins|minute|minutes|mint|moment|bit|while|(?<=some )time|minat|nimisham|nimidam|neram|der|सेकंड|सेकेंड|मिनट|मिनिट|देर|समय|நிமிஷம்|நிமிடம்|நேரம்|செகண்ட்)"
)
A_MOMENT = re.compile(
    # not "5 messages in 10 minutes", "a second time", "every 5 minutes"
    rf"(?<= )(?<!every )(?<!har )(?<!हर )(?<! in )(?<!within )(?<!last )(?<!past )(?! ?(?:a|one|another) second time )(?:{_A_MOMENT}|thodi der|kuch der|thori der|थोड़ी देर|कुछ देर)(?: (?:ke liye|के लिए|ku|க்கு))?(?= )"
)
_MOMENT = A_MOMENT.pattern[len("(?<= )") : -len("(?= )")]
# "Ek second, dusra phone aa raha hai", "wait, let me see": whatever follows, they are not done.
HOLD_START = re.compile(
    r"(?:^|\|) (?:(?:abhi|अभी|ippo|இப்போ|இப்ப|ok|haan|yes|no|nahi|acha|accha|arre|arey|are|just|bhai|bhaiya|sir|please|zara|thoda|konjam|ज़रा|जरा|थोड़ा|கொஞ்சம்|हाँ|हां|नहीं|अरे|अच्छा|भाई|भैया|சரி|ஐயோ|அண்ணா) )*"
    rf"(?:{_MOMENT}|wait|hold on|hang on|ruko|rukna|rukiye|ruk jao|ruk jaiye|thehro|irunga|porunga|रुको|रुकना|रुकिए|रुक जाओ|रुक जाइए|ठहरो|ठहरिए|இருங்க|பொறுங்க)(?= )"
)
_STOP = rf"(?:{phrases('stop_word')}|bas|बस)"
STOP_A_MOMENT = re.compile(
    rf"(?<= ){_STOP}(?: (?:it|there|here|this|right there|na|yaar|bhai|sir|please))? (?:\| )?{_MOMENT}(?= )"
    rf"|(?<= ){_MOMENT} {_STOP}(?= )"
)
# "Stop, let me ask my husband first": most likely a pause, so we ask.
ASKING_SOMEONE = re.compile(
    r"(?<= )(?:let me (?:ask|check|think|see|confirm|talk|speak|find out)|(?:asking|checking with|talking to|speaking to) (?:my|him|her|them|someone|everyone)|(?:i am|im|i m|still) (?:asking|checking|thinking|discussing)|(?:need|have) to (?:ask|check|think)"
    r"|(?:puch|pooch|poochh|soch|dekh)[^ |]* ?(?:ke|kar|raha|rahi|leta|leti|lu|loon|lun|na hai|ta|ti|ne do)(?: [^ |]+)?|(?:पूछ|सोच) ?(?:कर|के|रहा|रही|लेता|लेती|लूँ|लूं|ता|ती|ना है|ने दो|ने दीजिए)[^ |]*"
    r"|(?<!kettu )(?<!ketu )(?!(?:kettu|ketu) (?:kettu|ketu) )(?:ketu|kettu|kekk[a-z]*|kekanum|yosi[a-z]*|yosichu)|(?<!கேட்டு )(?!கேட்டு கேட்டு )(?:கேட்டு[^ |]*|கேக்[^ |]*|கேட்க[^ |]*|யோசி[^ |]*))(?= )"
)


def brief_stop(t: str) -> str:
    """ "Stop for a minute" is a "wait"."""
    return STOP_A_MOMENT.sub("wait", t)


def split_condition(t: str) -> tuple[str, str | None]:
    """Take the "or else" half out of a message.

    Returns the rest, and what the wish hangs on: "call" if they want a phone call first, "other"
    for anything else ("only if my brother is home"), None if there is no condition or if booking
    the day they name is all it takes ("come tomorrow or cancel it").
    """
    whole = t = WENT_AWAY.sub(" ", POLITE_IF.sub(" ", t))
    if UNTIL.search(t) and REFUSAL.search(t):
        t = "|".join(" " if REFUSAL.search(f" {c.strip()} ") else c for c in t.split("|"))
    elif not CALL_IF.search(t):
        t = _drop_or_else(t)
        t = _drop_if(t)
    if t == whole and not ONLY_IF.search(t):
        return t, None
    return t, "call" if CALLS.search(whole) else "other"


# "Parso batata hoon", "will tell you tonight": the day is when they tell us, not a delivery day.
TELL_YOU_THEN = re.compile(
    r"(?<= )(?:(?:will|ll|shall|can) (?:tell|inform|update|message|msg|text|confirm to) (?:you|u|it)|let (?:you|u) know|(?:message|msg|text|ping|whatsapp) me|will (?:confirm|decide|reply|get back)|get back to (?:you|u)|reply (?:pan[a-z]*(?:ren|raen|ven)|kar(?:unga|ungi|enge|ta hu|ti hu)|dunga|dungi)"
    r"|(?:bata|bol|decide kar|confirm kar)(?:ta|ti|te|unga|ungi|oonga|oongi|enge|aunga|aungi| dunga| dungi| denge)|(?:बता|बोल)(?:ता|ती|ते|ऊँगा|ऊंगा|ऊँगी|ऊंगी|एंगे|एँगे|ूँगा|ूंगा|ूँगी|ूंगी| दूँगा| दूंगा| दूँगी| दूंगी)"
    r"|sol(?:ren|luren|raen|lren|raan|liduren|lidren|luven)|சொல்(?:றேன்|லுறேன்|கிறேன்|லிடறேன்|லிடுறேன்|வேன்|லுவேன்))(?= )"
)


def tells_us_then(clause: str) -> bool:
    return bool(TELL_YOU_THEN.search(clause)) and not WORDS.deliver.search(clause)


def split_pause(t: str) -> tuple[str, bool]:
    """Take "don't book it yet" out. "Don't come until I call" is no refusal either."""
    if not NOT_YET.search(t):
        return t, False
    kept = []
    for clause in t.split("|"):
        clause = f" {clause.strip()} "
        left = NOT_YET.sub(" ", clause)
        kept.append(" " if left != clause and REFUSAL.search(left) else left)
    return "|".join(kept), True


def is_hedged(t: str) -> bool:
    """A refusal with an "if" or an "or" in it. Then a bare "ok" does not send the parcel back."""
    t = POLITE_IF.sub(" ", t)
    return any(p.search(t) for p in (IF, OR_ELSE, IF_TAMIL, IF_TO, IF_TANGLISH))


def _drop_or_else(t: str) -> str:
    if not (m := OR_REFUSED.search(t)):
        return t
    before, joint = t[: m.start()], m.group().split()[0]
    if joint in _SOFT_OR and not before.strip(" |"):
        return t  # "ya cancel it"
    if REFUSAL.search(before):
        return t  # "return it or cancel it" is one wish, said twice
    return f"{before}| {t[m.end() :].strip()} "


def _drop_if(t: str) -> str:
    for pattern, wish in CANT_COMES:
        m = pattern.search(t) if pattern is not CANT_COME_AGAR or AGAR.search(t) else None
        if m and CALLS.search(f" {t[: m.end()].rsplit('|', 1)[-1].strip()} "):
            continue  # "if no call comes"
        if m and REFUSAL.search(f"{t[: m.start()]} | {t[m.end() :]}"):
            # Swap the "can't come" for a "come", and lose the refusal that hangs on it.
            clauses = f"{AGAR.sub('|', t[: m.start()])}{wish}| {t[m.end() :]}".split("|")
            return "|".join(c for c in clauses if not REFUSAL.search(f" {c.strip()} "))
    clauses = [f" {c.strip()} " for c in t.split("|")]
    for i, clause in enumerate(clauses):
        weak = IF_TAMIL.search(clause)
        if not (IF.search(clause) or weak) or WORDS.unavailable.search(clause):
            continue
        if (m := IF.search(clause)) and REFUSAL.search(f"{clause[: m.end()].rsplit(' ', 1)[0]} "):
            continue  # "ab nahi chahiye to cancel kar do" is a refusal with a "then" in it
        near = [i] if REFUSAL.search(clause) else [i, i + 1]
        if not any(REFUSAL.search(c) for c in clauses[near[0] : near[-1] + 1]):
            # "Cancel it, if nobody calls me"
            if not i or not CALLS.search(clause) or not REFUSAL.search(clauses[i - 1]):
                continue
            near = [i - 1, i]
        return "|".join(c for n, c in enumerate(clauses) if n not in near) or " "
    return t
