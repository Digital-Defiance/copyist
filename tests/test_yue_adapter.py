import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from copyist import models, yue
from copyist.song import SongError
from copyist.yue_adapter import adapter_model

WIDTHS = {"self_attn.q_proj": (2048, 2048), "self_attn.k_proj": (2048, 1024), "mlp.down_proj": (6144, 2048)}


def write_adapter(path: Path, shapes: dict[str, list[int]], meta: dict | None = None) -> Path:
    """A safetensors file with these F32 tensors (all zeros) and metadata."""
    header, offset = {}, 0
    for key, shape in shapes.items():
        size = 4
        for v in shape:
            size *= v
        header[key] = {"dtype": "F32", "shape": shape, "data_offsets": [offset, offset + size]}
        offset += size
    if meta is not None:
        header["__metadata__"] = meta
    raw = json.dumps(header).encode()
    path.write_bytes(len(raw).to_bytes(8, "little") + raw + bytes(offset))
    return path


def lora(layer: int, rank: int) -> dict[str, list[int]]:
    shapes = {}
    for target, (width_in, width_out) in WIDTHS.items():
        shapes[f"layers.{layer}.{target}.lora_A"] = [rank, width_in]
        shapes[f"layers.{layer}.{target}.lora_B"] = [width_out, rank]
    return shapes


FTW = {"base_model": "yue2-ftw", "half": "ar", "rank": "2"}


class AdapterModelTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="copyist-adapter-"))

    def test_a_4_6b_lora_on_the_new_layers_is_4_6b(self):
        path = write_adapter(self.dir / "voice.safetensors", {**lora(3, 2), **lora(37, 2)}, FTW)
        self.assertEqual(adapter_model(path), models.FTW_MODEL)

    def test_a_full_layer_change_saved_as_a_full_rank_pair_is_4_6b(self):
        layer = 37
        shapes = {f"layers.{layer}.self_attn.k_proj.lora_A": [1024, 2048],
                  f"layers.{layer}.self_attn.k_proj.lora_B": [1024, 1024],
                  f"layers.{layer}.self_attn.k_proj.alpha": [1]}
        path = write_adapter(self.dir / "full.safetensors", shapes, dict(FTW, rank="0", full_top="1"))
        self.assertEqual(adapter_model(path), models.FTW_MODEL)

    def test_a_4_6b_label_on_a_layer_it_does_not_have_is_refused(self):
        path = write_adapter(self.dir / "bad.safetensors", lora(38, 2), FTW)
        with self.assertRaisesRegex(SongError, "native YuE2 4.6B"):
            adapter_model(path)

    def test_mismatched_widths_are_refused(self):
        shapes = lora(5, 2)
        shapes["layers.5.self_attn.q_proj.lora_B"] = [1024, 2]
        with self.assertRaisesRegex(SongError, "native YuE2 4.6B"):
            adapter_model(write_adapter(self.dir / "bad.safetensors", shapes, FTW))

    def test_an_unlabelled_adapter_is_a_3b_voice(self):
        path = write_adapter(self.dir / "old.safetensors", lora(3, 2), {"half": "ar", "rank": "2"})
        self.assertEqual(adapter_model(path), "yue2")

    def test_a_3b_voice_past_layer_27_is_refused(self):
        with self.assertRaisesRegex(SongError, "outside the standard"):
            adapter_model(write_adapter(self.dir / "odd.safetensors", lora(30, 2), {"half": "ar"}))

    def test_4_6b_renders_its_own_voice_and_refuses_a_3b_one(self):
        write_adapter(self.dir / "ftw.safetensors", lora(37, 2), FTW)
        write_adapter(self.dir / "old.safetensors", lora(3, 2), {"half": "ar"})
        with mock.patch.object(models, "status", return_value={"path": "/models/ftw.gguf"}):
            req = {"adapters": [{"name": "ftw.safetensors", "scale": 1.0}]}
            self.assertEqual(yue._production_model(models.FTW_MODEL, req, str(self.dir)), "/models/ftw.gguf")
            with self.assertRaisesRegex(SongError, "own voice adapters"):
                yue._production_model(models.FTW_MODEL, {"adapters": [{"name": "old.safetensors"}]}, str(self.dir))
            with self.assertRaisesRegex(SongError, "own voice adapters"):
                yue._production_model(models.FTW_MODEL, req, None)


if __name__ == "__main__":
    unittest.main()
