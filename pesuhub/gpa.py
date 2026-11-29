"""SGPA / CGPA maths for PESU (made by Vidal Pradeep).

Checked against real PESU results:
  ISA 1 and ISA 2 are each /40, scaled to /20  -> 40
  + assignment /10                              -> FINAL ISA /50
  ESA /100 scaled to /50                        -> total /100
  5-credit courses also have lab /20            -> total /120, scaled back to /100
  SGPA = sum(credits x grade points) / credits taken   (an F counts its credits with 0 points)
  CGPA = credit-weighted average of SGPAs
PESU doesn't show lab marks, so the user enters an assumed value for 5-credit courses.
"""
from __future__ import annotations

GRADE_POINTS = {"S": 10, "A": 9, "B": 8, "C": 7, "D": 6, "E": 5, "F": 0}
DEFAULT_BANDS = "S:90, A:80, B:70, C:60, D:50, E:40"


def parse_bands(text: str) -> list[tuple[str, float]]:
    out = []
    for part in str(text or DEFAULT_BANDS).split(","):
        if ":" in part:
            g, v = part.split(":", 1)
            g = g.strip().upper()
            try:
                if g in GRADE_POINTS:
                    out.append((g, float(v)))
            except ValueError:
                pass
    return sorted(out, key=lambda x: -x[1]) or parse_bands(DEFAULT_BANDS)


def sgpa(subjects: list[dict]) -> float | None:
    """subjects: [{credits, grade}] -> SGPA (None if no graded credits)."""
    num = den = 0.0
    for s in subjects:
        g, c = (s.get("grade") or "").upper(), s.get("credits") or 0
        if g in GRADE_POINTS and c:
            num += c * GRADE_POINTS[g]
            den += c
    return round(num / den, 2) if den else None


def cgpa(sems: list[dict]) -> float | None:
    """sems: [{sgpa, credits}] -> credit-weighted CGPA."""
    num = den = 0.0
    for s in sems:
        if s.get("sgpa") is not None and s.get("credits"):
            num += s["sgpa"] * s["credits"]
            den += s["credits"]
    return round(num / den, 2) if den else None


def final_isa(isa1: float | None, isa2: float | None, assignment: float | None) -> float | None:
    """ISA 1 & 2 (/40 each -> /20 each) + assignment (/10) = FINAL ISA (/50)."""
    if isa1 is None and isa2 is None:
        return None
    return (isa1 or 0) / 2 + (isa2 or 0) / 2 + (assignment or 0)


def total_percent(final_isa_50: float, esa_100: float, credits: float = 4, lab_20: float | None = None) -> float:
    """Course total out of 100. 5-credit courses: (ISA 50 + ESA 50 + lab 20) / 120 * 100."""
    total = final_isa_50 + esa_100 / 2
    if credits >= 5:
        return (total + (lab_20 or 0)) / 120 * 100
    return total


def grade_for(percent: float, bands_text: str = DEFAULT_BANDS) -> str:
    for g, cut in parse_bands(bands_text):
        if percent >= cut - 1e-9:
            return g
    return "F"


def esa_needed(final_isa_50: float | None, bands_text: str = DEFAULT_BANDS, credits: float = 4,
               lab_20: float | None = None) -> dict:
    """ESA marks (out of 100) needed for each grade. None = not reachable even with 100."""
    if final_isa_50 is None:
        return {}
    out = {}
    for g, cut in parse_bands(bands_text):
        if credits >= 5:   # (ISA + ESA/2 + lab) / 120 * 100 >= cut
            need = (cut * 1.2 - final_isa_50 - (lab_20 or 0)) * 2
        else:              # ISA + ESA/2 >= cut
            need = (cut - final_isa_50) * 2
        need = max(0.0, need)
        out[g] = round(need, 1) if need <= 100 else None
    return out


def needed_sgpa(current_cgpa: float, credits_so_far: float, target_cgpa: float, next_credits: float) -> float | None:
    if not next_credits:
        return None
    return round((target_cgpa * (credits_so_far + next_credits) - current_cgpa * credits_so_far) / next_credits, 2)
