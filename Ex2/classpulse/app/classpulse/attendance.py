"""AttendanceService: class sessions, rotating check-in codes, check-in rules and reports."""
import hashlib
import hmac
import re
from datetime import datetime

from . import xlsx
from .clock import from_iso, iso, now_ms
from .errors import AppError, to_int

WINDOW_MS = 30 * 1000  # the code on the lecturer screen changes every 30 seconds
TICKET_MS = 3 * 60 * 1000  # after a valid scan the student has 3 minutes to finish the check-in


class AttendanceService:
    def __init__(self, store, roster, secret, now=now_ms):
        """`secret` derives the rotating codes; `now` is the clock (injected so tests control time)."""
        self.store = store
        self.roster = roster
        self.secret = secret.encode()
        self.now = now

    # ---------- sessions ----------
    def start_session(self, title=None):
        session = {
            "id": self.store.next_id("sessions"),
            "title": str(title or "הרצאה")[:100],
            "startedAt": iso(self.now()),
            "headcount": None,
        }
        self.store.data["sessions"].append(session)
        self.store.save()
        return session

    def current_session(self):
        sessions = self.store.data["sessions"]
        return sessions[-1] if sessions else None

    def get_session(self, session_id):
        wanted = to_int(session_id, "ההרצאה לא נמצאה")
        session = next((s for s in self.store.data["sessions"] if s["id"] == wanted), None)
        if not session:
            raise AppError("ההרצאה לא נמצאה")
        return session

    # ---------- rotating code ----------
    def _hmac(self, message):
        return hmac.new(self.secret, message.encode(), hashlib.sha256)

    def code_for(self, session_id, time_ms=None):
        """4-digit code of a session for the 30-second window that contains `time_ms`."""
        window = (self.now() if time_ms is None else time_ms) // WINDOW_MS
        digest = self._hmac(f"{session_id}:{window}").digest()
        return f"{int.from_bytes(digest[:4], 'big') % 10000:04d}"

    def code_expires_in_ms(self):
        return WINDOW_MS - self.now() % WINDOW_MS

    def is_code_valid(self, session_id, code):
        """Accepts the current code and the previous one (the student may be slow to type)."""
        now = self.now()
        return any(hmac.compare_digest(self.code_for(session_id, t), str(code)) for t in (now, now - WINDOW_MS))

    # ---------- scan ticket ----------
    def issue_ticket(self, session_id, code, device_id):
        """Exchanges a fresh code for a ticket bound to this phone.

        The code must be valid at scan time, but the student then has a few minutes to find their
        name without racing the 30-second code.
        """
        session = self.get_session(session_id)
        if not device_id:
            raise AppError("חסר מזהה מכשיר")
        if not self.is_code_valid(session["id"], code):
            raise AppError("קוד שגוי או שפג תוקפו")
        expires_at = self.now() + TICKET_MS
        return {"ticket": f"{expires_at}.{self._sign_ticket(session['id'], device_id, expires_at)}", "expiresAt": expires_at}

    def _sign_ticket(self, session_id, device_id, expires_at):
        return self._hmac(f"ticket:{session_id}:{device_id}:{expires_at}").hexdigest()

    def is_ticket_valid(self, session_id, device_id, ticket):
        expires_at, _, signature = str(ticket or "").partition(".")
        if not signature or not device_id or not expires_at.isdigit() or int(expires_at) <= self.now():
            return False
        return hmac.compare_digest(signature, self._sign_ticket(session_id, device_id, int(expires_at)))

    # ---------- check-in ----------
    def check_in(self, session_id, student_id, device_id=None, code=None, ticket=None):
        session = self.get_session(session_id)
        if ticket:
            allowed = self.is_ticket_valid(session["id"], device_id, ticket)
        else:
            allowed = self.is_code_valid(session["id"], code)
        if not allowed:
            raise AppError("קוד שגוי או שפג תוקפו")
        if device_id and any(r["deviceId"] == device_id for r in self._records(session["id"])):
            raise AppError("הטלפון הזה כבר שימש לרישום נוכחות")
        return self._add_record(session, student_id, device_id or None, "qr")

    def manual_check_in(self, session_id, student_id):
        """Lecturer marks a student by hand (dead battery, no phone)."""
        return self._add_record(self.get_session(session_id), student_id, None, "manual")

    def remove_check_in(self, session_id, student_id):
        """Lecturer removes a check-in (mistake, or a student who is not in the room)."""
        session = self.get_session(session_id)
        records = self.store.data["attendance"]
        kept = [r for r in records if not (r["sessionId"] == session["id"] and r["studentId"] == str(student_id))]
        if len(kept) == len(records):
            raise AppError("לסטודנט הזה אין רישום נוכחות")
        self.store.data["attendance"] = kept
        self.store.save()
        return {"removed": True}

    def _records(self, session_id):
        return [r for r in self.store.data["attendance"] if r["sessionId"] == session_id]

    def _add_record(self, session, student_id, device_id, method):
        student = self.roster.find(student_id)
        if not student:
            raise AppError("הסטודנט לא נמצא ברשימת הכיתה")
        if any(r["studentId"] == student["id"] for r in self._records(session["id"])):
            raise AppError("הסטודנט הזה כבר רשום כנוכח")
        record = {
            "sessionId": session["id"],
            "studentId": student["id"],
            "deviceId": device_id,
            "method": method,
            "time": iso(self.now()),
        }
        self.store.data["attendance"].append(record)
        self.store.save()
        return {"student": student, "time": record["time"], "method": method}

    # ---------- head count and reports ----------
    def set_headcount(self, session_id, count):
        session = self.get_session(session_id)
        number = to_int(count, "הספירה חייבת להיות מספר שלם")
        if number < 0:
            raise AppError("הספירה חייבת להיות מספר שלם")
        session["headcount"] = number
        self.store.save()
        return session

    def report(self, session_id):
        """Lecturer view: who is present, plus the comparison with the head count."""
        session = self.get_session(session_id)
        by_student = {r["studentId"]: r for r in self._records(session["id"])}
        rows = []
        for student in self.roster.all():
            record = by_student.get(student["id"])
            rows.append({
                "id": student["id"],
                "name": student["name"],
                "present": record is not None,
                "time": record["time"] if record else "",
                "method": record.get("method", "qr") if record else "",
            })
        checked_in = len(by_student)
        headcount = session["headcount"]
        return {
            "session": session,
            "rows": rows,
            "checkedIn": checked_in,
            "total": len(rows),
            "headcount": headcount,
            # positive = more check-ins than people seen in the room (possible remote check-ins)
            "mismatch": None if headcount is None else checked_in - headcount,
        }

    @staticmethod
    def _safe(value):
        """User text must never start a spreadsheet formula."""
        text = str(value)
        return "'" + text if text[:1] in ("=", "+", "-", "@") else text

    def to_xlsx(self, session_id):
        """Formatted Excel report: summary block, styled table, frozen header, filter."""
        report = self.report(session_id)
        session = report["session"]
        started = from_iso(session["startedAt"])
        exported = datetime.fromtimestamp(self.now() / 1000).astimezone()
        stamp = lambda d: d.strftime("%d/%m/%Y  %H:%M")
        total, present, mismatch = report["total"], report["checkedIn"], report["mismatch"]
        percent = (100 * present + total // 2) // total if total else 0

        if report["headcount"] is None:
            check = "לא נרשמה"
        elif mismatch > 0:
            check = f"{report['headcount']} אנשים – {'רישום אחד' if mismatch == 1 else f'{mismatch} רישומים'} יותר מהאנשים, כדאי לבדוק"
        elif mismatch < 0:
            check = f"{report['headcount']} אנשים – {-mismatch} לא נרשמו"
        else:
            check = f"{report['headcount']} אנשים – תואם לרישומים"

        info = lambda label, value: [None, (label, xlsx.LABEL), (value, xlsx.VALUE)]
        rows = [
            [("ClassPulse · דוח נוכחות", xlsx.TITLE)],
            info("הרצאה", self._safe(session["title"])),
            info("תאריך", stamp(started)),
            info("נוכחים", f"{present} מתוך {total} סטודנטים ({percent}%)"),
            info("נעדרים", "סטודנט אחד" if total - present == 1 else f"{total - present} סטודנטים"),
            info("ספירה בחדר", check),
            info("תאריך ייצוא", stamp(exported)),
            [],
            [(title, xlsx.HEADER) for title in ("מס'", "סטודנט", "סטטוס", "שעת רישום", "אופן רישום")],
        ]
        for number, row in enumerate(report["rows"], start=1):
            if row["present"]:
                method = "סומן ע״י המרצה" if row["method"] == "manual" else "טלפון (QR)"
                status = ("נוכח", xlsx.GOOD)
                when = from_iso(row["time"]).strftime("%H:%M:%S")
            else:
                method, status, when = "—", ("נעדר", xlsx.BAD), "—"
            rows.append([(number, xlsx.CENTER), (self._safe(row["name"]), xlsx.CELL), status, (when, xlsx.CENTER), (method, xlsx.CENTER)])

        return xlsx.build_xlsx(
            name="נוכחות",
            widths=[7, 34, 14, 16, 22],
            rows=rows,
            heights=[30, 20, 20, 20, 20, 20, 20, 10, 24],
            merges=["A1:E1"] + [f"C{n}:E{n}" for n in range(2, 8)],
            header_row=9,
        )

    def file_name(self, session_id):
        """File name for downloads, e.g. 'attendance-lecture-5-2026-11-15'."""
        session = self.get_session(session_id)
        slug = re.sub(r"[^a-z0-9]+", "-", session["title"].lower()).strip("-")[:40]
        return f"attendance-{slug or 'session-' + str(session['id'])}-{session['startedAt'][:10]}"

    def to_csv(self, session_id):
        report = self.report(session_id)
        session = report["session"]
        quote = lambda value: '"' + self._safe(value).replace('"', '""') + '"'
        lines = [",".join(map(quote, ("הרצאה", "תאריך", "מספר סטודנט", "שם", "נוכח", "שעת רישום", "אופן רישום")))]
        for row in report["rows"]:
            cells = (session["title"], session["startedAt"][:10], row["id"], row["name"], "כן" if row["present"] else "לא", row["time"], {"manual": "ידני", "": ""}.get(row["method"], "טלפון"))
            lines.append(",".join(map(quote, cells)))
        return "﻿" + "\r\n".join(lines) + "\r\n"  # the BOM makes Excel read Hebrew names correctly
