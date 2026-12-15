"""Study glossary: shorthand the people in a study use, and what it means.

Edit this per project. Keyword rules fail on mixed-language shorthand, so the
language-model classifier gets this glossary as context, and the offline
fallback classifier uses it directly.
"""
from __future__ import annotations

import re

# topic -> keywords that signal it
TOPICS: dict[str, list[str]] = {
    "fgd": ["fgd", "focus group", "focus-group", "fdg"],
    "idi": ["idi", "in-depth interview", "in depth interview"],
    "kii": ["kii", "key informant"],
    "upload": ["upload", "audio", "recording", "recordings"],
    "consent": ["consent"],
    "costing": ["costing"],
    "meeting": ["zoom", "meeting", "meet.google"],
    "mdr": ["mdr"],
    "quota": ["per unit", "how many interviews", "quota"],
}

# what a link is for, judged from the words around it
LINK_PURPOSES: dict[str, list[str]] = {
    "audio upload": ["audio", "recording", "upload"],
    "consent forms": ["consent"],
    "costing tool": ["costing"],
    "meeting": ["zoom", "meeting", "meet"],
}

# numeric rules the offline classifier can read: key, topic, pattern
RANGE = r"(\d+)\s*(?:to|-|–)\s*(\d+)"
RANGE_RULES = [
    ("fgd.size", "fgd", re.compile(RANGE + r"\s*(?:participants|people|members|persons|respondents)?", re.I)),
]

PEOPLE_WORDS = re.compile(r"participants|people|members|persons|respondents|women|men", re.I)

INCIDENT_WORDS = {
    "theft": ["stolen", "stole", "thugs", "robbed", "theft"],
    "refusal": ["refused", "refuse", "declined to be recorded", "did not consent"],
    "access": ["absent", "not in the office", "out of office", "no one at"],
    "power": ["no power", "power cut", "no electricity"],
    "safety": ["drunk", "attacked", "insecurity"],
    "calendar": ["sabbath", "market day", "burial", "funeral"],
    "equipment": ["lost phone", "phone lost", "battery", "phone broke"],
}


def topic_of(text: str) -> str:
    low = text.lower()
    for topic, words in TOPICS.items():
        if any(re.search(rf"\b{re.escape(w)}\b", low) for w in words):
            return topic
    return ""


def link_purpose(text: str) -> str:
    low = text.lower()
    for purpose, words in LINK_PURPOSES.items():
        if any(w in low for w in words):
            return purpose
    return ""
