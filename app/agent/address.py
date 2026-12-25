"""Pulls a corrected address out of a chat message, and masks it for the LLM.

Runs on our side only. Whatever it recognises as address text is replaced with [ADDRESS]
or [NUMBER], and only that masked copy may be sent to Gemini.
"""

import re

from app.agent.pincode import PIN, PIN_WORD, read_pincode
from app.agent.text import EVERYDAY, WORDS, clean, tokens

# Ten digits however they are grouped: 98765 43210, 987 654 3210, 98 76 54 32 10.
PHONE = re.compile(r"(?<!\d)(?:\+?91[ .-]{0,2}|0)?[6-9](?:[ .()-]{0,2}\d){9}(?!\d)")
PRICE = re.compile(  # "200 rs cheaper" is not house number 200
    r"(?:\brs\.? ?|₹ ?)\d+(?:/-)?|(?<![\w-])\d+ ?(?:rs|rupees?|rupaye|rupay|/-|रुपये|रुपए|ரூபாய்|ரூபா)(?!\w)",
    re.IGNORECASE,
)
# "Mere paas 500 ka note hai": they have money, they do not live near it.
I_HAVE_MONEY = re.compile(
    r"\d+ ?(?:ka |ke |ki |का |के |की |rupees? |rs )?(?:notes?|change|chhutt\w*|chutt\w*|cash|नोट|छुट्ट\S*|खुल्ल\S*|कैश|நோட்ட?\S*|சில்லற\S*)(?!\w)",
    re.IGNORECASE,
)
AT_SIGN = re.compile(r"\S+ ?@ ?\S+")  # emails and UPI ids
_STREET_NAME = (
    r"(?:[A-Za-z]+ ){1,3}(?:road|rd|street|nagar|colony|marg|villa|apartments?|society|lane)"
)
NOT_STREET = re.compile(
    rf"\bnot (?:the )?({_STREET_NAME})[ ,]+(?:but |its |it is |it's )+({_STREET_NAME})",
    re.IGNORECASE,
)
# "302 nahi 203", "flat 19 not 9", "makan 32 hai, 23 nahi", "change flat 9 to 19": a number
# that was wrong, and the right one. "23 nahi 32" is not 23, but "32, 23 nahi" is 32.
_NOT = r"(?:nahi+n?|nhi|नहीं|नही|இல்லைங்க|இல்லை|இல்ல|illai|illa)"
_IS = r"(?: ?,? ?(?:is|hai|h|है|nga|thaan|dhaan|sir|ji|ங்க|தான்))*"
_KIND = r"(?:(?:flat|house|door|plot|room|makan|ghar|gali|galli|lane|street|sector|block|number|no|गली|मकान|फ्लैट|नंबर|எண்) ?)*"
_RIGHT, _WRONG = (rf"(?P<{side}>(?:[A-Za-z][-/]?)?\d[\w/-]*)" for side in ("right", "wrong"))
CORRECTIONS = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        rf"(?<![\w/-]){_RIGHT}{_IS},? not (?:the )?{_KIND}{_WRONG}",
        rf"(?<![\w/-]){_RIGHT}{_IS}[ ,]+{_KIND}{_WRONG} {_NOT}{_IS}(?=\s*(?:$|[,.;!]))",
        rf"(?<![\w/-]){_WRONG}\s*{_NOT}[ ,]+(?:hai |है |its |it is )?{_KIND}{_RIGHT}",
        rf"\bnot {_KIND}{_WRONG}[ ,]+(?:but |its |it is |it's )*{_KIND}{_RIGHT}",
        rf"\bchange (?:the |my |from )*{_KIND}{_WRONG} to {_KIND}{_RIGHT}",
        rf"(?<![\w/-]){_WRONG} (?:ki jagah|ke badle|ke bajay|की जगह|के बदले|ku badhila?|க்கு பதிலா?க?) {_KIND}{_RIGHT}",
        rf"(?<![\w/-]){_RIGHT} instead of {_KIND}{_WRONG}",
    )
]

# "House number mattum thappu, 180 nu irukanum", "45 नंबर मकान": all it says is a house number.
_HOUSE = r"(?:house|door|flat|makan|ghar|plot|veetu|veettu|मकान|घर|फ्लैट|प्लॉट|வீட்டு|கதவு|பிளாட்)"
_NUMBER = r"(?:number|num|no|nambar|नंबर|नम्बर|நம்பர்|எண்)"
_CHANGE = (
    r"(?:thappu|thappaa? p[ou]t+\w*|thavaru|wrong|galat (?:likh|daal|dal|bhej|de)\w*(?: (?:diya|di|gaya|gayi))?|galat|incorrect|change|badal\w*|maath\w*"
    r"|(?:गलत|ग़लत) (?:लिख|डाल|भेज|दे)\S*(?: (?:दिया|दी|गया|गई))?|गलत|ग़लत|बदल\S*|தப்பா போட்\S*|தப்பு|தவறு|மாத்த\S*)"
)
HOUSE_NUMBER_WRONG = re.compile(
    rf"(?:(?:sirf|only|just|bas|सिर्फ|केवल|बस) )?(?<!\w)({_HOUSE}) ?(?:(?:ka|का) )?{_NUMBER}(?: (?:mattum|only|bas|is|hai|h|है|மட்டும்))* {_CHANGE}"
    r"(?:[\s,.:\-]+|(?<!\w)(?:hai|h|it is|it's|its|it should be|should be|correct|sahi|is|one|to|ko|please|है|सही|को)(?!\w))*(?<!\w)(\d{1,4}[A-Za-z]?)(?!\w)"
    r"(?: (?:nu |னு )?(?:irukanum|irukkanum|இருக்கணும்|hona chahiye|kar do|kardo|kar dijiye|होना चाहिए|कर दो|कर दीजिए|है|hai))?",
    re.IGNORECASE,
)
# "Building ka naam Shanti Niketan hai, Sadan nahi": a name with one wrong word in it.
_NAME_WORDS = r"[^\s\d,.;!?]+(?: [^\s\d,.;!?]+){0,2}?"
NAME_CORRECTED = re.compile(
    r"(?<!\w)(?:building|society|apartments?|colony|road|street|gali|area|house|बिल्डिंग|इमारत|सोसाइटी|सोसायटी|अपार्टमेंट|कॉलोनी|रोड|सड़क|गली|அபார்ட்மெண்ட்|பில்டிங்|தெரு|காலனி) (?:(?:ka|ki|का|की|oda) )?"
    rf"(?:name|naam|नाम|peru|per|பேர்|பெயர்)(?: (?:is|hai|है))? (?P<right>{_NAME_WORDS}){_IS},? "
    rf"(?:not (?P<not>{_NAME_WORDS})(?=\s*(?:$|[,.;!।]))|(?P<nahi>{_NAME_WORDS}) {_NOT}{_IS})",
    re.IGNORECASE,
)
NUMBER_THEN_HOUSE = re.compile(
    rf"(?<![\w/-])(\d{{1,4}}[A-Za-z]?) {_NUMBER} ({_HOUSE})(?![\w\u0900-\u0dff])", re.IGNORECASE
)

