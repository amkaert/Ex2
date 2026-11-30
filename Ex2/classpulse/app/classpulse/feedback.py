"""FeedbackService: student questions and suggestions (during or after class)."""
from .clock import iso, now_ms
from .errors import AppError, to_int


class FeedbackService:
    MAX_LENGTH = 500

    def __init__(self, store, now=now_ms):
        self.store = store
        self.now = now

    def add(self, session_id, text, name="", kind="suggestion"):
        clean = str(text or "").strip()
        if not clean:
            raise AppError("ההודעה ריקה")
        if len(clean) > self.MAX_LENGTH:
            raise AppError("ההודעה ארוכה מדי (עד 500 תווים)")
        try:
            session = int(session_id) or None
        except (TypeError, ValueError):
            session = None
        comment = {
            "id": self.store.next_id("comments"),
            "sessionId": session,
            "text": clean,
            "name": str(name or "").strip()[:60] or "אנונימי",
            "type": "question" if kind == "question" else "suggestion",
            "read": False,
            "time": iso(self.now()),
        }
        self.store.data["comments"].append(comment)
        self.store.save()
        return comment

    def set_read(self, comment_id, read=True):
        """Lecturer marks a comment as handled (or not)."""
        wanted = to_int(comment_id, "ההודעה לא נמצאה")
        comment = next((c for c in self.store.data["comments"] if c["id"] == wanted), None)
        if not comment:
            raise AppError("ההודעה לא נמצאה")
        comment["read"] = bool(read)
        self.store.save()
        return comment

    def list(self, session_id=None):
        comments = self.store.data["comments"]
        if not session_id:
            return comments
        wanted = to_int(session_id, "ההרצאה לא נמצאה")
        return [c for c in comments if c["sessionId"] == wanted]
