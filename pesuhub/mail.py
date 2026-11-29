"""Optional Gmail helper (made by Vidal Pradeep).

Finds Google Form links in your mail (assignments, registrations, feedback...) and
checks whether you have submitted them by looking for Google's response receipts
("Thanks for filling out ..."). Everything runs on your PC; it connects only to
imap.gmail.com with a Gmail *app password* and only READS mail.

Limits: Google only sends a receipt when the form owner turned on "send responders
a copy" (or you ticked "Send me a copy"). Without a receipt, a form stays
"not confirmed" until you mark it done yourself.
"""
from __future__ import annotations

import datetime as dt
import email
import email.header
import email.utils
import html as htmllib
import imaplib
import re

FORM_RE = re.compile(r"https?://(?:docs\.google\.com/forms/(?:u/\d+/)?d/(?:e/)?([A-Za-z0-9_-]{20,})[^\s\"'<>)]*"
                     r"|forms\.gle/([A-Za-z0-9]+))", re.I)
RECEIPT_SENDER = "forms-receipts-noreply@google.com"
# Only PESU-related mail is read: mentions "pesu" anywhere, or comes from a PES address.
DEFAULT_SCOPE = "pesu OR from:pes.edu OR from:pesu.pes.edu"
DEADLINE_RE = re.compile(
    r"(?:deadline|due(?:\s+date)?|last\s+date|submit\s+(?:it\s+)?(?:by|before)|on\s+or\s+before|before|by)\s*[:\-]?\s*"
    r"((?:\d{1,2}(?:st|nd|rd|th)?[\s/.-]+(?:\d{1,2}|jan\w*|feb\w*|mar\w*|apr\w*|may|jun\w*|jul\w*|aug\w*|sep\w*|oct\w*|nov\w*|dec\w*)"
    r"(?:[\s/.,-]+\d{2,4})?)|(?:(?:jan\w*|feb\w*|mar\w*|apr\w*|may|jun\w*|jul\w*|aug\w*|sep\w*|oct\w*|nov\w*|dec\w*)\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?)"
    r"|today|tomorrow|tonight)", re.I)


class MailError(Exception):
    pass


def _dec(s) -> str:
    if not s:
        return ""
    parts = []
    for text, enc in email.header.decode_header(s):
        parts.append(text.decode(enc or "utf-8", "replace") if isinstance(text, bytes) else text)
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def _body(msg) -> str:
    texts, htmls = [], []
    for part in msg.walk() if msg.is_multipart() else [msg]:
        ctype = part.get_content_type()
        if part.get_content_disposition() == "attachment":
            continue
        try:
            payload = part.get_payload(decode=True)
            if payload is None:
                continue
            txt = payload.decode(part.get_content_charset() or "utf-8", "replace")
        except Exception:
            continue
        if ctype == "text/plain":
            texts.append(txt)
        elif ctype == "text/html":
            htmls.append(txt)
    if htmls:  # keep hrefs so links survive
        h = " ".join(htmls)
        h = re.sub(r'<a\s[^>]*href="([^"]+)"[^>]*>', r" \1 ", h, flags=re.I)
        h = re.sub(r"<(script|style).*?</\1>", " ", h, flags=re.S | re.I)
        texts.append(htmllib.unescape(re.sub(r"<[^>]+>", " ", h)))
    return re.sub(r"[ \t\r\f\v]+", " ", "\n".join(texts))


