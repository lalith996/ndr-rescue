"""Finds the pincode in a message, also when the customer corrects one.

"400013 wrong hai, 400021 sahi hai", "change 400013 to 400021", "4 0 0 0 2 1".
"""

import re

PIN = re.compile(r"(?<!\d)([1-9]\d{2} ?\d{3})(?!\d)")
PIN_WORD = r"(?:pin ?code|pin ?no|pincod|zip ?code|postal code|pin|पिन ?कोड|पिनकोड|पिन|பின் ?கோடு|பின்கோட்|பின்)"
LABELLED = re.compile(
    rf"{PIN_WORD}\s*(?:number|no|is|hai|है|:|=|-)*\s*(\d{{3,9}})(?!\d)", re.IGNORECASE
)
SPACED = re.compile(r"(?<![\d-])([1-9](?:[ .-]?\d){5})(?![\d-])")
SHORT = re.compile(r"(?<!\d)(\d{5}|\d{7})(?!\d)")
ANY = re.compile(r"(?<!\d)(\d{3,8})(?!\d)")
# "Flat 302", "45 नंबर मकान": sent when we asked for the pincode, and still a house.
_HOUSE = r"(?:flat|house|door|makan|ghar|plot|room|shop|block|sector|street|gali|no|number|nambar|मकान|फ्लैट|घर|प्लॉट|सेक्टर|गली|नंबर|கதவு|வீட்டு|பிளாட்|எண்)"
HOUSE_BEFORE = re.compile(rf"(?<!\w){_HOUSE}[\s.:\-]*$", re.IGNORECASE)
HOUSE_AFTER = re.compile(rf"^\s*(?:{_HOUSE}|floor|flr|மாடி|मंज़िल|मंजिल)(?!\w)", re.IGNORECASE)
LABEL_BEFORE = re.compile(rf"(?:{PIN_WORD}[\s:=\-]*(?:is|hai|है|number|no)?\s*)?$", re.IGNORECASE)

_WRONG = r"(?<!\w)(?:wrong|galat|incorrect|old|purana|(?:is|was) not|nahi+n?|nhi|गलत|ग़लत|पुराना|नहीं|தவறு|தப்பு|பழைய|இல்ல|இல்லை|illa|illai|thappu)"
WRONG_AFTER = re.compile(
    rf"^[\s,]*(?:(?:is|was|hai|है|to|toh|ye|yeh) )*(?:{_WRONG}|tha|था|thi)(?!\w)", re.IGNORECASE
)
WRONG_BEFORE = re.compile(
    rf"(?:{_WRONG}|\bnot|earlier|before|previous|pehle|pahle|पहले|instead of|change|gave|replace|from|munnadi|முன்பு)"
    rf"(?: (?:i|the|my|maine|wala|{PIN_WORD}|is|was|gave|wrote|said|diya|likha))*[\s:]*$",
    re.IGNORECASE,
)
PIN_IS_WRONG = re.compile(
    rf"{PIN_WORD}(?: (?:is|was|hai|है|to|toh|bhi|no|number|code))* (?:{_WRONG})(?!\w)"
    rf"|(?:wrong|galat|गलत|தவறான|தப்பான) {PIN_WORD}",
    re.IGNORECASE,
)


def read_pincode(text: str, asked: str, about_address: bool) -> tuple[str | None, str]:
    """The pincode and the text without it. "" means they only said that it is wrong.

    Pincodes with a digit missing are returned too: those are for the agent to reject.
    """
    patterns = [PIN, LABELLED]
    if asked == "pincode":
        patterns += [SPACED, ANY]
    elif about_address:
        patterns.append(SHORT)
    found = next(
        (
            hits
            for p in patterns
            if (hits := [m for m in p.finditer(text) if not _is_house(text, m)])
        ),
        [],
    )
    if not found:
        return ("" if PIN_IS_WRONG.search(text) else None), text

    wrong = [_is_wrong(text, found, i) for i in range(len(found))]
    # Of several, the last one that nobody called wrong counts: "400013. Sorry, 400021."
    good = [m for m, bad in zip(found, wrong, strict=True) if not bad]
    pincode = re.sub(r"\D", "", good[-1][1]) if good else ""
    for m in reversed(found):
        start = LABEL_BEFORE.search(text[: m.start(1)]).start()
        text = f"{text[:start]} | [NUMBER] | {text[m.end(1) :]}"
    return pincode, text


def _is_house(text: str, m: re.Match) -> bool:
    if len(m[1]) > 4:
        return False
    before, after = text[: m.start(1)], text[m.end(1) :]
    label = LABEL_BEFORE.search(before).group()
    return not label and bool(HOUSE_BEFORE.search(before) or HOUSE_AFTER.search(after))


def _is_wrong(text: str, found: list[re.Match], i: int) -> bool:
    before = text[found[i - 1].end(1) if i else 0 : found[i].start(1)]
    after = text[found[i].end(1) : found[i + 1].start(1) if i + 1 < len(found) else None]
    # "400013 nahi 400021": the word between two pincodes belongs to the first one.
    wrong_before = WRONG_BEFORE.search(re.split(r"[,;.|\n]", before)[-1]) if not i else None
    if i and not WRONG_AFTER.search(before):
        wrong_before = WRONG_BEFORE.search(before)
    return bool(wrong_before or WRONG_AFTER.search(after))
