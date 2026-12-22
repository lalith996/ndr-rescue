"""Pulls a corrected address out of a chat message, and masks it for the LLM.

Runs on our side only. Whatever it recognises as address text is replaced with [ADDRESS]
or [NUMBER], and only that masked copy may be sent to Gemini.
"""

import re

from app.agent.text import WORDS, clean, tokens

PIN = re.compile(r"(?<!\d)([1-9]\d{2} ?\d{3})(?!\d)")
PIN_WORD = r"(?:pin ?code|pin ?no|pincod|zip ?code|postal code|pin|पिन ?कोड|पिनकोड|पिन|பின் ?கோடு|பின்கோட்|பின்)"
LABELLED_PIN = re.compile(
    rf"{PIN_WORD}\s*(?:number|no|is|hai|है|:|=|-)*\s*(\d{{3,9}})(?!\d)", re.IGNORECASE
)
SHORT_PIN = re.compile(r"(?<!\d)(\d{5}|\d{7})(?!\d)")
ANY_PIN = re.compile(r"(?<!\d)(\d{3,8})(?!\d)")
# Ten digits however they are grouped: 98765 43210, 987 654 3210, 98 76 54 32 10.
PHONE = re.compile(r"(?<!\d)(?:\+?91[ .-]{0,2}|0)?[6-9](?:[ .()-]{0,2}\d){9}(?!\d)")
AT_SIGN = re.compile(r"\S+ ?@ ?\S+")  # emails and UPI ids
# "302 nahi 203", "not 302, 203": only the second one counts.
_NUMBER = r"((?:[A-Za-z][-/]?)?\d[\w/-]*)"
X_NOT_Y = [
    re.compile(
        rf"{_NUMBER}\s*(?:nahi+n?|nhi|नहीं|இல்ல|இல்லை|illa|illai)[ ,]+(?:hai |है |its |it is )?{_NUMBER}",
        re.I,
    ),
    re.compile(rf"\bnot {_NUMBER}[ ,]+(?:but |its |it is |it's )?{_NUMBER}", re.I),
]

BEFORE_PLACE = r"(?:near by|nearby|near to|near|nr\.?|opposite to|opposite|opp\.?|behind|beside|next to|in front of|close to|adjacent to|backside of)"
JUST = r"(?:thik |theek |bilkul |just |ekdum |ठीक |बिल्कुल |एकदम )?"
AFTER_PLACE = rf"(?:k[e]? {JUST}(?:paas|pas|samne|saamne|piche|peeche|bagal|upar|uper|niche|neeche)|के {JUST}(?:पास|सामने|पीछे|बगल|नज़दीक|नजदीक|ऊपर|नीचे)|அருகில்|அருகே|பக்கத்தில்|பக்கத்துல|பக்கம்|எதிரில்|எதிரே|எதிர்ல|எதிர்புறம்|பின்னால்|பின்னாடி|மேல|மேலே|மேல்|கீழ|கீழே|kitta|pakkathula|pakkathil|arugil|edhire|ethire|edhirla|ethirla)"
# "Bete ke paas" is near my son, not near a landmark.
NOT_A_PLACE = re.compile(
    r"\b(?:missing|wrong|galat|nahi|not|chhuta|bete|beti|bhai|doctor|dr|mere|hamare|aapke|courier|uncle|aunty|dost|friend)\b"
    r"|बेटे|बेटी|भाई|डॉक्टर|मेरे|हमारे|आपके|दोस्त|नहीं|गलत|என்|உங்க",
    re.IGNORECASE,
)
LANDMARK_WORD = r"(?:land ?mark|लैंडमार्क|லேண்ட்மார்க்|அடையாளம்)"
_PLACE = r"([^,;।|\n]+?)"
_END = rf"(?=\s*(?:[,;।|\n]|\.(?:\s|$)|$|(?:and )?{PIN_WORD}\b|\d{{5,6}}\b))"
LANDMARKS = [
    re.compile(
        rf"\b{LANDMARK_WORD}\s*(?:is|hai|है|:|-|=)*\s*(?:{BEFORE_PLACE}\s+)?{_PLACE}{_END}",
        re.IGNORECASE,
    ),
    re.compile(rf"(?:^|(?<=[,;।|\n.]))\s*{_PLACE}\s+{AFTER_PLACE}(?!\w)", re.IGNORECASE),
    re.compile(rf"(?<!\w){BEFORE_PLACE}\s+(?:the |to )?{_PLACE}{_END}", re.IGNORECASE),
]

