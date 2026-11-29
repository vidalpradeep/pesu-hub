"""PESU Hub - a local dashboard for PESU Academy.

Runs only on your computer (http://127.0.0.1:5057). Your password is never
sent anywhere except to pesuacademy.com, and if you tick "remember me" it is
kept in Windows Credential Manager (encrypted to your Windows account).
"""
from __future__ import annotations

import os
import re
import sys
import threading
import time
import traceback
import webbrowser

from flask import Flask, abort, jsonify, request, send_from_directory

from . import filters, gpa, mail, notify, planner, store

VERSION = "2.2"
from .pesu import CONTENT_TYPES, DEFAULT_TYPES, LoginFailed, NotLoggedIn, PesuClient, _safe

PORT = 5057
KEYRING_SERVICE = "PESU-Hub"
AUTHOR = "Vidal Pradeep"
FROZEN = getattr(sys, "frozen", False)  # True when running as PESU Hub.exe
HERE = (os.path.join(sys._MEIPASS, "pesuhub") if FROZEN  # type: ignore[attr-defined]
        else os.path.dirname(os.path.abspath(__file__)))

app = Flask(__name__, static_folder=os.path.join(HERE, "static"), static_url_path="/static")
client = PesuClient()
state = {"display_name": "", "last_check": None, "last_error": None}
job = {"running": False, "kind": "", "done": 0, "total": 0, "message": "", "errors": [], "finished_at": None}
job_lock = threading.Lock()


# ------------------------------------------------------------ credentials
def _keyring():
    try:
        import keyring
        return keyring
    except Exception:
        return None


def save_password(username: str, password: str):
    kr = _keyring()
    if kr:
        kr.set_password(KEYRING_SERVICE, username, password)


def load_password(username: str) -> str | None:
    kr = _keyring()
    try:
        return kr.get_password(KEYRING_SERVICE, username) if kr else None
    except Exception:
        return None


def forget_password(username: str):
    kr = _keyring()
    try:
        if kr:
            kr.delete_password(KEYRING_SERVICE, username)
    except Exception:
        pass


def try_auto_login():
    s = store.get_settings()
    user = s.get("username")
    if user and not client.logged_in:
        pw = load_password(user)
        if pw:
            try:
                state["display_name"] = client.login(user, pw) or s.get("display_name", "")
                store.log("info", "Signed in automatically")
                return True
            except Exception as e:
                state["last_error"] = str(e)
    return client.logged_in


# --------------------------------------------------------------- guard
@app.before_request
def guard():
    # Block other websites from driving this local API (they can't add custom headers).
    if request.path.startswith("/api/") and request.method != "GET":
        if request.headers.get("X-PESU-Hub") != "1":
            abort(403)
    host = (request.host or "").split(":")[0]
    if host not in ("127.0.0.1", "localhost"):
        abort(403)


@app.errorhandler(NotLoggedIn)
def _nl(_e):
    return jsonify(error="not_logged_in", message="Please sign in to PESU Academy."), 401


@app.errorhandler(LoginFailed)
def _lf(e):
    return jsonify(error="login_failed", message=str(e)), 401


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


def alert(title: str, msg: str):
    """Windows notification - only if the user turned notifications on (off by default)."""
    if store.get_settings().get("notify"):
        alert(title, msg)


# ------------------------------------------------------------------ auth
@app.get("/api/status")
def status():
    s = store.get_settings()
    anns = store.list_announcements()
    return jsonify(
        logged_in=client.logged_in,
        username=s.get("username"),
        display_name=state["display_name"] or s.get("display_name", ""),
        remembered=bool(s.get("username") and load_password(s["username"])),
        settings={k: s[k] for k in store.DEFAULTS},
        new_count=sum(1 for a in anns if a["is_new"] and not filters.is_muted(a["title"], a["body"], s)),
        categories={k: v[0] for k, v in filters.CATEGORIES.items()},
        last_check=state["last_check"],
        last_error=state["last_error"],
        job=job,
        content_types=CONTENT_TYPES,
        default_types=list(DEFAULT_TYPES),
        last_sem=s.get("last_sem"),
        version=VERSION,
        author=AUTHOR,
    )


@app.post("/api/login")
def login():
    d = request.get_json(force=True)
    user = (d.get("username") or "").strip()
    pw = d.get("password") or ""
    name = client.login(user, pw)
    state["display_name"] = name
    state["last_error"] = None
    store.set_settings({"username": user, "display_name": name})
    if d.get("remember"):
        save_password(user, pw)
    else:
        forget_password(user)
    store.log("info", "Signed in")
    threading.Thread(target=check_announcements, daemon=True).start()
    return jsonify(ok=True, display_name=name)


