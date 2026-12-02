"""Audio-language models as song judges, run through llama.cpp's server.

Two optional judges for `copyist evaluate` (docs/song-evaluator.md):

- qwen-omni: Qwen3-Omni-30B-A3B-Instruct (Apache 2.0), 4-bit GGUF, ~20 GB.
- flamingo: NVIDIA Music Flamingo, 8-bit GGUF, ~9 GB. Its weights are
  non-commercial: it reads and critiques only, and its output never becomes
  training data.

Weights are fetched by scripts/setup-judges.sh into .cache/judge/models, never
committed. Each judge listens to one window of a clip (60 s by default, from
30 s in when the clip is long enough, to skip intros) and answers in JSON:
five 1-10 ratings and one sentence.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

AXES = ["pitch", "vocal_naturalness", "musicality", "audio_quality", "overall"]

PROMPT = (
    "You are a strict music critic judging a recording of a song. Listen carefully to the singing "
    "and the music. Rate each from 1 (very poor) to 10 (excellent, professional release):\n"
    "- pitch: is the singing in tune?\n"
    "- vocal_naturalness: does the voice sound like a real, expressive human singer?\n"
    "- musicality: phrasing, rhythm and how well voice and accompaniment fit together\n"
    "- audio_quality: is the recording clean, free of noise, artefacts and distortion?\n"
    "- overall: how good is this recording overall?\n"
    "Answer with JSON only, with your own numbers in place of N: "
    '{"pitch": N, "vocal_naturalness": N, "musicality": N, "audio_quality": N, "overall": N, '
    '"comment": "<your verdict in one sentence>"}'
)


@dataclass
class Model:
    name: str
    weights: str
    mmproj: str


MODELS = {
    "qwen-omni": Model("qwen-omni", "qwen3-omni/Qwen3-Omni-Q4_K_M.gguf", "qwen3-omni/mmproj-Q8_0.gguf"),
    "flamingo": Model("flamingo", "music-flamingo/music-flamingo-Q8_0.gguf", "music-flamingo/mmproj-bf16.gguf"),
}


class JudgeError(RuntimeError):
    pass


def judge_home() -> Path:
    env = os.environ.get("COPYIST_JUDGE_DIR")
    return Path(env).expanduser() if env else Path(".cache/judge").resolve()


def find(name: str) -> tuple[Path, Path, Path]:
    """(llama-server, weights, mmproj) for a judge, or a plain-English error saying how to set it up."""
    home = judge_home()
    server = home / "llama.cpp/build/bin/llama-server"
    m = MODELS[name]
    weights, mmproj = home / "models" / m.weights, home / "models" / m.mmproj
    missing = [p for p in (server, weights, mmproj) if not p.is_file()]
    if missing:
        raise JudgeError(f"The {name} judge isn't set up ({missing[0]} is missing). "
                         f"Run scripts/setup-judges.sh {name}.")
    return server, weights, mmproj


def window(path: Path, out: Path, seconds: float = 60.0, skip: float = 30.0) -> None:
    """A 16 kHz mono WAV of one window of the clip: from `skip` s in if the clip is long enough."""
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                str(path)], capture_output=True, text=True).stdout.strip() or 0)
    start = skip if dur >= skip + seconds else max(0.0, dur - seconds) if dur > seconds else 0.0
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.2f}", "-t", f"{seconds:.2f}", "-i", str(path),
                    "-ac", "1", "-ar", "16000", str(out)], check=True)


def parse(text: str) -> dict:
    """The ratings from a model's answer; missing or unreadable ratings are left out."""
    m = re.search(r"\{.*\}", text, re.S)
    row: dict = {}
    if m:
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError:
            data = {}
        for a in AXES:
            try:
                v = float(data.get(a))
                if 1 <= v <= 10:
                    row[a] = v
            except (TypeError, ValueError):
                pass
        if isinstance(data.get("comment"), str):
            row["comment"] = data["comment"][:300]
    if not any(a in row for a in AXES):  # fall back to "pitch: 6" style answers
        for a in AXES:
            n = re.search(a.replace("_", "[ _]") + r'"?\s*[:=]\s*(\d+(?:\.\d+)?)', text, re.I)
            if n and 1 <= float(n.group(1)) <= 10:
                row[a] = float(n.group(1))
    vals = [row[a] for a in AXES if a in row]
    row["Mean"] = round(sum(vals) / len(vals), 3) if vals else None
    return row


