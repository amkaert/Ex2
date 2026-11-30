"""Store: tiny JSON-file persistence layer (KISS - no database server needed)."""
import json
import os


class Store:
    COLLECTIONS = ("sessions", "attendance", "comments", "polls", "votes")

    def __init__(self, file=None):
        """`file` is the path of the JSON file, or None to keep everything in memory (tests)."""
        self.file = file
        self.data = {name: [] for name in self.COLLECTIONS}
        if file and os.path.exists(file):
            with open(file, encoding="utf-8") as f:
                self.data.update(json.load(f))

    def save(self):
        if not self.file:
            return
        # write to a temporary file first, so a crash cannot leave a half-written database
        temp = self.file + ".tmp"
        with open(temp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)
        os.replace(temp, self.file)

    def next_id(self, collection):
        items = self.data[collection]
        return max(item["id"] for item in items) + 1 if items else 1
