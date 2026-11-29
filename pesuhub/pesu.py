"""PESU Academy client.

READ-ONLY by design: this module only calls the portal pages a student uses to
*view* things (announcements, semesters, subjects, units, classes, materials)
and the file-download links. It never calls withdraw/drop/feedback/registration
or any other action that changes something on your account.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field

import requests
from bs4 import BeautifulSoup

BASE = "https://www.pesuacademy.com"
ADMIN = BASE + "/Academy/s/studentProfilePESUAdmin"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

MENU_COURSES = 653
MENU_ANNOUNCEMENTS = 667
MENU_ATTENDANCE = 660
MENU_CALENDAR = 668
MENU_TIMETABLE = 669
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

# Content-type ids used by the "My Courses" pages.
CONTENT_TYPES = {
    2: "Slides",
    3: "Notes",
    6: "Question Bank",
    7: "QA",
    9: "References",
    5: "Assignments",
}
DEFAULT_TYPES = (2, 3, 6)


class NotLoggedIn(Exception):
    pass


class LoginFailed(Exception):
    pass


def _clean(s: str | None) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _looks_like_login(resp: requests.Response) -> bool:
    if resp.status_code in (401, 403):
        return True
    ct = resp.headers.get("content-type", "")
    if "html" not in ct and "json" not in ct and "text" not in ct:
        return False
    t = resp.text[:20000]
    return 'name="j_password"' in t or "j_spring_security_check" in t


@dataclass
class PesuClient:
    username: str | None = None
    password: str | None = None
    session: requests.Session = field(default_factory=requests.Session)
    csrf: str | None = None
    logged_in: bool = False
    last_activity: float = 0.0
    _lock: threading.RLock = field(default_factory=threading.RLock)

    def __post_init__(self):
        self.session.headers["User-Agent"] = UA

    # ------------------------------------------------------------------ auth
    def login(self, username: str | None = None, password: str | None = None) -> str:
        """Log in. Returns the student's display name if found."""
        with self._lock:
            if username:
                self.username = username
            if password:
                self.password = password
            if not (self.username and self.password):
                raise LoginFailed("Username and password are needed.")
            self.session = requests.Session()
            self.session.headers["User-Agent"] = UA
            r = self.session.get(BASE + "/Academy/", timeout=30)
            soup = BeautifulSoup(r.text, "html.parser")
            tok = soup.find("input", {"name": "_csrf"})
            data = {
                "_csrf": tok["value"] if tok else "",
                "j_username": self.username,
                "j_password": self.password,
            }
            r = self.session.post(BASE + "/Academy/j_spring_security_check",
                                  data=data, timeout=30, allow_redirects=True)
            r = self.session.get(BASE + "/Academy/s/studentProfilePESU", timeout=30)
            if _looks_like_login(r) or "csrf-token" not in r.text:
                self.logged_in = False
                raise LoginFailed("PESU Academy rejected the login. Check your SRN/username and password.")
            self._read_csrf(r.text)
            self.logged_in = True
            self.last_activity = time.time()
            m = re.search(r'class="app-name-font"[^>]*>([^<]+)<', r.text)
            return _clean(m.group(1)) if m else ""

    def _read_csrf(self, html: str):
        m = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', html)
        if m:
            self.csrf = m.group(1)

    def logout_local(self):
        with self._lock:
            self.session = requests.Session()
            self.session.headers["User-Agent"] = UA
            self.logged_in = False
            self.csrf = None

    def _headers(self):
        h = {"X-Requested-With": "XMLHttpRequest"}
        if self.csrf:
            h["X-CSRF-Token"] = self.csrf
        return h

    def _request(self, method: str, url: str, *, retry: bool = True, **kw) -> requests.Response:
        """Request with automatic re-login when the 20-minute session has expired."""
        with self._lock:
            if not self.logged_in:
                if self.username and self.password:
                    self.login()
                else:
                    raise NotLoggedIn()
            kw.setdefault("timeout", 60)
            extra = kw.pop("headers", {})
            r = self.session.request(method, url, headers={**self._headers(), **extra}, **kw)
            if _looks_like_login(r):
                self.logged_in = False
                if retry and self.username and self.password:
                    self.login()
                    return self._request(method, url, retry=False, headers=extra, **kw)
                raise NotLoggedIn()
            self.last_activity = time.time()
            return r

    def keep_alive(self) -> bool:
        """Touch a light page so the portal session doesn't time out."""
        try:
            r = self._request("GET", BASE + "/Academy/s/studentProfile/getStudentSemestersPESU",
                              params={"_": int(time.time() * 1000)})
            return r.ok
        except Exception:
            return False

    def _admin_get(self, **params) -> str:
        params["_"] = int(time.time() * 1000)
        return self._request("GET", ADMIN, params=params).text

    # --------------------------------------------------------- announcements
    def announcements(self) -> list[dict]:
        html = self._admin_get(menuId=MENU_ANNOUNCEMENTS, url="studentProfilePESUAdmin",
                               controllerMode=6411, actionType=5, id=0, selectedData=0)
        soup = BeautifulSoup(html, "html.parser")
        out = []
        for w in soup.select("div.elem-info-wrapper"):
            title_el = w.find("h4")
            title = _clean(title_el.get_text(" ")) if title_el else ""
            date_el = w.select_one(".text-date")
            date = _clean(date_el.get_text()) if date_el else ""
            ann_id = None
            rm = w.find(attrs={"onclick": re.compile(r"handleShowMoreAnnouncement")})
            if rm:
                m = re.search(r"handleShowMoreAnnouncement\(\s*\d+\s*,\s*\d+\s*,\s*(\d+)", rm["onclick"])
                ann_id = m.group(1) if m else None
            files = []
            for a in w.find_all("a", href=re.compile(r"handleDownloadAnoncemntdoc")):
                m = re.search(r"handleDownloadAnoncemntdoc\('?(\d+)'?\)", a["href"])
                if m:
                    files.append({"id": m.group(1), "name": _clean(a.get_text())})
            body_parts = [_clean(p.get_text(" ")) for p in w.find_all("p")]
            body = " ".join(b for b in body_parts if b)
            if not ann_id:
                ann_id = "t:" + re.sub(r"\W+", "_", (date + title))[:120]
            out.append({"id": ann_id, "title": title, "date": date, "body": body, "files": files})
        return out

    def announcement_file_url(self, file_id: str) -> str:
        return f"{ADMIN}/downloadAnoncemntdoc/{file_id}"

    # ---------------------------------------------------------------- courses
    def semesters(self) -> list[dict]:
        r = self._request("GET", BASE + "/Academy/s/studentProfile/getStudentSemestersPESU",
                          params={"_": int(time.time() * 1000)})
        text = r.text
        if text.startswith('"'):
            try:
                text = r.json()
            except Exception:
                pass
        soup = BeautifulSoup(text, "html.parser")
        return [{"id": o["value"], "name": _clean(o.get_text())} for o in soup.find_all("option") if o.get("value")]

    def subjects(self, sem_id: str) -> list[dict]:
        r = self._request("POST", ADMIN, data={"controllerMode": 6403, "actionType": 38,
                                               "id": sem_id, "menuId": MENU_COURSES})
        soup = BeautifulSoup(r.text, "html.parser")
        out = []
        for tr in soup.select("tr[id^=rowWiseCourseContent_]"):
            sid = tr["id"].split("_", 1)[1]
            tds = tr.find_all("td")
            code = _clean(tds[0].find(string=True)) if tds else ""
            title = _clean(tds[1].get_text()) if len(tds) > 1 else ""
            ctype = _clean(tds[2].get_text()) if len(tds) > 2 else ""
            out.append({"id": sid, "code": code.lstrip("."), "title": title, "type": ctype})
        return out

    def units(self, subject_id: str) -> dict:
        html = self._admin_get(controllerMode=6403, actionType=42, id=subject_id, menuId=MENU_COURSES)
        soup = BeautifulSoup(html, "html.parser")
        units = []
        for el in soup.find_all(attrs={"onclick": re.compile(r"handleclassUnit\(")}):
            m = re.search(r"handleclassUnit\('?(\d+)'?\)", el["onclick"])
            if m and not any(u["id"] == m.group(1) for u in units):
                units.append({"id": m.group(1), "name": _clean(el.get_text())})
        extras = []
        for el in soup.find_all(attrs={"onclick": re.compile(r"loadIframe\(")}):
            doc = _doc_from_onclick(el["onclick"])
            if doc:
                extras.append({**doc, "title": _clean(el.get_text()) or "Document"})
        sub_type = soup.find("input", {"id": "subType"})
        return {"units": units, "extras": extras,
                "subType": sub_type["value"] if sub_type else "3"}

    def classes(self, subject_id: str, unit_id: str, sub_type: str = "3") -> list[dict]:
        html = self._admin_get(controllerMode=6403, actionType=43, coursecontentid=unit_id,
                               menuId=MENU_COURSES, selectedData=subject_id, subType=sub_type)
        soup = BeautifulSoup(html, "html.parser")
        header = [th.get("id") for th in soup.select("tr th")]
        out = []
        for tr in soup.find_all("tr", onclick=re.compile(r"handleclasscoursecontentunit")):
            m = re.search(r"handleclasscoursecontentunit\('([^']+)'\s*,\s*'(\d+)'\s*,\s*'(\d+)'\s*,\s*'(\d+)'",
                          tr["onclick"])
            if not m:
                continue
            title_el = tr.select_one(".short-title")
            counts = {}
            # The portal's HTML nests rows badly, so only trust cells that belong to *this* class.
            own = [td for td in tr.find_all("td") if m.group(1) in td.get("onclick", "")]
            for td in own[1:]:  # own[0] is the class-title cell
                oc = td.get("onclick", "")
                mm = re.search(r",\s*(\d+)\s*,\s*event", oc)
                if mm and int(mm.group(1)) not in counts:
                    txt = _clean(td.get_text()).replace("*", "").strip()
                    counts[int(mm.group(1))] = 0 if txt in ("", "-") else int(re.sub(r"\D", "", txt) or 0)
            out.append({"courseunitid": m.group(1), "classNo": m.group(4),
                        "title": _clean(title_el.get_text()) if title_el else f"Class {m.group(4)}",
                        "counts": counts})
        return out

    def class_materials(self, subject_id: str, unit_id: str, cls: dict, ctype: int,
                        sub_type: str = "3") -> list[dict]:
        html = self._admin_get(controllerMode=6403, actionType=60, selectedData=subject_id, id=ctype,
                               unitid=cls["courseunitid"], coursecontentid=unit_id,
                               classno=cls["classNo"], menuId=MENU_COURSES, subType=sub_type)
        soup = BeautifulSoup(html, "html.parser")
        out = []
        for el in soup.find_all(attrs={"onclick": re.compile(r"(downloadcoursedoc|loadIframe)\(")}):
            doc = _doc_from_onclick(el["onclick"])
            if doc:
                out.append({**doc, "title": _clean(el.get_text()) or cls["title"]})
        return out

    # ------------------------------------------------------------ attendance
    def attendance(self, sem_id: str) -> list[dict]:
        """Per-subject attendance for a semester: attended/total/percent ('NA' rows have None)."""
        r = self._request("POST", ADMIN, data={"controllerMode": 6407, "actionType": 8,
                                               "batchClassId": sem_id, "menuId": MENU_ATTENDANCE})
        soup = BeautifulSoup(r.text, "html.parser")
        out = []
        for tr in soup.select("#subjetInfo tr, table tbody tr"):
            tds = [_clean(td.get_text()) for td in tr.find_all("td")]
            if len(tds) < 4 or any(o["code"] == tds[0] and o["title"] == tds[1] for o in out):
                continue
            m = re.match(r"(\d+)\s*/\s*(\d+)", tds[2])
            attended, total = (int(m.group(1)), int(m.group(2))) if m else (None, None)
            pct = float(tds[3]) if re.match(r"^[\d.]+$", tds[3]) else None
            out.append({"code": tds[0], "title": tds[1], "attended": attended, "total": total, "percent": pct})
        return out

    def timetable(self) -> dict:
        """Weekly timetable of the current semester.

        Returns {"slots": {order: {"start","end"}}, "days": {1..6: [{"slot","subject_id","code","title"}]}}
        where day 1 = Monday.
        """
        import json
        html = self._admin_get(menuId=MENU_TIMETABLE, url="studentProfilePESUAdmin",
                               controllerMode=6415, actionType=5, id=0, selectedData=0)
        slots = {}
        m = re.search(r"var timeTableTemplateDetailsJson\s*=\s*(\[.*?\]);", html, re.S)
        if m:
            for s in json.loads(m.group(1)):
                if s.get("timeTableTemplateDetailsStatus", 0) == 0:
                    slots[int(s["orderedBy"])] = {"start": _hhmm(s.get("startTime")), "end": _hhmm(s.get("endTime"))}
        days: dict[int, list] = {}
        m = re.search(r"var timeTableJson\s*=\s*(\{.*?\});", html, re.S)
        tt = json.loads(m.group(1)) if m else {}
        for key, vals in tt.items():
            if not key.startswith("ttMngRow_"):
                continue
            _, day, slot, _n = key.split("_")
            sid = next((v.split("_", 1)[1] for v in vals if v.startswith("ttSubject_")), None)
            text = tt.get(key.replace("ttMngRow_", "ttDivText_"), [])
            label = next((v.split("&&", 1)[1] for v in text if v.startswith("ttSubject_") and "&&" in v), "")
            code, _, title = label.partition("-")
            if sid:
                days.setdefault(int(day), []).append({"slot": int(slot), "subject_id": sid,
                                                      "code": code.strip(), "title": title.strip().title()})
        for d in days.values():
            d.sort(key=lambda x: x["slot"])
        return {"slots": slots, "days": days}

    def calendar(self) -> list[dict]:
        """Official academic calendar events: one entry per day (multi-day events are expanded)."""
        import datetime as dt
        import json
        html = self._admin_get(menuId=MENU_CALENDAR, url="studentProfilePESUAdmin",
                               controllerMode=6413, actionType=5, id=0, selectedData=0)
        m = re.search(r"JSON\.parse\(JSON\.stringify\((\[.*?\])\)\)", html, re.S)
        if not m:
            return []
        out = []
        for e in json.loads(m.group(1)):
            start, end = _pdate(e.get("startDate")), _pdate(e.get("endDate"))
            if not start:
                continue
            end = end if end and end > start else start + dt.timedelta(days=1)
            d = start
            while d < end:
                out.append({"date": d.isoformat(), "name": _clean(e.get("name")), "type": e.get("eventType", ""),
                            "holiday": bool(e.get("isHoliday")), "is_class": bool(e.get("isClass")),
                            "term_start": (_pdate(e.get("coestartdate")) or start).isoformat(),
                            "term_end": (_pdate(e.get("coeenddate")) or end).isoformat()})
                d += dt.timedelta(days=1)
        return out

    # --------------------------------------------------------------- results
    def results(self, sem_id: str) -> dict | None:
        """Final results of one semester (read-only): credits, SGPA, CGPA and per-subject marks/grades."""
        r = self._request("POST", ADMIN, data={"controllerMode": 6402, "actionType": 9,
                                               "semid": sem_id, "menuId": 652})
        soup = BeautifulSoup(r.text, "html.parser")
        summary = {}
        bar = soup.select_one(".info-contents .dashboard-info-bar")
        if bar:
            for div in bar.find_all("div", recursive=False):
                h = div.find("h6")
                if h:
                    summary[_clean(h.get_text()).lower()] = _clean(div.get_text().replace(h.get_text(), ""))
        subjects = []
        for block in soup.select("div.clearfix"):
            head = block.select_one(".header-info")
            marks_bar = block.select_one(".dashboard-info-bar")
            if not head or not marks_bar:
                continue
            title_h6 = head.find("h6")
            code = _clean(title_h6.find("span").get_text()).rstrip("- ").strip() if title_h6 and title_h6.find("span") else ""
            name = _clean(title_h6.get_text().replace(title_h6.find("span").get_text(), "")) if title_h6 and title_h6.find("span") else ""
            cm = re.search(r"Credits:\s*([\d.]+)\s*/\s*([\d.]+)", _clean(head.get_text()))
            marks = {}
            grade = None
            for div in marks_bar.find_all("div", recursive=False):
                h = div.find("h6")
                if not h:
                    continue
                label = _clean(h.get_text()).upper()
                big = div.select_one(".f-size-2x-big, .f-size-semi-big")
                val = _clean(big.get_text()) if big else ""
                if label == "ESA":
                    grade = val or None
                else:
                    mm = re.search(r"/\s*([\d.]+)", div.get_text())
                    marks[label] = {"got": _num(val), "out_of": _num(mm.group(1)) if mm else None}
            if any(s["code"] == code and s["marks"] == marks and s["grade"] == grade for s in subjects):
                continue  # PESU's nested HTML repeats some blocks
            subjects.append({"code": code, "name": name, "grade": grade,
                             "credits_earned": _num(cm.group(1)) if cm else None,
                             "credits": _num(cm.group(2)) if cm else None, "marks": marks})
        if not subjects and not summary:
            return None
        earned = re.match(r"([\d.]+)\s*/\s*([\d.]+)", summary.get("earned credits", ""))
        return {"sgpa": _num(summary.get("sgpa")), "cgpa": _num(summary.get("cgpa")),
                "credits_earned": _num(earned.group(1)) if earned else None,
                "credits_taken": _num(earned.group(2)) if earned else None, "subjects": subjects}

    # -------------------------------------------------------------- download
    def download(self, url: str, dest_dir, fallback_name: str) -> "tuple[str, int]":
        import os
        r = self._request("GET", url, stream=True, timeout=180)
        name = None
        cd = r.headers.get("content-disposition", "")
        m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd)
        if m:
            name = requests.utils.unquote(m.group(1))
        import tempfile
        import zipfile
        os.makedirs(dest_dir, exist_ok=True)
        # Stream to a temp file first, then decide the real file type from its contents
        # (the portal labels PowerPoint/Word files as "application/zip").
        fd, tmp = tempfile.mkstemp(dir=dest_dir, suffix=".part")
        size = 0
        with os.fdopen(fd, "wb") as f:
            for chunk in r.iter_content(65536):
                f.write(chunk)
                size += len(chunk)
        with open(tmp, "rb") as f:
            head = f.read(8)
        ext = ""
        if head[:4] == b"%PDF":
            ext = ".pdf"
        elif head[:2] == b"PK":
            try:
                with zipfile.ZipFile(tmp) as z:
                    names = z.namelist()
                ext = (".pptx" if any(n.startswith("ppt/") for n in names) else
                       ".docx" if any(n.startswith("word/") for n in names) else
                       ".xlsx" if any(n.startswith("xl/") for n in names) else ".zip")
            except zipfile.BadZipFile:
                ext = ".zip"
        elif head[:4] == b"\xd0\xcf\x11\xe0":  # old Office formats
            ext = os.path.splitext(name or "")[1] or ".ppt"
        if not ext:
            ext = os.path.splitext(name or "")[1]
        if not ext:
            ct = r.headers.get("content-type", "")
            ext = next((v for k, v in {"pdf": ".pdf", "png": ".png", "jpeg": ".jpg", "html": ".html",
                                       "text/plain": ".txt"}.items() if k in ct), "")
        base = _safe(fallback_name) or _safe(os.path.splitext(name or "file")[0])
        if ext and base.lower().endswith(ext):
            base = base[: -len(ext)]
        path = os.path.join(dest_dir, base + ext)
        os.replace(tmp, path)
        return path, size