def _norm_title(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def extract_forms(subject: str, body: str) -> list[dict]:
    out, seen = [], set()
    for m in FORM_RE.finditer(body):
        url = m.group(0).rstrip(".,;")
        key = m.group(1) or ("gle:" + m.group(2))
        if key in seen:
            continue
        seen.add(key)
        out.append({"form_key": key, "url": url})
    return out


def find_deadline(text: str) -> str | None:
    m = DEADLINE_RE.search(text or "")
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else None


def receipt_title(subject: str, body: str) -> str | None:
    """Google receipt subjects look like: Thanks for filling out "Form title" / Your response to ..."""
    for pat in (r"filling out\s*[\"“'‘]?(.+?)[\"”'’]?\s*$", r"response to\s*[\"“'‘]?(.+?)[\"”'’]?\s*$",
                r"[\"“](.+?)[\"”]"):
        m = re.search(pat, subject or "", re.I)
        if m:
            return m.group(1).strip()
    return None


class Gmail:
    def __init__(self, address: str, app_password: str):
        self.address, self.password = address.strip(), app_password.replace(" ", "")

    def _connect(self):
        try:
            box = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=30)
            box.login(self.address, self.password)
        except imaplib.IMAP4.error as e:
            raise MailError("Gmail refused the login. Check the address and the 16-letter app password "
                            "(not your normal password).") from e
        except OSError as e:
            raise MailError(f"Couldn't reach Gmail: {e}") from e
        typ, _ = box.select('"[Gmail]/All Mail"', readonly=True)
        if typ != "OK":
            box.select("INBOX", readonly=True)
        return box

    def test(self):
        box = self._connect()
        box.logout()

    def _search(self, box, gmail_query: str, limit: int) -> list[bytes]:
        quoted = gmail_query.replace("\\", "\\\\").replace('"', '\\"')  # IMAP quoted-string escaping
        typ, data = box.search(None, "X-GM-RAW", f'"{quoted}"')
        if typ != "OK":
            return []
        ids = data[0].split()
        return ids[-limit:]

    def _fetch(self, box, ids):
        for i in reversed(ids):
            typ, data = box.fetch(i, "(X-GM-MSGID BODY.PEEK[])")
            if typ != "OK" or not data or not isinstance(data[0], tuple):
                continue
            gm = re.search(rb"X-GM-MSGID (\d+)", data[0][0])
            yield (gm.group(1).decode() if gm else i.decode()), email.message_from_bytes(data[0][1])

    def scan(self, days: int = 60, limit: int = 150, scope: str = DEFAULT_SCOPE) -> dict:
        """Return {'forms': [...], 'receipts': [...]} - Google Form links only, nothing else.

        Privacy + speed: only mail matching `scope` (by default anything mentioning PESU or sent
        from a pes.edu address) is read. Receipts are looked up per form id, so other mail is never opened.
        """
        scope = f"({scope.strip()}) " if scope and scope.strip() else ""
        box = self._connect()
        try:
            forms, receipts = [], []
            ids = self._search(box, f"{scope}(docs.google.com/forms OR forms.gle) newer_than:{days}d -from:{RECEIPT_SENDER}", limit)
            for mid, msg in self._fetch(box, ids):
                subject, body = _dec(msg.get("Subject")), _body(msg)
                links = extract_forms(subject, body)
                if not links:
                    continue
                when = email.utils.parsedate_to_datetime(msg.get("Date")) if msg.get("Date") else None
                forms.append({"msg_id": mid, "subject": subject or "(no subject)", "from": _dec(msg.get("From")),
                              "date": when.astimezone().isoformat() if when else None, "links": links,
                              "deadline": find_deadline(subject + "\n" + body),
                              "snippet": re.sub(r"\s+", " ", body)[:280]})
            # Receipts: search only for the exact forms found above (long form ids appear in Google's receipts).
            keys = {l["form_key"] for f in forms for l in f["links"] if not l["form_key"].startswith("gle:")}
            seen_rec = set()
            for key in list(keys)[:40]:
                for mid, msg in self._fetch(box, self._search(box, f"from:{RECEIPT_SENDER} {key}", 3)):
                    if mid in seen_rec:
                        continue
                    seen_rec.add(mid)
                    subject, body = _dec(msg.get("Subject")), _body(msg)
                    links = extract_forms(subject, body)
                    receipts.append({"msg_id": mid, "subject": subject, "title": receipt_title(subject, body),
                                     "keys": list({l["form_key"] for l in links} | {key})})
            return {"forms": forms, "receipts": receipts, "scanned_at": dt.datetime.now().isoformat()}
        finally:
            try:
                box.logout()
            except Exception:
                pass


def resolve_short(url: str) -> str | None:
    """forms.gle/xyz -> the long form id (follows Google's redirect, no cookies sent)."""
    import requests
    try:
        r = requests.head(url, allow_redirects=True, timeout=10)
        m = FORM_RE.search(r.url)
        return m.group(1) if m and m.group(1) else None
    except Exception:
        return None


