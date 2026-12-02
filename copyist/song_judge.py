"""`copyist evaluate`: an automatic listener's opinion of a song recording.

The judge is SongEval (ASLP-lab) on MuQ features: five 1-5 ratings per clip
(coherence, musicality, memorability, clarity, naturalness). It is optional.
scripts/setup-songeval.sh fetches its code, checkpoint and Python into
.cache/judge/songeval; nothing of it is kept in this repository. Its licence
is non-commercial (the README says CC BY-NC-SA 4.0, the LICENSE file Apache
2.0; we take the stricter), so scores are for internal evaluation only and
never train anything.

SongEval was trained on full songs: score a mix, not a bare vocal, when you
can. Its scores are an automatic listener's guess, not a measurement; the
real-vs-spoiled check (docs/song-evaluator.md) is what says it's useful.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

AXES = ["Coherence", "Musicality", "Memorability", "Clarity", "Naturalness", "Mean"]


class EvaluateError(RuntimeError):
    pass


def songeval_home() -> Path:
    """Where SongEval lives: COPYIST_SONGEVAL_DIR, else the developer setup in .cache/."""
    env = os.environ.get("COPYIST_SONGEVAL_DIR")
    return Path(env).expanduser() if env else Path(".cache/judge/songeval").resolve()


def find_songeval() -> tuple[Path, Path]:
    """(python, source folder) for SongEval, or a plain-English error saying how to set it up."""
    home = songeval_home()
    python, src = home / "env/bin/python", home / "src"
    if not python.is_file() or not (src / "ckpt/model.safetensors").is_file():
        raise EvaluateError(f"SongEval isn't set up in {home}. Run scripts/setup-songeval.sh "
                            "(about 1.5 GB), or set COPYIST_SONGEVAL_DIR.")
    return python, src


def score(files: list[str | Path], max_seconds: float = 180.0) -> list[dict]:
    """SongEval's ratings for each audio file, in order."""
    python, src = find_songeval()
    worker = Path(__file__).with_name("songeval_worker.py")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "scores.json"
        cmd = [str(python), str(worker), "--src", str(src), "-o", str(out),
               "--max-seconds", str(max_seconds), *map(str, files)]
        r = subprocess.run(cmd, env={**os.environ, "PYTORCH_ENABLE_MPS_FALLBACK": "1"})
        if r.returncode != 0 or not out.exists():
            raise EvaluateError(f"SongEval failed (exit {r.returncode}); see the messages above.")
        return json.loads(out.read_text())


def table(rows: list[dict]) -> str:
    """A Markdown table of the ratings, one row per file."""
    head = "| File | " + " | ".join(AXES) + " |"
    lines = [head, "|" + "---|" * (len(AXES) + 1)]
    for r in rows:
        name = Path(r["path"]).name
        lines.append(f"| {name} | " + " | ".join(f"{r[a]:.2f}" for a in AXES) + " |")
    return "\n".join(lines)
