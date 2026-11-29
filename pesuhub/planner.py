"""Attendance maths + bunk planner (made by Vidal Pradeep).

Works out, per subject, how many more classes you can skip and still finish the
semester at your target attendance. Remaining classes come from the weekly
timetable laid over the official calendar (holidays, ISA days, "Tuesday
timetable" swap days, last working day), plus your own marks (holiday / bunk /
class-will-happen).
"""
from __future__ import annotations

import datetime as dt
import math
import re

ESA_MIN = 75.0  # PESU's eligibility cut-off
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
DAY_ORDER_RE = re.compile(r"\b(monday|tuesday|wednesday|thursday|friday|saturday)\s*time\s*-?\s*table", re.I)
TEST_RE = re.compile(r"^\s*(ISA|ESA)\b", re.I)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def relevant_events(events: list[dict], first_year: bool) -> list[dict]:
    """First-years (S&H) follow the '- S&H' events; everyone else ignores them."""
    out = []
    for e in events:
        is_sh = "s&h" in e["name"].lower()
        if e["holiday"] or is_sh == first_year:
            out.append(e)
    return out


def term_bounds(events: list[dict]) -> tuple[dt.date | None, dt.date | None]:
    start = next((dt.date.fromisoformat(e["date"]) for e in events
                  if "commencement" in e["name"].lower()), None)
    lwd = [dt.date.fromisoformat(e["date"]) for e in events if re.search(r"\bLWD\b|last working day", e["name"], re.I)]
    end = max(lwd) if lwd else None
    if not start and events:
        start = dt.date.fromisoformat(min(e["term_start"] for e in events))
    if not end and events:
        end = dt.date.fromisoformat(max(e["term_end"] for e in events))
    return start, end


def classify_day(d: dt.date, day_events: list[dict], override: dict | None, timetable: dict) -> dict:
    """What happens on date d: a normal day (with which weekday's timetable) or no classes (and why)."""
    names = [e["name"] for e in day_events]
    info = {"date": d.isoformat(), "weekday": d.weekday() + 1, "events": names,
            "override": override["kind"] if override else None, "classes": [], "kind": "class", "label": ""}
    kind = override["kind"] if override else None
    holiday_ev = next((e for e in day_events if e["holiday"]), None)
    test_ev = next((e for e in day_events if TEST_RE.match(e["name"]) or e["type"] == "Test Schedule"), None)
    if kind == "holiday":
        info.update(kind="holiday", label="Holiday (marked by you)")
        return info
    if kind != "class":
        if holiday_ev:
            info.update(kind="holiday", label=holiday_ev["name"])
            return info
        if test_ev:
            info.update(kind="test", label=f'{test_ev["name"]} - no regular classes')
            return info
        if d.weekday() == 6:
            info.update(kind="weekend", label="Sunday")
            return info
    order = d.weekday() + 1
    for n in names:
        m = DAY_ORDER_RE.search(n)
        if m:
            order = DAY_NAMES.index(m.group(1).capitalize()) + 1
            info["label"] = f"Follows {m.group(1).capitalize()} timetable"
    classes = [dict(c) for c in timetable.get("days", {}).get(order, timetable.get("days", {}).get(str(order), []))]
    slots = timetable.get("slots", {})
    bunk_subjects = set(override.get("subjects") or []) if kind == "bunk" else set()
    for c in classes:
        s = slots.get(c["slot"]) or slots.get(str(c["slot"])) or {}
        c["start"], c["end"] = s.get("start", ""), s.get("end", "")
        c["bunk"] = kind == "bunk" and (not bunk_subjects or c["subject_id"] in bunk_subjects)
    info["classes"] = classes
    if not classes:
        info.update(kind="free", label=info["label"] or "No classes")
    elif kind == "bunk":
        info["label"] = "Bunk planned"
    return info


