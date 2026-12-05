"""Rule-based query planner: turn a question into time range + slots + keywords.

First cut. The design calls for an LLM planner emitting JSON; this covers the common
phrasings in English and Kannada so retrieval works offline and with no brain at all.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from datetime import time as dtime

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
             "eight": 8, "nine": 9, "ten": 10, "a": 1, "an": 1, "couple of": 2, "few": 3}
KN_DIGITS = str.maketrans("೦೧೨೩೪೫೬೭೮೯", "0123456789")

# question words -> observation slots
SLOT_HINTS = {
    "clothing": ["wear", "wearing", "wore", "dressed", "shirt", "hoodie", "t-shirt", "jacket",
                 "outfit", "clothes", "ಧರಿಸಿ", "ಬಟ್ಟೆ", "ಶರ್ಟ್", "ಹಾಕಿಕೊಂಡಿದ್ದೆ"],
    "drink": ["drink", "drinking", "drank", "coffee", "tea", "juice", "ಕುಡಿ", "ಕಾಫಿ", "ಟೀ"],
    "holding": ["holding", "held", "in my hand", "carrying", "ಹಿಡಿದು"],
    "location": ["where was i", "where am i", "which room", "location", "ಎಲ್ಲಿದ್ದೆ"],
    "activity": ["doing", "working on", "ಮಾಡುತ್ತಿದ್ದೆ"],
}
DAYPARTS = {"morning": (5, 12), "afternoon": (12, 17), "evening": (17, 21), "night": (21, 29),
            "ಬೆಳಿಗ್ಗೆ": (5, 12), "ಮಧ್ಯಾಹ್ನ": (12, 17), "ಸಂಜೆ": (17, 21), "ರಾತ್ರಿ": (21, 29)}


@dataclass
class QueryPlan:
    text: str
    t0: float | None = None
    t1: float | None = None
    slots: list[str] = field(default_factory=list)
    visual: bool = False

    @property
    def has_time(self) -> bool:
        return self.t0 is not None


def _day(d: datetime) -> tuple[datetime, datetime]:
    start = datetime.combine(d.date(), dtime.min, tzinfo=d.tzinfo)
    return start, start + timedelta(days=1)


def parse_time_range(text: str, now: datetime | None = None) -> tuple[float | None, float | None]:
    now = now or datetime.now().astimezone()
    t = " " + text.lower().translate(KN_DIGITS) + " "
    for w, n in NUM_WORDS.items():
        t = re.sub(rf"\b{w}\b(?=\s+(?:days?|hours?|minutes?|mins?|weeks?)\b)", str(n), t)

    rng: tuple[datetime, datetime] | None = None
    if m := re.search(r"(\d+)\s*(minutes?|mins?|hours?|hrs?)\s+ago", t):
        n = int(m.group(1))
        delta = timedelta(minutes=n) if m.group(2).startswith("m") else timedelta(hours=n)
        centre = now - delta
        pad = max(delta * 0.25, timedelta(minutes=10))
        rng = (centre - pad, centre + pad)
    elif m := re.search(r"(?:last|past)\s+(\d+)\s*(minutes?|mins?|hours?|hrs?)", t):
        n = int(m.group(1))
        rng = (now - (timedelta(minutes=n) if m.group(2).startswith("m") else timedelta(hours=n)),
               now)
    elif m := re.search(r"(\d+)\s*(?:days?\s+ago|ದಿನ(?:ಗಳ)?\s*ಹಿಂದೆ)", t):
        rng = _day(now - timedelta(days=int(m.group(1))))
    elif m := re.search(r"(\d+)\s*weeks?\s+ago", t):
        start = _day(now - timedelta(weeks=int(m.group(1))))[0]
        rng = (start - timedelta(days=3), start + timedelta(days=4))
    elif re.search(r"day before yesterday|ಮೊನ್ನೆ", t):
        rng = _day(now - timedelta(days=2))
    elif re.search(r"\byesterday\b|ನಿನ್ನೆ|last night", t):
        rng = _day(now - timedelta(days=1))
    elif re.search(r"\btoday\b|this (?:morning|afternoon|evening)|tonight|ಇವತ್ತು|ಇಂದು|ಈ ದಿನ", t):
        rng = _day(now)
    elif re.search(r"\blast week\b|ಕಳೆದ ವಾರ", t):
        start = _day(now - timedelta(days=now.weekday() + 7))[0]
        rng = (start, start + timedelta(days=7))
    elif re.search(r"\bthis week\b|ಈ ವಾರ", t):
        start = _day(now - timedelta(days=now.weekday()))[0]
        rng = (start, now)
    else:
        for i, wd in enumerate(WEEKDAYS):
            if re.search(rf"\b(?:last |on )?{wd}\b", t):
                back = (now.weekday() - i) % 7 or 7
                rng = _day(now - timedelta(days=back))
                break

    if rng is None:
        return None, None
    # narrow to a part of the day if one is named
    for part, (h0, h1) in DAYPARTS.items():
        if part in t and rng[1] - rng[0] == timedelta(days=1):
            rng = (rng[0] + timedelta(hours=h0), rng[0] + timedelta(hours=h1))
            break
    return rng[0].timestamp(), rng[1].timestamp()


def plan(text: str, now: datetime | None = None) -> QueryPlan:
    t0, t1 = parse_time_range(text, now)
    low = text.lower()
    slots = [slot for slot, hints in SLOT_HINTS.items() if any(h in low for h in hints)]
    visual = bool(slots) or any(w in low for w in ("look", "see", "saw", "colour", "color", "ನೋಡ"))
    return QueryPlan(text=text, t0=t0, t1=t1, slots=slots, visual=visual)
