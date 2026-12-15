"""Privacy at the door. Runs before anything is stored or sent to a model.

Rules:
- Phone numbers and emails are masked.
- Money talk (pay, allowances, amounts) is flagged `restricted`: it is stored
  for the manager only, never quoted in an answer, never sent to a model.
- Media is never stored. Only the fact that it arrived is kept.
"""
from __future__ import annotations

import re

PHONE = re.compile(r"(?<!\d)(?:\+?\d[\d\s-]{8,14}\d)(?!\d)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
MONEY = re.compile(
    r"\b(pay|paid|payment|payments|unpaid|salary|salaries|allowance|facilitation|"
    r"per diem|per-diem|stipend|ugx|shs|usd|airtime money|mobile money|momo)\b",
    re.I,
)


def redact(text: str) -> str:
    text = EMAIL.sub("[email]", text)
    return PHONE.sub("[phone]", text)


def is_restricted(text: str) -> bool:
    return bool(MONEY.search(text))
