# The song evaluator (`copyist evaluate`)

An automatic listener's opinion of a recording, with nobody listening. It is
optional, and it is a guess, not a measurement: use it to rank takes and
catch regressions, next to the objective checks (`copyist follow`, the pitch
and lyric reports).

```
scripts/setup-songeval.sh                  # once: about 1.5 GB into .cache/judge/songeval
copyist evaluate take1.wav take2.wav -o ratings.md
```

It prints five 1-5 ratings per file (coherence, musicality, memorability,
clarity, naturalness) and their mean. It judges at most the first 180 s of
each file (`--max-seconds`). It runs on the Mac's GPU (MPS) in a few seconds a
clip, so it needs no GPU window.

## The judge and its licence

The judge is [SongEval](https://github.com/ASLP-lab/SongEval) on
[MuQ](https://github.com/tencent-ailab/MuQ) features. SongEval's README says
CC BY-NC-SA 4.0 while its LICENSE file says Apache 2.0, and MuQ's weights are
non-commercial, so we take the stricter reading:

- its code and weights are fetched by the setup script, never committed or shipped;
- its scores are for internal evaluation only: never training labels, never training data.

The worker (`copyist/songeval_worker.py`) runs in SongEval's own Python and
imports nothing from Copyist. MuQ needs `transformers` 4.x (5.x breaks it); the
setup script pins it.

## Does it work? (2026-12-02, no human ratings)

With no human ratings, we checked the judge on what we know must be true:
real recordings should beat spoiled copies of themselves. 22 real recordings
(12 a cappella VocalSet excerpts, 10 RWC-Pop songs), each spoiled three ways.
Share of pairs where the real recording scored higher (mean rating):

| Spoiled by | VocalSet (a cappella) | RWC-Pop (full songs) |
|---|---|---|
| Out of tune (±80 cents, every 0.4 s) | 100% | 100% |
| 30% slower (time-stretched) | 100% | 100% |
| White noise at 5 dB SNR | 8% | 50% |

So it hears bad tuning and smeared, wrong-tempo audio every time, and it is
blind to noise (it even prefers a noisy bare voice, perhaps because noise
fills the silence a full song would have). Don't use it to judge recording
quality or noise.

It is trained on full songs, and it shows: real a cappella singers average
2.49, against 3.91 for real pop songs. **Compare like with like**: mixes with
mixes, bare vocals with bare vocals.

Agreement with our own checks on the 15 pilot vocals is weak (Spearman 0.15
against the share of notes in tune, 0.35 against words Whisper understood;
neither significant at n = 15). It is not a substitute for `copyist follow`.

## First comparison (2026-12-02)

Mean of the five ratings (1-5), first 180 s of each clip:

| Clips | n | Mean | Coherence | Musicality | Naturalness |
|---|---|---|---|---|---|
| Suno songs (the owner's) | 11 | **4.40** | 4.49 | 4.40 | 4.27 |
| ACE-Step 1.5 (the five songs, two styles each) | 10 | 3.90 | 3.99 | 3.88 | 3.88 |
| YuE2 productions from Copyist scores | 5 | 4.07 | 4.17 | 4.16 | 3.88 |
| Real pop songs (RWC-Pop) | 10 | 3.91 | 4.08 | 3.81 | 3.88 |
| Pilot: SoulX vocal over the sfizz band | 15 | 2.72 | 2.81 | 2.78 | 2.60 |
| Real singers a cappella (VocalSet) | 12 | 2.49 | 2.56 | 2.63 | 2.40 |
| Pilot: SoulX vocal alone | 15 | 2.31 | 2.35 | 2.49 | 2.24 |

- Among full songs, Suno > YuE2 > real 1990s-2000s pop > the pilot mixes. The
  judge likes modern, dense production; RWC-Pop's older studio sound may cost
  it, so "above real pop" means "sounds like what the judge was trained to
  like", not "better than people".
- The pilot's sung-data mixes (SoulX over the sfizz band) are far behind YuE2
  and Suno: 2.72 against 4.07 and 4.40. That's expected for training data
  meant for exact labels, not for listening.
- The bare pilot vocals score a little below real a cappella singers (2.31 against 2.49).
- ACE-Step 1.5 (MIT; `scripts/eval/ace_generate.py`, turbo DiT + 1.7B LM, 120 s, ~70 s a song on the M4 Max): 8 of 10 between 3.8 and 4.3; both Tyger takes about 2.8. Evaluation clips only, never training data.

The scores, manifest and log are in `out/judge/songeval/` on the Mac (not committed).

## Audio-language judges (`--judge qwen-omni`, `--judge flamingo`)

Two more optional judges, run through llama.cpp's server (built by
`scripts/setup-judges.sh`, which also fetches the GGUF weights):

- **qwen-omni**: Qwen3-Omni-30B-A3B-Instruct, Apache 2.0, 4-bit (~20 GB).
- **flamingo**: NVIDIA Music Flamingo, 8-bit (~9 GB). Non-commercial weights:
  it reads and critiques only; its output never becomes training data.

Each hears one 60 s window (from 30 s in, to skip intros) and answers five 1-10
ratings (pitch, vocal naturalness, musicality, audio quality, overall) and one
sentence. The prompt gives no example numbers: an example anchored Flamingo,
which copied it back.

LM Studio can't serve them: its OpenAI-style server takes text and images, not
audio (checked 2026-12-02). If a server you already run can, point
`COPYIST_JUDGE_URL` (and `COPYIST_JUDGE_MODEL`) at it and no llama-server starts.

`scripts/eval/judge_all.py` scores the whole comparison set, with spoiled copies,
unattended and resumable. Validation results: pending a GPU window.
