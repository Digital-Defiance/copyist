"""Score the judge-comparison set with the audio-language judges, unattended and resumable.

Reads out/judge/songeval/manifest.json (plus any ACE clips in out/judge/ace), writes spoiled copies of
the real recordings once (the same three spoilers as SongEval's check), then scores every clip with
each judge named on the command line into out/judge/<judge>/scores.json.

    .venv/bin/python scripts/eval/judge_all.py qwen-omni flamingo
"""
import importlib.util
import json
import sys
from pathlib import Path

import soundfile as sf

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from copyist import llm_judge  # noqa: E402

OUT = ROOT / "out/judge"


def worker():
    spec = importlib.util.spec_from_file_location("sw", ROOT / "copyist/songeval_worker.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def clips() -> list[dict]:
    items = json.loads((OUT / "songeval/manifest.json").read_text())
    items += [{"id": p.stem, "group": "ace", "path": str(p)} for p in sorted((OUT / "ace").glob("ace-*.wav"))]
    spoiled_dir = OUT / "spoiled"
    spoiled_dir.mkdir(exist_ok=True)
    sw = None
    extra = []
    for n, it in enumerate(items):
        if it["group"] != "real":
            continue
        for k in ("noise", "detune", "slow"):
            p = spoiled_dir / f"{it['id']}~{k}.wav"
            if not p.exists():
                sw = sw or worker()
                # spoil the same 60 s window the judges hear (30-90 s, or the start of a short clip)
                wav = sw.load(it["path"], 95.0)
                wav = wav[30 * sw.SR:90 * sw.SR] if len(wav) >= 90 * sw.SR else wav[:60 * sw.SR]
                sf.write(p, sw.degrade(wav, k, seed=n), sw.SR)
            extra.append({"id": f"{it['id']}~{k}", "group": f"real-{k}", "path": str(p)})
    return items + extra


def main(judges: list[str]) -> None:
    items = clips()
    for name in judges:
        out = OUT / name / "scores.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        rows = json.loads(out.read_text()) if out.exists() else []
        done = {r["path"]: r for r in rows}
        meta = {it["path"]: it for it in items}

        def save(row):
            row.update(id=meta[row["path"]]["id"], group=meta[row["path"]]["group"])
            rows.append(row)
            out.write_text(json.dumps(rows, indent=1))
            print(f"{name:10s} {row['group']:12s} {row.get('Mean')}  {row['id']}", flush=True)

        llm_judge.score(name, [it["path"] for it in items], done=done, on_row=save)


if __name__ == "__main__":
    main(sys.argv[1:])
