"""LoRA / QLoRA fine-tuning script for a specialized ClaimAudit verifier & omission model.

Consumes the leak-free chat-format JSONL produced by:
    python eval/build_dataset.py --sources sec,arxiv,pubmed,tos,builtin --max-per-source 40 --export-sft

Supports Qwen2.5-3B/7B-Instruct, Llama-3.1-8B-Instruct, or any HuggingFace CausalLM.
Includes `--dry-run` to validate dataset formatting, splits, and balance without a GPU.

Usage:
    # 1. Validate dataset splits & token statistics on CPU (no GPU or torch needed)
    python training/finetune_lora.py --dataset eval/datasets/sft_train.jsonl --dry-run

    # 2. Train LoRA adapter on a single 16 GB GPU (install extras: pip install -e ".[train]")
    python training/finetune_lora.py \
        --dataset eval/datasets/sft_train.jsonl \
        --base-model Qwen/Qwen2.5-3B-Instruct \
        --output-dir training/outputs/claimaudit-qwen2.5-3b-lora \
        --epochs 3 \
        --load-in-4bit
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from typing import Any


def load_sft_splits(dataset_path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Load chat JSONL and partition strictly by doc-grouped `meta.split` (zero leakage)."""
    if not dataset_path.is_file():
        raise FileNotFoundError(
            f"SFT dataset not found: {dataset_path}\n"
            "Generate it first with:\n"
            "  python eval/build_dataset.py --sources sec,arxiv,pubmed,tos,builtin --max-per-source 25 --export-sft"
        )

    train_rows: list[dict[str, Any]] = []
    val_rows: list[dict[str, Any]] = []
    task_counts: Counter[str] = Counter()
    source_counts: Counter[str] = Counter()
    split_counts: Counter[str] = Counter()
    doc_ids_by_split: dict[str, set[str]] = {"train": set(), "val": set(), "test": set()}
    total_chars = 0

    for line_no, raw in enumerate(dataset_path.read_text(encoding="utf-8").splitlines(), start=1):
        s = raw.strip()
        if not s:
            continue
        row = json.loads(s)
        msgs = row.get("messages")
        if not isinstance(msgs, list) or len(msgs) != 3:
            raise ValueError(f"Line {line_no}: expected 3 chat messages (system/user/assistant).")
        roles = [m.get("role") for m in msgs]
        if roles != ["system", "user", "assistant"]:
            raise ValueError(f"Line {line_no}: unexpected roles {roles}.")
        # Verify assistant target is valid JSON
        json.loads(msgs[2]["content"])

        meta = row.get("meta") or {}
        split = str(meta.get("split") or "train")
        doc_id = str(meta.get("doc_id") or f"row_{line_no}")
        split_counts[split] += 1
        task_counts[str(meta.get("task_type") or "unknown")] += 1
        source_counts[str(meta.get("source") or "unknown")] += 1
        doc_ids_by_split.setdefault(split, set()).add(doc_id)
        total_chars += sum(len(str(m.get("content") or "")) for m in msgs)

        if split == "val":
            val_rows.append({"messages": msgs})
        elif split == "train":
            train_rows.append({"messages": msgs})
        # Held-out `test` split is NEVER fed into training!

    leak_tv = doc_ids_by_split["train"] & doc_ids_by_split["val"]
    leak_tt = doc_ids_by_split["train"] & doc_ids_by_split["test"]
    if leak_tv or leak_tt:
        raise RuntimeError(f"Document leakage detected across splits: tv={leak_tv}, tt={leak_tt}")

    n_total = sum(split_counts.values())
    stats = {
        "dataset": str(dataset_path),
        "total_examples": n_total,
        "train_examples": len(train_rows),
        "val_examples": len(val_rows),
        "held_out_test_examples": split_counts.get("test", 0),
        "approx_tokens_total": round(total_chars / 3.8),
        "by_task": dict(sorted(task_counts.items())),
        "by_source": dict(sorted(source_counts.items())),
        "unique_docs_by_split": {k: len(v) for k, v in doc_ids_by_split.items()},
        "doc_leakage": False,
    }
    return train_rows, val_rows, stats