def plan(attendance: list[dict], subjects: list[dict], timetable: dict, events: list[dict],
         overrides: dict, target: float, today: dt.date | None = None, first_year: bool = False) -> dict:
    today = today or dt.date.today()
    target = max(1.0, min(100.0, float(target)))
    t = target / 100.0
    events = relevant_events(events, first_year)
    start, end = term_bounds(events)
    by_date: dict[str, list] = {}
    for e in events:
        by_date.setdefault(e["date"], []).append(e)

    # ---- calendar days (whole term, so the UI can show past + future)
    days = []
    remaining: dict[str, int] = {}
    bunks: dict[str, int] = {}
    if start and end:
        d = min(start, today)
        while d <= end:
            info = classify_day(d, by_date.get(d.isoformat(), []), overrides.get(d.isoformat()), timetable)
            info["past"] = d < today
            info["today"] = d == today
            if d >= today:
                for c in info["classes"]:
                    remaining[c["subject_id"]] = remaining.get(c["subject_id"], 0) + 1
                    if c["bunk"]:
                        bunks[c["subject_id"]] = bunks.get(c["subject_id"], 0) + 1
            days.append(info)
            d += dt.timedelta(days=1)

    # ---- match attendance rows to subject ids (titles are the reliable key)
    by_title = {_norm(s["title"]): s for s in subjects}
    by_code = {}
    for s in subjects:
        by_code.setdefault(_norm(s["code"]), []).append(s)
    rows = []
    tot_a = tot_t = tot_r = tot_b = 0
    for a in attendance:
        sub = by_title.get(_norm(a["title"]))
        if not sub:
            cands = by_code.get(_norm(a["code"]), [])
            sub = cands[0] if len(cands) == 1 else None
        sid = sub["id"] if sub else None
        A, T = a["attended"], a["total"]
        R, B = remaining.get(sid, 0), bunks.get(sid, 0)
        row = {"code": a["code"].lstrip("."), "title": a["title"], "subject_id": sid,
               "attended": A, "total": T, "percent": a["percent"], "remaining": R, "planned_bunks": B,
               "per_week": sum(1 for v in timetable.get("days", {}).values() for c in v if c["subject_id"] == sid)}
        if A is None or T is None:
            row["status"] = "na"
            rows.append(row)
            continue
        row.update(calc(A, T, R, B, t))
        rows.append(row)
        tot_a += A; tot_t += T; tot_r += R; tot_b += B
    overall = calc(tot_a, tot_t, tot_r, tot_b, t) if tot_t else None
    if overall:
        overall.update(attended=tot_a, total=tot_t, remaining=tot_r, planned_bunks=tot_b)
    return {"target": target, "esa_min": ESA_MIN, "today": today.isoformat(),
            "term_start": start.isoformat() if start else None, "term_end": end.isoformat() if end else None,
            "classes_over": bool(end and today > end) or (end is not None and tot_r == 0),
            "subjects": rows, "overall": overall, "days": days}


def calc(A: int, T: int, R: int, B: int, t: float) -> dict:
    """A attended of T so far, R classes still scheduled, B of them planned as bunks, t target (0-1)."""
    now = 100.0 * A / T if T else 100.0
    final_total = T + R
    projected = 100.0 * (A + R - B) / final_total if final_total else now
    best = 100.0 * (A + R) / final_total if final_total else now
    # biggest k with (A + R - k) / (T + R) >= t
    max_bunks = math.floor(A + R - t * final_total + 1e-9)
    # if classes stopped today: how many in a row could you skip / must you attend
    skip_now = max(0, math.floor(A / t - T + 1e-9)) if t > 0 else 0
    need_now = max(0, math.ceil((t * T - A) / (1 - t) - 1e-9)) if t < 1 else 0
    if now < ESA_MIN:
        status = "done"            # below 75 right now
    elif projected < ESA_MIN:
        status = "danger"          # your bunk plan drops you below 75
    elif projected < t * 100 - 1e-9:
        status = "below_target"
    else:
        status = "safe"
    return {"now": round(now, 2), "projected": round(projected, 2), "best_possible": round(best, 2),
            "max_bunks": max(max_bunks, 0), "bunks_left": max_bunks - B, "unreachable": max_bunks < 0,
            "skip_now": skip_now, "need_now": need_now, "status": status}


# ------------------------------------------------------------------ bridge bunks + study week
OFF_KINDS = ("holiday", "weekend", "free")