# Words that make a chunk of text look like an address line.
ADDRESS_WORDS = re.compile(
    r"\b(?:flat|house|home no|plot|block|sector|sec|road|rd|street|st|nagar|colony|apartments?|apts?|appartment"
    r"|society|lane|cross|main|floor|flr|tower|villa|layout|phase|stage|gali|galli|mohalla|chowk|marg"
    r"|wing|room|door|h ?no|d ?no|building|bldg|enclave|park|vihar|puram|salai|theru|garden|gardens|residency"
    r"|heights|extension|extn|bazar|bazaar|market|quarters?|chawl|niwas|bhavan|bhawan|manzil|complex|avenue"
    r"|ward|village|post|hostel|pg|ngr|makan|ghar no|ghar number|terrace|plaza|estate|township)\b"
    r"|मकान|फ्लैट|फ़्लैट|गली|नगर|कॉलोनी|कालोनी|रोड|सड़क|मोहल्ला|सेक्टर|अपार्टमेंट|टावर|ब्लॉक|मार्ग|भवन|प्लॉट|विहार|मंज़िल|मंजिल|एन्क्लेव"
    r"|தெரு|சாலை|நகர்|வீடு|பிளாட்|ஃப்ளாட்|பிளாட்|மாடி|அபார்ட்மெண்ட்|காலனி|கதவு எண்|ரோடு|கிராஸ்|வீட்டு எண்|பிளாக்",
    re.IGNORECASE,
)
HOUSE_NUMBER = re.compile(
    r"(?<![\w:])(?:[A-Za-z]{1,2}[-/ ]?)?\d{1,4}(?:[-/]?[A-Za-z0-9]{1,3})*(?![\w:])"
)

# Lead-ins such as "The address is wrong. It is ..." carry no address themselves.
INTRO = re.compile(
    r"(?:(?:my |the |full |correct |right |new |sahi |pura |poora |complete |naya |mera )*(?:address|adress|addr|pata)"
    r"\s*(?:is|hai|ye hai|yeh hai|note karo|likho|likh lo)?\s*[:\-]\s*"
    r"|(?:my |the |full |correct |right |new |complete |actual )+(?:address|adress) (?:is|should be)\s+(?!wrong|not|incorrect|galat|missing|incomplete)"
    r"|(?:sahi|pura|poora|naya|mera) (?:address|pata)\s*(?:hai|ye hai|yeh hai)?\s+(?!galat|wrong)"
    r"|\bit is\s+|\bit should be\s+|(?:सही |पूरा |नया |मेरा )+(?:पता|एड्रेस)\s*(?:है|यह है|ये है)?\s*[:\-,]?\s*(?!गलत)"
    r"|(?:சரியான |முழு |புதிய |புது |என் )+(?:முகவரி|அட்ரஸ்)(?: இது| இதுதான்)?\s*[:\-,]?\s*(?!தவறு))",
    re.IGNORECASE,
)
CHATTER = re.compile(
    r"^(?:.*\b(?:address|adress|pata)\b.*\b(?:wrong|galat|incorrect|not correct|missing|incomplete|change|update|badal\w*|adhoora)\b.*"
    r"|.*\b(?:wrong|galat|incorrect|incomplete|change|update)\b.*\b(?:address|adress|pata)\b.*"
    r"|.*\b(?:house|flat|ghar|door)\b.*\b(?:no|number|num)\b.*\b(?:missing|galat|wrong|nahi|not)\b.*"
    r"|.*(?:पता|एड्रेस|मकान नंबर|घर का नंबर).*(?:गलत|ग़लत|अधूरा|छूट|नहीं).*"
    r"|.*(?:முகவரி|அட்ரஸ்|வீட்டு எண்).*(?:தவறு|தப்பு|இல்லை|விடுபட்).*"
    r"|(?:full |correct |new |my |the )*(?:address|adress|pata|पता|முகவரி)(?: is| hai| है)?"
    r"|(?:sorry|ok|okay|yes|no|haan|nahi|ji|please|pls|hi|hello|thanks|हाँ|हां|जी|नहीं|माफ़ कीजिए|माफ कीजिए|ஆம்|சரி|இல்லை|மன்னிக்கவும்))$",
    re.IGNORECASE,
)
# Trimmed from both ends of an address line.
EDGE_NOISE = re.compile(
    r"^(?:(?:deliver|send|bring|come|bhej(?:o|na|do)?|to|at|it|is|its|the address|address|my|new|on|and|aur|please|pls|sorry|no|yes"
    r"|haan|kindly|in|par|pe|ko|mein|main|i live|i stay|i am|we are|full|correct|sahi|ye|yeh|hai|है|और|कृपया)[\s:,\-]+)+"
    r"|(?:[\s,\-]+(?:hai|है|par|pe|ko|mein|please|pls|and|aur|bhej|do|bhejo|deliver|kar|karo|में|पर|को|भेजो|भेज|दीजिए|and|with|la|le|ku|dhaan|thaan|ஆகும்))+$",
    re.IGNORECASE,
)
# "Flat number is 203" on its own changes the number and keeps the street.
HOUSE_ONLY = re.compile(
    r"^(?:(?:my|the|its?|new|correct|sahi|mera|naya) )*(flat|house|door|plot|room|unit|shop|makan|ghar|फ्लैट|मकान|வீடு|பிளாட்)?"
    r"[ .]*(?:(?:number|no|num|nambar|नंबर|எண்)[ .]*)?(?:is|hai|है|:|-)?\s*"
    r"((?:[A-Za-z][-/ ]?)?\d{1,4}(?:[-/]?[A-Za-z0-9]{1,3})?)(?: (?:hai|है))?$",
    re.IGNORECASE,
)
NO_LANDMARK = re.compile(
    r"^(?:no|none|nil|na|n/a|nothing|no landmark.*|nahi(?:n)?(?: hai)?|koi nahi.*|kuch nahi.*|नहीं.*|कोई नहीं.*|இல்லை.*|எதுவும் இல்லை.*|illa.*)$",
    re.IGNORECASE,
)

