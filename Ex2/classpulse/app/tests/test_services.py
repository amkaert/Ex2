"""Unit tests for the service classes. Run from the app folder with:  python -m unittest"""
import io
import json
import unittest
import zipfile

from classpulse.attendance import TICKET_MS, WINDOW_MS, AttendanceService
from classpulse.errors import AppError
from classpulse.feedback import FeedbackService
from classpulse.llm import LLMService
from classpulse.polls import PollService
from classpulse.qr import qr_matrix
from classpulse.store import Store
from classpulse.students import StudentRoster
from classpulse.xlsx import column_name


class Clock:
    """A clock the test can move forward."""

    def __init__(self, ms=1_800_000_000_000):  # 15 January 2027
        self.ms = ms

    def __call__(self):
        return self.ms


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.store = Store()  # in memory
        self.roster = StudentRoster.from_csv('id,name\n1,Dana Levi\n2,Omar Haddad\n3,"=Evil, Name"\n')
        self.att = AttendanceService(self.store, self.roster, "test-secret", self.clock)
        self.session = self.att.start_session("Lecture 1")
        self.sid = self.session["id"]

    def code(self):
        return self.att.code_for(self.sid)


class RosterTests(ServiceTest):
    def test_parses_csv_skips_header_keeps_commas_in_names(self):
        self.assertEqual(len(self.roster.all()), 3)
        self.assertEqual(self.roster.find("2")["name"], "Omar Haddad")
        self.assertEqual(self.roster.find(3)["name"], "=Evil, Name")
        self.assertIsNone(self.roster.find("99"))

    def test_ignores_bom_blank_and_broken_lines(self):
        roster = StudentRoster.from_csv("﻿ID , Name\r\n\r\n7,  Noa  \r\nno comma here\r\n,missing id\r\n")
        self.assertEqual(roster.all(), [{"id": "7", "name": "Noa"}])


