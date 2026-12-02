"""SongEval scoring, run inside SongEval's own Python (see copyist/song_judge.py).

This file imports nothing from Copyist: `copyist evaluate` runs it with the
SongEval environment that scripts/setup-songeval.sh makes. SongEval's code and
weights (and MuQ's) are fetched there at setup time, never kept in this repo:
they are non-commercial, so the scores are for internal evaluation only and
never become training labels or data.

SongEval predicts five 1-5 ratings of a song: coherence, musicality,
memorability, clarity, naturalness. It was trained on full songs, so a mix is
judged more fairly than an a cappella vocal.

    python songeval_worker.py --src DIR -o scores.json a.wav b.mp3
    python songeval_worker.py --src DIR -o scores.json --manifest m.json --degrade

A manifest is [{"id", "group", "path"}, ...]. With --degrade, each clip in a
group named "real" also gets three spoiled copies (noise, out-of-tune wobble,
slowed down), to check the judge prefers the real thing. Results are written
after every clip, and a rerun skips clips already scored.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")

import librosa  # noqa: E402
import numpy as np  # noqa: E402

SR = 24000
AXES = ["Coherence", "Musicality", "Memorability", "Clarity", "Naturalness"]
DEGRADATIONS = ("noise", "detune", "slow")


def load(path: str, max_seconds: float) -> np.ndarray:
    wav, _ = librosa.load(path, sr=SR, mono=True, duration=max_seconds)
    peak = float(np.max(np.abs(wav))) or 1.0
    return (wav / peak * 0.9).astype(np.float32)


def degrade(wav: np.ndarray, kind: str, seed: int) -> np.ndarray:
    """A spoiled copy: what a worse singer or a worse recording would sound like."""
    rng = np.random.default_rng(seed)
    if kind == "noise":  # white noise at 5 dB SNR
        p = float(np.mean(wav**2)) or 1e-8
        out = wav + rng.normal(0, np.sqrt(p / 10 ** 0.5), wav.shape).astype(np.float32)
    elif kind == "detune":  # every 0.4 s pushed up to ±80 cents at random
        seg = int(0.4 * SR)
        parts = []
        for i in range(0, len(wav), seg):
            chunk = wav[i:i + seg]
            if len(chunk) < 2048:
                parts.append(chunk)
                continue
            parts.append(librosa.effects.pitch_shift(chunk, sr=SR, n_steps=float(rng.uniform(-0.8, 0.8))))
        out = np.concatenate(parts)
    elif kind == "slow":  # 30% slower, with phase-vocoder smear
        out = librosa.effects.time_stretch(wav, rate=0.7)
    else:
        raise ValueError(kind)
    peak = float(np.max(np.abs(out))) or 1.0
    return (out / peak * 0.9).astype(np.float32)


class Judge:
    def __init__(self, src: Path) -> None:
        import torch

        sys.path.insert(0, str(src))
        from hydra.utils import instantiate
        from muq import MuQ
        from omegaconf import OmegaConf
        from safetensors.torch import load_file

        self.device = torch.device("mps" if torch.backends.mps.is_available() else "cpu")
        cfg = OmegaConf.load(src / "config.yaml")
        model = instantiate(cfg.generator)
        model.load_state_dict(load_file(str(src / "ckpt/model.safetensors"), device="cpu"), strict=False)
        self.model = model.to(self.device).eval()
        self.muq = MuQ.from_pretrained("OpenMuQ/MuQ-large-msd-iter").to(self.device).eval()

    def score(self, wav: np.ndarray) -> dict[str, float]:
        import torch

        with torch.no_grad():
            return self._score(torch, wav)

    def _score(self, torch, wav: np.ndarray) -> dict[str, float]:
        audio = torch.from_numpy(wav).unsqueeze(0).to(self.device)
        hidden = self.muq(audio, output_hidden_states=True)["hidden_states"][6]
        s = self.model(hidden).squeeze(0).float().cpu().numpy()
        out = {a: round(float(v), 4) for a, v in zip(AXES, s)}
        out["Mean"] = round(float(np.mean(s)), 4)
        return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*")
    ap.add_argument("--src", required=True, help="the SongEval checkout (config.yaml, ckpt/)")
    ap.add_argument("--manifest")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--degrade", action="store_true")
    ap.add_argument("--max-seconds", type=float, default=180.0)
    args = ap.parse_args()

    items = json.loads(Path(args.manifest).read_text()) if args.manifest else []
    items += [{"id": str(Path(f)), "group": "input", "path": f} for f in args.files]
    out_path = Path(args.out)
    done = json.loads(out_path.read_text()) if out_path.exists() else []
    seen = {r["id"] for r in done}
    judge = Judge(Path(args.src))
    for n, item in enumerate(items):
        jobs = [(item["id"], item["group"], None)]
        if args.degrade and item["group"] == "real":
            jobs += [(f'{item["id"]}~{k}', f"real-{k}", k) for k in DEGRADATIONS]
        if all(j[0] in seen for j in jobs):
            continue
        wav = load(item["path"], args.max_seconds)
        for jid, group, kind in jobs:
            if jid in seen:
                continue
            clip = wav if kind is None else degrade(wav, kind, seed=n)
            row = {"id": jid, "group": group, "path": item["path"], "seconds": round(len(clip) / SR, 1)}
            row.update(judge.score(clip))
            done.append(row)
            seen.add(jid)
            print(f"{group:14s} {row['Mean']:.3f}  {jid}", file=sys.stderr, flush=True)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(done, indent=1))


if __name__ == "__main__":
    main()
