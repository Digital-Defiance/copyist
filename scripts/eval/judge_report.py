"""Summarise every judge's scores on the comparison set: group means, real-vs-spoiled win rates,
and agreement between judges. Prints Markdown.

    .venv/bin/python scripts/eval/judge_report.py
"""
import json
import statistics as st
from collections import defaultdict
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "out/judge"
JUDGES = {"songeval": "SongEval (1-5)", "flamingo": "Music Flamingo (1-10)", "qwen-omni": "Qwen3-Omni (1-10)"}
ORDER = ["suno", "ace", "yue2", "rwcpop", "pilot-mix", "vocalset", "pilot-vocal"]
NAMES = {"suno": "Suno (owner's songs)", "ace": "ACE-Step 1.5", "yue2": "YuE2 from Copyist scores",
         "rwcpop": "Real pop songs (RWC-Pop)", "pilot-mix": "Pilot: SoulX vocal + band",
         "vocalset": "Real singers a cappella (VocalSet)", "pilot-vocal": "Pilot: SoulX vocal alone"}


def key(r):
    g = r["group"]
    if g.startswith("real"):
        src = "vocalset" if r["id"].startswith("vocalset") else "rwcpop"
        return src if g == "real" else f"{src}{g[4:]}"
    return g


def load():
    data = {}
    for j in JUDGES:
        p = OUT / j / "scores.json"
        if p.exists():
            data[j] = {r["id"]: r for r in json.loads(p.read_text()) if r.get("Mean") is not None}
    return data


def rank(v):
    order = sorted(range(len(v)), key=lambda i: v[i])
    r = [0.0] * len(v)
    for pos, i in enumerate(order):
        r[i] = pos
    return r


def spearman(a, b):
    return st.correlation(rank(a), rank(b)) if len(a) > 2 else float("nan")


def main():
    data = load()
    print("## Group means\n")
    print("| Clips | n | " + " | ".join(JUDGES[j] for j in data) + " |")
    print("|---|---|" + "---|" * len(data))
    for g in ORDER:
        cells, n = [], 0
        for j, rows in data.items():
            v = [r["Mean"] for r in rows.values() if key(r) == g]
            n = max(n, len(v))
            cells.append(f"{st.mean(v):.2f}" if v else "–")
        print(f"| {NAMES[g]} | {n} | " + " | ".join(cells) + " |")
    print("\n## Real beats its spoiled copy (share of pairs, mean rating)\n")
    print("| Spoiler | Source | " + " | ".join(JUDGES[j] for j in data) + " |")
    print("|---|---|" + "---|" * len(data))
    for k in ("detune", "slow", "noise"):
        for src in ("vocalset", "rwcpop"):
            cells = []
            for j, rows in data.items():
                wins = ties = n = 0
                for i, r in rows.items():
                    if key(r) == src and f"{i}~{k}" in rows:
                        d = rows[f"{i}~{k}"]["Mean"]
                        n += 1
                        wins += r["Mean"] > d
                        ties += r["Mean"] == d
                cells.append(f"{wins / n:.0%} ({ties} ties)" if n else "–")
            print(f"| {k} | {src} | " + " | ".join(cells) + " |")
    print("\n## Agreement between judges (Spearman, unspoiled clips both judged)\n")
    js = list(data)
    for a in range(len(js)):
        for b in range(a + 1, len(js)):
            ids = [i for i in data[js[a]] if i in data[js[b]] and "~" not in i]
            x = [data[js[a]][i]["Mean"] for i in ids]
            y = [data[js[b]][i]["Mean"] for i in ids]
            print(f"- {js[a]} vs {js[b]}: {spearman(x, y):.2f} over {len(ids)} clips")
    print("\n## Spread\n")
    for j, rows in data.items():
        v = [r["Mean"] for r in rows.values()]
        print(f"- {j}: min {min(v):.2f}, max {max(v):.2f}, stdev {st.pstdev(v):.2f}, "
              f"distinct values {len(set(v))} of {len(v)}")


if __name__ == "__main__":
    main()
