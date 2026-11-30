"""Integration test: starts the real HTTP server and walks through a full lecture."""
import http.client
import json
import threading
import unittest

from classpulse.llm import LLMService
from classpulse.store import Store
from classpulse.students import StudentRoster
from server import App, create_server


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app = App(Store(), StudentRoster.from_csv("id,name\n1,Dana Levi\n2,Omar Haddad\n"), "s", "9999", LLMService())
        cls.server = create_server(app, host="127.0.0.1", port=0)  # port 0 = any free port
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def call(self, path, body=None, pin=None):
        """Returns (status, headers, raw bytes)."""
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Content-Type": "application/json"}
        if pin:
            headers["x-pin"] = pin
        if body is None:
            connection.request("GET", path, headers=headers)
        else:
            connection.request("POST", path, body if isinstance(body, bytes) else json.dumps(body), headers)
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, dict(response.getheaders()), data

    def json(self, path, body=None, pin=None, expect=200):
        status, _, data = self.call(path, body, pin)
        self.assertEqual(status, expect, data[:200])
        return json.loads(data)

    def test_full_lecture_flow(self):
        # pages are served, files outside the public folder are not
        for page in ("/", "/lecturer.html", "/style.css", "/ui.js", "/headcount.js"):
            self.assertEqual(self.call(page)[0], 200, page)
        for sneaky in ("/../server.py", "/..%2fserver.py", "/%2e%2e/data/students.csv", "/nothing.html"):
            self.assertEqual(self.call(sneaky)[0], 404, sneaky)
        self.assertEqual(self.call("/api/unknown")[0], 404)

        # lecturer actions need the PIN
        self.json("/api/sessions", {"title": "L1"}, expect=401)
        self.json("/api/sessions", {"title": "L1"}, pin="0000", expect=401)
        session = self.json("/api/sessions", {"title": "L1"}, pin="9999")
        self.assertEqual(session["title"], "L1")
        sid = session["id"]
        self.assertEqual(self.json("/api/sessions/current")["id"], sid)
        self.assertEqual(len(self.json("/api/students")), 2)

        # students cannot read the code or the QR; the lecturer can
        self.json(f"/api/sessions/{sid}/code", expect=401)
        code = self.json(f"/api/sessions/{sid}/code", pin="9999")["code"]
        self.assertRegex(code, r"^\d{4}$")
        self.json("/api/qr?text=hello", expect=401)
        self.assertEqual(len(self.json("/api/qr?text=hello", pin="9999")["rows"]), 21)

        # check-in with the code typed by hand
        self.json("/api/checkin", {"sessionId": sid, "code": code, "studentId": "1", "deviceId": "d1"})
        again = self.json("/api/checkin", {"sessionId": sid, "code": code, "studentId": "1", "deviceId": "d2"}, expect=400)
        self.assertIn("כבר", again["error"])

        # QR scan: the code becomes a ticket, used later for the check-in
        ticket = self.json("/api/ticket", {"sessionId": sid, "code": code, "deviceId": "d9"})["ticket"]
        self.json("/api/checkin", {"sessionId": sid, "ticket": ticket, "studentId": "2", "deviceId": "d9"})

        # lecturer un-marks a student by hand
        self.json(f"/api/sessions/{sid}/manual", {"studentId": "2", "present": False}, expect=401)
        self.json(f"/api/sessions/{sid}/manual", {"studentId": "2", "present": False}, pin="9999")

        # comments
        self.json("/api/comments", {"sessionId": sid, "text": "Nice", "type": "question"})
        self.json(f"/api/comments?sessionId={sid}", expect=401)
        comments = self.json(f"/api/comments?sessionId={sid}", pin="9999")
        self.assertEqual([(c["text"], c["type"], c["read"]) for c in comments], [("Nice", "question", False)])
        self.assertTrue(self.json(f"/api/comments/{comments[0]['id']}/read", {}, pin="9999")["read"])

        # poll
        poll = self.json("/api/polls", {"sessionId": sid, "question": "OK?", "options": ["Y", "N"]}, pin="9999")
        self.assertEqual(self.json(f"/api/polls/active?sessionId={sid}")["id"], poll["id"])
        self.json(f"/api/polls/{poll['id']}/vote", {"option": 0, "deviceId": "d1"})
        self.assertEqual(self.json(f"/api/polls/{poll['id']}/results")["total"], 1)
        self.json(f"/api/polls/{poll['id']}/close", {}, pin="9999")
        self.assertIsNone(self.json(f"/api/polls/active?sessionId={sid}"))

        # report and spreadsheets
        self.json(f"/api/sessions/{sid}/headcount", {"count": 1}, pin="9999")
        report = self.json(f"/api/sessions/{sid}/attendance", pin="9999")
        self.assertEqual((report["checkedIn"], report["mismatch"], report["total"]), (1, 0, 2))
        self.assertEqual(self.call(f"/api/sessions/{sid}/export.csv")[0], 401)
        status, _, csv = self.call(f"/api/sessions/{sid}/export.csv?pin=9999")
        self.assertEqual(status, 200)
        self.assertIn('"Dana Levi","כן"', csv.decode("utf-8"))
        self.assertIn('"Omar Haddad","לא"', csv.decode("utf-8"))
        self.assertEqual(self.call(f"/api/sessions/{sid}/export.xlsx")[0], 401)
        status, headers, xlsx = self.call(f"/api/sessions/{sid}/export.xlsx?pin=9999")
        self.assertEqual(status, 200)
        self.assertRegex(headers["Content-Disposition"], r"attachment; filename=\"attendance-l1-\d{4}-\d\d-\d\d\.xlsx\"")
        self.assertEqual(xlsx[:2], b"PK")

        # bad input gives a clear 400, never a crash
        self.assertEqual(self.json("/api/checkin", b"{not json", expect=400)["error"], "הבקשה אינה JSON תקין")
        self.assertEqual(self.json("/api/checkin", b"[1, 2]", expect=400)["error"], "הבקשה אינה JSON תקין")
        self.json("/api/checkin", {"sessionId": "abc", "code": code, "studentId": "1"}, expect=400)
        self.json(f"/api/polls/{poll['id']}/vote", {"option": "x", "deviceId": "d5"}, expect=400)

        # AI features fail clearly when no model is connected
        self.assertIn("לא מחובר", self.json("/api/summary", {"transcript": "x" * 100}, pin="9999", expect=400)["error"])
        self.json("/api/headcount/ai", {"image": "data:image/jpeg;base64,AAAA"}, expect=401)

        # connecting the AI model from the dashboard needs the PIN and does not echo the key
        config = {"url": "https://llm.test/v1/chat/completions", "key": "top-secret", "model": "m"}
        self.json("/api/llm/config", config, expect=401)
        status, _, data = self.call("/api/llm/config", config, pin="9999")
        self.assertTrue(json.loads(data)["configured"])
        self.assertNotIn(b"top-secret", data)
        self.assertNotIn(b"top-secret", self.call("/api/llm/status", pin="9999")[2])

    def test_many_phones_at_the_same_moment(self):
        """40 students press the button together: every check-in is kept, none twice."""
        roster = StudentRoster.from_csv("\n".join(f"{i},Student {i}" for i in range(1, 41)))
        app = App(Store(), roster, "s", "9999", LLMService())
        session = app.attendance.start_session("Rush")
        code = app.attendance.code_for(session["id"])
        results = []

        def press(i):
            body = json.dumps({"sessionId": session["id"], "code": code, "studentId": str(i), "deviceId": f"phone-{i}"}).encode()
            results.append(app.handle("POST", "/api/checkin", {}, body).status)
            results.append(app.handle("POST", "/api/checkin", {}, body).status)  # impatient double tap

        threads = [threading.Thread(target=press, args=(i,)) for i in range(1, 41)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(results), [200] * 40 + [400] * 40)
        self.assertEqual(app.attendance.report(session["id"])["checkedIn"], 40)


if __name__ == "__main__":
    unittest.main()
