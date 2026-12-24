"""Renders the sentences in replies.toml in the customer's language."""

import re
import tomllib
from datetime import date
from pathlib import Path

LANGUAGES = ("en", "hinglish", "hi", "ta")
TEMPLATES = tomllib.loads(Path(__file__).with_name("replies.toml").read_text())

SLOT_NAMES = {
    "en": {"morning": "morning", "afternoon": "afternoon", "evening": "evening"},
    "hinglish": {"morning": "subah", "afternoon": "dopahar", "evening": "shaam"},
    "hi": {"morning": "सुबह", "afternoon": "दोपहर", "evening": "शाम"},
    "ta": {"morning": "காலை", "afternoon": "மதியம்", "evening": "மாலை"},
}
WEEKDAYS = {
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    "hinglish": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    "hi": ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"],
    "ta": ["திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு"],
}
MONTHS = {
    "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    "hinglish": [
        "Jan",
        "Feb",
        "Mar",
        "Apr",
        "May",
        "Jun",
        "Jul",
        "Aug",
        "Sep",
        "Oct",
        "Nov",
        "Dec",
    ],
    "hi": [
        "जनवरी",
        "फ़रवरी",
        "मार्च",
        "अप्रैल",
        "मई",
        "जून",
        "जुलाई",
        "अगस्त",
        "सितंबर",
        "अक्टूबर",
        "नवंबर",
        "दिसंबर",
    ],
    "ta": [
        "ஜனவரி",
        "பிப்ரவரி",
        "மார்ச்",
        "ஏப்ரல்",
        "மே",
        "ஜூன்",
        "ஜூலை",
        "ஆகஸ்ட்",
        "செப்டம்பர்",
        "அக்டோபர்",
        "நவம்பர்",
        "டிசம்பர்",
    ],
}
RELATIVE = {
    "en": ("today", "tomorrow"),
    "hinglish": ("aaj", "kal"),
    "hi": ("आज", "कल"),
    "ta": ("இன்று", "நாளை"),
}
AND = {"en": " or ", "hinglish": " ya ", "hi": " या ", "ta": " அல்லது "}


def render(key: str, lang: str, **values) -> str:
    return TEMPLATES[key][lang].format(**values)


def day_name(day: date, today: date, lang: str) -> str:
    """ "tomorrow (Wednesday, 23 Dec)". The date is always spelled out: "kal" is ambiguous."""
    full = f"{WEEKDAYS[lang][day.weekday()]}, {day.day} {MONTHS[lang][day.month - 1]}"
    offset = (day - today).days
    return f"{RELATIVE[lang][offset]} ({full})" if offset in (0, 1) else full


def spoken_visit(day: date, slot: str, today: date, lang: str) -> str:
    """ "tomorrow, Wednesday evening". For a call, where nobody wants to hear a date in brackets."""
    return f"{spoken_day(day, today, lang)} {SLOT_NAMES[lang][slot]}"


def spoken_day(day: date, today: date, lang: str) -> str:
    offset, weekday = (day - today).days, WEEKDAYS[lang][day.weekday()]
    return f"{RELATIVE[lang][offset]}, {weekday}" if offset in (0, 1) else weekday


def day_list(days: list[date], lang: str) -> str:
    names = [f"{WEEKDAYS[lang][d.weekday()]} {d.day}" for d in days]
    return ", ".join(names[:-1]) + AND[lang] + names[-1] if len(names) > 1 else names[0]


def without_emoji(text: str) -> str:
    """The formal brand tone."""
    return re.sub(r" ?[\U0001F300-\U0001FAFF✅]", "", text)