BEFORE_PLACE = r"(?:near by|nearby|near to|near|nr\.?|opposite to|opposite|opp\.?|behind|beside|next to|in front of|close to|adjacent to|backside of)"
JUST = r"(?:thik |theek |bilkul |just |ekdum |ठीक |बिल्कुल |एकदम )?"
AFTER_PLACE = rf"(?:k[e]? {JUST}(?:paas|pas|pass|samne|saamne|piche|peeche|bagal|upar|uper|niche|neeche)(?: mein| me| hi)*|के {JUST}(?:पास|सामने|पीछे|बगल|नज़दीक|नजदीक|ऊपर|नीचे)(?: में| ही)*|அருகில்|அருகே|பக்கத்தில்|பக்கத்தில|பக்கத்துல|பக்கம்|எதிரில்|எதிரே|எதிர்ல|எதிர்புறம்|பின்னால்|பின்னாடி|(?:மேல|மேலே|மேல்|கீழ|கீழே)(?! வ)|kitta|(?:ku |kku )?(?:pinnadi|pinnaadi|pinnala)|pakkathula|pakkathila|pakkathil|pakathula|pakkam|arugil|edhire|ethire|edhirla|ethirla)"
# "Bete ke paas" is near my son, not near a landmark.
NOT_A_PLACE = re.compile(
    r"\b(?:missing|wrong|galat|nahi|not|chhuta|bete|beti|bhai|doctor|dr|mere|hamare|aapke|courier|uncle|aunty|dost|friend|a[dt]h?uk+u|i[dt]h?uk+u)\b"
    r"|बेटे|बेटी|भाई|डॉक्टर|मेरे|हमारे|आपके|दोस्त|नहीं|गलत|कूरियर|कुरियर|डिलीवरी|என்|உங்க|கூரியர்|டெலிவரி|delivery boy",
    re.IGNORECASE,
)
# "Appa kitta kekkanum", "guard ke paas de dena". But "Mother Dairy ke paas" is a place.
PERSON = re.compile(
    r"^(?:(?:my|mere|meri|mera|hamare|apne|the|your|aapke|en|enga|unga|periya|delivery|मेरे|मेरी|हमारे|अपने|என்|எங்க) )*"
    r"(?:husband|wife|appa|amma|mummy|mumma|mom|mother|papa|dad|father|son|daughter|sister|brother|bhabhi|didi|maa|pati"
    r"|patni|biwi|akka|anna|thambi|thangachi|paati|thatha|mama|mami|chacha|chachi|officer|manager|neighbou?r|padosi"
    r"|security|guard|watchman|rider|boy|boss|owner|maid|senior|supervisor|family|sir|madam|yaar\w*|oruthar"
    r"|avan|aval|avar|avanga|paiyan|payyan|ponnu|magan|magal|manaivi|kanavar|அவன்|அவள்|அவர்|அவங்க|பையன்|பொண்ணு|மகன்|மகள்"
    r"|मम्मी|पापा|माँ|मां|पिताजी|पति|पत्नी|बीवी|भाभी|दीदी|चाचा|चाची|गार्ड|पड़ोसी|चौकीदार|मैनेजर"
    r"|அப்பா|அம்மா|அக்கா|அண்ணா|தம்பி|கணவர்|மனைவி|பாட்டி|தாத்தா|மாமா|மாமி|செக்யூரிட்டி|வாட்ச்மேன்)(?: ji| sir| जी)?$",
    re.IGNORECASE,
)
# Signs that a chunk is a sentence about a place, not its name.
SENTENCE = re.compile(
    r"\b(?:is|are|was|were|since|because|cant|can't|cannot|pay|cheaper|wrong|correct|only|just add|add|tha|thi|hoon|karna|karni"
    r"|galat|baki|baaki|pincode|pin code|address|my|your|he|she|they|i|we|not working|\d+ days?|same (?:as|to|hai|thing|only)"
    r"|(?:by|in|give|paying) cash|cash (?:dunga|dungi|denge|de|on|ready)|(?:sahi|wahi|same|right|galat) (?:hai|h|tha)"
    r"|likh (?:do|lo|dijiye|lijiye|dena|lena|diya|kar)|(?:kar|karo) (?:do|dijiye|dena|lo)|the rider|your rider"
    r"|vandhu|vanthu|varanum|kudukk?anum|kodukk?anum)\b"
    r"|(?<!\S)(?:गलत|सही|वही|बाकी|पिन ?कोड|पता|एड्रेस|लिख(?:ो|ना|िए)?|जोड़(?:ो|ना)?|करना|था|थी|हूँ|பின் ?கோடு|அட்ரஸ்|முகவரி|சரி|தப்பு|தவறு"
    r"|சேர்[^\s,.]*|சேத்து[^\s,.]*|வந்து|வரணும்|குடுக்கணும்|கொடுக்கணும்|ஈஸியா[^\s,.]*|சுலபமா[^\s,.]*|आसानी से|[^\s,.]+(?:ங்க|ன்னு|லாம்|லாமே))(?=[\s,.]|$)"
    # "You can find it easily"
    r"|\b(?:easy to (?:find|spot|reach)|easily|aa?sani se|mil (?:jayega|jaega|jaayega)|kandu ?pidi\w*)\b",
    re.IGNORECASE,
)
# "landmark me X likh do", "landmark add karna tha - X", "लैंडमार्क के लिए X लिख लीजिए"
AROUND_LANDMARK = re.compile(
    r"^(?:(?:me|mein|mai|add|karna|karo|kar do|kar lo|kar dijiye|tha|hai|likho|likh do|likh lo|ke liye|for|as|bhi|to|please|pls|ka|ku|ah)\b[\s:\-–]*|[\s:\-–]+|(?:में|के लिए|जोड़ना|है|था|का)(?:\s+|$))+"
    r"|\s+(?:(?:add|note|mention|save|update|put)(?: it| that| karo| kar do| kar lo| kar dijiye| pannunga| pannidunga| panni\w*)?|likh\w*(?: do| lo| dijiye| lijiye| dena| lena)?|daal(?: do| dijiye| dena)|dal do"
    r"|लिख(?: दो| लो| दीजिए| लीजिए| देना| लेना)|डाल(?: दो| दीजिए)|नोट कर(?: लो| लीजिए| दो)|जोड़(?: दो| दीजिए)|(?:இருக்குன்னு|இருக்குனு|ன்னு)?\s*(?:சேர்த்து\S*|சேத்து\S*|போட்டு\S*|போடுங்க|நோட் \S+|எழுதி\S*))$",
    re.IGNORECASE,
)
LABELS = re.compile(
    r"\b(?:number|num|no|name|and|aur|both|details|bas|only|just|sirf|wal[aie]|vali|hai|h|ye|yeh|bhi)\b|बस|सिर्फ|वाल[ाीे]|है|ये|यह|भी|नंबर|नम्बर|नाम|और|घर|நம்பர்|எண்|பேர்|பெயர்|வீட்டு|மாத்தம்|மாற்றம்|அதுல|இல்ல",
    re.IGNORECASE,
)
# "400013 likha hai, hona chahiye 400021": what is written there is not a street.
WRITTEN = re.compile(
    r"\b(?:written|shown|showing|shows|entered|typed|given|mentioned|likha|likhi|likhaa|diya|dala|daala|nu|potturuk\w*|potruk\w*|irukku?)\b"
    r"|लिखा|लिखी|दिया|डाला|डला|(?<!\S)னு(?!\S)|போட்டிருக்\S*|போட்டுருக்\S*|எழுதி\S*|இருக்கு",
    re.IGNORECASE,
)
LANDMARK_WORD = r"(?:land ?mark|लैंडमार्क|லேண்ட்மார்க்|அடையாளத்துக்கு|அடையாளமா|அடையாளம்)"
_PLACE = r"([^,;।|\n]+?)"
# "Adyar. Ganapathy Stores pakkathula": the place starts after the full stop, but not after "St."
_LAST_PLACE = r"((?:(?!(?<!\b(?:dr|st|mr|no))\.\s)[^,;।|\n])+?)"
_END = rf"(?=\s*(?:[,;।|\n]|\.(?:\s|$)|$|(?:and )?{PIN_WORD}\b|\d{{5,6}}\b))"
LANDMARKS = [
    re.compile(
        rf"\b{LANDMARK_WORD}\s*(?:is|hai|है|:|-|=)*\s*(?:{BEFORE_PLACE}\s+)?{_PLACE}{_END}",
        re.IGNORECASE,
    ),
    re.compile(rf"(?:^|(?<=[,;।|\n.]))\s*{_LAST_PLACE}\s+{AFTER_PLACE}(?!\w)", re.IGNORECASE),
    re.compile(rf"(?<!\w){BEFORE_PLACE}\s+(?:the |to )?{_PLACE}{_END}", re.IGNORECASE),
    # "Paas mein Hanuman mandir hai", "அருகில் பிள்ளையார் கோவில் உள்ளது"
    re.compile(
        r"(?:^|(?<=[,;।|\n.]))\s*(?:(?:(?:mere |hamare |मेरे |हमारे )?(?:ghar ke |घर के )?|வீட்டுக்கு |வீட்டு )"
        r"(?:paas|bagal|samne|saamne|peeche|piche|पास|बगल|सामने|पीछे)(?: mein| me| hi| में| ही)*"
        r"|அருகில்|அருகே|பக்கத்தில்|பக்கத்துல|எதிரில்|எதிர்ல|எதிரே|pakkathula|arugil|edhirla)"
        rf"\s+(?:ek |एक |ஒரு |oru )?{_PLACE}\s+(?:hai|है|உள்ளது|இருக்கு\S*|இருக்கிறது|irukku|iruku){_END}",
        re.IGNORECASE,
    ),
]

