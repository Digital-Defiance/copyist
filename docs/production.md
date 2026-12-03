# Production audio

`copyist produce` sends a song's own score to **YuE2** and gets a stereo recording back. The score stays the source of truth: YuE2 is asked to perform the notes Copyist wrote, not to invent a new tune.

```
copyist produce songs/amazing-grace.yaml                 # verse 1, 4-bar intro
copyist produce songs/amazing-grace.yaml --verses 4
copyist produce songs/amazing-grace.yaml --seed 831001 --device MTL0
copyist produce songs/amazing-grace.yaml --takes 4 --take try   # four takes in one run: takes/try-1 ... try-4
copyist produce songs/amazing-grace.yaml --takes 4 --draft      # four quick drafts (12 render steps), to choose from
copyist finish songs/amazing-grace.yaml seed-831001-3           # the one you like, again at full quality
```

Output goes to `out/<song>/production/`:

- `production.wav`: the recording, 48 kHz stereo
- `yue-request.json`: exactly what was sent (style, lyrics, the score, both seeds)

## Checking that it sang our tune

A production is only useful if it performs the score. `copyist follow` checks that, note by note. It works best on the separated vocal: a full mix makes the pitch tracker follow the band. Separate with Demucs (in `.cache/demucs`):

```
.cache/demucs/.venv/bin/demucs -d mps --two-stems vocals --other-method none \
  -o out/amazing-grace/production out/amazing-grace/production/production.wav
copyist follow songs/amazing-grace.yaml out/amazing-grace/production/htdemucs/production/vocals.wav
```

YuE2 doesn't keep Copyist's clock exactly: it shortens the intro and drifts a little. So `follow` first finds the recording's overall timing (up to `--search` seconds early or late; default 3), then lets each 4-bar phrase drift up to 0.6 s from it. It counts a note sung in any octave and says which octave; `--written-octave` turns that allowance off. It writes `<recording>-follow.md` beside the recording and exits non-zero if fewer than 80% of notes match (`--pass-share`).

## YuE2 sings an octave below what it's given

Measured on Amazing Grace verse 1, seed 831001:

| Melody in the ABC | What YuE2 sang | Notes matched | Timing |
|---|---|---|---|
| as written (D4–D5) | D3–D4, an octave below | 32 of 32 | 0.9 s early, easing to 0.4 s |
| an octave up (D5–D6) | D4–D5, the written octave | 30 of 32 (29 in the written octave) | about 1.9 s early |

The spectrum confirms the first voice really was down there; it wasn't a tracking error. So `copyist/yue.py` writes the vocal one octave above where it should sound (`SUNG_OCTAVE_BELOW = 1`), and `copyist produce --octave 0` turns that off. The second render was on a 2-core CPU with 8 flow steps instead of 32, so it sounds rougher than a Mac render; the notes come from the earlier stage and aren't affected.

A strict check at the planned time scored 0 of 32 on the first render. That's why `follow` has its allowances.

On an Apple M4 Max, that verse (47 seconds, Metal, `MTL0`) rendered in 45 seconds.

## Setup (once)

The quickest way to get the model files is `copyist models download singer --accept-licence` (it prints the licence first without the flag), or the sound tab of `copyist serve`. They go into Copyist's data folder (`copyist models` says where). The renderer itself still comes from the build below.

The engine is [yue2.cpp](https://github.com/ServeurpersoCom/yue2.cpp) (MIT), which runs YuE2's weights. On a Mac the build turns Metal on by itself. `scripts/setup-yue.sh` clones it into `.cache/yue2.cpp`, builds it, and downloads the weights into `.cache/yue/` (it uses `huggingface_hub` from the Copyist environment):

- `YuE2-3B-Q6_K.gguf` (the model)
- `YuE2-Vae-F32.gguf` (the decoder; this one is never quantized, because its weights are the audio)

Then add the lines the script prints to your shell profile:

```
export COPYIST_YUE_SYNTH=".cache/yue2.cpp/build/yue-synth"
export COPYIST_YUE_MODEL=".cache/yue/YuE2-3B-Q6_K.gguf"
export COPYIST_YUE_VAE=".cache/yue/YuE2-Vae-F32.gguf"
export COPYIST_YUE_DEVICE=MTL0
```

Paths can be absolute. `MTL0` is the Mac GPU. Leave the device unset and yue-synth picks one.

## Try YuE2 4.6B

Ruach Studio's [YuE2-RS-FTW-4.6B](https://huggingface.co/goldhub/YuE2-RS-FTW-4.6B) adds ten trained layers to both the score and audio stages of YuE2. It uses the same Copyist score, lyrics, and standard decoder. Its developer's demos use a different decoder and sampling settings, so they do not establish what the larger model alone improves on a supplied score.

With the singer and renderer installed, download the optional 4.88 GB checkpoint and select it for a take:

```
copyist models download yue2-ftw --accept-licence
copyist produce songs/amazing-grace.yaml --model yue2-ftw --take ftw --device MTL0
```

On the local page, the download is in **Install extras**. Then use **Sound → Make a take → Model → YuE2 4.6B**. A draft records its model so that **Finish this take** uses the same weights. The standard YuE2 3B remains the default. A voice trained on 3B stays on 3B: its adapters address the original layers by number, which changed in 4.6B. A voice trained on 4.6B itself (docs/voice-lora.md) renders with `--model yue2-ftw --lora`; Copyist reads each adapter's label and refuses a 3B voice on 4.6B. The page still offers voices with 3B only.

The 4.6B weights are **CC BY-NC-SA 4.0**, for non-commercial use. Its release does not offer the original YuE2's permission for creators to sell songs. These renders are for evaluation and are not training data for Copyist.

First comparison on an M4 Max (2 December 2026): stock YuE2 3B Q6_K and FTW 4.6B Q8_0, same scores, standard decoder, seed 831001, no intro, 32 render steps. Notes are counted in the written octave with the usual `follow` timing search. Lyrics are the share of words Whisper heard in order from the separated vocal.

| Song | Written notes, 3B → 4.6B | Lyrics heard, 3B → 4.6B | SongEval /5, 3B → 4.6B | Render time, 3B → 4.6B |
|---|---:|---:|---:|---:|
| Amazing Grace | 30/32 → 30/32 | 92% → 96% | 3.76 → 3.78 | 37.5 s → 45.9 s |
| Major-General's Song | 94/128 → 119/128 | 86% → 66% | 3.68 → 3.33 | 38.3 s → 49.1 s |

4.6B rendered both songs on Metal and followed more notes on the patter song, where Whisper understood fewer words and the optional [SongEval](song-evaluator.md) judge rated the mix lower. This is one take per model per song. Audio and reports are in the ignored `out/ftw-ab/` directory on the test Mac.

## Licence

The YuE2 weights (including these GGUF conversions) are CC BY-NC 4.0, with an extra permission dated 16 September 2026: an individual creator may sell the songs they generate. A company needs a separate licence from the YuE team before it uses the weights commercially. Copyist does not ship the weights. See [DECISIONS.md](../DECISIONS.md).

## What gets sent

The request is YuE2's own ABC, not Copyist's song file. Two voices, `Vocal` and `Ins`; chord symbols in the vocal part; a pickup padded with a rest so every bar is complete; an intro of the tune's opening chords with no melody. Both seeds in the request are the `--seed` value, so the same song file and seed render the same recording. The requested length is the length of that score.