@app.post("/api/logout")
def logout():
    """Sign out = forget passwords AND remove the student's data from this PC."""
    s = store.get_settings()
    if s.get("username"):
        forget_password(s["username"])
    kr = _keyring()
    try:
        if kr and s.get("gmail_address"):
            kr.delete_password(GMAIL_KEYRING, s["gmail_address"])
    except Exception:
        pass
    client.username = client.password = None
    client.logout_local()
    state.update(display_name="", last_check=None, last_error=None)
    store.clear_personal()
    store.log("info", "Signed out and personal data removed")
    return jsonify(ok=True)


# --------------------------------------------------------- announcements
def check_announcements(notify_new=True):
    try:
        items = client.announcements()
    except NotLoggedIn:
        state["last_error"] = "Session expired - sign in again."
        return []
    except Exception as e:
        state["last_error"] = f"Couldn't reach PESU Academy: {e}"
        return []
    state["last_check"] = time.time()
    state["last_error"] = None
    new = store.upsert_announcements(items)
    s = store.get_settings()
    if new:
        store.log("news", f"{len(new)} new announcement(s)")
        new = [a for a in new if not filters.is_muted(a["title"], a["body"], s)]  # don't ping for hidden stuff
        if notify_new and new and s.get("notify"):
            kws = [k.strip().lower() for k in str(s.get("watch_keywords", "")).split(",") if k.strip()]
            for a in new[:5]:
                hit = next((k for k in kws if k in (a["title"] + " " + a["body"]).lower()), None)
                alert(("⭐ " if hit else "") + "PESU: New announcement", a["title"])
            if len(new) > 5:
                alert("PESU Academy", f"…and {len(new) - 5} more new announcements")
        if s.get("auto_download_announcement_files"):
            for a in new:
                for f in a["files"]:
                    try:
                        _download_announcement_file(f["id"], f["name"])
                    except Exception:
                        pass
    return new


@app.get("/api/announcements")
def announcements():
    s = store.get_settings()
    rows = store.list_announcements(request.args.get("q"))
    for a in rows:
        a["tags"] = filters.tags(a["title"], a["body"], s.get("my_programme") or "B.Tech")
        a["muted"] = filters.is_muted(a["title"], a["body"], s)
    return jsonify(rows)


@app.post("/api/announcements/refresh")
def refresh_announcements():
    if not client.logged_in and not try_auto_login():
        raise NotLoggedIn()
    new = check_announcements(notify_new=False)
    return jsonify(new=len(new), error=state["last_error"])


@app.post("/api/announcements/read")
def ann_read():
    store.mark_announcements_read()
    return jsonify(ok=True)


@app.post("/api/announcements/star")
def ann_star():
    store.toggle_star(request.get_json(force=True)["id"])
    return jsonify(ok=True)


def _download_announcement_file(file_id: str, name: str) -> str:
    dest = os.path.join(store.get_settings()["download_dir"], "Announcements")
    base = os.path.splitext(name)[0] if name else f"announcement_{file_id}"
    existing = [f for f in os.listdir(dest)] if os.path.isdir(dest) else []
    for f in existing:
        if os.path.splitext(f)[0] == _safe(base):
            return os.path.join(dest, f)
    path, _ = client.download(client.announcement_file_url(file_id), dest, base)
    return path


@app.post("/api/announcements/file")
def ann_file():
    d = request.get_json(force=True)
    path = _download_announcement_file(str(d["id"]), d.get("name", ""))
    if d.get("open"):
        _open_path(path)
    return jsonify(ok=True, path=path)


# ---------------------------------------------------------------- courses
@app.get("/api/semesters")
def semesters():
    return jsonify(client.semesters())


@app.get("/api/subjects")
def subjects():
    sem = request.args["sem"]
    store.set_settings({"last_sem": sem})
    subs = client.subjects(sem)
    counts = {}
    for m in store.list_materials():
        counts.setdefault(m["subject_id"], [0, 0])
        counts[m["subject_id"]][0] += 1
        if m["downloaded_path"] and os.path.exists(m["downloaded_path"]):
            counts[m["subject_id"]][1] += 1
    for s in subs:
        s["indexed"], s["downloaded"] = counts.get(s["id"], [0, 0])
    return jsonify(subs)


