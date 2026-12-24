"""Text helpers shared by the rule reader: normalising, phrase matching, language."""

import re
import tomllib
import unicodedata
from pathlib import Path
from types import SimpleNamespace

INDIC_DIGITS = {ord(c): str(unicodedata.digit(c)) for c in "०१२३४५६७८९௦௧௨௩௪௫௬௭௮௯"}
ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff"))


# Hinglish and Tanglish have no fixed spelling. The first one stands for the rest, both in what
# customers type and in our own phrase lists.
_SAME_WORD = """
    nahi: nhi nahin nahii naheen nahee nhin nehi nahe
    chahiye: chaiye chahie chaie chahye chaahiye chahiyee chaheye chayie chaiyye chiye
    wapas: wapis waapas waapis vapas vapis vaapas vaapis wapus vapus wapass
    kar: kr | karo: kro | karna: krna | kardo: krdo | karke: krke | karega: krega
    bhejo: bhjo bejo | bhej: bhj | bhejdo: bhjdo bejdo | bhejna: bhjna
    hoon: hu hun hoo | raha: rha | rahi: rhi | rahe: rhe
    kal: kl kall | aaj: aj aaaj | parso: parson parsoo parsu prso prsu | abhi: abi abhii
    subah: subha subeh sbh subhe | shaam: sham shaaam saam
    dopahar: dopehar dopahr dupahar dopeher dopehr duphar dophar
    theek: thik thk teek thikk theekh | sahi: shi sahii | haan: haa hn haaan haanji hanji hnji
    mujhe: muje mjhe mujhey mujhko | paise: pese paisey | baad: baadh
    dijiye: dijie dijiyega deejiye dijiyee | lijiye: lijie leejiye
    please: pls plz plss plzz plese pleas | tomorrow: tmrw tmr tomo tomorow tommorow tommorrow tomorrw tmrrw
    delivery: delivry dilivery delivary delevery delivey dilevery dlvry | address: adress addres addrs adrs addr adres
    you: u | your: ur | cancel: cancle cancell cancal cansel | online: onlin onlne
    message: msg mesage messege massage | messages: msgs mesages messeges
    naalaikku: naalaiku nalaiku nalaikku naalaki naalaikki nalaki
    venum: vennum venm vendum veenum | vendam: venam venaam vendaam venda veendam vendaa
    vaanga: vanga vaango | anuppunga: anupunga anuppungo | pannunga: panunga pannungo
    pannidunga: panidunga pannirunga | seri: serii | illa: ille illaa
    before: b4 bfr befor | after: aftr afta | day after: dayafter
    maattanga: maatanga matanga mattanga maataanga maattaanga | maattaru: maataru mataru maataaru maattaaru
    maaten: maatten matten maatein maaden | maattom: maatom matom maatoom mattom
    irukku: iruku irukkku irukuu | sollunga: solunga | enakku: enaku yenaku
"""
SPELLINGS = {
    variant: word.strip()
    for line in re.split(r"[\n|]", _SAME_WORD)
    if ":" in line
    for word, variants in [line.split(":")]
    for variant in variants.split()
}


