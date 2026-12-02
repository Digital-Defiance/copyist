"""Generate ACE-Step 1.5 songs from the public-domain song files, for judge comparisons only.

ACE-Step 1.5 is MIT. These clips are evaluation material: never training data.
Run with ACE-Step's own Python (scripts/eval/README.md):

    .cache/judge/ace/src/.venv/bin/python scripts/eval/ace_generate.py out/judge/ace
"""
import re
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
ACE = ROOT / ".cache/judge/ace/src"
sys.path.insert(0, str(ACE))

from acestep.handler import AceStepHandler  # noqa: E402
from acestep.inference import GenerationConfig, GenerationParams, generate_music  # noqa: E402
from acestep.llm_inference import LLMHandler  # noqa: E402

STYLES = {
    "amazing-grace": "gospel ballad, warm female vocal, piano and organ, choir swell",
    "silent-night": "gentle christmas folk, soft male vocal, acoustic guitar and strings",
    "when-the-saints": "upbeat new orleans jazz, brass band, joyful male vocal",
    "the-tyger": "dark cinematic art song, dramatic female vocal, orchestra",
    "major-general": "comic operetta patter song, fast baritone vocal, orchestra",
}
POP = "modern pop, bright female vocal, drums, bass, synth pads"


def lyrics(song: dict) -> str:
    verses = []
    for v in song["lyrics"][:3]:
        text = re.sub(r"(?<=\w)-(?=\w)", "", v).replace("_", "").replace("-", " ")
        text = re.sub(r"\s+", " ", text).strip()
        lines = re.split(r"(?<=[,;.!?])\s+", text)
        verses.append("[verse]\n" + "\n".join(lines))
    return "\n\n".join(verses)


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    dit = AceStepHandler()
    msg, ok = dit.initialize_service(project_root=str(ACE), config_path="acestep-v15-turbo", device="auto")
    assert ok, msg
    lm = LLMHandler()
    msg, ok = lm.initialize(checkpoint_dir=str(ACE / "checkpoints"), lm_model_path="acestep-5Hz-lm-1.7B",
                            backend="mlx", device="auto")
    assert ok, msg
    for name, style in STYLES.items():
        song = yaml.safe_load((ROOT / "songs" / f"{name}.yaml").read_text())
        for tag, caption in (("own", style), ("pop", POP)):
            target = out / f"ace-{name}-{tag}.wav"
            if target.exists():
                continue
            params = GenerationParams(task_type="text2music", thinking=True, caption=caption,
                                      lyrics=lyrics(song), vocal_language="en", duration=120,
                                      inference_steps=8, guidance_scale=1.0, seed=1234)
            t0 = time.time()
            res = generate_music(dit, lm, params=params, config=GenerationConfig(batch_size=1, audio_format="wav"),
                                 save_dir=str(out / "raw"))
            assert res.success, res.status_message
            Path(res.audios[0]["path"]).rename(target)
            print(f"{target.name}: {time.time() - t0:.0f} s", flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
