# Fine-Tuning a Dedicated Small Verifier Model (LoRA / QLoRA)

Train an open-weights 3B–7B verifier model (`Qwen2.5-3B/7B-Instruct` or `Llama-3.1-8B-Instruct`) exclusively on **compliant public documents** (zero user uploads!) and drop it straight into ClaimAudit's **100% offline Ollama stack**.

---

## Step 1: Scale Up the Public Synthetic Dataset (Zero User Data)

`eval/build_dataset.py` fetches **SEC EDGAR** (20+ companies, multiple 10-K/10-Q filings), **arXiv** PDFs, **PubMed** RCT abstracts, **U.S. HUD-90105a** government lease & public Terms of Service, plus optional `--local-dir` public files.

It partitions examples strictly by `doc_id` (`70% train / 15% val / 15% test` — zero document leakage) and emits both **claim verification** and **omission detection** chat pairs into `eval/datasets/sft_train.jsonl`.

```bash
# Quick (~200–350 examples)
python eval/build_dataset.py --sources sec,arxiv,pubmed,tos,builtin --max-per-source 5 --export-sft

# Large fine-tuning run (~3,000–8,000+ examples)
python eval/build_dataset.py --sources sec,arxiv,pubmed,tos,builtin --max-per-source 60 --max-pages 10 --export-sft
```

Validate splits, JSON targets, and zero document leakage on CPU first:

```bash
python training/finetune_lora.py --dataset eval/datasets/sft_train.jsonl --dry-run
```

---

## Step 2: Run QLoRA Fine-Tuning (Single 16 GB GPU / Colab T4 / A10G)

```bash
pip install -e ".[train]" bitsandbytes

python training/finetune_lora.py \
  --dataset eval/datasets/sft_train.jsonl \
  --base-model Qwen/Qwen2.5-3B-Instruct \
  --output-dir training/outputs/claimaudit-qwen2.5-3b-lora \
  --epochs 3 \
  --load-in-4bit \
  --merge-and-save
```

---

## Step 3: Deploy Locally in Ollama (Zero API Cost, 100% Air-Gapped)

Convert `merged_hf/` to GGUF (via `llama.cpp`), register with `Modelfile.template`, and launch ClaimAudit offline:

```bash
ollama create claimaudit-verifier -f training/Modelfile.template

# macOS / Linux
./scripts/start-local-private.sh claimaudit-verifier

# Windows PowerShell
.\scripts\start-local-private.ps1 -Model claimaudit-verifier
```

Then benchmark end-to-end against the deterministic baseline:

```bash
LLM_BASE_URL=http://127.0.0.1:11434/v1 LLM_API_KEY=ollama LLM_MODEL=claimaudit-verifier python eval/run_benchmark.py --live
```
