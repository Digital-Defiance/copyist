"""Train a LoRA on YuE2's autoregressive half (docs/voice-lora.md).

The AR half writes a song's semantic tokens from its style and lyrics; a LoRA
on it learns how an artist sounds. Half the batches come from the artist and
half from YuE2's own songs, so the model keeps its grammar. Checkpoints are
saved in a form yue2.cpp loads with --adapters.

usage: train.py --dataset DIR/dataset.pt --snapshot YUE2_DIR --out OUT_DIR [--steps 800]

Runs on Apple Silicon (mps), CUDA or CPU. On a Mac, run it under `caffeinate -i`
so the machine doesn't sleep; `--resume` picks up after an interruption.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import signal
import sys
import time
from pathlib import Path

os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")

import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.checkpoint import checkpoint
from yue2.modeling_yue2 import YuE2Config, YuE2ForCausalLM
from yue2.nar import attention
from yue2.protocol import CODEC_OFFSET, MUSIC_END

SITES = (("self_attn", ("q_proj", "k_proj", "v_proj", "o_proj")), ("mlp", ("gate_proj", "up_proj", "down_proj")))
LOGIT_CHUNK = 1024
FTW_REVISION = "3fa252c83045959f58b23aa12ded16843149e1d0"
FTW_WEIGHTS_SHA256 = "c996d2905b2e7971e362a615dcdd152cf5cd51e19588f6658bca6068bd2079ae"
FTW_CONFIG_SHA256 = "8661be8f01a6b4a62de1cf14e6c29d322d1e58f916487041a74446d41955b716"


class LoRALinear(nn.Module):
    """base(x) + B(A(x)), with A and B in float32. Starts as the base layer (B = 0)."""

    def __init__(self, base: nn.Linear, rank: int):
        super().__init__()
        self.base = base
        dev = base.weight.device
        self.lora_A = nn.Parameter(torch.randn(rank, base.in_features, device=dev) / math.sqrt(base.in_features))
        self.lora_B = nn.Parameter(torch.zeros(base.out_features, rank, device=dev))

    def forward(self, x):
        return self.base(x) + ((x.float() @ self.lora_A.T) @ self.lora_B.T).to(x.dtype)

    def trainable(self) -> dict[str, nn.Parameter]:
        return {"lora_A": self.lora_A, "lora_B": self.lora_B}

    def adapter_tensors(self) -> dict[str, torch.Tensor]:
        return {"lora_A": self.lora_A.detach().float().cpu().contiguous(),
                "lora_B": self.lora_B.detach().float().cpu().contiguous()}


class FullLinear(nn.Module):
    """A projection trained in full: a float32 copy of the weight, and the original kept to save the change.

    yue2.cpp merges adapters onto its quantized weights and takes only LoRA pairs for layer projections,
    so the change D = W - W0 is saved as an exact full-rank pair: B @ A = D with an identity on the
    smaller side (rank = min(in, out)) and alpha = rank, so the merge adds exactly D.
    """

    def __init__(self, base: nn.Linear):
        super().__init__()
        if base.bias is not None:
            raise ValueError("YuE2's projections have no bias")
        self.weight = nn.Parameter(base.weight.detach().float())
        self.register_buffer("original", base.weight.detach().to(torch.bfloat16).cpu(), persistent=False)

    def forward(self, x):
        return F.linear(x.float(), self.weight).to(x.dtype)

    def trainable(self) -> dict[str, nn.Parameter]:
        return {"weight": self.weight}

    def adapter_tensors(self) -> dict[str, torch.Tensor]:
        d = (self.weight.detach().cpu() - self.original.float()).to(torch.bfloat16)
        out_f, in_f = d.shape
        rank = min(in_f, out_f)
        eye = torch.eye(rank, dtype=torch.bfloat16)
        a, b = (eye, d) if in_f <= out_f else (d, eye)
        return {"lora_A": a.contiguous(), "lora_B": b.contiguous(), "alpha": torch.tensor([float(rank)])}


def add_lora(model, rank: int) -> dict[str, LoRALinear]:
    """LoRA on every AR projection (not the nar_ ones). Keys are yue2.cpp's adapter names."""
    sites = {}
    for i, layer in enumerate(model.model.layers):
        for block, names in SITES:
            mod = getattr(layer, block)
            for n in names:
                wrapped = LoRALinear(getattr(mod, n), rank)
                setattr(mod, n, wrapped)
                sites[f"layers.{i}.{block}.{n}"] = wrapped
    return sites