@app.get("/api/materials")
def materials():
    rows = store.list_materials(request.args.get("subject_id"), request.args.get("q"))
    for r in rows:
        r["downloaded"] = bool(r["downloaded_path"] and os.path.exists(r["downloaded_path"]))
    return jsonify(rows)


def _start_job(kind, target, *args):
    with job_lock:
        if job["running"]:
            return False
        job.update(running=True, kind=kind, done=0, total=0, message="Starting…", errors=[], finished_at=None)

    def run():
        try:
            target(*args)
        except NotLoggedIn:
            job["errors"].append("Signed out - please sign in again.")
        except Exception as e:
            traceback.print_exc()
            job["errors"].append(str(e))
        finally:
            job["running"] = False
            job["finished_at"] = time.time()
    threading.Thread(target=run, daemon=True).start()
    return True


def _scan(sem_id, sem_name, subjects, types, then_download):
    found = new = 0
    plan = []
    job["message"] = "Reading course units…"
    for sub in subjects:
        info = client.units(sub["id"])
        subj_label = f'{sub["code"]} - {sub["title"]}'
        for ex in info["extras"]:
            store.upsert_material({**ex, "ctype": "Course Info", "sem": sem_name, "subject_id": sub["id"],
                                   "subject": subj_label, "unit": "_Course", "class_title": ex["title"],
                                   "class_no": "0"})
        for u in info["units"]:
            plan.append((sub, subj_label, u, info["subType"]))
    job["total"] = len(plan)
    for sub, subj_label, u, sub_type in plan:
        job["message"] = f'{sub["title"]} › {u["name"]}'
        try:
            classes = client.classes(sub["id"], u["id"], sub_type)
        except NotLoggedIn:
            raise
        except Exception as e:
            job["errors"].append(f'{u["name"]}: {e}')
            job["done"] += 1
            continue
        seen_unit_docs = set()
        for cls in classes:
            for t in types:
                if cls["counts"].get(t, 1) == 0:
                    continue
                try:
                    docs = client.class_materials(sub["id"], u["id"], cls, t, sub_type)
                except NotLoggedIn:
                    raise
                except Exception as e:
                    job["errors"].append(f'{cls["title"]}: {e}')
                    continue
                for d in docs:
                    if d["doc_id"] in seen_unit_docs:
                        continue
                    seen_unit_docs.add(d["doc_id"])
                    found += 1
                    if store.upsert_material({**d, "ctype": CONTENT_TYPES.get(t, str(t)), "sem": sem_name,
                                              "subject_id": sub["id"], "subject": subj_label, "unit": u["name"],
                                              "class_title": cls["title"], "class_no": cls["classNo"]}):
                        new += 1
                time.sleep(0.15)  # be gentle with the portal
        job["done"] += 1
    job["message"] = f"Found {found} files ({new} new)."
    store.log("scan", job["message"])
    if then_download:
        ids = [m["doc_id"] for s in subjects for m in store.list_materials(s["id"])
               if not (m["downloaded_path"] and os.path.exists(m["downloaded_path"]))
               and (m["ctype"] in {CONTENT_TYPES.get(t) for t in types} or m["ctype"] == "Course Info")]
        _download_docs(ids)


@app.post("/api/scan")
def scan():
    d = request.get_json(force=True)
    if not client.logged_in and not try_auto_login():
        raise NotLoggedIn()
    subs = d["subjects"]
    types = [int(t) for t in d.get("types") or DEFAULT_TYPES]
    ok = _start_job("scan", _scan, d["sem_id"], d["sem_name"], subs, types, bool(d.get("download")))
    return jsonify(ok=ok, message=None if ok else "Something is already running - wait for it to finish.")


def _material_dir(m):
    root = store.get_settings()["download_dir"]
    return os.path.join(root, _safe(m["sem"]), _safe(m["subject"]), _safe(m["unit"]), _safe(m["ctype"]))


def _download_docs(ids):
    job.update(kind="download", done=0, total=len(ids), message="Downloading…")
    for doc_id in ids:
        m = store.get_material(doc_id)
        if not m:
            job["done"] += 1
            continue
        num = m["class_no"].zfill(2) if m["class_no"] and m["class_no"] != "0" else ""
        name = f'{num} - {m["title"]}' if num else m["title"]
        job["message"] = f'{m["subject"]} › {name}'
        try:
            path, _ = client.download(m["url"], _material_dir(m), name)
            store.set_downloaded(doc_id, path)
        except NotLoggedIn:
            raise
        except Exception as e:
            job["errors"].append(f"{name}: {e}")
        job["done"] += 1
        time.sleep(0.1)
    job["message"] = f"Downloaded {job['done'] - len(job['errors'])} of {len(ids)} files."
    store.log("download", job["message"])
    if store.get_settings().get("notify") and ids:
        alert("PESU Hub", job["message"])