CITIES = {
    "110": "Delhi", "226": "Lucknow", "302": "Jaipur", "400": "Mumbai", "411": "Pune",
    "500": "Hyderabad", "560": "Bengaluru", "600": "Chennai", "641": "Coimbatore", "800": "Patna",
}  # fmt: skip
CITY_NAMES = re.compile(
    r"^(?:new )?(?:delhi|lucknow|jaipur|mumbai|bombay|pune|hyderabad|bengaluru|bangalore|chennai|madras|coimbatore|kovai|patna"
    r"|दिल्ली|लखनऊ|जयपुर|मुंबई|पुणे|हैदराबाद|बेंगलुरु|बैंगलोर|चेन्नई|पटना|சென்னை|கோயம்புத்தூர்|கோவை|மும்பை|பெங்களூரு)$",
    re.IGNORECASE,
)


def city_for(pincode: str, on_file: str) -> str:
    return CITIES.get(pincode[:3], on_file)


def read_address(text: str, asked: str, is_other_talk) -> tuple[dict[str, str], str]:
    """Return the address parts found, and the text with every private bit masked.

    `is_other_talk(chunk)` says whether a chunk is about something else, such as a day or a
    payment, so "kal shaam ko bhej do" next to an address does not end up inside it.
    """
    text = AT_SIGN.sub("[NUMBER]", clean(text))
    text = PHONE.sub("[NUMBER]", text)
    for pattern in X_NOT_Y:
        text = pattern.sub(r"\2", text)
    parts: dict[str, str] = {}

    if asked == "landmark" and not PIN.search(text) and "[" not in text:
        if NO_LANDMARK.match(text.strip(" .!")):
            return {"landmark": ""}, "[ADDRESS]"
        is_place = not (is_other_talk(text) or _asks_us(text) or _is_house(text))
        if is_place and not any(p.search(text) for p in LANDMARKS):
            return {"landmark": text.strip(" .,!")}, "[ADDRESS]"

    # Pincode, including ones with a digit missing: those are for the agent to reject.
    pin = PIN.search(text) or LABELLED_PIN.search(text)
    if not pin and asked == "pincode":
        pin = ANY_PIN.search(text)
    if not pin and (ADDRESS_WORDS.search(text) or asked == "address"):
        pin = SHORT_PIN.search(text)
    if pin:
        parts["pincode"] = pin[1].replace(" ", "")
        start = re.search(
            rf"(?:{PIN_WORD}[\s:=\-]*(?:is|hai|है|number|no)?\s*)?$",
            text[: pin.start(1)],
            re.IGNORECASE,
        )
        text = f"{text[: start.start()]} | [NUMBER] | {text[pin.end(1) :]}"

    if found := _find_landmark(text, is_other_talk):
        parts["landmark"], (start, end) = found
        text = f"{text[:start]} | [ADDRESS] | {text[end:]}"

    line, text = _read_line(text, asked, bool(parts), is_other_talk)
    if line:
        parts["line1"] = line
    return parts, re.sub(r"\s*\|[\s|]*", ", ", text).strip(" ,")


def _asks_us(text: str) -> bool:
    return "?" in text or bool(WORDS.question_word.search(tokens(text)))


def _is_house(chunk: str) -> bool:
    return bool(HOUSE_ONLY.match(_trim(chunk.split(",")[-1])))