class AttendanceTests(ServiceTest):
    def test_check_in_with_correct_code(self):
        result = self.att.check_in(self.sid, "1", "phone-a", code=self.code())
        self.assertEqual(result["student"]["name"], "Dana Levi")
        self.assertEqual(self.att.report(self.sid)["checkedIn"], 1)

    def test_wrong_code_is_rejected(self):
        wrong = "0001" if self.code() == "0000" else "0000"
        with self.assertRaisesRegex(AppError, "קוד"):
            self.att.check_in(self.sid, "1", "phone-a", code=wrong)

    def test_code_is_four_digits_and_depends_on_session_and_time(self):
        self.assertRegex(self.code(), r"^\d{4}$")
        codes = {self.att.code_for(self.sid, self.clock.ms + i * WINDOW_MS) for i in range(50)}
        self.assertGreater(len(codes), 40)  # it really rotates
        self.assertEqual(self.att.code_expires_in_ms(), WINDOW_MS - self.clock.ms % WINDOW_MS)

    def test_previous_code_accepted_older_code_rejected(self):
        old = self.code()
        self.clock.ms += WINDOW_MS
        self.assertTrue(self.att.is_code_valid(self.sid, old))
        self.clock.ms += WINDOW_MS
        current = {self.att.code_for(self.sid, t) for t in (self.clock.ms, self.clock.ms - WINDOW_MS)}
        if old not in current:  # a 4-digit code can repeat by chance
            self.assertFalse(self.att.is_code_valid(self.sid, old))

    def test_same_student_twice_and_same_phone_twice_are_rejected(self):
        self.att.check_in(self.sid, "1", "phone-a", code=self.code())
        with self.assertRaisesRegex(AppError, "כבר רשום"):
            self.att.check_in(self.sid, "1", "phone-b", code=self.code())
        with self.assertRaisesRegex(AppError, "טלפון"):
            self.att.check_in(self.sid, "2", "phone-a", code=self.code())

    def test_unknown_student_and_unknown_session_are_rejected(self):
        with self.assertRaisesRegex(AppError, "רשימת הכיתה"):
            self.att.check_in(self.sid, "99", "phone-a", code=self.code())
        for bad in (42, "abc", None):
            with self.assertRaisesRegex(AppError, "ההרצאה לא נמצאה"):
                self.att.check_in(bad, "1", "phone-a", code=self.code())

    def test_scan_ticket_allows_slow_check_in_on_the_same_phone_for_3_minutes(self):
        with self.assertRaisesRegex(AppError, "קוד"):
            self.att.issue_ticket(self.sid, "nope", "phone-a")
        with self.assertRaisesRegex(AppError, "מזהה מכשיר"):
            self.att.issue_ticket(self.sid, self.code(), "")
        ticket = self.att.issue_ticket(self.sid, self.code(), "phone-a")["ticket"]
        self.clock.ms += 2 * WINDOW_MS + 5000  # the code on the screen has changed twice
        with self.assertRaisesRegex(AppError, "קוד"):  # another phone cannot use it
            self.att.check_in(self.sid, "1", "phone-other", ticket=ticket)
        with self.assertRaisesRegex(AppError, "קוד"):  # a changed ticket is refused
            self.att.check_in(self.sid, "1", "phone-a", ticket=ticket + "x")
        self.assertEqual(self.att.check_in(self.sid, "1", "phone-a", ticket=ticket)["method"], "qr")
        late = self.att.issue_ticket(self.sid, self.code(), "phone-b")["ticket"]
        self.clock.ms += TICKET_MS + 1
        with self.assertRaisesRegex(AppError, "קוד"):
            self.att.check_in(self.sid, "2", "phone-b", ticket=late)

    def test_lecturer_marks_and_unmarks_by_hand(self):
        self.assertEqual(self.att.manual_check_in(self.sid, "2")["method"], "manual")
        with self.assertRaisesRegex(AppError, "כבר רשום"):
            self.att.manual_check_in(self.sid, "2")
        with self.assertRaisesRegex(AppError, "רשימת הכיתה"):
            self.att.manual_check_in(self.sid, "99")
        row = next(r for r in self.att.report(self.sid)["rows"] if r["id"] == "2")
        self.assertEqual((row["present"], row["method"]), (True, "manual"))
        self.assertRegex(self.att.to_csv(self.sid), r'"Omar Haddad","כן","[^"]+","ידני"')
        self.att.remove_check_in(self.sid, "2")
        self.assertEqual(self.att.report(self.sid)["checkedIn"], 0)
        with self.assertRaisesRegex(AppError, "אין רישום"):
            self.att.remove_check_in(self.sid, "2")

    def test_headcount_mismatch(self):
        self.att.check_in(self.sid, "1", "phone-a", code=self.code())
        self.att.check_in(self.sid, "2", "phone-b", code=self.code())
        self.assertIsNone(self.att.report(self.sid)["mismatch"])
        self.att.set_headcount(self.sid, 1)
        self.assertEqual(self.att.report(self.sid)["mismatch"], 1)
        for bad in (-3, "many", 2.5, None, True):
            with self.assertRaisesRegex(AppError, "מספר שלם"):
                self.att.set_headcount(self.sid, bad)

    def test_csv_lists_every_student_and_neutralises_formulas(self):
        self.att.check_in(self.sid, "1", "phone-a", code=self.code())
        csv = self.att.to_csv(self.sid)
        self.assertTrue(csv.startswith("﻿"))
        lines = csv.strip().split("\r\n")
        self.assertEqual(len(lines), 4)  # header + 3 students
        self.assertIn('"Dana Levi","כן"', lines[1])
        self.assertIn('"Omar Haddad","לא"', lines[2])
        self.assertIn("\"'=Evil, Name\"", lines[3])

    def test_excel_report_is_valid_with_summary_styles_and_safe_text(self):
        self.att.check_in(self.sid, "1", "phone-a", code=self.code())
        self.att.manual_check_in(self.sid, "2")
        self.att.set_headcount(self.sid, 1)
        archive = zipfile.ZipFile(io.BytesIO(self.att.to_xlsx(self.sid)))
        self.assertIsNone(archive.testzip())  # every part passes its checksum
        self.assertEqual(
            sorted(archive.namelist()),
            ["[Content_Types].xml", "_rels/.rels", "xl/_rels/workbook.xml.rels", "xl/styles.xml", "xl/workbook.xml", "xl/worksheets/sheet1.xml"],
        )
        sheet = archive.read("xl/worksheets/sheet1.xml").decode()
        self.assertIn("Lecture 1", sheet)
        self.assertIn("2 מתוך 3 סטודנטים (67%)", sheet)
        self.assertIn("רישום אחד יותר מהאנשים", sheet)
        self.assertRegex(sheet, r'Dana Levi</t></is></c><c r="C10" s="7" t="inlineStr"><is><t xml:space="preserve">נוכח')
        self.assertIn("סומן ע״י המרצה", sheet)
        self.assertIn("'=Evil, Name", sheet)  # formula text is neutralised
        self.assertIn('<c r="C12" s="8"', sheet)  # the absent row uses the red style
        self.assertIn('<pane ySplit="9"', sheet)
        self.assertIn('<autoFilter ref="A9:E12"/>', sheet)
        self.assertEqual(self.att.file_name(self.sid), "attendance-lecture-1-2027-01-15")
        self.assertEqual([column_name(i) for i in (0, 25, 26, 701, 702)], ["A", "Z", "AA", "ZZ", "AAA"])