@app.post("/api/download")
def download():
    d = request.get_json(force=True)
    if not client.logged_in and not try_auto_login():
        raise NotLoggedIn()
    ids = d.get("doc_ids") or []
    if d.get("subject_id"):
        ids = [m["doc_id"] for m in store.list_materials(d["subject_id"])
               if d.get("force") or not (m["downloaded_path"] and os.path.exists(m["downloaded_path"]))]
    ok = _start_job("download", _download_docs, ids)
    return jsonify(ok=ok, count=len(ids), message=None if ok else "Something is already running - wait for it to finish.")


@app.get("/api/job")
def get_job():
    return jsonify(job)


# ------------------------------------------------------------ attendance
def _cached(key, max_age, fetch, refresh=False):
    """Fresh PESU data when possible, last saved copy when PESU is unreachable."""
    if not store.get_settings().get("username"):
        raise NotLoggedIn()  # signed out: no personal data at all
    if not refresh:
        hit = store.cache_get(key, max_age)
        if hit is not None:
            return hit
    try:
        val = fetch()
        store.cache_set(key, val)
        return val
    except Exception:
        hit = store.cache_get(key)
        if hit is None:
            raise
        return hit


def build_plan(sem_id=None, target=None, today=None, refresh=False, extras=True) -> dict:
    """Attendance plan for a semester + bridge bunks, study week and upcoming events (current sem)."""
    if not client.logged_in:
        try_auto_login()
    s = store.get_settings()
    sems = _cached("semesters", 86400, client.semesters, refresh)
    if not sems:
        raise LoginFailed("No semesters found on PESU Academy.")
    sem = next((x for x in sems if x["id"] == sem_id), sems[0])
    latest = sem["id"] == sems[0]["id"]
    att = _cached(f"att:{sem['id']}", 600, lambda: client.attendance(sem["id"]), refresh)
    subs = _cached(f"subjects:{sem['id']}", 86400, lambda: client.subjects(sem["id"]), refresh)
    # The timetable and calendar only describe the current semester.
    tt = _cached("timetable", 6 * 3600, client.timetable, refresh) if latest else {"days": {}, "slots": {}}
    cal = _cached("calendar", 6 * 3600, client.calendar, refresh) if latest else []
    target = float(target or s.get("target_attendance", 75))
    first_year = sem["name"].strip().lower() in ("sem-1", "sem-2")
    result = planner.plan(att, subs, tt, cal, store.get_overrides(), target, today=today, first_year=first_year)
    result.update(semesters=sems, sem=sem, latest=latest)
    if extras and latest:
        gap = int(s.get("bridge_gap", 1))
        br = planner.bridges(result, gap)
        for b in br:
            b["sentence"] = planner.bridge_sentence(b)
        result["bridges"] = br
        result["bridge_gap"] = gap
        result["bridges_whatif"] = planner.what_if_skip(result, [d for b in br for d in b["dates"]], target) if br else None
        sd = planner.study_week(result, int(s.get("study_days", 5)))
        result["study_days"] = sd
        result["study_whatif"] = planner.what_if_skip(result, sd, target) if sd else None
        today_s = result["today"]
        evs = planner.relevant_events(cal, first_year)
        upcoming, seen = [], set()
        for e in sorted(evs, key=lambda e: e["date"]):
            key = re.sub(r"\s+\d+$", "", e["name"])
            if e["date"] >= today_s and key not in seen and (planner.TEST_RE.match(e["name"]) or e["holiday"]
                                                             or re.search(r"\bLWD\b|ESA|FAD", e["name"])):
                seen.add(key)
                upcoming.append(e)
        result["upcoming"] = upcoming[:8]
    return result


@app.get("/api/attendance/plan")
def attendance_plan():
    today = None
    if re.match(r"^\d{4}-\d{2}-\d{2}$", request.args.get("today", "")):  # preview another date (testing)
        import datetime as _dt
        today = _dt.date.fromisoformat(request.args["today"])
    return jsonify(build_plan(request.args.get("sem"), request.args.get("target"), today,
                              request.args.get("refresh") == "1"))


