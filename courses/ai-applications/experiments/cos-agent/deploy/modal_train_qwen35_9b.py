"""Train a Qwen/Qwen3.5-9B QLoRA adapter on Modal H100 with completion-only loss masking.

Importing this module never deploys or requires GPU libraries.
Run from the repo root:
    modal run courses/ai-applications/experiments/cos-agent/deploy/modal_train_qwen35_9b.py \\
        --dataset-dir courses/ai-applications/experiments/cos-agent/data/qlora/v4/qwen35_9b_subset_5000_20261202 \\
        --epochs 2
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from time import perf_counter
from typing import Any

import modal

APP_NAME = "ppopy-qwen35-9b-qlora"
BASE_MODEL = "Qwen/Qwen3.5-9B"
MODEL_REVISION = "c202236235762e1c871ad0ccb60c8ee5ba337b9a"

app = modal.App(APP_NAME)
data_volume = modal.Volume.from_name("ppopy-qlora-data", create_if_missing=True)
output_volume = modal.Volume.from_name("ppopy-qlora-outputs", create_if_missing=True)
cache_volume = modal.Volume.from_name("ppopy-inference-cache", create_if_missing=True)

image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install("torch==2.9.1", index_url="https://download.pytorch.org/whl/cu128")
    .pip_install(
        "transformers==5.4.0",
        "accelerate==1.12.0",
        "peft==0.17.1",
        "bitsandbytes==0.48.2",
        "safetensors==0.5.3",
        "pydantic==2.12.5",
    )
    .env(
        {
            "HF_HOME": "/cache/huggingface",
            "TOKENIZERS_PARALLELISM": "false",
            "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
        }
    )
)


def _extract_id_list(encoded: Any) -> list[int]:
    """Normalize apply_chat_template return types across transformers versions."""
    if isinstance(encoded, dict) or hasattr(encoded, "keys"):
        ids = encoded["input_ids"]
    else:
        ids = encoded
    if hasattr(ids, "tolist"):
        ids = ids.tolist()
    if ids and isinstance(ids[0], list):
        ids = ids[0]
    return [int(x) for x in ids]


def build_completion_only_example(
    tokenizer: Any,
    messages: list[dict[str, str]],
    *,
    max_seq_len: int = 8192,
) -> dict[str, list[int]] | None:
    """Encode a 3-turn [system, user, assistant] example and mask non-assistant tokens with -100."""
    if len(messages) != 3 or [m.get("role") for m in messages] != ["system", "user", "assistant"]:
        return None
    prompt_ids = _extract_id_list(
        tokenizer.apply_chat_template(
            messages[:2],
            tokenize=True,
            add_generation_prompt=True,
            enable_thinking=False,
        )
    )
    full_ids = _extract_id_list(
        tokenizer.apply_chat_template(
            messages,
            tokenize=True,
            add_generation_prompt=False,
            enable_thinking=False,
        )
    )
    if len(full_ids) > max_seq_len or len(prompt_ids) >= len(full_ids):
        return None
    if full_ids[: len(prompt_ids)] != prompt_ids:
        raise ValueError("Chat template prompt prefix mismatch; refusing unsafe completion masking")
    labels = [-100] * len(prompt_ids) + full_ids[len(prompt_ids) :]
    if not any(tok != -100 for tok in labels):
        raise ValueError("No unmasked assistant tokens found in labels")
    return {
        "input_ids": full_ids,
        "attention_mask": [1] * len(full_ids),
        "labels": labels,
    }


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def resolve_manifest_split_paths(dataset_root: Path) -> tuple[list[Path], list[Path], int, int]:
    """Resolve and SHA-256 verify whitelisted train/val files from manifest.json."""
    manifest_path = dataset_root / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"Missing manifest.json in {dataset_root}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    splits = manifest["splits"]
    resolved: dict[str, list[Path]] = {}
    expected_totals: dict[str, int] = {}
    for split_name in ("train", "val"):
        split_meta = splits[split_name]
        expected_totals[split_name] = int(split_meta["total"])
        paths: list[Path] = []
        for entry in split_meta["files"]:
            file_path = dataset_root / entry["file"]
            if not file_path.exists():
                raise FileNotFoundError(f"Missing whitelisted {split_name} file: {file_path}")
            actual_sha = _sha256_file(file_path)
            if actual_sha != entry["sha256"]:
                raise ValueError(
                    f"SHA-256 mismatch for {file_path.name}: expected {entry['sha256']}, got {actual_sha}"
                )
            paths.append(file_path)
        resolved[split_name] = paths
    return resolved["train"], resolved["val"], expected_totals["train"], expected_totals["val"]


def _load_jsonl_examples(
    paths: list[Path], tokenizer: Any, max_seq_len: int
) -> tuple[list[dict[str, list[int]]], dict[str, int]]:
    examples: list[dict[str, list[int]]] = []
    stats = {"loaded": 0, "kept": 0, "dropped": 0, "max_tokens_kept": 0, "total_tokens_kept": 0}
    for path in sorted(paths):
        with path.open("r", encoding="utf-8-sig") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                stats["loaded"] += 1
                row = json.loads(line)
                encoded = build_completion_only_example(tokenizer, row["messages"], max_seq_len=max_seq_len)
                if encoded is None:
                    stats["dropped"] += 1
                    continue
                examples.append(encoded)
                n_tok = len(encoded["input_ids"])
                stats["kept"] += 1
                stats["total_tokens_kept"] += n_tok
                if n_tok > stats["max_tokens_kept"]:
                    stats["max_tokens_kept"] = n_tok
    return examples, stats


@app.function(
    image=image,
    gpu="H100",
    cpu=8,
    memory=65536,
    timeout=14400,
    volumes={"/data": data_volume, "/outputs": output_volume, "/cache": cache_volume},
)
def train_qlora(
    *,
    run_name: str = "qwen35-9b-v4-subset5000",
    dataset_subdir: str = "qwen35_9b_subset_5000_20261202",
    epochs: float = 2.0,
    learning_rate: float = 1e-4,
    grad_accum_steps: int = 16,
    lora_r: int = 16,
    lora_alpha: int = 32,
    lora_dropout: float = 0.05,
    max_seq_len: int = 8192,
    max_steps: int = -1,
    seed: int = 20261202,
) -> dict[str, Any]:
    import torch
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import (
        AutoModelForImageTextToText,
        AutoTokenizer,
        BitsAndBytesConfig,
        Trainer,
        TrainerCallback,
        TrainingArguments,
        set_seed,
    )

    started = perf_counter()
    set_seed(seed)
    data_volume.reload()
    dataset_root = Path("/data") / dataset_subdir
    train_paths, val_paths, expected_train, expected_val = resolve_manifest_split_paths(dataset_root)
    out_dir = Path("/outputs") / run_name
    out_dir.mkdir(parents=True, exist_ok=True)

    tokenizer = AutoTokenizer.from_pretrained(BASE_MODEL, revision=MODEL_REVISION)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token

    train_examples, train_stats = _load_jsonl_examples(train_paths, tokenizer, max_seq_len)
    val_examples, val_stats = _load_jsonl_examples(val_paths, tokenizer, max_seq_len)
    if train_stats["dropped"] != 0 or val_stats["dropped"] != 0:
        raise ValueError(f"Unexpected dropped rows: train={train_stats}, val={val_stats}")
    if train_stats["kept"] != expected_train or val_stats["kept"] != expected_val:
        raise ValueError(
            f"Row count mismatch vs manifest: train={train_stats['kept']}/{expected_train}, "
            f"val={val_stats['kept']}/{expected_val}"
        )

    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=torch.bfloat16,
    )
    model = AutoModelForImageTextToText.from_pretrained(
        BASE_MODEL,
        revision=MODEL_REVISION,
        quantization_config=bnb_config,
        dtype=torch.bfloat16,
        device_map={"": 0},
        attn_implementation="sdpa",
    )
    cache_volume.commit()

    model.config.use_cache = False
    model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
    lora_config = LoraConfig(
        r=lora_r,
        lora_alpha=lora_alpha,
        lora_dropout=lora_dropout,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )
    model = get_peft_model(model, lora_config)
    trainable_params, all_params = model.get_nb_trainable_parameters()

    class _ListDataset(torch.utils.data.Dataset):
        def __init__(self, items: list[dict[str, list[int]]]):
            self.items = items

        def __len__(self) -> int:
            return len(self.items)

        def __getitem__(self, idx: int) -> dict[str, list[int]]:
            return self.items[idx]

    pad_id = int(tokenizer.pad_token_id)

    def collate_fn(features: list[dict[str, list[int]]]) -> dict[str, torch.Tensor]:
        max_len = max(len(f["input_ids"]) for f in features)
        input_ids, attention_mask, labels = [], [], []
        for f in features:
            pad_n = max_len - len(f["input_ids"])
            input_ids.append(f["input_ids"] + [pad_id] * pad_n)
            attention_mask.append(f["attention_mask"] + [0] * pad_n)
            labels.append(f["labels"] + [-100] * pad_n)
        return {
            "input_ids": torch.tensor(input_ids, dtype=torch.long),
            "attention_mask": torch.tensor(attention_mask, dtype=torch.long),
            "labels": torch.tensor(labels, dtype=torch.long),
        }

    class _VolumeCommitCallback(TrainerCallback):
        def on_save(self, args, state, control, **kwargs):
            output_volume.commit()
            return control

    training_args = TrainingArguments(
        output_dir=str(out_dir / "checkpoints"),
        num_train_epochs=epochs,
        max_steps=max_steps,
        per_device_train_batch_size=1,
        per_device_eval_batch_size=1,
        gradient_accumulation_steps=grad_accum_steps,
        learning_rate=learning_rate,
        lr_scheduler_type="cosine",
        warmup_ratio=0.05,
        weight_decay=0.01,
        max_grad_norm=1.0,
        bf16=True,
        optim="paged_adamw_8bit",
        gradient_checkpointing=True,
        gradient_checkpointing_kwargs={"use_reentrant": False},
        logging_steps=10,
        eval_strategy="epoch",
        save_strategy="epoch",
        save_total_limit=3,
        seed=seed,
        report_to="none",
        remove_unused_columns=False,
    )

    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=_ListDataset(train_examples),
        eval_dataset=_ListDataset(val_examples),
        data_collator=collate_fn,
        callbacks=[_VolumeCommitCallback()],
    )
    train_result = trainer.train()
    eval_metrics = trainer.evaluate()

    final_adapter_dir = out_dir / "final_adapter"
    model.save_pretrained(str(final_adapter_dir))
    tokenizer.save_pretrained(str(final_adapter_dir))

    summary = {
        "run_name": run_name,
        "base_model": BASE_MODEL,
        "gpu": torch.cuda.get_device_name(0),
        "trainable_params": trainable_params,
        "all_params": all_params,
        "trainable_pct": round(trainable_params / max(all_params, 1) * 100.0, 4),
        "train_stats": train_stats,
        "val_stats": val_stats,
        "hyperparams": {
            "epochs": epochs,
            "max_steps": max_steps,
            "learning_rate": learning_rate,
            "grad_accum_steps": grad_accum_steps,
            "lora_r": lora_r,
            "lora_alpha": lora_alpha,
            "lora_dropout": lora_dropout,
            "max_seq_len": max_seq_len,
            "seed": seed,
        },
        "train_loss": float(train_result.training_loss),
        "global_step": int(train_result.global_step),
        "eval_metrics": {k: float(v) for k, v in eval_metrics.items() if isinstance(v, (int, float))},
        "elapsed_seconds": round(perf_counter() - started, 2),
        "final_adapter_volume_path": f"/outputs/{run_name}/final_adapter",
    }
    (out_dir / "training_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    output_volume.commit()
    return summary


@app.local_entrypoint()
def main(
    dataset_dir: str = "courses/ai-applications/experiments/cos-agent/data/qlora/v4/qwen35_9b_subset_5000_20261202",
    run_name: str = "qwen35-9b-v4-subset5000",
    epochs: float = 2.0,
    learning_rate: float = 1e-4,
    max_steps: int = -1,
    skip_upload: bool = False,
) -> None:
    local_root = Path(dataset_dir)
    remote_subdir = local_root.name

    if not skip_upload:
        train_paths, val_paths, _, _ = resolve_manifest_split_paths(local_root)
        files = [local_root / "manifest.json", *train_paths, *val_paths]
        with data_volume.batch_upload(force=True) as batch:
            for file_path in files:
                batch.put_file(str(file_path), f"/{remote_subdir}/{file_path.name}")

    summary = train_qlora.remote(
        run_name=run_name,
        dataset_subdir=remote_subdir,
        epochs=epochs,
        learning_rate=learning_rate,
        max_steps=max_steps,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