def merge_line(old: str, new: str) -> str:
    """Customers correct an address in pieces. Work out what this piece replaces."""
    house = HOUSE_ONLY.match(new)
    if house:
        number = " ".join(p for p in ((house[1] or "").capitalize(), house[2]) if p)
        if not old:
            return number
        current = re.search(rf"(?:(\w+)\s+(?:(?:no|number)\.?\s*)?)?{HOUSE_NUMBER.pattern}", old)
        if not current:
            return f"{number}, {old}"
        label = current[1] if current[1] and HOUSE_ONLY.match(f"{current[1]} 1") else None
        start = current.start() if label or not current[1] else current.end(1) + 1
        if label and not house[1]:
            number = f"{label} {house[2]}"
        return f"{old[:start]}{number}{old[current.end() :]}"
    if not old or HOUSE_NUMBER.search(new) or new.lower() in old.lower():
        return new if not old or HOUSE_NUMBER.search(new) else old
    return f"{old}, {new}"


def _find_landmark(text: str, is_other_talk) -> tuple[str, tuple[int, int]] | None:
    for i, pattern in enumerate(LANDMARKS):
        for m in reversed(list(pattern.finditer(text))):
            place = _trim(m[1])
            if len(place) < 3 or "[" in place or NOT_A_PLACE.search(place):
                continue
            if i and (
                is_other_talk(place) or (HOUSE_NUMBER.search(place) and ADDRESS_WORDS.search(place))
            ):
                continue
            relation = re.match(rf"\s*({BEFORE_PLACE})", m.group(), re.IGNORECASE)
            if relation and relation[1].lower().startswith(("opp", "behind", "in front")):
                place = f"{relation[1].capitalize()} {place}"
            return place, m.span()
    return None


def _read_line(text: str, asked: str, has_parts: bool, is_other_talk) -> tuple[str, str]:
    # "H.No. 12, 3rd St. East" must not be split at the dots.
    text = re.sub(
        r"\b(?:(h|d)\.\s*(?=no\b)|(no)\.\s*(?=\w*\d)|(apt|bldg|st|rd|flr|opp|nr|dr|mr|mrs)\.\s*(?=\w))",
        lambda m: next(g for g in m.groups() if g) + " ",
        text,
        flags=re.IGNORECASE,
    )
    intro = next(reversed(list(INTRO.finditer(text))), None)
    chunks = re.split(r"([,;।|\n]|\.(?=\s|$)|[!?])", text[intro.end() :] if intro else text)
    head = text[: intro.end()] if intro else ""

    expecting = asked in ("address", "pincode")
    line: list[str] = []
    for i in range(0, len(chunks), 2):
        chunk = _trim(chunks[i])
        if not chunk or "[" in chunk or CHATTER.match(chunk):
            continue
        number = HOUSE_NUMBER.search(chunk)
        word = ADDRESS_WORDS.search(chunk)
        other = is_other_talk(chunk)
        strong = (number and word) or (
            (number or word) and not other and (has_parts or expecting or intro or line)
        )
        continues = line and not other
        volunteered = intro and not other and len(chunk.split()) >= 2
        if CITY_NAMES.match(chunk):
            chunks[i] = " [ADDRESS] "
        elif strong or continues or volunteered:
            line.append(_drop_other_talk(chunk, is_other_talk) if other else chunk)
            chunks[i] = " [ADDRESS] "
    if not line and expecting and has_parts:  # "Shanti Niketan, near SBI ATM, 400021"
        for i in range(0, len(chunks), 2):
            chunk = _trim(chunks[i])
            if chunk and "[" not in chunk and not CHATTER.match(chunk) and not is_other_talk(chunk):
                line.append(chunk)
                chunks[i] = " [ADDRESS] "
    found = ", ".join(c for c in line if c)
    # A sentence that mentions a street ("your man went to another street") is not an address.
    if found and not re.search(r"\d", found) and WORDS.small_talk.search(tokens(found)):
        return "", text
    # One loose number or word is not an address unless we asked for one.
    house = HOUSE_ONLY.match(found)
    enough = len(line) > 1 or _is_full_line(found) or (house and house[1])
    if not (has_parts or expecting or intro) and not enough:
        return "", text
    return found, head + "".join(chunks)


def _is_full_line(line: str) -> bool:
    return bool(HOUSE_NUMBER.search(line) and ADDRESS_WORDS.search(line) and len(line) > 9)


def _trim(chunk: str) -> str:
    chunk = chunk.strip(" .,-:")
    while (shorter := EDGE_NOISE.sub("", chunk).strip(" .,-:")) != chunk:
        chunk = shorter
    return chunk


def _drop_other_talk(chunk: str, is_other_talk) -> str:
    """Trim talk about days or payment from both ends of a mixed chunk."""
    words = chunk.split()
    while len(words) > 1 and is_other_talk(words[0]) and not HOUSE_NUMBER.fullmatch(words[0]):
        words = words[1:]
    while len(words) > 1 and is_other_talk(words[-1]) and not HOUSE_NUMBER.fullmatch(words[-1]):
        words = words[:-1]
    return _trim(" ".join(words))