class StoreTests(unittest.TestCase):
    def test_data_survives_a_restart(self):
        import os
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            file = os.path.join(folder, "db.json")
            first = Store(file)
            first.data["sessions"].append({"id": 5, "title": "שיעור 1"})
            first.save()
            again = Store(file)
            self.assertEqual(again.data["sessions"][0]["title"], "שיעור 1")
            self.assertEqual(again.next_id("sessions"), 6)
            self.assertEqual(again.next_id("polls"), 1)
            self.assertFalse(os.path.exists(file + ".tmp"))


class FeedbackTests(ServiceTest):
    def test_stores_comments_defaults_to_anonymous_rejects_empty_and_long(self):
        feedback = FeedbackService(self.store, self.clock)
        feedback.add(1, " Please slow down ", "")
        feedback.add(2, "Other session", "Dana")
        self.assertEqual(len(feedback.list(1)), 1)
        self.assertEqual(feedback.list("1")[0]["name"], "אנונימי")
        self.assertEqual(feedback.list(1)[0]["text"], "Please slow down")
        self.assertEqual(len(feedback.list()), 2)
        with self.assertRaisesRegex(AppError, "ריקה"):
            feedback.add(1, "   ")
        with self.assertRaisesRegex(AppError, "ארו(ך|כה) מדי"):
            feedback.add(1, "x" * 501)

    def test_comment_type_and_read_state(self):
        feedback = FeedbackService(self.store, self.clock)
        question = feedback.add(1, "What is HMAC?", kind="question")
        suggestion = feedback.add(1, "More examples please", kind="anything else")
        self.assertEqual((question["type"], suggestion["type"], question["read"]), ("question", "suggestion", False))
        self.assertTrue(feedback.set_read(question["id"])["read"])
        self.assertFalse(feedback.set_read(question["id"], False)["read"])
        with self.assertRaisesRegex(AppError, "לא נמצאה"):
            feedback.set_read(999)


class PollTests(ServiceTest):
    def test_create_vote_once_per_phone_results_close(self):
        polls = PollService(self.store)
        for bad in (["only one"], [], None, ["a", "  "], list("abcdefg")):
            with self.assertRaisesRegex(AppError, "2 עד 6"):
                polls.create(1, "Q", bad)
        with self.assertRaisesRegex(AppError, "ריקה"):
            polls.create(1, "  ", ["a", "b"])
        poll = polls.create(1, "Clear so far?", ["Yes", "No"])
        polls.vote(poll["id"], 0, "phone-a")
        polls.vote(poll["id"], "1", "phone-b")
        with self.assertRaisesRegex(AppError, "כבר הצבעת"):
            polls.vote(poll["id"], 0, "phone-a")
        for bad in (7, -1, "x", None):
            with self.assertRaisesRegex(AppError, "אפשרות לא תקינה"):
                polls.vote(poll["id"], bad, "phone-c")
        with self.assertRaisesRegex(AppError, "מזהה מכשיר"):
            polls.vote(poll["id"], 0, "")
        results = polls.results(poll["id"])
        self.assertEqual([o["votes"] for o in results["options"]], [1, 1])
        self.assertEqual(results["total"], 2)
        second = polls.create(1, "Next?", ["A", "B"])
        self.assertEqual(polls.active(1)["id"], second["id"])  # a new poll closes the old one
        with self.assertRaisesRegex(AppError, "נסגר"):
            polls.vote(poll["id"], 0, "phone-z")
        polls.close(second["id"])
        self.assertIsNone(polls.active(1))
        self.assertIsNone(polls.active(None))
        with self.assertRaisesRegex(AppError, "הסקר לא נמצא"):
            polls.results(999)