@app.post("/api/attendance/days")
def attendance_days():
    """Mark several days at once (plan all bridge bunks / study week), or clear them."""
    d = request.get_json(force=True)
    kind = d.get("kind")
    if kind not in (None, "", "bunk", "holiday", "class"):
        abort(400)
    for date in (d.get("dates") or [])[:60]:
        if re.match(r"^\d{4}-\d{2}-\d{2}$", str(date)):
            store.set_override(str(date), kind, [])
    return jsonify(ok=True)


# ----------------------------------------------------------------- grades
@app.get("/api/grades")
def grades():
    if not client.logged_in:
        try_auto_login()
    refresh = request.args.get("refresh") == "1"
    sems = _cached("semesters", 86400, client.semesters, refresh)
    out = []
    for i, sem in enumerate(sems):
        age = 6 * 3600 if i == 0 else 7 * 86400  # past results rarely change
        try:
            r = _cached(f"results:{sem['id']}", age, lambda sid=sem["id"]: client.results(sid), refresh)
        except NotLoggedIn:
            raise
        except Exception:
            r = None
        out.append({"id": sem["id"], "name": sem["name"], "current": i == 0, "results": r})
    s = store.get_settings()
    return jsonify(semesters=out, bands=gpa.parse_bands(s.get("grade_bands")), points=gpa.GRADE_POINTS,
                   default_lab=s.get("default_lab_marks", 15), whatif=store.cache_get("gpa_whatif") or {})


@app.post("/api/grades/whatif")
def grades_whatif():
    d = request.get_json(force=True)
    store.cache_set("gpa_whatif", d if isinstance(d, dict) else {})
    return jsonify(ok=True)


# ------------------------------------------------------------------ gmail
GMAIL_KEYRING = "PESU-Hub-Gmail"
gmail_state = {"scanning": False, "error": None}


def _gmail():
    s = store.get_settings()
    addr = s.get("gmail_address")
    kr = _keyring()
    pw = kr.get_password(GMAIL_KEYRING, addr) if (kr and addr) else None
    return mail.Gmail(addr, pw) if (s.get("gmail_enabled") and addr and pw) else None


def gmail_scan(notify_new=True):
    g = _gmail()
    if not g or gmail_state["scanning"]:
        return None
    gmail_state["scanning"] = True
    try:
        s_ = store.get_settings()
        res = g.scan(int(s_.get("gmail_days", 60)), scope=s_.get("gmail_scope") or mail.DEFAULT_SCOPE)
        resolved = store.cache_get("gmail_resolved") or {}
        for f in res["forms"]:
            for link in f["links"]:
                if link["form_key"].startswith("gle:"):
                    if link["form_key"] not in resolved:
                        resolved[link["form_key"]] = mail.resolve_short(link["url"])
                    link["resolved"] = resolved[link["form_key"]]
        store.cache_set("gmail_resolved", resolved)
        old = {r["key"] for r in mail.match(store.cache_get("gmail_scan") or {}, {})}
        store.cache_set("gmail_scan", res)
        gmail_state["error"] = None
        rows = mail.match(res, store.cache_get("gmail_marks") or {})
        new = [r for r in subject_forms(rows) if r["key"] not in old and r["status"] == "pending"]
        if notify_new and old and new and store.get_settings().get("notify"):
            alert(f"PESU Hub: new {new[0]['subject_title']} form", new[0]["subject"] + (f" (+{len(new) - 1} more)" if len(new) > 1 else ""))
        return rows
    except mail.MailError as e:
        gmail_state["error"] = str(e)
    except Exception as e:
        gmail_state["error"] = f"Gmail check failed: {e}"
    finally:
        gmail_state["scanning"] = False


@app.get("/api/gmail")
def gmail_get():
    s = store.get_settings()
    scan = store.cache_get("gmail_scan") or {}
    return jsonify(enabled=bool(s.get("gmail_enabled")), address=s.get("gmail_address"), connected=_gmail() is not None,
                   forms=subject_forms(), scanned_at=scan.get("scanned_at"),
                   scope=s.get("gmail_scope") or mail.DEFAULT_SCOPE, **gmail_state)


def current_subjects() -> list[dict]:
    sems = store.cache_get("semesters") or []
    if not sems:
        try:
            sems = _cached("semesters", 86400, client.semesters)
        except Exception:
            return []
    try:
        return _cached(f"subjects:{sems[0]['id']}", 86400, lambda: client.subjects(sems[0]["id"])) or []
    except Exception:
        return store.cache_get(f"subjects:{sems[0]['id']}") or []


