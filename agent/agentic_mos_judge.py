import mimetypes
mimetypes.init()

class MOSJudgeRemote:
    def __init__(self, api_base: str = "http://127.0.0.1:5008", timeout: float = 20.0):
        self.base = api_base.rstrip("/")
        self.timeout = timeout

    def _guess_mime(self, path: str) -> str:
        ext = os.path.splitext(path)[1].lower()
        if ext in (".wav", ".wave"): return "audio/wav"
        if ext in (".mp3",):         return "audio/mpeg"
        mime, _ = mimetypes.guess_type(path)
        return mime or "application/octet-stream"

    def score_file(self, path: str) -> float:
        mime = self._guess_mime(path)
        with open(path, "rb") as f:
            r = requests.post(
                self.base + "/score",
                files={"audio": (os.path.basename(path), f, mime)},
                timeout=self.timeout
            )
        r.raise_for_status()
        return float(r.json()["mos"])

    def score_pair(self, before: str, after: str) -> float:
        return self.score_file(after) - self.score_file(before)