class FakeHttp:
    """Stands in for the network: records the requests and returns prepared answers."""

    def __init__(self, answer="OK", status=200):
        self.calls = []
        self.answer = answer
        self.status = status

    def __call__(self, method, url, headers, body=None):
        self.calls.append({"method": method, "url": url, "headers": headers, "body": json.loads(body) if body else None})
        if url.endswith("/readme"):
            return 200, "# My project"
        if "/git/trees/" in url:
            return 200, json.dumps({"tree": [{"path": "README.md"}, {"path": "src/main.py"}]})
        return self.status, json.dumps({"choices": [{"message": {"content": self.answer}}]})


class LLMTests(unittest.TestCase):
    def llm(self, **kwargs):
        http = FakeHttp(**kwargs)
        return LLMService("https://llm.test/v1/chat/completions", "k", "m", http), http

    def test_refuses_to_run_when_not_configured(self):
        llm = LLMService()
        self.assertFalse(llm.is_configured())
        with self.assertRaisesRegex(AppError, "לא מחובר"):
            llm.summarize("x" * 100)
        with self.assertRaisesRegex(AppError, "לא מחובר"):
            llm.review_repos(["https://github.com/a/b"])

    def test_summarize_sends_the_transcript_and_returns_the_answer(self):
        llm, http = self.llm(answer="SUMMARY")
        self.assertEqual(llm.summarize("Today we talked about class diagrams. " * 5), "SUMMARY")
        call = http.calls[0]
        self.assertEqual(call["headers"]["Authorization"], "Bearer k")
        self.assertEqual(call["body"]["model"], "m")
        self.assertIn("class diagrams", call["body"]["messages"][1]["content"])
        with self.assertRaisesRegex(AppError, "קצר מדי"):
            llm.summarize("short")

    def test_review_repos_reads_readme_and_file_list_and_reports_errors(self):
        self.assertEqual(LLMService.parse_repo("https://github.com/benmoshe/Intro2SE/"), "benmoshe/Intro2SE")
        self.assertEqual(LLMService.parse_repo("https://github.com/c/d.git"), "c/d")
        self.assertIsNone(LLMService.parse_repo("https://example.com/x/y"))
        llm, http = self.llm(answer="REVIEW")
        urls = ["https://github.com/a/b", "not a link", "https://github.com/c/d.git", "https://github.com/a/b"]
        self.assertEqual(llm.review_repos(urls), "REVIEW")
        prompt = http.calls[-1]["body"]["messages"][1]["content"]
        for expected in ("### a/b", "### c/d", "# My project", "src/main.py"):
            self.assertIn(expected, prompt)
        self.assertEqual(prompt.count("### a/b"), 1)  # duplicates are reviewed once
        for bad in (["nothing"], [], None, "https://github.com/a/b"):
            with self.assertRaisesRegex(AppError, "לפחות קישור אחד"):
                llm.review_repos(bad)
        failing, _ = self.llm(status=500)
        with self.assertRaisesRegex(AppError, "500"):
            failing.chat("s", "u")
        empty, _ = self.llm(answer="")
        with self.assertRaisesRegex(AppError, "תשובה ריקה"):
            empty.chat("s", "u")

    def test_can_be_connected_at_runtime_and_never_exposes_the_key(self):
        llm = LLMService()
        with self.assertRaisesRegex(AppError, "https"):
            llm.configure("http://insecure", "k", "m")
        with self.assertRaisesRegex(AppError, "שם מודל"):
            llm.configure("https://x.test/v1", "k", "")
        with self.assertRaisesRegex(AppError, "מפתח"):
            llm.configure("https://x.test/v1", "", "m")
        status = llm.configure("https://x.test/v1", "secret", "m")
        self.assertEqual(status, {"configured": True, "url": "https://x.test/v1", "model": "m"})
        self.assertNotIn("secret", json.dumps(status))
        llm.configure("https://x.test/v1", "", "m2")  # an empty key keeps the old one
        self.assertEqual(llm.key, "secret")

    def test_counts_people_in_a_photo_through_a_vision_model(self):
        image = "data:image/jpeg;base64,AAAA"
        llm, http = self.llm(answer="There are 31 people.")
        self.assertEqual(llm.count_people(image), 31)
        self.assertEqual(http.calls[0]["body"]["messages"][1]["content"][1]["image_url"]["url"], image)
        for bad in ("https://example.com/a.jpg", "data:text/html;base64,AAAA", None):
            with self.assertRaisesRegex(AppError, "JPEG או PNG"):
                llm.count_people(bad)
        blind, _ = self.llm(answer="I cannot see images.")
        with self.assertRaisesRegex(AppError, "לא החזיר מספר"):
            blind.count_people(image)