def subject_forms(rows=None) -> list[dict]:
    """Only forms about one of this semester's subjects. Club, fest and other forms are dropped."""
    import datetime as _dt
    rows = rows if rows is not None else mail.match(store.cache_get("gmail_scan") or {}, store.cache_get("gmail_marks") or {})
    subs = current_subjects()
    today = _dt.date.today()
    out = []
    for r in rows:
        if "clubs" in filters.tags(r["subject"], r["snippet"]) and not mail.subject_match(r["subject"], subs):
            continue
        sub = mail.subject_match(f"{r['subject']} {r['snippet']}", subs)
        if not sub:
            continue
        due = mail.parse_deadline(r["deadline"], r["date"])
        out.append({**r, "subject_title": sub["title"], "subject_code": (sub.get("code") or "").lstrip("."),
                    "due": due, "days_left": (_dt.date.fromisoformat(due) - today).days if due else None})
    return out


@app.get("/api/home/assignments")
def home_assignments():
    """Subject forms still to fill -> shown on Home with time left."""
    items = [f for f in subject_forms() if f["status"] == "pending" and not (f["days_left"] is not None and f["days_left"] < -1)]
    items.sort(key=lambda x: (x["days_left"] is None, x["days_left"] if x["days_left"] is not None else 0))
    return jsonify(items=items[:8], connected=_gmail() is not None)


@app.post("/api/gmail/connect")
def gmail_connect():
    d = request.get_json(force=True)
    addr, pw = str(d.get("address", "")).strip(), str(d.get("app_password", "")).replace(" ", "")
    if not re.match(r"^[^@\s]+@[^@\s]+$", addr) or len(pw) < 12:
        return jsonify(ok=False, message="Enter your Gmail address and the 16-letter app password."), 400
    try:
        mail.Gmail(addr, pw).test()
    except mail.MailError as e:
        return jsonify(ok=False, message=str(e)), 400
    kr = _keyring()
    if kr:
        kr.set_password(GMAIL_KEYRING, addr, pw)
    store.set_settings({"gmail_enabled": True, "gmail_address": addr})
    threading.Thread(target=gmail_scan, kwargs={"notify_new": False}, daemon=True).start()
    return jsonify(ok=True)


@app.post("/api/gmail/disconnect")
def gmail_disconnect():
    s = store.get_settings()
    kr = _keyring()
    try:
        if kr and s.get("gmail_address"):
            kr.delete_password(GMAIL_KEYRING, s["gmail_address"])
    except Exception:
        pass
    store.set_settings({"gmail_enabled": False})
    store.cache_set("gmail_scan", {})
    return jsonify(ok=True)


@app.post("/api/gmail/refresh")
def gmail_refresh():
    rows = gmail_scan(notify_new=False)
    return jsonify(ok=rows is not None, error=gmail_state["error"])


@app.post("/api/gmail/mark")
def gmail_mark():
    d = request.get_json(force=True)
    marks = store.cache_get("gmail_marks") or {}
    if d.get("status") in ("done", "hidden", "pending"):
        marks[str(d["key"])] = d["status"] if d["status"] != "pending" else None
        marks = {k: v for k, v in marks.items() if v}
    store.cache_set("gmail_marks", marks)
    return jsonify(ok=True)


@app.post("/api/attendance/day")
def attendance_day():
    d = request.get_json(force=True)
    date = str(d.get("date", ""))
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
        abort(400)
    kind = d.get("kind")
    if kind not in (None, "", "holiday", "bunk", "class"):
        abort(400)
    store.set_override(date, kind, [str(s) for s in (d.get("subjects") or [])][:50])
    return jsonify(ok=True)


# --------------------------------------------------------------- files
def _open_path(path):
    root = os.path.realpath(store.get_settings()["download_dir"])
    real = os.path.realpath(path)
    if not (real == root or real.startswith(root + os.sep)):
        abort(403)
    if os.path.isfile(real):
        os.startfile(real)  # type: ignore[attr-defined]
    elif os.path.isdir(real):
        os.startfile(real)  # type: ignore[attr-defined]