def bridges(result: dict, max_gap: int = 1) -> list[dict]:
    """Short runs of class days (<= max_gap) squeezed between days off -> bunk them for a long break."""
    days = [d for d in result["days"] if not d["past"]]
    out = []
    i = 0
    while i < len(days):
        if days[i]["kind"] != "class":
            i += 1
            continue
        j = i
        while j + 1 < len(days) and days[j + 1]["kind"] == "class":
            j += 1
        run = days[i:j + 1]
        before = i - 1 >= 0 and days[i - 1]["kind"] in OFF_KINDS
        after = j + 1 < len(days) and days[j + 1]["kind"] in OFF_KINDS
        if len(run) <= max_gap and before and after:
            a, b = i - 1, j + 1
            while a - 1 >= 0 and days[a - 1]["kind"] in OFF_KINDS:
                a -= 1
            while b + 1 < len(days) and days[b + 1]["kind"] in OFF_KINDS:
                b += 1
            reasons = [d["label"] for d in days[a:b + 1] if d["kind"] == "holiday"]
            if reasons:  # only real holidays make it worth it (not plain weekends)
                missed: dict[str, int] = {}
                for d in run:
                    for c in d["classes"]:
                        missed[c["subject_id"]] = missed.get(c["subject_id"], 0) + 1
                out.append({"dates": [d["date"] for d in run], "bunk_days": len(run),
                            "break_from": days[a]["date"], "break_to": days[b]["date"],
                            "break_days": b - a + 1, "holidays": reasons, "missed": missed,
                            "classes": sum(missed.values()),
                            "planned": all(d["override"] == "bunk" for d in run)})
        i = j + 1
    return out


def study_week(result: dict, n_days: int = 5) -> list[str]:
    """The last n class days before the last working day."""
    cls = [d["date"] for d in result["days"] if not d["past"] and d["kind"] == "class"]
    return cls[-n_days:] if n_days > 0 else []


def what_if_skip(result: dict, dates: list[str], target: float) -> dict:
    """Effect of bunking every class on `dates` (on top of the current plan) for each subject."""
    t = target / 100.0
    extra: dict[str, int] = {}
    chosen = set(dates)
    for d in result["days"]:
        if d["date"] in chosen and not d["past"]:
            for c in d["classes"]:
                if not c["bunk"]:
                    extra[c["subject_id"]] = extra.get(c["subject_id"], 0) + 1
    subs = []
    tot = {"A": 0, "T": 0, "R": 0, "B": 0}
    for s in result["subjects"]:
        if s.get("status") == "na" or s["subject_id"] is None:
            continue
        A, T, R = s["attended"], s["total"], s["remaining"]
        B = s["planned_bunks"] + extra.get(s["subject_id"], 0)
        r = calc(A, T, R, B, t)
        # classes you must still attend among the ones you are NOT bunking, and what % of them that is
        must = max(0, math.ceil(t * (T + R) - A - 1e-9))
        free = R - B
        r.update(code=s["code"], title=s["title"], subject_id=s["subject_id"], extra_bunks=extra.get(s["subject_id"], 0),
                 must_attend=must, other_classes=free,
                 recommended=round(100.0 * must / free, 1) if free > 0 else None,
                 possible=must <= free)
        subs.append(r)
        tot["A"] += A; tot["T"] += T; tot["R"] += R; tot["B"] += B
    overall = calc(tot["A"], tot["T"], tot["R"], tot["B"], t) if tot["T"] else None
    if overall:
        must = max(0, math.ceil(t * (tot["T"] + tot["R"]) - tot["A"] - 1e-9))
        free = tot["R"] - tot["B"]
        overall.update(must_attend=must, other_classes=free,
                       recommended=round(100.0 * must / free, 1) if free > 0 else None, possible=must <= free)
    return {"subjects": subs, "overall": overall, "all_possible": all(s["possible"] for s in subs)}


def _fmt(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return d.strftime("%a %d %b").replace(" 0", " ")


def bridge_sentence(b: dict) -> str:
    """'If you bunk Thu 22 Oct (1 day), you get 4 days off: Sat 17 Oct - Tue 20 Oct (Ayudha Pooja).'"""
    days = " + ".join(_fmt(x) for x in b["dates"])
    what = "this 1 day" if b["bunk_days"] == 1 else f"these {b['bunk_days']} days"
    return (f"If you bunk {what} ({days}), you get {b['break_days']} days off in a row: "
            f"{_fmt(b['break_from'])} - {_fmt(b['break_to'])} ({', '.join(dict.fromkeys(b['holidays']))}).")