class QrTests(unittest.TestCase):
    def test_square_matrix_with_the_three_corner_squares(self):
        rows = qr_matrix("https://classpulse.example/?s=12&c=4821")
        size = len(rows)
        self.assertEqual((size - 17) % 4, 0)
        self.assertTrue(all(len(row) == size and set(row) <= {"0", "1"} for row in rows))
        corner = ["1111111", "1000001", "1011101", "1011101", "1011101", "1000001", "1111111"]
        self.assertEqual([row[:7] for row in rows[:7]], corner)
        self.assertEqual([row[-7:] for row in rows[:7]], corner)
        self.assertEqual([row[:7] for row in rows[-7:]], corner)
        self.assertEqual(rows[6][7:-7], ("01" * size)[: size - 14])  # the dotted timing line
        self.assertNotEqual(rows, qr_matrix("https://classpulse.example/?s=12&c=4822"))

    def test_known_code_matches_the_standard(self):
        # Reference: version 1, level M, mask 7, produced by an independent, widely used encoder
        # (Kazuhiko Arase's QRCode for JavaScript). Every one of the 441 modules must agree.
        expected = [
            "111111100101001111111", "100000100011101000001", "101110100001001011101", "101110100001101011101",
            "101110100011101011101", "100000101110001000001", "111111101010101111111", "000000000100000000000",
            "100101101001110100000", "000100000001001110111", "010101100101011100101", "001001001000101001000",
            "100000101111010110001", "000000001100000001000", "111111100001111110110", "100000101100000100011",
            "101110100100110001010", "101110101110001000011", "101110100111011111001", "100000100001100000000",
            "111111101110000010010",
        ]
        self.assertEqual(qr_matrix("ClassPulse", mask=7), expected)

    def test_size_grows_with_the_text_and_limits_are_enforced(self):
        # the standard's capacity in bytes for level M, versions 1 to 10
        capacity = [14, 26, 42, 62, 84, 106, 122, 152, 180, 213]
        for version, limit in enumerate(capacity, start=1):
            self.assertEqual(len(qr_matrix("x" * limit)), 17 + 4 * version)
            if version < 10:
                self.assertEqual(len(qr_matrix("x" * (limit + 1))), 17 + 4 * (version + 1))
        self.assertEqual(len(qr_matrix("שלום")), 21)  # counted in bytes, not characters
        with self.assertRaisesRegex(AppError, "ארו(ך|כה) מדי"):
            qr_matrix("x" * 214)
        for empty in ("", None):
            with self.assertRaisesRegex(AppError, "ריק"):
                qr_matrix(empty)


if __name__ == "__main__":
    unittest.main()