@app.post("/api/open")
def open_path():
    d = request.get_json(force=True)
    path = d.get("path")
    if d.get("doc_id"):
        m = store.get_material(d["doc_id"])
        path = m and m["downloaded_path"]
        if d.get("folder") and m:
            path = os.path.dirname(path) if path else _material_dir(m)
    if not path:
        path = store.get_settings()["download_dir"]
    os.makedirs(store.get_settings()["download_dir"], exist_ok=True)
    if path and not os.path.exists(path):
        os.makedirs(path, exist_ok=True) if not os.path.splitext(path)[1] else None
    _open_path(path)
    return jsonify(ok=True)


# ------------------------------------------------------------- settings
@app.post("/api/settings")
def settings():
    d = request.get_json(force=True)
    clean = {}
    if "download_dir" in d and str(d["download_dir"]).strip():
        clean["download_dir"] = os.path.abspath(os.path.expanduser(str(d["download_dir"]).strip()))
    if "check_minutes" in d:
        clean["check_minutes"] = max(10, min(24 * 60, int(d["check_minutes"])))
    for b in ("notify", "keep_alive", "auto_download_announcement_files"):
        if b in d:
            clean[b] = bool(d[b])
    if "watch_keywords" in d:
        clean["watch_keywords"] = str(d["watch_keywords"])[:1000]
    if "target_attendance" in d:
        clean["target_attendance"] = max(1, min(100, float(d["target_attendance"])))
    for k, lo, hi in (("bridge_gap", 1, 3), ("study_days", 0, 15),
                      ("gmail_days", 7, 365), ("default_lab_marks", 0, 20)):
        if k in d:
            clean[k] = max(lo, min(hi, int(float(d[k]))))
    if "muted_categories" in d and isinstance(d["muted_categories"], list):
        clean["muted_categories"] = [c for c in d["muted_categories"] if c in filters.CATEGORIES]
    if "mute_keywords" in d:
        clean["mute_keywords"] = str(d["mute_keywords"])[:500]
    if "my_programme" in d:
        clean["my_programme"] = str(d["my_programme"])[:40] or "B.Tech"
    for b in ("bridge_alerts", "absent_alerts", "seen_news_filter"):
        if b in d:
            clean[b] = bool(d[b])
    if "grade_bands" in d:
        clean["grade_bands"] = ", ".join(f"{g}:{v:g}" for g, v in gpa.parse_bands(str(d["grade_bands"])))
    if "gmail_scope" in d:
        clean["gmail_scope"] = str(d["gmail_scope"]).replace('"', "")[:300] or mail.DEFAULT_SCOPE
    if "seen_version" in d:
        clean["seen_version"] = str(d["seen_version"])[:20]
    store.set_settings(clean)
    return jsonify(ok=True, settings=store.get_settings())


STARTUP_FILE = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup",
                            "PESU Hub.vbs")


@app.get("/api/startup")
def startup_get():
    return jsonify(enabled=os.path.exists(STARTUP_FILE))


@app.post("/api/startup")
def startup_set():
    enable = bool(request.get_json(force=True).get("enabled"))
    if enable:
        with open(STARTUP_FILE, "w", encoding="utf-8") as f:
            f.write('Set sh = CreateObject("WScript.Shell")\n')
            if FROZEN:
                f.write(f'sh.CurrentDirectory = "{os.path.dirname(sys.executable)}"\n')
                f.write(f'sh.Run """{sys.executable}"" --no-browser", 0, False\n')
            else:
                pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
                f.write(f'sh.CurrentDirectory = "{os.path.dirname(HERE)}"\n')
                f.write(f'sh.Run """{pyw}"" -m pesuhub --no-browser", 0, False\n')
    elif os.path.exists(STARTUP_FILE):
        os.remove(STARTUP_FILE)
    return jsonify(enabled=os.path.exists(STARTUP_FILE))


@app.post("/api/test-notification")
def test_notification():
    notify.toast("PESU Hub", "Notifications are working 👍")
    return jsonify(ok=True)


# ------------------------------------------------------------ background
def absent_check():
    """Compare fresh attendance with the last copy; alert on newly marked absences."""
    s = store.get_settings()
    if not s.get("absent_alerts"):
        return
    sems = _cached("semesters", 86400, client.semesters)
    if not sems:
        return
    sid = sems[0]["id"]
    prev = store.cache_get(f"att_prev:{sid}")
    now = client.attendance(sid)
    store.cache_set(f"att:{sid}", now)
    store.cache_set(f"att_prev:{sid}", now)
    if not prev:
        return
    old = {(a["code"], a["title"]): a for a in prev}
    for a in now:
        o = old.get((a["code"], a["title"]))
        if not o or a["total"] is None or o["total"] is None:
            continue
        new_classes, new_present = a["total"] - o["total"], a["attended"] - o["attended"]
        if new_classes > 0 and new_present < new_classes:
            absent = new_classes - new_present
            pct = round(100 * a["attended"] / a["total"], 1)
            alert(f"Marked absent: {a['title'][:30]}",
                         f"{absent} class{'es' if absent > 1 else ''} marked absent - now {a['attended']}/{a['total']} ({pct}%)."
                         + (" ur done buddy 💀" if pct < planner.ESA_MIN else " Wrong? Tell your teacher soon."))