# Words that make a chunk of text look like an address line.
ADDRESS_WORDS = re.compile(
    r"\b(?:flat|house|home no|plot|block|sector|sec|road|rd|street|st|nagar|colony|apartments?|apts?|appartment"
    r"|society|lane|cross|main|floor|flr|tower|villa|layout|phase|stage|gali|galli|mohalla|chowk|marg"
    r"|nilayam|illam|sadan|kutir|nivas|wada|wing|room|door|h ?no|d ?no|building|bldg|enclave|park|vihar|puram|salai|theru|garden|gardens|residency"
    r"|mansion|niketan|heights|extension|extn|bazar|bazaar|market|quarters?|chawl|niwas|bhavan|bhawan|manzil|complex|avenue"
    r"|ward|village|post|hostel|pg|ngr|peth|ganj|wadi|qr no|qtr no|qtr|makan|ghar no|ghar number|terrace|plaza|estate|township)\b"
    r"|मकान|फ्लैट|फ़्लैट|गली|नगर|कॉलोनी|कालोनी|रोड|सड़क|मोहल्ला|सेक्टर|अपार्टमेंट|टावर|ब्लॉक|मार्ग|भवन|पेठ|वाडा|प्लॉट|विहार|बिल्डिंग|इमारत|सोसाइटी|सोसायटी|मंज़िल|मंजिल|एन्क्लेव"
    r"|தெரு|சாலை|நகர்|வீடு|பிளாட்|ஃப்ளாட்|மாடி|வீதி|நிலையம்|அபார்ட்மெண்ட்|காலனி|கதவு எண்|ரோடு|கிராஸ்|வீட்டு (?:எண்|நம்பர்)|பிளாக்|இல்லம்|மாளிகை|सदन|निवास|निकेतन",
    re.IGNORECASE,
)
HOUSE_NUMBER = re.compile(
    r"(?<![\w:])(?:[A-Za-z]{1,2}[-/ ]?)?\d{1,4}(?:[-/]?[A-Za-z0-9]){0,12}(?![\w:])"
)

_FLOOR_WORD = r"(?:floor|flr|manzil|mala|मंज़िल|मंजिल|மாடி)"
_FLOOR = rf"\d{{1,2}}(?:st|nd|rd|th|वीं|வது)? ?{_FLOOR_WORD}"
_ANY_FLOOR = rf"(?:{_FLOOR}|\d{{1,2}}(?:st|nd|rd|th)\b)"  # "4th floor, not 3rd"
# "The lift in our building is broken and I am on the 6th floor" is about the stairs. We have the
# address. ("3rd floor, no lift" is short enough to add the floor to it.)
THE_LIFT = re.compile(
    r"\b(?:lift|elevator|stairs|seedhi\w*)\b|लिफ्ट|लिफ़्ट|सीढ़ी|லிஃப்ட்|லிப்ட்|படி ஏறி", re.IGNORECASE
)
# "Only if he comes up to the 6th floor", "6th floor tak aaye": how far to climb, no new address.
COME_UP = re.compile(
    rf"\b(?:come|comes|bring|brings|bringing|carry|carries|climb|climbs|deliver|delivers)(?: it)?(?: all the way)?(?: up)?(?: to)?(?: the| my)? {_FLOOR}"
    rf"|{_FLOOR} (?:tak|तक|varaikkum|varai|வரைக்கும்|வரை) (?:aa|le|la|pahu|chad|आ|ले|ला|पहु|चढ़|va|kondu|வ|கொண்டு)",
    re.IGNORECASE,
)
FLOOR_NOT = re.compile(rf"({_FLOOR}),? not (?:the )?{_ANY_FLOOR}", re.IGNORECASE)
FLOOR_NAHI = re.compile(rf"{_ANY_FLOOR} {_NOT},? ({_FLOOR})", re.IGNORECASE)
_BLOCK = r"\b(block|wing|tower|sector)"
BLOCK_NOT = re.compile(
    rf"{_BLOCK} ([A-Za-z]),? not (?:(?:block|wing|tower|sector) )?[A-Za-z]\b", re.IGNORECASE
)
BLOCK_NAHI = re.compile(
    rf"{_BLOCK} [A-Za-z] {_NOT},? (?:(?:block|wing|tower|sector) )?([A-Za-z])\b", re.IGNORECASE
)
_LETTER = r"\b([A-Za-z]) (block|wing|tower)"
LETTER_NOT = re.compile(
    rf"{_LETTER},? not (?:the )?[A-Za-z]\b(?: (?:block|wing|tower)\b)?", re.IGNORECASE
)
LETTER_NAHI = re.compile(rf"\b[A-Za-z] (?:block|wing|tower) {_NOT},? {_LETTER}\b", re.IGNORECASE)
ABOUT_TIME = re.compile(
    r"\b(?:baje|bje|am|pm|o'?clock|ko|date|tarikh|come|aana|aao|deliver|send|bhej\w*|mani\w*|vaanga|at)\b|बजे|(?<!\S)को(?!\S)|तारीख|மணி|தேதி|வாங்க",
    re.IGNORECASE,
)