def _doc_from_onclick(onclick: str) -> dict | None:
    m = re.search(r"downloadcoursedoc\('([^']+)'\)", onclick)
    if m:
        return {"doc_id": m.group(1), "url": f"{BASE}/Academy/s/referenceMeterials/downloadcoursedoc/{m.group(1)}"}
    m = re.search(r"loadIframe\('([^'#]+)", onclick)
    if m:
        path = m.group(1)
        return {"doc_id": path.rstrip("/").rsplit("/", 1)[-1], "url": BASE + path}
    return None


def _num(s):
    try:
        return float(str(s).strip())
    except (TypeError, ValueError):
        return None


def _hhmm(s: str | None) -> str:
    """'01:15:16 PM' -> '13:15'."""
    import datetime as dt
    for fmt in ("%I:%M:%S %p", "%I:%M %p", "%H:%M:%S", "%H:%M"):
        try:
            return dt.datetime.strptime((s or "").strip(), fmt).strftime("%H:%M")
        except ValueError:
            pass
    return (s or "")[:5]


def _pdate(s: str | None):
    """'Aug 3, 2026, 12:00:00 AM' -> date."""
    import datetime as dt
    if not s:
        return None
    s = s.replace(" ", " ").strip()
    for fmt in ("%b %d, %Y, %I:%M:%S %p", "%b %d, %Y %I:%M:%S %p", "%b %d, %Y"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def _safe(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "").strip(" .")
    return name[:120]