def hall_ticket_check():
    """Hall ticket page shows 'not available' until it's released."""
    if store.cache_get("hallticket_seen"):
        return
    html = client._admin_get(menuId=658, url="studentProfileAdmin", controllerMode=6590, actionType=5, id=0, selectedData=0)
    if "not available" not in html.lower() and len(html) > 800:
        store.cache_set("hallticket_seen", time.time())
        alert("PESU Hub: hall ticket is out 🎫", "Open PESU Academy → Hall Ticket to download it.")


def bridge_alerts():
    """Tell the user about bridge bunks once per semester, and again a week before each one."""
    s = store.get_settings()
    if not (s.get("notify") and s.get("bridge_alerts")):
        return
    p = build_plan()
    br = p.get("bridges") or []
    if not br or p.get("classes_over"):
        return
    told = store.cache_get("bridge_alerts_sent") or {}
    term = p.get("term_end") or ""
    if not told.get("summary:" + term):
        ones = sum(1 for b in br if b["bunk_days"] == 1)
        twos = len(br) - ones
        alert("🌉 Bridge bunks this semester",
              f"{len(br)} found: {ones} where bunking 1 day gives a long break, {twos} where bunking 2 days does. "
              f"Best: {max(br, key=lambda b: b['break_days'])['break_days']} days off. Open PESU Hub > Attendance.")
        told["summary:" + term] = time.time()
    import datetime as _dt
    soon = (_dt.date.fromisoformat(p["today"]) + _dt.timedelta(days=7)).isoformat()
    for b in br:
        key = "soon:" + b["dates"][0]
        if not b["planned"] and b["dates"][0] <= soon and not told.get(key):
            alert(f"🌉 {'1-day' if b['bunk_days'] == 1 else '2-day'} bridge bunk coming up", planner.bridge_sentence(b))
            told[key] = time.time()
    store.cache_set("bridge_alerts_sent", told)


def background_loop():
    time.sleep(3)
    try_auto_login()
    last = {"news": 0.0, "absent": 0.0, "hall": 0.0, "bridge": 0.0, "gmail": 0.0}
    while True:
        try:
            s = store.get_settings()
            if client.logged_in or try_auto_login():
                now = time.time()
                if now - last["news"] > int(s["check_minutes"]) * 60:
                    check_announcements()
                    last["news"] = now
                for key, every, fn in (("absent", 3 * 3600, absent_check), ("hall", 6 * 3600, hall_ticket_check),
                                       ("bridge", 12 * 3600, bridge_alerts)):
                    if now - last[key] > every:
                        last[key] = now
                        try:
                            fn()
                        except Exception:
                            traceback.print_exc()
                if s.get("keep_alive") and time.time() - client.last_activity > 8 * 60 and not job["running"]:
                    client.keep_alive()
            if s.get("gmail_enabled") and time.time() - last["gmail"] > int(s["check_minutes"]) * 60:
                last["gmail"] = time.time()
                gmail_scan()
        except Exception:
            traceback.print_exc()
        time.sleep(30)



def main():
    import socket
    no_browser = "--no-browser" in sys.argv
    with socket.socket() as sck:
        if sck.connect_ex(("127.0.0.1", PORT)) == 0:  # already running
            if not no_browser:
                webbrowser.open(f"http://127.0.0.1:{PORT}/")
            return
    store.db()
    threading.Thread(target=background_loop, daemon=True).start()
    if not no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(f"http://127.0.0.1:{PORT}/")).start()
    print("=" * 56)
    print(f"  PESU Hub  -  made by {AUTHOR}")
    print("=" * 56)
    print(f"  Running at http://127.0.0.1:{PORT}/")
    print("  Keep this window open. Close it to stop PESU Hub.\n")
    app.run(host="127.0.0.1", port=PORT, debug=False, use_reloader=False, threaded=True)