def add_full(model, top: int) -> dict[str, FullLinear]:
    """Train every AR projection of the last `top` layers in full; everything else stays frozen."""
    layers = model.model.layers
    if not 1 <= top <= len(layers):
        raise ValueError(f"--full-top must be between 1 and {len(layers)}")
    sites = {}
    for i in range(len(layers) - top, len(layers)):
        for block, names in SITES:
            mod = getattr(layers[i], block)
            for n in names:
                wrapped = FullLinear(getattr(mod, n))
                setattr(mod, n, wrapped)
                sites[f"layers.{i}.{block}.{n}"] = wrapped
    return sites


def pick_device(name: str) -> str:
    if name != "auto":
        return name
    if torch.backends.mps.is_available():
        return "mps"
    return "cuda" if torch.cuda.is_available() else "cpu"


def digest(path: Path) -> str:
    """Hash a training input without loading it into memory."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(1 << 22):
            h.update(block)
    return h.hexdigest()


def snapshot_identity(snapshot: str | None, tiny: bool = False) -> dict[str, str]:
    """Identify the base and pin the exact model an adapter was trained against."""
    if tiny:
        return {"base_model": "tiny"}
    if snapshot is None:
        raise ValueError("--snapshot is required")
    folder = Path(snapshot)
    config = folder / "config.json"
    depth = json.loads(config.read_text(encoding="utf-8"))["num_hidden_layers"]
    if depth not in (28, 38):
        raise ValueError(f"Expected a 28-layer YuE2 3B or the 38-layer YuE2 4.6B. Found {depth} layers.")
    sha256 = digest(folder / "model.safetensors")
    info = {"base_model": "yue2", "base_sha256": sha256, "base_config_sha256": digest(config)}
    if depth == 38:
        if sha256 != FTW_WEIGHTS_SHA256 or info["base_config_sha256"] != FTW_CONFIG_SHA256:
            raise ValueError(f"The 38-layer snapshot doesn't match the official YuE2 4.6B release at {FTW_REVISION}.")
        info.update(base_model="yue2-ftw", base_revision=FTW_REVISION)
    return info


def load_model(args, dev):
    if args.tiny:   # a small random YuE2 with the real vocabulary, for testing this script
        cfg = YuE2Config(hidden_size=64, num_hidden_layers=2, num_attention_heads=4, num_key_value_heads=2,
                         head_dim=16, intermediate_size=128, vocab_size=184704)
        torch.manual_seed(0)
        model = YuE2ForCausalLM(cfg).to(torch.bfloat16)
    else:
        model = YuE2ForCausalLM.from_pretrained(args.snapshot, torch_dtype=torch.bfloat16, low_cpu_mem_usage=True)
    model = model.to(dev).eval()
    model.requires_grad_(False)
    return model


def ar_layer(layer, x, cos, sin):
    """One layer of the AR path, with attention in query blocks (what YuE2 does on MPS and CPU)."""
    q, k, v = layer.self_attn.project_qkv(layer.input_layernorm(x), cos, sin)
    h = attention(q[0], k[0], v[0], causal=True)
    x = x + layer.self_attn.o_proj(h.flatten(1)[None])
    return x + layer.mlp(layer.post_attention_layernorm(x))


def chunk_loss(lm_head, h, target):
    return F.cross_entropy(lm_head(h).float(), target, reduction="sum")


def sequence(item, max_len: int, dev):
    prefix = [int(t) for t in item["prefix"]]
    room = max_len - len(prefix) - 1
    codes = [int(c) + CODEC_OFFSET for c in item["codec"]]
    body = codes[:room] + ([MUSIC_END] if len(codes) <= room else [])
    return torch.tensor([prefix + body], device=dev), len(prefix)


def lm_loss(model, ids, n_prefix, grad=True):
    """Mean cross entropy over the codec tokens only (the prompt is given, not learned)."""
    bb = model.model
    x = bb.embed_tokens(ids)
    cos, sin = bb.rotary_emb(torch.arange(ids.shape[1], device=ids.device)[None])
    for layer in bb.layers:
        x = checkpoint(ar_layer, layer, x, cos, sin, use_reentrant=False) if grad else ar_layer(layer, x, cos, sin)
    h = bb.norm(x[0])[n_prefix - 1:-1]
    target = ids[0, n_prefix:]
    total = 0.0
    for s in range(0, len(h), LOGIT_CHUNK):
        part = (model.lm_head, h[s:s + LOGIT_CHUNK], target[s:s + LOGIT_CHUNK])
        total = total + (checkpoint(chunk_loss, *part, use_reentrant=False) if grad else chunk_loss(*part))
    return total / len(h)


def save_adapter(sites, rank: int, path: Path, info: dict):
    from safetensors.torch import save_file
    tensors = {f"{key}.{name}": t for key, m in sites.items() for name, t in m.adapter_tensors().items()}
    meta = {"rank": str(rank), "half": "ar", "format": "copyist yue-lora 1", **{k: str(v) for k, v in info.items()}}
    tmp = path.with_suffix(".tmp")
    save_file(tensors, str(tmp), metadata=meta)
    tmp.replace(path)


def load_resume(path: Path, identity: dict) -> dict:
    """Check a saved run before loading the model or applying optimizer state."""
    state = torch.load(path, map_location="cpu", weights_only=False)
    saved = state.get("identity")
    if saved is None:
        raise ValueError("This older checkpoint has no training identity. Start a new run in a new output folder.")
    changed = sorted(key for key in identity if saved.get(key) != identity[key])
    if changed:
        raise ValueError("Cannot resume with changed training inputs or settings: " + ", ".join(changed) + ".")
    return state


def save_resume(path: Path, identity: dict, step: int, optimizer, sites: dict) -> None:
    """A stop during a save leaves the previous checkpoint intact."""
    tmp = path.with_suffix(".pt.tmp")
    torch.save({"identity": identity, "step": step, "opt": optimizer.state_dict(), "random": random.getstate(),
                "trained": {f"{key}.{name}": p.detach().cpu()
                            for key, layer in sites.items() for name, p in layer.trainable().items()}}, tmp)
    tmp.replace(path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--snapshot", help="YuE2 3B or official YuE2 4.6B folder (model.safetensors, config.json)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--steps", type=int, default=800, help="optimizer steps (default 800; past ~1500 it memorizes)")
    ap.add_argument("--rank", type=int, default=32)
    ap.add_argument("--lr", type=float, help="learning rate (default 1e-4 for a LoRA, 1e-5 with --full-top)")
    ap.add_argument("--full-top", type=int, default=0, metavar="N",
                    help="train the last N layers' projections in full instead of a LoRA on every layer")
    ap.add_argument("--artist-share", type=float, default=0.5, help="share of songs drawn from the artist (default 0.5)")
    ap.add_argument("--accumulate", type=int, default=1, help="songs per optimizer step (default 1)")
    ap.add_argument("--max-len", type=int, default=8192, help="tokens per song, prompt included (25 per second)")
    ap.add_argument("--save-from", type=int, default=300)
    ap.add_argument("--save-every", type=int, default=100)
    ap.add_argument("--eval-every", type=int, default=100)
    ap.add_argument("--device", default="auto")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--resume", action="store_true", help="continue from OUT/resume.pt")
    ap.add_argument("--tiny", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if not args.tiny and not args.snapshot:
        sys.exit("--snapshot is required")
    if args.lr is None:
        args.lr = 1e-5 if args.full_top else 1e-4
    if args.full_top < 0:
        sys.exit("--full-top must be 0 (a LoRA) or a number of layers.")
    if min(args.steps, args.rank, args.accumulate, args.max_len, args.save_every, args.eval_every) < 1:
        sys.exit("Steps, rank, accumulation, sequence length and checkpoint intervals must be positive.")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    resume = out / "resume.pt"
    if args.resume != resume.is_file():
        sys.exit(f"No checkpoint to resume: {resume}" if args.resume else
                 f"A checkpoint already exists at {resume}; use --resume or a new output folder.")
    try:
        base = snapshot_identity(args.snapshot, args.tiny)
        identity = {**base, "dataset_sha256": digest(Path(args.dataset)),
                    **{key: getattr(args, key) for key in ("steps", "rank", "full_top", "lr", "artist_share", "accumulate", "max_len")}}
        state = load_resume(resume, identity) if args.resume else None
    except (OSError, ValueError, KeyError) as e:
        sys.exit(f"Training inputs: {e}")

    stop_signal = None

    def request_stop(signum, _frame):
        nonlocal stop_signal
        stop_signal = signum

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    dev = pick_device(args.device)
    random.seed(args.seed)
    torch.manual_seed(args.seed)
    data = torch.load(args.dataset, weights_only=False)
    artist = [d for d in data if d["src"] == "artist"]
    held = [d for d in data if d["src"] == "artist_val"]
    minted = [d for d in data if d["src"] == "minted"]
    minted_val = [d for d in data if d["src"] == "minted_val"][:6]
    if not artist or not minted:
        sys.exit("The dataset needs artist songs and minted songs (run prepare.py).")
    print(f"device {dev}; artist {len(artist)} (+{len(held)} held out), minted {len(minted)}", flush=True)

    model = load_model(args, dev)
    try:
        sites = add_full(model, args.full_top) if args.full_top else add_lora(model, args.rank)
    except ValueError as e:
        sys.exit(str(e))
    params = [p for m in sites.values() for p in m.trainable().values()]
    opt = torch.optim.AdamW(params, lr=args.lr, betas=(0.9, 0.95), weight_decay=0.0)
    what = f"top {args.full_top} layers in full" if args.full_top else f"LoRA rank {args.rank}"
    print(f"{what}: {sum(p.numel() for p in params) / 1e6:.1f}M parameters", flush=True)

    start = 1
    if state is not None:
        with torch.no_grad():
            for key, m in sites.items():
                for name, p in m.trainable().items():
                    p.copy_(state["trained"][f"{key}.{name}"])
        opt.load_state_dict(state["opt"])
        random.setstate(state["random"])
        start = state["step"] + 1
        print(f"resumed after step {state['step']}", flush=True)
        del state

    @torch.no_grad()
    def evaluate():
        result = {}
        for tag, items in (("artist_held_out", held), ("artist_trained", artist[:4]), ("minted_val", minted_val)):
            losses = []
            for item in items:
                if stop_signal:
                    return None
                losses.append(lm_loss(model, *sequence(item, args.max_len, dev), grad=False).item())
            if losses:
                result[tag] = round(sum(losses) / len(losses), 4)
        return result

    def report(step: int):
        e = evaluate()
        if e is None:
            return
        print(f"EVAL step {step} {e}", flush=True)
        with (out / "train.log").open("a") as log:
            log.write(json.dumps({"step": step, **e}) + "\n")

    def save(step: int, numbered: bool):
        save_resume(resume, identity, step, opt, sites)
        info = {**base, "step": step, "steps": args.steps, "lr": args.lr}
        if args.full_top:
            info["full_top"] = args.full_top
        if numbered:
            save_adapter(sites, 0 if args.full_top else args.rank, out / f"step-{step}.safetensors", info)
        save_adapter(sites, 0 if args.full_top else args.rank, out / "last.safetensors", info)

    if start == 1 and not stop_signal:
        report(0)
    warm, t0 = 50, time.time()
    last_step = saved_step = start - 1
    for step in range(start, args.steps + 1):
        if stop_signal:
            break
        for g in opt.param_groups:
            g["lr"] = args.lr * min(1.0, step / warm) * (0.2 + 0.8 * 0.5 * (1 + math.cos(math.pi * step / args.steps)))
        total = 0.0
        for _ in range(args.accumulate):
            item = random.choice(artist) if random.random() < args.artist_share else random.choice(minted)
            loss = lm_loss(model, *sequence(item, args.max_len, dev)) / args.accumulate
            loss.backward()
            total += loss.item()
        torch.nn.utils.clip_grad_norm_(params, 1.0)
        opt.step()
        opt.zero_grad(set_to_none=True)
        last_step = step
        if step <= 3 or step % 10 == 0:
            per = (time.time() - t0) / (step - start + 1)
            eta = per * (args.steps - step) / 3600
            print(f"step {step}/{args.steps} loss {total:.3f} {per:.1f} s/step, about {eta:.1f} h to go", flush=True)
        if step % args.save_every == 0 or step == args.steps:
            save(step, numbered=step >= args.save_from or step == args.steps)
            saved_step = step
        if stop_signal:
            break
        if step % args.eval_every == 0 or step == args.steps:
            report(step)
    if stop_signal:
        if last_step > saved_step:
            save(last_step, numbered=False)
        print(f"Stopped after step {last_step}." + (" Use --resume to continue." if resume.is_file() else ""),
              flush=True)
        return 128 + stop_signal
    print(f"Done. Adapters are in {out} (step-N.safetensors); load one with yue-synth --adapters {out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