# Weekdays are misspelt in too many ways to list: "shukrwar", "thrusday", "vyaalakizhamai".
WEEKDAY_SPELLINGS = [
    (re.compile(pattern), day)
    for pattern, day in (
        (r"mo?nd[ae]y|mon?dya|mnd[ae]?y|mundey|munday|moday|moanday|monady", "monday"),
        (r"t(?:ue?s|eus|use|use|ues)e?d[ae]?y", "tuesday"),
        (r"we(?:dn|nd|d|n)?e?n?e?s+e?s?d[ae]?y|wedn?e?n?e?day", "wednesday"),
        (r"th[uire]{1,2}r?u?s?d[ae]?y", "thursday"),
        (r"f(?:ri|ir|r|ry|rai|rie)d[ae]?y", "friday"),
        (r"s(?:at|ta|et)[ue]?r?d[ae]?y", "saturday"),
        (r"s[uo]nd[ae]?y", "sunday"),
        (r"som[ao]?[vw]a+r", "somvar"),
        (r"mangal?[ao]?[vw]a+r", "mangalvar"),
        (r"bu[dh]+[ao]?[vw]a+r", "budhvar"),
        (r"guru?u?[vw]a+r|b[ri]+hasp[a-z]*[vw]a+r|[vb][ie]+r[vw]a+r", "guruvar"),
        (r"sh?uk+h?[aeu]?r?[aeu]?[vw]a+r", "shukravar"),
        (r"sh?an[iey]+[vw]a+r", "shanivar"),
        (r"rav[iey]+[vw]a+r|it+[ae]?[vw]a+r", "ravivar"),
        (r"thi?ng[a-z]*k?ki[zl]h?amai", "thingal"),
        (r"(?:s|ch)ev+[a-z]*ki[zl]h?amai", "sevvai"),
        (r"[bp]h?u[dt]h?a[a-z]*ki[zl]h?amai", "budhan"),
        (r"vi?y[a-z]*ki[zl]h?amai", "viyazhan"),
        (r"vel+[a-z]*ki[zl]h?amai", "velli kizhamai"),
        (r"sani[a-z]*ki[zl]h?amai", "sani kizhamai"),
        (r"[ng]*[jy][ny]?a+[a-z]*ki[zl]h?amai", "nyayiru"),
    )
]
WEEKDAY_ENDING = ("day", "dy", "dey", "ar", "mai")

# So is "message", and a STOP must not depend on how it is spelt: "mesg", मैसज, மெசெஞ்.
MESSAGE_SPELLINGS = [
    (re.compile(r"m[ae]?i?ss?[aei]?(?:d?g|j)e?(?=s?$)"), "message"),
    (re.compile(r"म[ेैॅ]?(?:स्)?स[ेैि]?ज\u093c?(?=ेस$|$)"), "मैसेज"),
    (re.compile(r"ம[ெேை]?(?:ஸ்|ச்)?[சஸ][ெேை]?[ஜஞ]"), "மெசேஜ"),
]
# "msg mt bhejo", but not "MT Nagar"
MAT = re.compile(r"(?<= )mt(?= (?:bhej|kar|aa|de|la|le|do|call|phone|message)[a-z]* )")
# "aaj k baad", "bete k paas", but not a lone "k"
KE = re.compile(
    r"(?<=[a-z] )k(?= (?:baad|bad|paas|pas|liye|saath|sath|andar|upar|niche|badle|ghar|time) )"
)
# "s pa anuppunga": yes, not size S
S_FOR_YES = re.compile(
    r"^ s(?= (?:pa |da |bro |sir |anna |akka |ji |bhai |please |ok |send |anuppu|bhej|book|come |confirm))"
)


def _spell_word(word: str) -> str:
    if word in SPELLINGS:
        return SPELLINGS[word]
    if word[:1] in ("m", "म", "ம"):
        for pattern, stem in MESSAGE_SPELLINGS:
            if m := pattern.match(word):
                return stem + word[m.end() :]
    if word.endswith(WEEKDAY_ENDING) and word != "weekday":
        return next((day for p, day in WEEKDAY_SPELLINGS if p.fullmatch(word)), word)
    return word


def spell(t: str) -> str:
    return " ".join(_spell_word(word) for word in t.split(" "))


def clean(text: str) -> str:
    """One form per character, ASCII digits, single spaces. Keeps case and punctuation."""
    text = unicodedata.normalize("NFKC", text).translate(INDIC_DIGITS).translate(ZERO_WIDTH)
    text = re.sub(r"(?<=\s)@ ?(?=\d{1,2}(?!\d))", "at ", text)  # "tomorrow @ 5"
    return re.sub(r"\s+", " ", text.replace("’", "'").replace("`", "'")).strip()