def run_training(args: argparse.Namespace) -> None:
    train_rows, val_rows, stats = load_sft_splits(args.dataset)
    print(json.dumps(stats, indent=2, ensure_ascii=False))

    if args.dry_run:
        print("\n[dry-run] Dataset schema, JSON targets, and zero-leakage splits verified OK.")
        return

    if len(train_rows) < 10:
        print("Warning: fewer than 10 training examples — generate more with --max-per-source 40.", file=sys.stderr)

    try:
        import torch
        from datasets import Dataset
        from peft import LoraConfig
        from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
        from trl import SFTConfig, SFTTrainer
    except ImportError as exc:
        raise SystemExit(
            f"Missing training dependency ({exc}). Install with:\n"
            '  pip install -e ".[train]" bitsandbytes'
        ) from exc

    quant_config = None
    if args.load_in_4bit:
        quant_config = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16,
        )

    tokenizer = AutoTokenizer.from_pretrained(args.base_model, use_fast=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    model = AutoModelForCausalLM.from_pretrained(
        args.base_model,
        quantization_config=quant_config,
        device_map="auto",
        torch_dtype=torch.bfloat16 if torch.cuda.is_available() and torch.cuda.is_bf16_supported() else torch.float16,
    )

    lora_cfg = LoraConfig(
        r=args.lora_r,
        lora_alpha=args.lora_alpha,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=[
            "q_proj", "k_proj", "v_proj", "o_proj",
            "gate_proj", "up_proj", "down_proj",
        ],
    )

    train_ds = Dataset.from_list(train_rows)
    eval_ds = Dataset.from_list(val_rows) if val_rows else None

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "dataset_stats.json").write_text(
        json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    sft_cfg = SFTConfig(
        output_dir=str(out_dir),
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch_size,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr,
        lr_scheduler_type="cosine",
        warmup_ratio=0.06,
        logging_steps=10,
        save_strategy="epoch",
        eval_strategy="epoch" if eval_ds is not None else "no",
        max_seq_length=args.max_seq_len,
        bf16=torch.cuda.is_available() and torch.cuda.is_bf16_supported(),
        fp16=torch.cuda.is_available() and not torch.cuda.is_bf16_supported(),
        report_to="none",
        seed=args.seed,
    )

    trainer = SFTTrainer(
        model=model,
        processing_class=tokenizer,
        train_dataset=train_ds,
        eval_dataset=eval_ds,
        peft_config=lora_cfg,
        args=sft_cfg,
    )
    trainer.train()

    adapter_dir = out_dir / "lora_adapter"
    trainer.save_model(str(adapter_dir))
    tokenizer.save_pretrained(str(adapter_dir))
    print(f"\nSaved LoRA adapter -> {adapter_dir}")

    if args.merge_and_save:
        merged_dir = out_dir / "merged_hf"
        merged = trainer.model.merge_and_unload()
        merged.save_pretrained(str(merged_dir))
        tokenizer.save_pretrained(str(merged_dir))
        print(f"Saved merged HF checkpoint -> {merged_dir}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Fine-tune a small ClaimAudit verifier with LoRA/QLoRA.")
    parser.add_argument("--dataset", type=Path, default=Path("eval/datasets/sft_train.jsonl"))
    parser.add_argument("--base-model", default="Qwen/Qwen2.5-3B-Instruct")
    parser.add_argument("--output-dir", default="training/outputs/claimaudit-qwen2.5-3b-lora")
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--batch-size", type=int, default=2)
    parser.add_argument("--grad-accum", type=int, default=8)
    parser.add_argument("--lr", type=float, default=2e-4)
    parser.add_argument("--max-seq-len", type=int, default=2048)
    parser.add_argument("--lora-r", type=int, default=16)
    parser.add_argument("--lora-alpha", type=int, default=32)
    parser.add_argument("--load-in-4bit", action="store_true", help="Enable QLoRA 4-bit NF4 quantization")
    parser.add_argument("--merge-and-save", action="store_true", help="Also save merged HF weights")
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--dry-run", action="store_true", help="Validate JSONL schema & splits on CPU only")
    args = parser.parse_args()
    run_training(args)


if __name__ == "__main__":
    main()