# In "Budhwar Peth", "Link Road" and "Friday market" the first word is a name, not a day or a
# payment. So the one or two words in front of these never count as talk about something else.
NAMED = (
    r"nagar|ngr|colony|road|rd|street|marg|gali|galli|vihar|enclave|apartments?|apts?|society|villa|layout"
    r"|gardens?|residency|heights|baza+r|market|chowk|circle|peth|pet|ganj|pur|puram|wadi|salai|theru|bhavan|bhawan"
    r"|niwas|illam|nilayam|kudil|sadan|kunj|dham|kutir|mansion|court|arcade|manzil|complex|plaza|towers?|estate|park|extension|mohalla|chawl|building|village|nivas|wada|kutumb"
    r"|पेठ|नगर|रोड|मार्ग|गली|कॉलोनी|बाज़ार|बाजार|वाडा|विहार|भवन|निवास|தெரு|சாலை|நகர்|ரோடு|வீதி|நிலையம்|இல்லம்|காலனி"
)
PLACES = (
    r"mandir|masjid|mosque|temple|church|gurudwara|dargah|kovil|koil|palli|station|stand|stop|depot|gate|factory|studio"
    r"|atm|bank|school|college|hospital|clinic|hotel|restaurant|dhaba|bakery|dairy|sweets?|stores?|shop|dukaan|dukan"
    r"|kirana|medicals?|pharmacy|mall|cinema|theatre|theater|ground|maidan|stadium|office|signal|bridge|flyover|tank"
    r"|pump|library|court|thana|godown|workshop|garage|gym|salon|parlou?r|cafe|post|club|hall|kadai|lake|talab"
    r"|मंदिर|मस्जिद|स्टेशन|बैंक|स्कूल|अस्पताल|दुकान|बाज़ार|बाजार|चौक|கோவில்|கோயில்|கடை|பள்ளி|வங்கி|ஸ்டேஷன்"
)
SLASHED_HOUSE = re.compile(r"^\d{1,4}/\d{1,4}[A-Za-z]?(?= [^\W\d])")  # "14/2 Lakshmi Nivas"
_NAME = (
    r"(?!(?:to|at|in|on|near|the|a|and|or|is|my|our|this|that|not|no|please|deliver|send|come|bring|ko|ke|ki|ka|mein|me"
    r"|main|par|pe|se|aur|ya|hai|nahi|mera|mere|kal|aaj|parso|abhi|today|tomorrow|tonight|naalaikku|innaikku)\b)(?:[^\W\d\u0900-\u0dff]|[\u0900-\u0963\u0971-\u097f\u0b80-\u0be5])+"
)
NAMED_PLACE = re.compile(
    rf"(?<!\S)(?:{_NAME} ){{1,2}}(?:{NAMED}|{PLACES})(?!\w)|\b(?:hotel|cafe|cinema|dr) (?:{_NAME} ?){{1,2}}",
    re.IGNORECASE,
)
ENDS_IN_PLACE = re.compile(
    rf"^(?:\S+ ){{0,5}}(?:{NAMED}|{PLACES})$|^(?:hotel|cafe|cinema) (?:\S+ ?){{1,4}}$",
    re.IGNORECASE,
)
BUSINESS = re.compile(
    r"(?<!\w)(?:stores?|shop|medicals?|pharmacy|chemists?|clinic|hospital|bank|school|college|academy|institute|hotel|restaurant|cafe|bakery|sweets|textiles?|silks|electronics|electricals|motors|garage"
    r"|salon|parlou?r|boutique|studio|mart|supermarket|kirana|general|traders|trading|enterprises?|agenc(?:y|ies)|industries|tech|technologies|solutions|systems|software|services|consultancy|labs?"
    r"|jewell?ers|furniture|hardware|opticals|tailors|library|gym|office|company|co|corp|inc|ltd|limited|pvt|llp|& sons|दुकान|स्टोर|मेडिकल|क्लिनिक|अस्पताल|स्कूल|कॉलेज|बैंक|होटल|कंपनी|ऑफिस"
    r"|கடை|ஸ்டோர்\S*|மெடிக்கல்\S*|பேங்க்|வங்கி|ஹோட்டல்|ஸ்கூல்|பள்ளி|கம்பெனி|மருத்துவமனை|கிளினிக்)(?![\w\u0900-\u0dff])",
    re.IGNORECASE,
)
OFFICE_FLOOR = re.compile(
    r"(?:\d{1,2}(?:st|nd|rd|th)?|ground|first|second|third|fourth|fifth) floor|(?:office|suite|unit|level)\b",
    re.IGNORECASE,
)
# Parts that can be corrected on their own: "3rd floor", "tower B", "sector 5", "street no 4".
_NO = r"(?:(?: ?no| ?number| ?num| ?नंबर| ?नं)?[ .:]*)"
_ID = r"(?:\d{1,3}[A-Za-z]?|[A-Za-z])"
SMALL_PARTS = {
    "floor": re.compile(
        r"(?<!\S)(?:\d{1,2}(?:वीं|वी|री|ली)? ?|(?:पहली|दूसरी|तीसरी|चौथी|पाँचवीं|पांचवीं) )(?:मंज़िल|मंजिल)(?![^\s,.])"
        r"|(?<!\S)(?:\d{1,2}(?:வது|ஆவது)? ?|(?:முதல்|இரண்டாவது|ரெண்டாவது|மூன்றாவது|மூணாவது) )மாடி(?![^\s,.])|"
        r"\b(?:(?:\d{1,2} ?(?:st|nd|rd|th)?|ground|first|second|third|fourth|fifth|top|last) (?:floor|flr|mala|manzil)"
        r"|floor (?:no )?\d{1,2})\b", re.IGNORECASE,
    ),
    "tower": re.compile(rf"(?<!\S)(?:टावर|ब्लॉक|विंग|பிளாக்){_NO} ?{_ID}(?!\w)|\b(?:(?:tower|wing|block|building|bldg){_NO} ?{_ID}|{_ID} (?:tower|wing|block))\b", re.IGNORECASE),
    "sector": re.compile(rf"(?<!\S)(?:सेक्टर|फेज|வார்டு){_NO} ?{_ID}(?!\w)|\b(?:sector|sec|phase|stage|ward){_NO} ?{_ID}\b", re.IGNORECASE),
    "lane": re.compile(
        rf"(?<!\S)(?:गली|क्रॉस|கிராஸ்){_NO} ?\d{{1,3}}(?!\w)|"
        rf"\b(?:(?:street|gali|galli|lane|cross|main|road){_NO} ?\d{{1,3}}|\d{{1,3}}(?:st|nd|rd|th) (?:street|cross|main|lane|road))\b",
        re.IGNORECASE,
    ),
}  # fmt: skip
AROUND_A_FLOOR = re.compile(
    r"\b(?:lift (?:is )?(?:not working|broken|nahi|band|kharab|illa)|no lift|enga|en|veedu|naanga|i|im|i'm|am|we|we're|are|its|it's|is|my|our|the|on|in|at|to|live|lives|stay|deliver|come|there|please|flat|house|ghar|mera"
    r"|mere|hamara|main|mai|mein|me|pe|par|ko|ka|ke|hu|hun|hoon|hai|hain|rehta|rehte|rehti|rahta|rahte|rahti|dena|de|do|dijiye|aana|lana"
    r"|wala|wale|la|irukken|irukkom|irukku|vaanga|kudunga)\b|(?<!\S)(?:मैं|हम|में|पर|को|पे|हूँ|हूं|है|हैं|रहता|रहते|रहती|घर|मेरा|हमारा|देना|दो|आना|लिफ्ट नहीं"
    r"|ல|எங்க|எங்கள்|என்|வீடு|வீட்டுல|நாங்க|நான்|இருக்கேன்|இருக்கோம்|இருக்கு|வாங்க|குடுங்க)(?!\S)",
    re.IGNORECASE,
)
STREET = re.compile(
    r"\b(?:road|rd|street|marg|salai|theru)$|(?:रोड|सड़क|मार्ग|தெரு|சாலை|ரோடு)$", re.IGNORECASE
)

