"""PollService: on-the-spot polls. One open poll per session, one vote per phone."""
from .errors import AppError, to_int


class PollService:
    def __init__(self, store):
        self.store = store

    def create(self, session_id, question, options):
        session = to_int(session_id, "ההרצאה לא נמצאה")
        text = str(question or "").strip()
        choices = [str(o).strip() for o in (options if isinstance(options, list) else [])]
        choices = [c for c in choices if c]
        if not text:
            raise AppError("השאלה ריקה")
        if not 2 <= len(choices) <= 6:
            raise AppError("סקר צריך 2 עד 6 אפשרויות")
        # closing the previous poll keeps the student screen simple: there is only ever one poll
        for poll in self.store.data["polls"]:
            if poll["sessionId"] == session:
                poll["open"] = False
        poll = {"id": self.store.next_id("polls"), "sessionId": session, "question": text, "options": choices, "open": True}
        self.store.data["polls"].append(poll)
        self.store.save()
        return poll

    def get(self, poll_id):
        wanted = to_int(poll_id, "הסקר לא נמצא")
        poll = next((p for p in self.store.data["polls"] if p["id"] == wanted), None)
        if not poll:
            raise AppError("הסקר לא נמצא")
        return poll

    def active(self, session_id):
        try:
            session = int(session_id)
        except (TypeError, ValueError):
            return None
        return next((p for p in self.store.data["polls"] if p["sessionId"] == session and p["open"]), None)

    def close(self, poll_id):
        poll = self.get(poll_id)
        poll["open"] = False
        self.store.save()
        return poll

    def vote(self, poll_id, option, device_id):
        poll = self.get(poll_id)
        if not poll["open"]:
            raise AppError("הסקר נסגר")
        if not device_id:
            raise AppError("חסר מזהה מכשיר")
        index = to_int(option, "אפשרות לא תקינה")
        if not 0 <= index < len(poll["options"]):
            raise AppError("אפשרות לא תקינה")
        votes = self.store.data["votes"]
        if any(v["pollId"] == poll["id"] and v["deviceId"] == device_id for v in votes):
            raise AppError("כבר הצבעת בסקר הזה")
        votes.append({"pollId": poll["id"], "option": index, "deviceId": device_id})
        self.store.save()
        return self.results(poll["id"])

    def results(self, poll_id):
        poll = self.get(poll_id)
        votes = [v for v in self.store.data["votes"] if v["pollId"] == poll["id"]]
        return {
            "id": poll["id"],
            "question": poll["question"],
            "open": poll["open"],
            "total": len(votes),
            "options": [
                {"text": text, "votes": sum(1 for v in votes if v["option"] == i)} for i, text in enumerate(poll["options"])
            ],
        }