class Server:
    """llama-server with one judge loaded, on a free local port."""

    def __init__(self, name: str) -> None:
        self.proc = None
        url = os.environ.get("COPYIST_JUDGE_URL")  # an OpenAI-style server you already run, with this judge loaded
        if url:
            self.base, self.model = url.rstrip("/"), os.environ.get("COPYIST_JUDGE_MODEL", name)
            return
        server, weights, mmproj = find(name)
        self.model = name
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.base = f"http://127.0.0.1:{port}"
        self.log = tempfile.NamedTemporaryFile(prefix=f"judge-{name}-", suffix=".log", delete=False)
        self.proc = subprocess.Popen([str(server), "-m", str(weights), "--mmproj", str(mmproj), "--host", "127.0.0.1",
                                      "--port", str(port), "-c", "16384", "-ngl", "999", "--jinja"],
                                     stdout=self.log, stderr=subprocess.STDOUT)
        deadline = time.time() + 900
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise JudgeError(f"llama-server stopped while loading {name}; see {self.log.name}")
            try:
                with urllib.request.urlopen(f"{self.base}/health", timeout=5) as r:
                    if r.status == 200:
                        return
            except OSError:
                pass
            time.sleep(2)
        self.close()
        raise JudgeError(f"{name} took too long to load; see {self.log.name}")

    def ask(self, wav: Path, prompt: str = PROMPT) -> str:
        audio = base64.b64encode(wav.read_bytes()).decode()
        body = {"model": self.model, "messages": [{"role": "user", "content": [
                    {"type": "input_audio", "input_audio": {"data": audio, "format": "wav"}},
                    {"type": "text", "text": prompt}]}],
                "temperature": 0, "seed": 0, "max_tokens": 300}
        req = urllib.request.Request(f"{self.base}/v1/chat/completions",
                                     data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=900) as r:
            return json.loads(r.read())["choices"][0]["message"]["content"]

    def close(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(30)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def score(name: str, files: list[str | Path], seconds: float = 60.0, done: dict | None = None,
          on_row=None) -> list[dict]:
    """The judge's ratings (1-10) and comment for each file, in order. `done` maps path → an earlier row to reuse."""
    if not shutil.which("ffmpeg"):
        raise JudgeError("The audio judges need ffmpeg (brew install ffmpeg).")
    rows: list[dict] = []
    server = None
    if not os.environ.get("COPYIST_JUDGE_URL"):
        find(name)  # fail early, before any audio work
    try:
        with tempfile.TemporaryDirectory() as tmp:
            for i, f in enumerate(files):
                if done and str(f) in done:
                    rows.append(done[str(f)])
                    continue
                server = server or Server(name)
                clip = Path(tmp) / f"{i}.wav"
                window(Path(f), clip, seconds)
                answer = server.ask(clip)
                row = {"path": str(f), "judge": name, **parse(answer), "raw": answer[:600]}
                rows.append(row)
                if on_row:
                    on_row(row)
    finally:
        if server:
            server.close()
    return rows


def table(rows: list[dict]) -> str:
    """A Markdown table of the ratings and comments, one row per file."""
    cols = AXES + ["Mean"]
    lines = ["| File | " + " | ".join(cols) + " | Comment |", "|" + "---|" * (len(cols) + 2)]
    for r in rows:
        cells = [f"{r[c]:.1f}" if isinstance(r.get(c), (int, float)) else "–" for c in cols]
        comment = (r.get("comment") or "").replace("|", "/")
        lines.append(f"| {Path(r['path']).name} | " + " | ".join(cells) + f" | {comment} |")
    return "\n".join(lines)
