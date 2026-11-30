"""StudentRoster: loads the class list from a CSV file with the columns "id,name"."""
import re


class StudentRoster:
    def __init__(self, students):
        self.students = students

    @classmethod
    def from_csv(cls, text):
        students = []
        for line in text.lstrip("﻿").splitlines():
            line = line.strip()
            if not line or re.match(r"id\s*,", line, re.IGNORECASE) or "," not in line:
                continue
            student_id, name = line.split(",", 1)  # only the first comma separates: names may contain commas
            student_id, name = student_id.strip(), name.strip()
            if len(name) >= 2 and name[0] == name[-1] == '"':
                name = name[1:-1]
            if student_id and name:
                students.append({"id": student_id, "name": name})
        return cls(students)

    @classmethod
    def from_file(cls, file):
        with open(file, encoding="utf-8") as f:
            return cls.from_csv(f.read())

    def all(self):
        return self.students

    def find(self, student_id):
        wanted = str(student_id)
        return next((s for s in self.students if s["id"] == wanted), None)