def match(scan: dict, manual: dict, form_titles: dict | None = None) -> list[dict]:
    """Merge form mails with receipts + your manual marks. One row per form."""
    rec_keys = {k for r in scan.get("receipts", []) for k in r["keys"]}
    rec_titles = {_norm_title(r["title"]) for r in scan.get("receipts", []) if r.get("title")}
    rows, seen = [], set()
    for f in scan.get("forms", []):
        for link in f["links"]:
            key = link.get("resolved") or link["form_key"]
            if key in seen:
                continue
            seen.add(key)
            title = (form_titles or {}).get(key) or f["subject"]
            submitted = key in rec_keys or link["form_key"] in rec_keys or \
                any(t and (t in _norm_title(f["subject"]) or _norm_title(title) == t) for t in rec_titles)
            mark = manual.get(key)
            status = mark or ("submitted" if submitted else "pending")
            rows.append({"key": key, "url": link["url"], "subject": f["subject"], "from": f["from"], "date": f["date"],
                         "deadline": f["deadline"], "snippet": f["snippet"], "status": status,
                         "receipt": submitted, "msg_id": f["msg_id"]})
    order = {"pending": 0, "submitted": 1, "done": 1, "hidden": 2}
    rows.sort(key=lambda r: (order.get(r["status"], 0), -(dt.datetime.fromisoformat(r["date"]).timestamp() if r["date"] else 0)))
    return rows


MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def parse_deadline(text: str | None, sent: str | None = None) -> str | None:
    """'30th November 2026' / '13-10-2026' / 'Dec 2' / 'tomorrow' -> ISO date (None if unclear)."""
    if not text:
        return None
    ref = dt.datetime.fromisoformat(sent).date() if sent else dt.date.today()
    t = text.lower().strip()
    if t in ("today", "tonight"):
        return ref.isoformat()
    if t == "tomorrow":
        return (ref + dt.timedelta(days=1)).isoformat()
    def mk(y, m, d):
        try:
            year = int(y) if y else ref.year
            year = year + 2000 if year < 100 else year
            v = dt.date(year, int(m), int(d))
            if not y and v < ref - dt.timedelta(days=60):  # no year written + long past -> it means next year
                v = dt.date(v.year + 1, v.month, v.day)
            return v.isoformat()
        except (ValueError, TypeError):
            return None
    m = re.match(r"(\d{1,2})(?:st|nd|rd|th)?[\s/.-]+(\d{1,2})(?:[\s/.-]+(\d{2,4}))?$", t)
    if m:
        return mk(m.group(3), m.group(2), m.group(1))
    m = re.match(r"(\d{1,2})(?:st|nd|rd|th)?[\s/.,-]+([a-z]+)(?:[\s/.,-]+(\d{2,4}))?$", t)
    if m and m.group(2)[:3] in MONTHS:
        return mk(m.group(3), MONTHS[m.group(2)[:3]], m.group(1))
    m = re.match(r"([a-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?$", t)
    if m and m.group(1)[:3] in MONTHS:
        return mk(m.group(3), MONTHS[m.group(1)[:3]], m.group(2))
    return None


STOP = {"and", "its", "of", "for", "the", "to", "in", "with", "&", "i", "ii", "-"}


def subject_match(text: str, subjects: list[dict]) -> dict | None:
    """Find which subject a form mail is about: full title, course code, or acronym (OS, CN, DSA, DLCD)."""
    low = re.sub(r"\s+", " ", (text or "").lower())
    best = None
    for s in subjects:
        title = (s.get("title") or "").strip()
        code = (s.get("code") or "").lstrip(".").strip()
        words = [w for w in re.split(r"[\s,&()-]+", title) if w and w.lower() not in STOP]
        acro = "".join(w[0] for w in words).upper()
        if title and title.lower() in low:
            score = 3
        elif code and code.lower() in low:
            score = 3
        elif len(acro) >= 2 and re.search(rf"(?<![A-Za-z]){re.escape(acro)}(?![A-Za-z])", text or ""):
            score = 2
        else:
            continue
        if not best or score > best[0]:
            best = (score, s)
    return best[1] if best else None