def tokens(text: str) -> str:
    """Lower-case words with single spaces and ' | ' at clause breaks, padded both ends."""
    t = clean(text).lower()
    t = re.sub(r"(\w)'(\w)", r"\1\2", t)  # don't -> dont
    t = re.sub(r"(?<=\d)[:.](?=\d)", "_", t)  # keep 6:30 in one piece
    t = re.sub(r"(?<=\d)-(?=[^\W\d])", "", t)  # and 2-ஆம்
    t = re.sub(r"(?<=[a-z0-9])-(?=[\u0900-\u097f\u0b80-\u0bff])", " ", t)  # message-உம், list-ல
    t = re.sub(r"([a-z])\1{2,}", r"\1", t)  # pleaseee -> please
    t = re.sub(r"[,.!?।;:\n()\-–—…/]+", " | ", t)
    t = re.sub(r"[\"'“”*_~](?!\d)", " ", t)
    t = " " + spell(re.sub(r"\s+", " ", t).strip()) + " "
    return S_FOR_YES.sub(" yes", KE.sub("ke", MAT.sub("mat", t)))


PHRASES = {
    name: sorted(
        {spell(" ".join(w.split())) for w in unicodedata.normalize("NFKC", words).split(",")} - {""}
    )
    for name, words in tomllib.loads(Path(__file__).with_name("phrases.toml").read_text()).items()
}


def phrases(name: str) -> str:
    """One entry of phrases.toml as a regex, longest first. A trailing * matches any ending.

    A Tamil word drops its last dot when an ending follows: மெசேஜ், but மெசேஜும். So "்*" also
    matches without the dot.
    """
    ordered = sorted(PHRASES[name], key=len, reverse=True)
    return "|".join(re.escape(w.replace("்*", "*")).replace(r"\*", r"[^ |]*") for w in ordered)


# WORDS.yes, WORDS.deliver, WORDS.monday ... one compiled pattern per entry. They match on
# spaces, because \b breaks inside Indic words (vowel signs are not \w).
WORDS = SimpleNamespace(
    **{name: re.compile(rf"(?<= )(?:{phrases(name)})(?= )") for name in PHRASES}
)


def _everyday_words() -> set[str]:
    """Words that are nobody's name: a list of common ones, and those in our phrases."""
    text = Path(__file__).with_name("common_words.txt").read_text()
    lines = [line for line in text.splitlines() if not line.startswith("#")]
    listed = {w for phrases in PHRASES.values() for phrase in phrases for w in phrase.split()}
    words = {tokens(w).strip() for w in " ".join(lines).split()}
    return words | {w for w in listed if not w.endswith("*")}


EVERYDAY = _everyday_words()

# Tamil puts the "don't" into the ending: பண்ணாதீங்க, "pannadheenga".
TAMIL_DONT = re.compile(
    r"(?<= )(?:[^ |]+ாத(?:[ீே][^ |]*|ிங்க[^ |]*|ிர்கள்|ு|ுங்க)?|[a-z]+(?:adhee|aadhee|adhi|aadhe|adhe|atheeng|adheng)[a-z]*)(?= )"
)


# "pannidunga", "maathidunga", "vandhuttu": endings that Hindi and English do not have.
TANGLISH_ENDING = re.compile(
    r"(?<= )(?!pannidunga)[a-z]{2,}(?:idunga|udunga|ikonga|ikkonga|uttu|iyum|kkum|achu)(?= )"
)


def clauses(t: str) -> list[str]:
    return [f" {c.strip()} " for c in t.split("|") if c.strip()]


def language(text: str) -> str | None:
    """Best guess for the customer's language, or None when there is nothing to go on."""
    if re.search(r"[\u0b80-\u0bff]", text):
        return "ta"
    if re.search(r"[\u0900-\u097f]", text):
        return "hi"
    t = tokens(text)
    tamil = len(WORDS.tanglish.findall(t)) + len(TANGLISH_ENDING.findall(t))
    # "main", "do" or "se" also turn up in English text, so they count for less.
    weak = len(WORDS.hinglish_weak.findall(t))
    hinglish = len(WORDS.hinglish.findall(t)) - 0.6 * weak
    english = len(WORDS.english.findall(t))
    if tamil and tamil >= max(hinglish, 1) and tamil >= english * 0.5:
        return "ta"
    if hinglish >= 1 and hinglish >= english * 0.5:
        return "hinglish"
    return "en" if english >= 3 else None  # "Yes, correct" does not mean switch to English