# Lead-ins such as "The address is wrong. It is ..." carry no address themselves.
INTRO = re.compile(
    r"(?:(?:my |the |full |correct |right |new |sahi |pura |poora |complete |naya |mera )*(?:address|adress|addr|pata)"
    r"\s*(?:is|hai|ye hai|yeh hai|note karo|likho|likh lo)?\s*[:\-]\s*"
    r"|(?:my |the |full |correct |right |new |complete |actual )+(?:address|adress) (?:is|should be)\s+(?!wrong|not|incorrect|galat|missing|incomplete)"
    r"|(?:sahi|pura|poora|naya|mera) (?:address|pata)\s*(?:hai|ye hai|yeh hai)?\s+(?!galat|wrong)"
    # "Pudhu address 7B, Lakshmi Sadan", "pudhu address ezhudhikonga: 19, Roja Mansion"
    r"|(?:pudhu|puthu|pudhiya|puthiya|sariyana|naya|new) (?:address|adress|mugavari|pata)\s+(?=\d)"
    r"|(?:(?:address|adress|addr|pata)|(?:पता|एड्रेस|முகவரி|அட்ரஸ்))(?:\s+(?!(?:flat|house|door|plot|room|pin|land|street|road|no|number)\b)[^\s:,.\d]+){1,3}\s*:\s*"
    r"|\b(?:road|street|building|society|colony|area|apartment|flat|house) name (?:is|hai)?\s+"
    r"|\b(?:(?:my|our|the|new) )*(?:house|home|place) is (?:at |now )*(?=\d\S* [^\W\d])"
    r"|\b(?:shifted|moved) (?:to|in|into) (?:at |a )?(?:(?:new|my|our) )*(?:(?:place|home|address|house)(?: at| is)?[,:]? )?(?=(?:flat|house|door|plot|room|shop|h\.? ?no|d\.? ?no)\b|\d+[a-z]?[,/-])"
    r"|\bit is\s+|\bits\s+|\bit's\s+|\bit should be\s+|(?:सही |पूरा |नया |मेरा )+(?:पता|एड्रेस)\s*(?:है|यह है|ये है|लिखिए|लिख लीजिए|लिखो|लिख लो|नोट कीजिए|नोट करें|नोट कर लो)?\s*[:\-,]?\s*(?!गलत)"
    r"|(?:சரியான |முழு |புதிய |புது |என் )+(?:முகவரி|அட்ரஸ்)(?: இது| இதுதான்)?\s*[:\-,]?\s*(?!தவறு))",
    re.IGNORECASE,
)
CHATTER = re.compile(
    # "Hanuman mandir nahi", "not 3rd floor", "flat 5 is right but"
    r"^(?:not .*|.*[^\d\s] (?:nahi+n?|nhi|not|illa|नहीं|இல்ல|இல்லை)(?: hai| है)?|(?:pin|pin ?code|पिन)(?: bhi| also| भी)*"
    r"|.*\b(?:is|are|hai|to) (?:right|correct|fine|ok|sahi|theek)(?: hai)?(?: but| lekin| par)?|.*\b(?:address|adress|pata)\b.*\b(?:wrong|galat|incorrect|not correct|missing|incomplete|change|update|badal\w*|adhoora)\b.*"
    r"|.*\b(?:wrong|galat|incorrect|incomplete|change|update)\b.*\b(?:address|adress|pata)\b.*"
    r"|.*\b(?:house|flat|ghar|door)\b.*\b(?:no|number|num)\b.*\b(?:missing|galat|wrong|nahi|not)\b.*"
    r"|.*(?:पता|एड्रेस|मकान नंबर|घर का नंबर).*(?:गलत|ग़लत|अधूरा|छूट|नहीं).*"
    r"|.*(?:முகவரி|அட்ரஸ்|வீட்டு எண்).*(?:தவறு|தப்பு|இல்லை|விடுபட்).*"
    # "We have moved": they mention a house, but it is not the address
    r"|.*(?:\b(?:house|home|ghar|flat|place|veedu)\b|घर|मकान|வீடு).*(?:\b(?:shift\w*|moved|badal\w*|change\w*|maari\w*)\b|बदल|शिफ्ट|மாறி|மாத்தி|ஷிஃப்ட்).*"
    r"|(?:we|i|we have|i have|we've|i've|hum|hum log|हम|हम लोग|நாங்க) (?:have )?(?:shifted|moved|shift).*"
    r"|(?:full |correct |new |my |the )*(?:address|adress|pata|पता|முகவரி)(?: is| hai| है)?"
    # what is left of "Hanuman mandir ke bagal me padta h"
    r"|(?:padta|padti|padega|aata|milega|dikhega|dhan|dhaan|thaan|irukku|தான்|இருக்கு|पड़ता|पड़ेगा|आता|मिलेगा)(?: hai| h| है)*"
    r"|(?:wrong|galat|correct|right|sahi|use|instead of|earlier i gave|correct one is|new|old|likho|karo|change|to)(?: hai| है)?"
    r"|(?:(?:there is |there's )?(?:no|without) |the )?(?:lift|elevator|लिफ्ट|லிஃப்ட்)(?!\w).*"
    r"|(?:thappaa? pot\w*|தப்பா போட்\S*|galat (?:likh|daal|dal|de|bhej)\w*.*|(?:गलत|ग़लत) (?:लिख|डाल|दे|भेज)\S*.*|typo|my bad|my mistake|by mistake)"
    r"|(?:oh+|oho+|ayyo|arre|are|सॉरी|सारी|ओह|ओहो|अरे|சாரி|ஸாரி|ஐயோ|அய்யோ|sorry|ok|okay|yes|no|haan|nahi|ji|please|pls|hi|hello|thanks|हाँ|हां|जी|नहीं|माफ़ कीजिए|माफ कीजिए|ஆம்|சரி|இல்லை|மன்னிக்கவும்))$",
    re.IGNORECASE,
)
# Trimmed from both ends of an address line.
EDGE_NOISE = re.compile(
    r"^(?:(?:but|lekin|add|also|bhi|then|wala|correct one|use|deliver|send|bring|come|bhej(?:o|na|do)?|to|at|it|is|its|the address|address|my|new|on|and|aur|please|pls|sorry|no|yes|oh+|oho+|ayyo|are|सॉरी|सारी|ओह|ओहो|अरे|சாரி|ஸாரி|ஐயோ|அய்யோ|thappaa? pottu?t?en|தப்பா போட்டுட்டேன்"
    r"|nahi|nhi|नहीं|illa|இல்ல|arre|haan|kindly|in|par|pe|ko|mein|main|i live|i stay|i am|we are|full|correct|sahi|ye|yeh|hai|है|और|कृपया|now|ab|अब|ippo|இப்போ|இப்ப|இப்போது)[\s:,\-]+)+"
    r"|(?:[\s,\-]+(?:also|too|sir|ji|madam|bhai|bhaiya|सर|जी|भैया|சார்|bhi|likho|likh do|hai|है|par|pe|ko|mein|please|pls|and|aur|bhej|do|bhejo|deliver|kar|karo|nu|maathunga|maathidunga|podunga|னு|மாத்துங்க|மாத்திடுங்க|போடுங்க|में|पर|को|भेजो|भेज|दीजिए|with|la|le|ku|dhaan|thaan|ஆகும்))+$",
    re.IGNORECASE,
)
# "Flat number is 203" on its own changes the number and keeps the street.
HOUSE_ONLY = re.compile(
    r"^(?:(?:my|the|its?|new|correct|sahi|mera|naya) )*(flat|house|door|plot|room|unit|shop|makan|ghar|veetu|veettu|qr|qtr|quarter|फ्लैट|मकान|घर|प्लॉट|வீடு|வீட்டு|கதவு|பிளாட்)?"
    r"[ .]*(?:(?:ka|का) )?(?:(?:number|num|nambar|no|नंबर|नम्बर|எண்|நம்பர்)(?![a-z])[ .]*)?(?:is|hai|है|:|-)?\s*"
    r"((?:[A-Za-z][-/ ]?)?\d{1,4}(?:[-/]?[A-Za-z0-9]{1,3})?)(?: (?:hai|है|thaan|dhaan|தான்|is (?:the |my )?(?:right |correct |new )?(?:number|no|one)|is (?:right|correct)))?$",
    re.IGNORECASE,
)
# "Flat 302, 400021, landmark nahi hai"
HAS_NO_LANDMARK = re.compile(
    rf"(?:(?<=^)|(?<=[,;।|\n.]))\s*(?:(?:there is |there's )?(?:no|not any|without) {LANDMARK_WORD}(?: here| nearby| there)?"
    rf"|(?:koi |कोई )?{LANDMARK_WORD} (?:is )?(?:koi |कोई )?(?:nahi+n?|nhi|none|nil|not there|illa\w*|नहीं|இல்ல\S*|எதுவும் இல்ல\S*))(?: hai| h| है)?\s*(?=[,;।|\n.]|$)",
    re.IGNORECASE,
)
# "Landmark hata do" names no place, and "near my gate" helps nobody.
NO_PLACE = re.compile(
    r"^(?:hata\w*|remove\w*|delete\w*|change\w*|badal\w*|हटा\S*|बदल\S*|(?:(?:main |front |my |mere |hamare )?(?:gate|door|house|home|ghar|place|building|society))$)",
    re.IGNORECASE,
)
# "Ramesh ke paas de dena": he takes the parcel, he is not a landmark.
HAND_IT_TO = re.compile(
    r"^\s*(?:hi |ही )?(?:de|chhod|chod|rakh|rakhwa|drop|kudu|kodu|kuduthu|दे|छोड़|रख|குடு|கொடு)"
    r"(?:nga|ngo|dunga| ?dena| ?do| ?dijiye| ?jana|\s*(?:देना|दो|दीजिए|जाना)|த்து\S*|ங்க)?(?!\w)",
    re.IGNORECASE,
)
# "Bus stand kitta vandhu call pannunga": where they meet the courier, not where they live.
MEET_THERE = re.compile(
    r"^\s*(?:vandhu|vanthu|vandhutu|aakar|aake|aa kar|aa ke|pahunch kar|pahuch kar|and call|then call|வந்து|வந்துட்டு|आकर|आके|आ कर|पहुँच कर|पहुंचकर)(?![\w\u0900-\u0dff])",
    re.IGNORECASE,
)
# "Flat 12 pocket C, Green Park, metro station ke paas": they send all of it once more.
WHOLE_ADDRESS = re.compile(
    r"^(?:(?:my|the|its|it's|new|full|address|is|sorry|no|mera|meri) )*(?:flat|house|h\.? ?no|d\.? ?no|door|plot|makan|ghar|room|qtr|quarter|फ्लैट|मकान|घर|प्लॉट|வீடு|வீட்டு|பிளாட்|கதவு)"
    r"\.?(?: ?(?:no|number|num|नंबर|எண்)\b)?[ .:#-]*\d[\w/-]*,? "
    rf"(?!{AFTER_PLACE})\S+ \S",
    re.IGNORECASE,
)
# "Mandir nahi masjid ke paas"
OTHER_PLACE = re.compile(rf"^[^,]*\S\s+{_NOT},?\s+(?=\S)", re.IGNORECASE)
NO_LANDMARK = re.compile(
    rf"^(?:no|none|nil|na|n/a|nothing|not needed|not required|no need|skip|leave it|dont know|don't know|do not know|not sure"
    rf"|no idea|(?:there is |there's |theres )?(?:no|not any) (?:{LANDMARK_WORD}|such).*|nahi+n?(?: hai)?(?: koi)?(?: {LANDMARK_WORD})?"
    r"|(?:(?:you |u )?(?:can |just )?ask any(?:one|body)|any(?:one|body) (?:will|can) (?:tell|show|guide)|every(?:one|body) knows|kisi se bhi (?:puch|pooch)|koi bhi bata"
    r"|किसी से भी पूछ|कोई भी बता|யாரை கேட்டாலும்|யார்கிட்ட கேட்டாலும்|yaara? kettalum).*"
    rf"|(?:pata|malum|maloom) nahi.*|(?:koi |kuch )?(?:{LANDMARK_WORD} )?(?:koi |kuch )?nahi+n?(?: hai| h)?|नहीं.*|(?:कोई |कुछ )?(?:{LANDMARK_WORD} )?नहीं.*|पता नहीं.*"
    rf"|(?:{LANDMARK_WORD} )?(?:எதுவும் )?(?:இல்லை|இல்ல|தெரியாது|வேண்டாம்).*|(?:{LANDMARK_WORD} )?(?:ethuvum )?(?:illa|illai|theriyathu|theriyala|venam)(?: .*)?)$",
    re.IGNORECASE,
)
# "Yes, there is a temple", "haan mandir hai paas mein"
LANDMARK_LEAD = re.compile(
    r"^(?:(?:yes|yeah|ya|ok|okay|haan|han|ha|ji|हाँ|हां|जी|ஆமா|ஆம்|aama)[\s,.]+)*"
    r"(?:(?:there is|there's|theres|we have|you will see|it is|its|it's|(?:my |our )?house is"
    r"|(?:mera |mere |hamara |hamare )?ghar(?: ke (?:paas|pas|samne|saamne|bagal)(?: mein| me| hi)*)?"
    r"|(?:मेरा |मेरे |हमारा |हमारे )?(?:घर|मकान)(?: के (?:पास|सामने|बगल)(?: में| ही)*)?|(?:எங்க |என் )?வீடு)\s+)?"
    rf"(?:{LANDMARK_WORD}\s+)?(?:(?:a|an|the|one|ek|एक|ஒரு|oru)\s+)?",
    re.IGNORECASE,
)
LANDMARK_TAIL = re.compile(
    r"(?:\s+(?:(?:you |u )?can ask any(?:one|body)|kisi se bhi (?:puch|pooch)\w*(?: lo| lena| lijiye)?|hai|h|है|there|nearby|near by|irukku|இருக்கு|(?:k[e]? |के )?(?:paas|pas|पास)(?: mein| me| में| hi)?|is there|only|padta|milega|dikhega|dekhiye|पड़ता|मिलेगा|दिखेगा|देखिए|paarunga|பாருங்க|இருக்குங்க|தான்|thaan))+$",
    re.IGNORECASE,
)

