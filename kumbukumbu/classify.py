"""Classify a message. Two classifiers with one interface:

- RuleClassifier: offline, deterministic, used for tests and as the fallback.
- ClaudeClassifier: a Claude model reads the redacted text plus the glossary.

Both return a `Classification`. Anything below the review threshold is not
filed; it goes to the review list instead.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Optional, Protocol

from . import glossary

CATEGORIES = [
    "instruction", "rule", "question", "field_report", "evidence",
    "upload", "incident", "logistics", "money", "link", "social", "other",
]
URL = re.compile(r"https?://[^\s<>\"']+|(?:tinyurl\.com|is\.gd|bit\.ly)/[^\s<>\"']+", re.I)
UNIT = re.compile(r"\bunit\s*(\d{1,4})\b", re.I)
QUESTION_START = re.compile(r"^(who|what|how|where|when|which|why|can|could|is|are|do|does|should|please help)\b", re.I)
IMPERATIVE = re.compile(r"\b(must|ensure|make sure|do not|don't|should|kindly|please|remember to|day\s*\d)\b", re.I)
REPORT = re.compile(r"\b(completed|done|finished|conducted|carried out)\b", re.I)
UPLOADY = re.compile(r"\b(uploaded|submitted|upload|audios?|recordings?|consent forms?|costing tool|send(ing)? the)\b", re.I)
SOCIAL = re.compile(r"^(thanks|thank you|ok+a*y*|noted|amen|good (morning|evening|afternoon)|hello|hi|welcome|yes+|yep|nope|no|oh+|well done|great|nice)\b[\s\w!.,]{0,25}$", re.I)
NO_LETTERS = re.compile(r"^[\W_\d]*$")  # emoji, punctuation, digits only
REQUEST = re.compile(r"\b(kindly clarify|clarify|please guide|please help|guide me|help me|i need your help|need help|someone to share|which link|using which|what do we do|how do (i|we))\b", re.I)
LOCATION = re.compile(r"\b(village|sub-?county|parish|ward|district|cell|division)\b", re.I)
LOGISTICS = re.compile(r"\b(meeting|zoom|letter|travel|transport|arrive|arrived|depart|schedule)\b", re.I)


@dataclass
class Classification:
    category: str
    confidence: float
    summary: str = ""
    topic: str = ""
    unit: str = ""
    district: str = ""
    rule: Optional[tuple[str, str]] = None  # (key, value)
    links: list[tuple[str, str]] = field(default_factory=list)  # (url, purpose)
    incident_kind: str = ""


class Classifier(Protocol):
    def classify(self, text: str, msg_type: str, sender_role: str) -> Classification: ...


def find_links(text: str) -> list[tuple[str, str]]:
    purpose = glossary.link_purpose(text)
    out = []
    for m in URL.finditer(text):
        url = m.group(0).rstrip(".,;)")
        if not url.startswith("http"):
            url = "https://" + url
        out.append((url, purpose))
    return out


def find_rule(text: str) -> Optional[tuple[str, str]]:
    topic = glossary.topic_of(text)
    for key, rule_topic, pattern in glossary.RANGE_RULES:
        if topic == rule_topic:
            m = pattern.search(text)
            if m and glossary.PEOPLE_WORDS.search(text):
                lo, hi = sorted((int(m.group(1)), int(m.group(2))))
                return key, f"{lo}-{hi}"
    return None


class RuleClassifier:
    def classify(self, text: str, msg_type: str, sender_role: str) -> Classification:
        t = (text or "").strip()
        topic = glossary.topic_of(t)
        unit = (UNIT.search(t).group(1) if UNIT.search(t) else "")
        links = find_links(t)
        base = dict(topic=topic, unit=unit, links=links, summary=t[:160])
        if msg_type in ("image", "video", "sticker") and not t:
            return Classification("evidence" if msg_type != "sticker" else "social", 0.8, **base)
        if msg_type == "document":
            return Classification("instruction" if sender_role in ("pi", "it", "data_lead") else "other", 0.7, **base)
        if SOCIAL.match(t) or (t and NO_LETTERS.match(t)):
            return Classification("social", 0.9, **base)
        for kind, words in glossary.INCIDENT_WORDS.items():
            if any(w in t.lower() for w in words):
                return Classification("incident", 0.8, incident_kind=kind, **base)
        rule = find_rule(t)
        if rule:
            return Classification("rule", 0.85, rule=rule, **base)
        if t.endswith("?") or QUESTION_START.match(t) or REQUEST.search(t):
            return Classification("question", 0.8, **base)
        if sender_role in ("pi", "it", "data_lead") and IMPERATIVE.search(t):
            return Classification("instruction", 0.8, **base)  # before link/upload: links are filed either way
        if links:
            return Classification("link", 0.85, **base)
        places = {m.group(1).lower().replace("-", "") for m in LOCATION.finditer(t)}
        if topic in ("fgd", "idi", "kii") and (REPORT.search(t) or len(places) >= 2):
            return Classification("field_report", 0.75, **base)
        if UPLOADY.search(t):
            return Classification("upload", 0.7, **base)
        if LOGISTICS.search(t):
            return Classification("logistics", 0.65, **base)
        if msg_type in ("image", "video"):
            return Classification("evidence", 0.65, **base)  # a captioned photo is still evidence
        return Classification("other", 0.3, **base)


SYSTEM_PROMPT = """You classify one WhatsApp message from a field research study group.
Return ONLY a JSON object with keys:
category (one of: {cats}), confidence (0-1), summary (max 160 chars),
topic (one of: {topics} or ""), unit (unit number or ""), district (or ""),
rule (null or {{"key": "<topic>.<name>", "value": "<value>"}}), incident_kind ("" or a short word).
A rule is a number or definition that sets how the work is done (for example an FGD size range).
A person quoting what a form says is a report, not a rule: only set `rule` when the sender states it as the requirement.
Study glossary: {glossary}
The message text has phone numbers and emails already masked. Never include participant details in the summary."""


class ClaudeClassifier:
    def __init__(self, client, model: str, fallback: Classifier | None = None):
        self.client = client
        self.model = model
        self.fallback = fallback or RuleClassifier()

    def classify(self, text: str, msg_type: str, sender_role: str) -> Classification:
        try:
            system = SYSTEM_PROMPT.format(
                cats=", ".join(CATEGORIES),
                topics=", ".join(glossary.TOPICS),
                glossary=json.dumps(glossary.TOPICS),
            )
            payload = json.dumps({"text": text, "type": msg_type, "sender_role": sender_role})
            resp = self.client.messages.create(
                model=self.model, max_tokens=400, system=system,
                messages=[{"role": "user", "content": payload}],
            )
            raw = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
            data = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
            if data.get("category") not in CATEGORIES:
                raise ValueError("bad category")
            rule = data.get("rule")
            return Classification(
                category=data["category"],
                confidence=float(data.get("confidence", 0.5)),
                summary=str(data.get("summary", ""))[:160],
                topic=str(data.get("topic", "")),
                unit=str(data.get("unit", "")),
                district=str(data.get("district", "")),
                rule=(rule["key"], str(rule["value"])) if isinstance(rule, dict) and rule.get("key") else None,
                links=find_links(text),  # links are found by pattern, not by the model
                incident_kind=str(data.get("incident_kind", "")),
            )
        except Exception:
            return self.fallback.classify(text, msg_type, sender_role)


def build_classifier(settings) -> Classifier:
    if settings.anthropic_key:
        import anthropic
        return ClaudeClassifier(anthropic.Anthropic(api_key=settings.anthropic_key), settings.anthropic_model)
    return RuleClassifier()
