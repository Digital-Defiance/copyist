"""Read enough of a local LoRA's safetensors header to select its YuE2 model."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .models import FTW_MODEL, PRODUCTION_MODELS
from .song import SongError

_MAX_HEADER = 1 << 20
_LAYER = re.compile(r"(?:^|\.)layers\.(\d+)\.")
# Input and output widths of the score tower projections trained by Copyist.
_PROJECTIONS = {
    "self_attn.q_proj": (2048, 2048), "self_attn.k_proj": (2048, 1024),
    "self_attn.v_proj": (2048, 1024), "self_attn.o_proj": (2048, 2048),
    "mlp.gate_proj": (2048, 6144), "mlp.up_proj": (2048, 6144), "mlp.down_proj": (6144, 2048),
}


def _header(path: Path) -> tuple[dict, int]:
    try:
        with path.open("rb") as file:
            length_bytes = file.read(8)
            length = int.from_bytes(length_bytes, "little")
            if len(length_bytes) != 8 or not 0 < length <= _MAX_HEADER:
                raise ValueError("invalid header length")
            raw = file.read(length)
            if len(raw) != length:
                raise ValueError("incomplete header")
            header = json.loads(raw)
            if not isinstance(header, dict):
                raise ValueError("invalid header")
            return header, path.stat().st_size - 8 - length
    except (OSError, ValueError):
        raise SongError(f"Can't read the voice adapter {path.name} as a safetensors file.") from None


_KEY = re.compile(r"layers\.(\d+)\.(self_attn\.[qkvo]_proj|mlp\.(?:gate|up|down)_proj)\.(lora_A|lora_B|alpha)")
_DTYPES = {"F32": 4, "F16": 2, "BF16": 2}


def _native_ftw(header: dict, meta: dict, payload_size: int) -> bool:
    """Match a 4.6B adapter written by the Copyist trainer: LoRA pairs on score-stage projections of the
    38 layers, as a LoRA on every layer or a full-rank pair (with its alpha) on each trained layer."""
    if meta.get("half") != "ar" or not header:
        return False
    modules: dict[tuple[int, str], dict[str, list[int]]] = {}
    for key, info in header.items():
        match = _KEY.fullmatch(key)
        if not match or not isinstance(info, dict) or info.get("dtype") not in _DTYPES:
            return False
        shape, span = info.get("shape"), info.get("data_offsets")
        if not (isinstance(shape, list) and all(type(v) is int and v > 0 for v in shape)):
            return False
        if not (isinstance(span, list) and len(span) == 2 and all(type(v) is int for v in span)
                and 0 <= span[0] <= span[1] <= payload_size
                and span[1] - span[0] == _DTYPES[info["dtype"]] * _numel(shape)):
            return False
        layer = int(match.group(1))
        if layer >= 38:
            return False
        modules.setdefault((layer, match.group(2)), {})[match.group(3)] = shape
    for (_, target), parts in modules.items():
        width_in, width_out = _PROJECTIONS[target]
        a, b = parts.get("lora_A"), parts.get("lora_B")
        if a is None or b is None or len(a) != 2 or len(b) != 2:
            return False
        if a[1] != width_in or b[0] != width_out or a[0] != b[1]:
            return False
        if "alpha" in parts and _numel(parts["alpha"]) != 1:
            return False
    return True


def _numel(shape: list[int]) -> int:
    n = 1
    for v in shape:
        n *= v
    return n


def adapter_model(path: Path) -> str:
    """Return the supported model family. Unlabelled legacy adapters are for 3B."""
    header, payload_size = _header(path)
    meta = header.pop("__metadata__", {})
    if not isinstance(meta, dict):
        raise SongError(f"The voice adapter {path.name} has invalid metadata.")
    model_id = meta.get("base_model", "yue2")
    if model_id not in PRODUCTION_MODELS:
        raise SongError(f"The voice adapter {path.name} names an unsupported base model.")
    if model_id == FTW_MODEL:
        if not _native_ftw(header, meta, payload_size):
            raise SongError(f"The voice adapter {path.name} does not have the native YuE2 4.6B training layout.")
    elif any(int(layer) >= 28 for key in header for layer in _LAYER.findall(key)):
        raise SongError(f"The voice adapter {path.name} has layers outside the standard YuE2 3B model.")
    return model_id
