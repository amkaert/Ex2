"""ClassPulse demo server. Standard library only: run with `python server.py` (Python 3.9+)."""
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from classpulse.attendance import AttendanceService
from classpulse.errors import AppError
from classpulse.feedback import FeedbackService
from classpulse.llm import LLMService
from classpulse.polls import PollService
from classpulse.qr import qr_matrix
from classpulse.store import Store
from classpulse.students import StudentRoster

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PUBLIC_DIR = os.path.join(BASE_DIR, "public")
MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".png": "image/png"}
JSON_TYPE = "application/json; charset=utf-8"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_BODY = 3 * 1024 * 1024


class Response:
    def __init__(self, status, body, content_type=JSON_TYPE, headers=None):
        self.status = status
        self.body = json.dumps(body, ensure_ascii=False).encode() if content_type == JSON_TYPE else body
        self.content_type = content_type
        self.headers = headers or {}


class App:
    """The HTTP router: maps URLs to service methods, checks the PIN and serves the pages."""

    def __init__(self, store, roster, secret, pin, llm):
        self.roster = roster
        self.pin = pin
        self.llm = llm
        self.attendance = AttendanceService(store, roster, secret)
        self.feedback = FeedbackService(store)
        self.polls = PollService(store)
        self.lock = threading.RLock()  # requests run in threads; the data is changed by one at a time
        a, f, p = self.attendance, self.feedback, self.polls
        # (method, path pattern, lecturer only?, handler(match, body, query)).  "slow" handlers call the
        # LLM over the network and do not touch the data, so they run outside the lock.
        self.routes = [
            ("GET", r"/api/students", False, lambda m, b, q: roster.all()),
            ("GET", r"/api/sessions/current", False, lambda m, b, q: a.current_session()),
            ("POST", r"/api/sessions", True, lambda m, b, q: a.start_session(b.get("title"))),
            ("GET", r"/api/sessions/(\d+)/code", True, lambda m, b, q: {
                "code": a.code_for(a.get_session(m[1])["id"]),
                "expiresInMs": a.code_expires_in_ms(),
            }),
            ("GET", r"/api/qr", True, lambda m, b, q: {"rows": qr_matrix(q.get("text"))}),
            ("POST", r"/api/ticket", False, lambda m, b, q: a.issue_ticket(b.get("sessionId"), b.get("code"), b.get("deviceId"))),
            ("POST", r"/api/checkin", False, lambda m, b, q: a.check_in(
                b.get("sessionId"), b.get("studentId"), b.get("deviceId"), code=b.get("code"), ticket=b.get("ticket"))),
            ("POST", r"/api/sessions/(\d+)/manual", True, lambda m, b, q: (
                a.remove_check_in(m[1], b.get("studentId")) if b.get("present") is False else a.manual_check_in(m[1], b.get("studentId")))),
            ("GET", r"/api/sessions/(\d+)/attendance", True, lambda m, b, q: a.report(m[1])),
            ("POST", r"/api/sessions/(\d+)/headcount", True, lambda m, b, q: a.set_headcount(m[1], b.get("count"))),
            ("POST", r"/api/comments", False, lambda m, b, q: f.add(b.get("sessionId"), b.get("text"), b.get("name"), b.get("type"))),
            ("GET", r"/api/comments", True, lambda m, b, q: f.list(q.get("sessionId"))),
            ("POST", r"/api/comments/(\d+)/read", True, lambda m, b, q: f.set_read(m[1], b.get("read") is not False)),
            ("POST", r"/api/polls", True, lambda m, b, q: p.create(b.get("sessionId"), b.get("question"), b.get("options"))),
            ("GET", r"/api/polls/active", False, lambda m, b, q: p.active(q.get("sessionId"))),
            ("POST", r"/api/polls/(\d+)/vote", False, lambda m, b, q: p.vote(m[1], b.get("option"), b.get("deviceId"))),
            ("POST", r"/api/polls/(\d+)/close", True, lambda m, b, q: p.close(m[1])),
            ("GET", r"/api/polls/(\d+)/results", False, lambda m, b, q: p.results(m[1])),
            ("GET", r"/api/llm/status", True, lambda m, b, q: llm.status()),
            ("POST", r"/api/llm/config", True, lambda m, b, q: llm.configure(b.get("url"), b.get("key"), b.get("model"))),
        ]
        self.slow_routes = [
            ("POST", r"/api/headcount/ai", True, lambda m, b, q: {"count": llm.count_people(b.get("image"))}),
            ("POST", r"/api/summary", True, lambda m, b, q: {"text": llm.summarize(b.get("transcript"))}),
            ("POST", r"/api/review", True, lambda m, b, q: {"text": llm.review_repos(b.get("repos"))}),
        ]

    def is_lecturer(self, headers, query):
        given = str(headers.get("x-pin") or query.get("pin") or "")
        digest = lambda text: hashlib.sha256(text.encode()).digest()
        return hmac.compare_digest(digest(given), digest(self.pin))  # constant-time comparison

    def handle(self, method, target, headers, raw_body=b""):
        """Pure function of the request: easy to test without a network."""
        url = urlsplit(target)
        path = unquote(url.path)
        query = {key: values[0] for key, values in parse_qs(url.query).items()}
        try:
            export = re.fullmatch(r"/api/sessions/(\d+)/export\.(csv|xlsx)", path)
            if method == "GET" and export:
                if not self.is_lecturer(headers, query):
                    return Response(401, {"error": "קוד מרצה שגוי"})
                with self.lock:
                    name = self.attendance.file_name(export[1])
                    if export[2] == "xlsx":
                        body, kind = self.attendance.to_xlsx(export[1]), XLSX_TYPE
                    else:
                        body, kind = self.attendance.to_csv(export[1]).encode("utf-8"), "text/csv; charset=utf-8"
                return Response(200, body, kind, {"Content-Disposition": f'attachment; filename="{name}.{export[2]}"'})

            for routes, locked in ((self.routes, True), (self.slow_routes, False)):
                for route_method, pattern, lecturer_only, handler in routes:
                    match = re.fullmatch(pattern, path)
                    if method != route_method or not match:
                        continue
                    if lecturer_only and not self.is_lecturer(headers, query):
                        return Response(401, {"error": "קוד מרצה שגוי"})
                    body = self.parse_body(raw_body) if method == "POST" else {}
                    if locked:
                        with self.lock:
                            return Response(200, handler(match, body, query))
                    return Response(200, handler(match, body, query))

            if path.startswith("/api/"):
                return Response(404, {"error": "לא נמצא"})
            return self.static_file(path) if method == "GET" else Response(405, {"error": "פעולה לא מותרת"})
        except AppError as error:
            return Response(400, {"error": str(error)})
        except Exception:  # a bug on our side: log it, do not leak details to the browser
            traceback.print_exc()
            return Response(500, {"error": "שגיאה פנימית בשרת"})

    @staticmethod
    def parse_body(raw):
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            raise AppError("הבקשה אינה JSON תקין") from None
        if not isinstance(body, dict):
            raise AppError("הבקשה אינה JSON תקין")
        return body

    @staticmethod
    def static_file(path):
        relative = "index.html" if path == "/" else path.lstrip("/")
        file = os.path.realpath(os.path.join(PUBLIC_DIR, relative))
        if not file.startswith(PUBLIC_DIR + os.sep) or not os.path.isfile(file):  # also blocks ../ tricks
            return Response(404, b"Not found", "text/plain")
        with open(file, "rb") as f:
            return Response(200, f.read(), MIME.get(os.path.splitext(file)[1], "application/octet-stream"))


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def respond(self, response):
            self.send_response(response.status)
            self.send_header("Content-Type", response.content_type)
            self.send_header("Content-Length", str(len(response.body)))
            self.send_header("Cache-Control", "no-store")
            for name, value in response.headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(response.body)

        def do_GET(self):
            self.respond(app.handle("GET", self.path, {k.lower(): v for k, v in self.headers.items()}))

        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 <= length <= MAX_BODY:
                self.close_connection = True
                return self.respond(Response(400, {"error": "הבקשה גדולה מדי"}))
            body = self.rfile.read(length)
            self.respond(app.handle("POST", self.path, {k.lower(): v for k, v in self.headers.items()}, body))

        def log_message(self, *args):  # keep the console quiet; errors are printed by App.handle
            pass

    return Handler


def create_server(app, host="0.0.0.0", port=3000):
    server = ThreadingHTTPServer((host, port), make_handler(app))
    server.daemon_threads = True
    return server


def main():
    data_dir = os.path.join(BASE_DIR, "data")
    app = App(
        store=Store(os.path.join(data_dir, "db.json")),
        roster=StudentRoster.from_file(os.path.join(data_dir, "students.csv")),
        secret=os.environ.get("SECRET") or secrets.token_hex(16),
        pin=os.environ.get("LECTURER_PIN") or "1234",
        llm=LLMService(os.environ.get("LLM_API_URL"), os.environ.get("LLM_API_KEY"), os.environ.get("LLM_MODEL")),
    )
    port = int(os.environ.get("PORT") or 3000)
    server = create_server(app, port=port)
    print(f"ClassPulse is running: http://localhost:{port}  (lecturer: /lecturer.html)")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
        server.server_close()


if __name__ == "__main__":
    sys.exit(main())