# "Ghar ka no 56 hai, baki address same"
REST_IS_SAME = re.compile(
    r"[\s,.]*(?<!\S)(?:baki|baaki|rest|remaining|other things|everything else|बाकी|மத்த\S*|மீதி\S*|matha\w*|meedhi)\s[^,.;]*"
    r"(?:same|sahi|wahi|theek|correct|right|सही|वही|सेम|ठीक|அதே|சரி|adhe|seri)\S*(?: (?:hai|h|है|dhaan|thaan|தான்))?",
    re.IGNORECASE,
)
# In "Park Street" and "Main Road" both words are address words, and still it is a name.
NAMED_BY_TWO = re.compile(
    r"\b(?:park|main|garden|market|post|village|block|hostel|plaza|cross|[a-z]) "
    r"(?:street|road|rd|colony|plaza|nagar|block|avenue|lane|layout|extension|enclave|view|residency|apartments?|complex)\b",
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


# "Metro Cinema irukku, athu pakkathula thaan": the second half only points back at the first.
POINTS_BACK = re.compile(
    rf"[,.]\s*(?:its?|it is|it's|we are|wo|woh|usi|us|uske|वो|वह|उसी|उस|उसके|athu|adhu|athukku|அது|அதுக்கு|அதுக்குப்)\b[^,]*?(?:near(?: that| it)?|paas|पास|सामने|बगल|{AFTER_PLACE}).*$",
    re.IGNORECASE,
)


def is_piece(line: str) -> bool:
    """Only a house number, a floor, a tower: it changes an address but is not one."""
    for pattern in SMALL_PARTS.values():
        line = pattern.sub(" ", line)
    line = _trim(re.sub(r"\s+", " ", line).strip(" ,"))
    return not line or bool(HOUSE_ONLY.match(line))


def names_a_place(line: str) -> bool:
    """ "12 Gandhi Nagar, Shiv Mandir ke paas" has its landmark inside the line."""
    return bool(re.search(rf"(?<!\w)(?:{BEFORE_PLACE}|{AFTER_PLACE})(?!\w)", line, re.IGNORECASE))


def city_for(pincode: str, on_file: str) -> str:
    return CITIES.get(pincode[:3], on_file)


def read_address(text: str, asked: str, is_other_talk) -> tuple[dict[str, str], str]:
    """Return the address parts found, and the text with every private bit masked.

    `is_other_talk(chunk)` says whether a chunk is about something else, such as a day or a
    payment, so "kal shaam ko bhej do" next to an address does not end up inside it.
    """
    talks_of_other = is_other_talk

    def is_other_talk(chunk: str) -> bool:
        if asked in ("address", "pincode"):
            chunk = SLASHED_HOUSE.sub("", chunk)
        return not HOUSE_ONLY.match(chunk) and talks_of_other(NAMED_PLACE.sub(" ", chunk))

    text = I_HAVE_MONEY.sub("[NUMBER]", AT_SIGN.sub("[NUMBER]", clean(text)))
    if asked == "landmark" and WHOLE_ADDRESS.match(text):
        asked = "address"
    text = PHONE.sub("[NUMBER]", text)
    parts: dict[str, str] = {}
    text, same = REST_IS_SAME.subn("", NOT_STREET.sub(r"it is \2", text))
    if name := NAME_CORRECTED.search(text):
        parts["wrong"], parts["right"] = name["not"] or name["nahi"], name["right"]
        text = f"{text[: name.start()]} {text[name.end() :]}"
    if fixed := _corrected_number(text := _corrected_piece(text)):
        text, *swap = fixed
        if swap[0]:
            parts["wrong"], parts["right"] = swap
    text = HOUSE_NUMBER_WRONG.sub(r"\1 no \2", text)

    text, none = HAS_NO_LANDMARK.subn(" ", text)
    if none:
        parts["landmark"] = ""
    if asked == "landmark" and not PIN.search(text) and "[" not in text:
        if NO_LANDMARK.match(text.strip(" .!")):
            return {**parts, "landmark": ""}, "[ADDRESS]"
        text = POINTS_BACK.sub("", text)
        place = LANDMARK_TAIL.sub("", LANDMARK_LEAD.sub("", text.strip(" .,!"))).strip(" .,!")
        is_place = place and not (
            is_other_talk(place) or _asks_us(text) or _is_house(place) or is_piece(place)
        )
        if place and not _asks_us(text) and ENDS_IN_PLACE.match(place):
            is_place = not talks_of_other(re.sub(r"\S+(?: \S+){0,3}$", "", place))
        if is_place and not any(p.search(text) for p in LANDMARKS[:1] + LANDMARKS[2:3]):
            place = re.sub(rf"\s+{AFTER_PLACE}.*$", "", OTHER_PLACE.sub("", place), flags=re.I)
            if len(place) > 1:
                return {**parts, "landmark": place}, "[ADDRESS]"

    pincode, text = read_pincode(
        text, asked, bool(ADDRESS_WORDS.search(text)) or asked == "address"
    )
    if pincode is not None:
        parts["pincode"] = pincode

    # "Any good place near Churchgate?" asks us something. It does not tell us where they live.
    told = (
        text if asked in ("address", "landmark", "pincode") else re.sub(r"[^,.!।]*\?", _blank, text)
    )
    if found := _find_landmark(told, asked, is_other_talk):
        place, (start, end) = found
        if place:
            parts["landmark"] = LANDMARK_TAIL.sub("", place) or place
        text = f"{text[:start]} | [ADDRESS] | {text[end:]}"

    before = text
    line, text = _read_line(text, asked, bool(parts.keys() - {"wrong", "right"}), is_other_talk)
    if line and asked == "opening" and THE_LIFT.search(before) and not is_piece(line):
        line, text = "", before
    if line:
        parts["line1"] = line
        if same:
            parts["rest"] = "same"
    return parts, re.sub(r"\s*\|[\s|]*", ", ", text).strip(" ,")


def _corrected_piece(text: str) -> str:
    """ "Block C not B", "3rd floor nahi 2nd floor": only the right one stays."""
    text = NUMBER_THEN_HOUSE.sub(r"\2 no \1", text)
    for pattern in (BLOCK_NAHI, BLOCK_NOT, LETTER_NAHI, LETTER_NOT):
        text = pattern.sub(r"\1 \2", text)
    return FLOOR_NOT.sub(r"\1", FLOOR_NAHI.sub(r"\1", text))


def _corrected_number(text: str) -> tuple[str, str, str] | None:
    """ "Gali 3 nahi 13": the text with only "gali 13" left, the wrong number and the right one."""
    m = next((m for p in CORRECTIONS if (m := p.search(text))), None)
    if not m or re.match(rf"\s*{_FLOOR_WORD}", text[m.end() :], re.IGNORECASE):
        return None  # "Flat 302, not 3rd floor"
    first = m.group()[: min(m.start("wrong"), m.start("right")) - m.start()]
    label = re.search(rf"{_KIND}$", first).group()
    fixed = f"{text[: m.start()]}{label}{m['right']}{text[m.end() :]}"
    clause = (
        re.split(r"[,.;!?\n|]", text[: m.start()])[-1]
        + re.split(r"[,.;!?\n|]", text[m.start() :])[0]
    )
    highest = max(int(re.search(r"\d+", m[side])[0]) for side in ("wrong", "right"))
    if not label and highest <= 31 and ABOUT_TIME.search(clause):
        # "come at 6 not 5", "24 nahi 25 ko"
        return fixed, "", ""
    return fixed, m["wrong"], m["right"]


def _blank(m: re.Match) -> str:
    return "?" * len(m.group())


def _asks_us(text: str) -> bool:
    return "?" in text or bool(WORDS.question_word.search(tokens(text)))


def _is_house(chunk: str) -> bool:
    return bool(HOUSE_ONLY.match(_trim(chunk.split(",")[-1])))


def merge_line(old: str, new: str) -> str:
    """Customers correct an address in pieces. Work out what this piece replaces."""
    if not old or new.lower() in old.lower():
        return old or new
    if HOUSE_ONLY.match(new):
        return _change_house(old, new)
    if is_piece(new):
        for kind, pattern in SMALL_PARTS.items():
            if piece := pattern.search(new):
                old = _change_piece(old, piece.group(), kind)
                new = pattern.sub(" ", new)
        left = _trim(re.sub(r"\s+", " ", new).strip(" ,"))
        return _change_house(old, left) if left else old
    if HOUSE_NUMBER.search(new):
        return new  # a whole new address
    parts = old.split(", ")
    streets = [i for i, part in enumerate(parts) if STREET.search(part)]
    if STREET.search(new) and "," not in new and streets:
        number = re.match(rf"{HOUSE_NUMBER.pattern} ", parts[streets[-1]])  # "12 Lake Road"
        parts[streets[-1]] = f"{number.group() if number else ''}{new}"
        return ", ".join(parts)
    return f"{old}, {new}"


def _change_house(old: str, new: str) -> str:
    house = HOUSE_ONLY.match(new)
    number = " ".join(p for p in ((house[1] or "").capitalize(), house[2]) if p)
    hidden = old
    for pattern in SMALL_PARTS.values():  # the 3 in "3rd floor" is not the house number
        hidden = pattern.sub(lambda m: "_" * len(m.group()), hidden)
    # Not \w+, which stops at the vowel signs of Hindi and Tamil.
    label = r"([^\s,]+)\s+(?:(?:no|number|नंबर|எண்)\.?\s*)?"
    current = re.search(rf"(?:{label})?{HOUSE_NUMBER.pattern}", hidden)
    if not current:
        return f"{number}, {old}"
    label = current[1] if current[1] and HOUSE_ONLY.match(f"{current[1]} 1") else None
    start = current.start() if label or not current[1] else current.end(1) + 1
    if label and not house[1]:
        number = f"{label} {house[2]}"
    return f"{old[:start]}{number}{old[current.end() :]}"


def _change_piece(old: str, piece: str, kind: str) -> str:
    if SMALL_PARTS[kind].search(old):
        return SMALL_PARTS[kind].sub(lambda _: piece, old, count=1)
    house, *rest = old.split(", ")
    if kind in ("floor", "tower") and HOUSE_NUMBER.search(house):
        return ", ".join([house, piece, *rest])
    return f"{old}, {piece}"


def _find_landmark(text: str, asked: str, is_other_talk) -> tuple[str, tuple[int, int]] | None:
    """The landmark and where it stands. An empty name means: only hide this part."""
    hide = None
    for i, pattern in enumerate(LANDMARKS):
        for m in reversed(list(pattern.finditer(text))):
            place = re.split(r"\s+(?:not|and not)\s", m[1].strip(), flags=re.IGNORECASE)[0]
            place = OTHER_PLACE.sub("", AROUND_LANDMARK.sub("", AROUND_LANDMARK.sub("", place)))
            place = _trim(place)
            place = re.sub(rf"\s+{AFTER_PLACE}$", "", LANDMARK_TAIL.sub("", place), flags=re.I)
            if len(place) < 3 or "[" in place or NOT_A_PLACE.search(place) or PERSON.match(place):
                continue
            if NO_PLACE.match(place):
                continue
            if HAND_IT_TO.match(text[m.end() :]) and not ENDS_IN_PLACE.match(place):
                continue
            if asked not in ("address", "landmark") and MEET_THERE.match(text[m.end() :]):
                continue
            # "Near tower 4" is a fine answer to "Is there a landmark?"
            house = HOUSE_NUMBER.search(place) and ADDRESS_WORDS.search(place)
            if i and (is_other_talk(place) or (house and asked != "landmark")):
                continue
            if SENTENCE.search(place):  # "the atm near my place is down since 2 days"
                hide = hide or ("", m.span())
                continue
            relation = re.match(rf"\s*({BEFORE_PLACE})", m.group(), re.IGNORECASE)
            if relation and relation[1].lower().startswith(("opp", "behind", "in front")):
                place = f"{relation[1].capitalize()} {place}"
            return place, m.span()
    return hide


def _read_line(text: str, asked: str, has_parts: bool, is_other_talk) -> tuple[str, str]:
    # "H.No. 12, 3rd St. East" must not be split at the dots.
    text = re.sub(
        r"\b(?:(h|d)\.\s*(?=no\b)|(no)\.\s*(?=\w*\d)|(?<=\d )(no)\.\s*(?=\w)|(apt|bldg|st|rd|flr|opp|nr|dr|mr|mrs)\.\s*(?=\w))",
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
        chunk = _just_the_floor(_trim(chunks[i]))
        if not chunk or "[" in chunk or CHATTER.match(chunk) or PRICE.search(chunk):
            continue
        if not expecting and COME_UP.search(chunk):
            continue
        number = HOUSE_NUMBER.search(chunk)
        word = ADDRESS_WORDS.search(chunk)
        if not number and (SENTENCE.search(chunk) or not _names_something(chunk)):
            continue
        other = is_other_talk(chunk)
        labelled = HOUSE_ONLY.match(chunk)
        strong = (
            (number and word)
            or (labelled and labelled[1])
            or any(p.search(chunk) for p in SMALL_PARTS.values())
            or ((number or word) and not other and (has_parts or expecting or intro or line))
        )
        continues = line and not other
        # "My son says it's his" is no address, "it's Shanti Niketan, 2nd floor" is.
        named = number or word or not re.match(r"\s*it", intro.group(), re.I) if intro else False
        volunteered = named and not other and len(chunk.split()) >= 2
        if line and re.fullmatch(r"\d{4,5}", chunk):  # half a pincode
            chunks[i] = " [NUMBER] "
            continue
        if CITY_NAMES.match(chunk):
            chunks[i] = " [ADDRESS] "
        elif strong or continues or volunteered:
            kept = _drop_other_talk(chunk, is_other_talk) if other else chunk
            line.append(_just_the_floor(kept))
            # "Kal shaam 2nd floor pe dena": the day has to stay readable.
            chunks[i] = chunks[i].replace(kept, " [ADDRESS] ") if other and kept else " [ADDRESS] "
    if line and has_parts and (at := _name_before(chunks, line[0], is_other_talk)) is not None:
        line.insert(0, _trim(chunks[at]))  # "WeWork, 5th floor, Embassy Park, 560038"
        chunks[at] = " [ADDRESS] "
    if not line and expecting and has_parts:  # "Shanti Niketan, near SBI ATM, 400021"
        for i in range(0, len(chunks), 2):
            chunk = _trim(chunks[i])
            if (
                chunk
                and "[" not in chunk
                and _names_something(WRITTEN.sub(" ", chunk))
                and not (CHATTER.match(chunk) or SENTENCE.search(chunk) or is_other_talk(chunk))
            ):
                line.append(chunk)
                chunks[i] = " [ADDRESS] "
    found = ", ".join(c for c in line if c)
    # A sentence that mentions a street ("your man went to another street") is not an address.
    story = WORDS.small_talk.search(tokens(found)) and not is_piece(found)  # "tower A" is none
    if found and not re.search(r"\d", found) and story:
        return "", text
    # One loose number or word is not an address unless we asked for one.
    house = HOUSE_ONLY.match(found)
    piece = is_piece(found) and any(p.search(found) for p in SMALL_PARTS.values())
    enough = len(line) > 1 or _is_full_line(found) or piece or (house and house[1])
    if not (has_parts or expecting or intro) and not enough:
        return "", text
    return found, head + "".join(chunks)


def _name_before(chunks: list[str], line: str, is_other_talk) -> int | None:
    """Where the name of a building, a shop or a company stands, right in front of the address.

    People put their own name there too, and that has no place in an address. So a name has to
    look like a business, or an office floor has to follow it.
    """
    first = next(i for i in range(0, len(chunks), 2) if "[ADDRESS]" in chunks[i])
    if first < 2:
        return None
    name = _trim(chunks[first - 2])
    if not re.search(r"[^\W\d_]{3}", name) or "[" in name or len(name.split()) > 4:
        return None
    if CHATTER.match(name) or SENTENCE.search(name) or is_other_talk(name):
        return None
    if ENDS_IN_PLACE.match(name) or BUSINESS.search(name):
        return first - 2
    if set(tokens(name).split()) & EVERYDAY:
        return None
    is_firm = re.fullmatch(r"[A-Z&]{2,6}|[A-Z][a-z]+[A-Z]\w*", name) or OFFICE_FLOOR.match(line)
    return first - 2 if is_firm else None


def _just_the_floor(chunk: str) -> str:
    """ "Im on the 3rd floor", "3rd floor pe hu lift nahi hai": the sentence is not the address."""
    piece = next((m for p in SMALL_PARTS.values() if (m := p.search(chunk))), None)
    if not piece:
        return chunk
    rest = AROUND_A_FLOOR.sub(" ", f"{chunk[: piece.start()]} {chunk[piece.end() :]}")
    return chunk if rest.strip(" ,.-") else piece.group()


def _names_something(chunk: str) -> bool:
    """ "House number, street, pincode are the same" has address words, but no address."""
    if NAMED_BY_TWO.search(chunk) or re.search(r"\b(?:tower|wing|block) a$", chunk, re.IGNORECASE):
        return True
    left = LABELS.sub(" ", ADDRESS_WORDS.sub(" ", chunk))
    return bool(re.sub(r"[\W\d_]+", "", left))


def _is_full_line(line: str) -> bool:
    return bool(HOUSE_NUMBER.search(line) and ADDRESS_WORDS.search(line) and len(line) > 9)


def _trim(chunk: str) -> str:
    chunk = chunk.strip(" .,-:")
    while (shorter := EDGE_NOISE.sub("", chunk).strip(" .,-:")) != chunk:
        if ADDRESS_WORDS.fullmatch(shorter) and chunk.lower().startswith(
            ("main ", "sahi ", "new ")
        ):
            break  # "Main Road" is a name
        chunk = shorter
    return chunk


def _drop_other_talk(chunk: str, is_other_talk) -> str:
    """Trim talk about days or payment from both ends of a mixed chunk."""
    words = chunk.split()
    named = re.compile(rf"\S+ (?:{NAMED}|{PLACES})(?!\w)", re.IGNORECASE)
    while (
        len(words) > 1
        and is_other_talk(words[0])
        and not HOUSE_NUMBER.fullmatch(words[0])
        and not named.match(" ".join(words[:2]))
    ):
        words = words[1:]
    while len(words) > 1 and is_other_talk(words[-1]) and not HOUSE_NUMBER.fullmatch(words[-1]):
        words = words[:-1]
    return _trim(" ".join(words))
