"""LLMService: lecture summary, homework review and an optional vision head count.

It talks to any "OpenAI-compatible" chat-completions endpoint, so the provider can be swapped
through settings (address, key, model) without touching the code.
"""
import json
import re
import urllib.error
import urllib.request

from .errors import AppError

# What each HTTP status from the provider usually means, shown to the lecturer next to the code.
STATUS_HINTS = {
    400: "הספק דחה את הבקשה (אם זו ספירה מתמונה - ייתכן שהמודל לא תומך בתמונות).",
    401: "מפתח ה-API שגוי.",
    403: "מפתח ה-API שגוי או שאין לו הרשאה למודל הזה.",
    404: "הכתובת או שם המודל שגויים.",
    429: "חרגתם ממכסת הבקשות. נסו שוב בעוד דקה.",
    500: "תקלה אצל הספק. נסו שוב בעוד דקה.",
    502: "תקלה אצל הספק. נסו שוב בעוד דקה.",
    503: "השרת של הספק עמוס כרגע. נסו שוב בעוד דקה או בחרו מודל אחר.",
}


def http_request(method, url, headers, body=None, timeout=120):
    """Default network function. Returns (status code, response text). Tests inject a fake one."""
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError) as error:
        raise AppError(f"אין חיבור ל-{url.split('/')[2]} ({getattr(error, 'reason', error)})") from None


class LLMService:
    def __init__(self, url=None, key=None, model=None, http=http_request):
        self.url = url
        self.key = key
        self.model = model
        self.http = http

    def is_configured(self):
        return bool(self.url and self.key and self.model)

    def configure(self, url, key, model):
        """Lets the lecturer connect a provider from the dashboard. The key is kept in memory only."""
        url = str(url or "").strip()
        model = str(model or "").strip()
        key = str(key or "").strip() or self.key  # an empty key keeps the current one
        if not re.fullmatch(r"https://\S+", url):
            raise AppError("הכתובת חייבת להתחיל ב-https://")
        if not model:
            raise AppError("חסר שם מודל")
        if not key:
            raise AppError("חסר מפתח API")
        self.url, self.key, self.model = url, key, model
        return self.status()

    def status(self):
        """Never returns the key."""
        return {"configured": self.is_configured(), "url": self.url or "", "model": self.model or ""}

    def chat(self, system, user):
        """`user` is a string, or a list of content parts (text + image) for vision models."""
        if not self.is_configured():
            raise AppError("מודל ה-AI לא מחובר. חברו אותו מכפתור ה-AI בלוח המרצה.")
        payload = {"model": self.model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {self.key}"}
        status, text = self.http("POST", self.url, headers, json.dumps(payload).encode())
        if status != 200:
            raise AppError(f"הבקשה למודל נכשלה ({status}). {STATUS_HINTS.get(status, '')}".strip())
        try:
            answer = json.loads(text)["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            answer = None
        if not answer:
            raise AppError("המודל החזיר תשובה ריקה")
        return answer

    def summarize(self, transcript):
        text = str(transcript or "").strip()
        if len(text) < 50:
            raise AppError("התמלול קצר מדי")
        return self.chat(
            "You summarize university lectures for students. Be concrete and faithful to the transcript.",
            "Summarize this lecture transcript. Write the whole answer in Hebrew, whatever the language of the transcript. "
            "Use these headings: (1) סקירה כללית - a 3-sentence overview, (2) נושאים עיקריים - the main topics as bullets, "
            "(3) מושגים והגדרות - definitions introduced, (4) משימות ומועדים - tasks or deadlines mentioned, "
            "(5) שאלות לחזרה - three self-check questions.\n\n" + text[:60000],
        )

    def count_people(self, data_url):
        """Second opinion for the head count: asks a vision-capable model how many people are in the photo.

        `data_url` is a JPEG or PNG as a data: URL (the browser sends a reduced copy).
        """
        if not re.fullmatch(r"data:image/(jpeg|png);base64,[A-Za-z0-9+/=]+", str(data_url or "")):
            raise AppError("התמונה חייבת להיות JPEG או PNG")
        answer = self.chat(
            "You count people in photos of classrooms. Answer with one whole number and nothing else.",
            [
                {"type": "text", "text": "How many people are visible in this photo? Include people who are far away or partly hidden."},
                {"type": "image_url", "image_url": {"url": data_url}},
            ],
        )
        match = re.search(r"\d+", str(answer))
        if not match:
            raise AppError("מודל ה-AI לא החזיר מספר (ייתכן שהוא לא תומך בתמונות)")
        return int(match.group())

    @staticmethod
    def parse_repo(url):
        """'owner/repo' from a GitHub URL, or None."""
        match = re.search(r"github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", str(url or "").strip())
        return f"{match.group(1)}/{match.group(2)}" if match else None

    def fetch_repo(self, repo):
        headers = {"User-Agent": "classpulse-demo"}
        status, readme = self.http("GET", f"https://api.github.com/repos/{repo}/readme", {**headers, "Accept": "application/vnd.github.raw"})
        if status != 200:
            readme = "(no README found)"
        status, tree = self.http("GET", f"https://api.github.com/repos/{repo}/git/trees/HEAD?recursive=1", headers)
        try:
            files = [item["path"] for item in json.loads(tree)["tree"]][:150] if status == 200 else []
        except (ValueError, KeyError, TypeError):
            files = []
        return {"repo": repo, "readme": readme[:8000], "files": files}

    def review_repos(self, urls):
        """Reviews each repository and compares them with each other."""
        repos = []
        for url in urls if isinstance(urls, list) else []:
            repo = self.parse_repo(url)
            if repo and repo not in repos:
                repos.append(repo)
        repos = repos[:6]
        if not repos:
            raise AppError("צריך לפחות קישור אחד למאגר GitHub")
        if not self.is_configured():  # fail before spending time on GitHub
            raise AppError("מודל ה-AI לא מחובר. חברו אותו מכפתור ה-AI בלוח המרצה.")
        contents = [self.fetch_repo(repo) for repo in repos]
        body = "\n\n---\n\n".join(f"### {c['repo']}\nFiles:\n" + "\n".join(c["files"]) + f"\n\nREADME:\n{c['readme']}" for c in contents)
        return self.chat(
            "You are a teaching assistant reviewing software-engineering homework. Be specific, fair and constructive. "
            "You only see the README and the file list, so say so when something cannot be judged.",
            "Review each repository below: strengths, weaknesses, missing deliverables, one concrete next step. "
            "Then add a short comparison table between the repositories. Write the whole answer in Hebrew "
            "(file names, code and technical terms may stay in English).\n\n" + body,
        )
