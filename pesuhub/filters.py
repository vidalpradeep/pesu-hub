"""Announcement categories, so you can hide what you don't need (made by Vidal Pradeep).

Your own main exam notices (ESA/ISA timetables, results, seating, hall tickets) are ALWAYS shown:
they can't be hidden by any category. Only backlog notices (backlog results, registration,
seating/allotment) have their own hide option.
"""
from __future__ import annotations

import re

BACKLOG_RX = r"backlog|supplementary|make-?\s?up\s+(exam|test)|re-?exam|arrear|reappear|re-?registration"
EXAM_RX = r"time\s?-?\s?table|\besa\b|\bisa\b|exam|hall\s?ticket|seating|result|allotment"

# Categories the user can hide. (Main exams are deliberately NOT in this list.)
CATEGORIES = {
    "backlog": ("Backlog (results, registration, seating)", BACKLOG_RX),
    "other_programmes": ("Other programmes (MBA, LLB, M.Sc, BBA…)", None),  # handled specially below
    "clubs": ("Clubs, fests & events",
              r"\bclubs?\b|fest\b|event|hackathon|workshop|competition|recruit|audition|cultural|sports|seminar|webinar|talk\b"),
    "placements": ("Placements & internships", r"placement|internship|\bintern\b|\bjob\b|career|company|drive\b|recruitment"),
    "fees": ("Fees, payments & scholarships", r"\bfees?\b|payment|scholarship|refund|due amount"),
    "hostel": ("Hostel, mess & transport", r"hostel|\bmess\b|transport|\bbus\b|shuttle"),
    "feedback": ("Feedback & surveys", r"feedback|survey|questionnaire"),
}

PROGRAMMES = (r"Ex-?\s?MBA|MBA|MCA|M\.?\s?Tech|M\.?\s?Sc|LL\.?\s?B|BBA(?:-[A-Z]+)?|B\.?\s?Com|BCA|B\.?\s?Sc|"
              r"BA-?\s?LLB|BBA-?\s?LLB|\bBA\b|BA-PA|B\.?\s?Des|M\.?\s?Des|Pharm\.?\s?D?|B\.?\s?Pharm|M\.?\s?Pharm|"
              r"B\.?\s?Arch|M\.?\s?Arch|Psychology|JMC|Nursing|Ph\.?\s?D|MBBS|BDS|Hotel Management|HEM")
PROG_RE = re.compile(rf"(?<![A-Za-z])(?:{PROGRAMMES})(?![A-Za-z])", re.I)


def _mine_re(my_programme: str):
    p = re.escape((my_programme or "B.Tech").strip()).replace(r"\.", r"\.?\s?")
    if (my_programme or "B.Tech").lower().replace(".", "").replace(" ", "") == "btech":
        p = r"B\.?\s?Tech|BTech|B\.?\s?E|Engineering|CSE|ECE|EEE|AIML|AI\s?&\s?ML"
    return re.compile(rf"(?<![A-Za-z])(?:{p})(?![A-Za-z])", re.I)


def tags(title: str, body: str, my_programme: str = "B.Tech") -> list[str]:
    text = f"{title} {body}"
    out = [k for k, (_, rx) in CATEGORIES.items() if rx and re.search(rx, text, re.I)]
    # "Other programmes": names some programme, and doesn't mention yours.
    if PROG_RE.search(title or "") and not _mine_re(my_programme).search(text):
        out.append("other_programmes")
    if re.search(EXAM_RX, text, re.I) and "backlog" not in out:
        out.append("main_exam")  # informational tag, never hideable
    return out


def is_muted(title: str, body: str, settings: dict) -> bool:
    muted = set(settings.get("muted_categories") or []) & set(CATEGORIES)
    t = set(tags(title, body, settings.get("my_programme") or "B.Tech"))
    if "main_exam" in t:
        # Main exam notices stay visible. Only "other programmes" (not your exams) or backlog can hide them.
        return bool(muted & t & {"other_programmes", "backlog"})
    if muted & t:
        return True
    words = [w.strip().lower() for w in str(settings.get("mute_keywords") or "").split(",") if w.strip()]
    text = f"{title} {body}".lower()
    return any(w in text for w in words)
