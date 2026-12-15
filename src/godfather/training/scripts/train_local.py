"""自有 SFT 训练脚本（后端 backend=local）。

被 `python -m godfather.training.scripts.train_local --config config.json` 调用。
特点：
- 只依赖 transformers + peft（trl 可选）；不依赖 LLaMA-Factory；
- 全程把进度以 JSONL 形式打到 stdout（{"event": "step", ...}），便于上层解析；
- 只在 assistant 回答上计算 loss（prompt 部分 label 置 -100）；
- 4bit（QLoRA）需要 CUDA 和 bitsandbytes。

注意：这是真实的训练脚本，不接受 mock。无法训练时以非零退出码结束并说明原因。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from array import array
from pathlib import Path
from typing import Any

PROMPT_TEMPLATE = "### 指令\n{prompt}\n\n### 回答\n{answer}"


def emit(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def log(message: str, level: str = "info", **extra: Any) -> None:
    emit({"event": "log", "level": level, "message": message, **extra})


def dtype_kwargs(dtype) -> dict:
    """兼容 transformers 4.x（torch_dtype）与 5.x（dtype）的参数名。"""
    import inspect

    from transformers import AutoModelForCausalLM

    try:
        accepted = set(inspect.signature(AutoModelForCausalLM.from_pretrained).parameters)
    except (TypeError, ValueError):
        accepted = set()
    if "dtype" in accepted:
        return {"dtype": dtype}
    return {"torch_dtype": dtype}


def encode_pair(tokenizer, prompt_text: str, answer_text: str, max_len: int) -> tuple[list[int], list[int], bool]:
    """只裁剪提示词左侧。无法容纳完整答案和至少一个条件 token 时返回空序列。"""
    if not answer_text.strip():
        return [], [], False
    answer_ids = list(tokenizer(answer_text, add_special_tokens=False)["input_ids"])
    if not answer_ids:
        return [], [], False
    eos_id = getattr(tokenizer, "eos_token_id", None)
    if isinstance(eos_id, int) and eos_id >= 0 and answer_ids[-1] != eos_id:
        answer_ids.append(eos_id)
    keep = max_len - len(answer_ids)
    if keep < 1:
        # 因果语言模型会平移标签。既不能去掉整个提示词，也不能教模型在半截答案后停止。
        return [], [], True
    prompt_ids = tokenizer(prompt_text, add_special_tokens=False)["input_ids"]
    if not prompt_ids:
        return [], [], False
    prompt_tail = list(prompt_ids[-keep:])
    return prompt_tail + answer_ids, [-100] * len(prompt_tail) + answer_ids, len(prompt_ids) > keep


def prepare_samples(tokenizer, records, max_len: int, review_limit: int, *, sections=False, limit=-1):
    """一次分词，缓存紧凑的 token 与标签起点。审核仅抽取有完整上下文的不同来源。"""
    samples = []
    candidates = {}
    empty = oversized = cropped = long_sections = 0
    for record in records:
        messages = {m["role"]: m["content"] for m in record["messages"]}
        system, user, answer = (messages.get(role, "") for role in ("system", "user", "assistant"))
        if getattr(tokenizer, "chat_template", None):
            prompt_text = tokenizer.apply_chat_template(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                tokenize=False, add_generation_prompt=True,
            )
        else:
            prompt = f"{system}\n\n{user}" if system else user
            prompt_text = PROMPT_TEMPLATE.format(prompt=prompt, answer="")

        ids, labels, truncated = encode_pair(tokenizer, prompt_text, answer, max_len)
        if sections and truncated:
            long_sections += 1
            continue
        if not ids:
            if truncated:
                oversized += 1
            else:
                empty += 1
            continue
        start = next(i for i, label in enumerate(labels) if label != -100)
        samples.append((array("I", ids), start))
        if truncated:
            cropped += 1
        elif review_limit:
            group = record.get("source_group_id") or record["id"]
            candidates.setdefault(group, (len(samples) - 1, record["id"], user, answer))
        if limit > 0 and len(samples) >= limit:
            break

    pool = list(candidates.values())
    count = min(len(pool), review_limit)
    review = [pool[i * len(pool) // count] for i in range(count)]
    stats = {
        "samples": len(samples), "truncated_samples": cropped, "skipped_samples": empty + oversized + long_sections,
        "dropped_empty_answer_samples": empty, "dropped_oversized_answer_samples": oversized,
    }
    if sections:
        stats["oversized_sections"] = long_sections
    return samples, review, stats


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    args = parser.parse_args()

    config_path = Path(args.config)
    config = json.loads(config_path.read_text(encoding="utf-8"))
    dataset_dir = Path(config["dataset_dir"])
    output_dir = Path(config["output_dir"])
    output_dir.mkdir(parents=True, exist_ok=True)

    log("开始导入训练依赖")
    try:
        import torch
        from torch.utils.data import Dataset as TorchDataset
        from transformers import (
            AutoModelForCausalLM,
            AutoTokenizer,
            Trainer,
            TrainingArguments,
            set_seed,
        )
    except Exception as exc:
        log(f"依赖缺失：{type(exc).__name__}: {exc}", level="error")
        emit({"event": "fatal", "message": f"缺少训练依赖：{exc}"})
        return 2

    base_model = config.get("base_model") or ""
    if not base_model:
        log("未指定 base_model", level="error")
        emit({"event": "fatal", "message": "未指定 base_model"})
        return 2
    if not Path(base_model).exists():
        log(f"基座模型目录不存在：{base_model}", level="error")
        emit({"event": "fatal", "message": f"基座模型不存在：{base_model}"})
        return 2

    device_request = config.get("device", "auto")
    if device_request == "auto":
        device = "cuda" if torch.cuda.is_available() else "cpu"
    else:
        device = device_request
    if device == "cuda" and not torch.cuda.is_available():
        emit({"event": "fatal", "message": "CUDA 不可用，请检查当前 Python 环境中的 PyTorch"})
        return 2
    log(f"计算设备：{device}（torch {torch.__version__}）")

    # ---- 4bit / QLoRA 判定 ----
    use_4bit = bool(config.get("load_in_4bit"))
    quant_mode = "none"
    if use_4bit:
        if device != "cuda" or not config.get("use_lora", True):
            emit({"event": "fatal", "message": "4bit 训练需要 CUDA 和 LoRA，CPU 试跑请关闭 4bit"})
            return 2
        try:
            from bitsandbytes.cextension import lib

            if not getattr(lib, "compiled_with_cuda", False):
                raise RuntimeError("bitsandbytes 的 CUDA 库未加载")
        except Exception as exc:
            emit({"event": "fatal", "message": f"bitsandbytes 不可用：{exc}"})
            return 2
        quant_mode = "nf4"

    # ---- 分词器 ----
    tokenizer = AutoTokenizer.from_pretrained(
        base_model,
        revision=config.get("tokenizer_revision") or None,
        trust_remote_code=False,
    )
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    tokenizer.padding_side = "right"

    has_chat_template = bool(getattr(tokenizer, "chat_template", None))
    log(f"分词器就绪：vocab={len(tokenizer)}，chat_template={'有' if has_chat_template else '无'}")

    # ---- 数据 ----
    train_file = dataset_dir / f"{config.get('train_split', 'train')}.jsonl"
    max_len = int(config.get("max_seq_length", 2048))
    review_limit = int((config.get("extra") or {}).get("review_samples", 0))
    with train_file.open(encoding="utf-8") as stream:
        records = (json.loads(line) for line in stream if line.strip())
        samples, reviews, stats = prepare_samples(
            tokenizer, records, max_len, review_limit, sections=(config.get("extra") or {}).get("paired_sections"),
            limit=config.get("max_train_samples", -1),
        )
    log(
        f"分词预检：可用 {len(samples)} 条，提示词裁剪 {stats['truncated_samples']} 条，"
        f"跳过空样本 {stats['dropped_empty_answer_samples']} 条，答案过长 {stats['dropped_oversized_answer_samples']} 条，"
        f"超长章节 {stats.get('oversized_sections', 0)} 条",
        level="warning" if stats["skipped_samples"] or stats["truncated_samples"] else "info",
    )
    if not samples:
        msg = "没有可用的训练样本，请检查输入和答案是否为空。"
        if stats["dropped_oversized_answer_samples"] or stats.get("oversized_sections"):
            msg = f"没有可用样本。完整答案和提示词无法放入 {max_len} 个 token，请增大最大序列长度或拆分材料。"
        emit({"event": "fatal", "message": msg})
        return 3

    class SFTDataset(TorchDataset):
        def __len__(self) -> int:
            return len(samples)

        def __getitem__(self, index: int) -> dict:
            tokens, start = samples[index]
            ids = tokens.tolist()
            return {"input_ids": ids, "labels": [-100] * start + ids[start:]}

    def collate(features: list[dict]) -> dict:
        max_length = max(len(f["input_ids"]) for f in features)
        pad_id = tokenizer.pad_token_id or 0
        input_ids, labels, attention = [], [], []
        for feature in features:
            length = len(feature["input_ids"])
            padding = max_length - length
            input_ids.append(feature["input_ids"] + [pad_id] * padding)
            labels.append(feature["labels"] + [-100] * padding)
            attention.append([1] * length + [0] * padding)
        return {
            "input_ids": torch.tensor(input_ids, dtype=torch.long),
            "labels": torch.tensor(labels, dtype=torch.long),
            "attention_mask": torch.tensor(attention, dtype=torch.long),
        }

    dataset = SFTDataset()

    # Trainer 初始化时才设置随机种子会错过 LoRA 权重初始化。
    set_seed(int(config.get("seed", 42)))

    # ---- 模型 ----
    load_kwargs: dict[str, Any] = {
        "trust_remote_code": False, "low_cpu_mem_usage": True, "use_safetensors": True,
    }
    model_dtype = torch.float32
    if device == "cuda":
        model_dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
    if config.get("base_revision"):
        load_kwargs["revision"] = config["base_revision"]
    if quant_mode == "nf4":
        from transformers import BitsAndBytesConfig

        load_kwargs["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_compute_dtype=model_dtype,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
        )
        load_kwargs["device_map"] = {"": 0}
    else:
        load_kwargs.update(dtype_kwargs(model_dtype))

    log(f"加载基座模型：{base_model}")
    model = AutoModelForCausalLM.from_pretrained(base_model, **load_kwargs)
    model.config.use_cache = False

    gradient_checkpointing = bool(config.get("gradient_checkpointing", True))
    checkpointing_options = {"use_reentrant": False}
    used_lora = False
    if config.get("use_lora", True):
        try:
            from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training

            if quant_mode == "nf4":
                model = prepare_model_for_kbit_training(
                    model,
                    use_gradient_checkpointing=gradient_checkpointing,
                    gradient_checkpointing_kwargs=checkpointing_options,
                )
            lora_config = LoraConfig(
                r=int(config.get("lora_rank", 16)),
                lora_alpha=int(config.get("lora_alpha", 32)),
                lora_dropout=float(config.get("lora_dropout", 0.05)),
                target_modules=list(config.get("target_modules") or ["q_proj", "v_proj"]),
                bias="none",
                task_type="CAUSAL_LM",
            )
            model = get_peft_model(model, lora_config)
            model.print_trainable_parameters()
            used_lora = True
        except Exception as exc:
            emit({"event": "fatal", "message": f"无法初始化 LoRA：{exc}"})
            return 2

    if device == "cpu":
        model.to("cpu")

    # ---- 训练参数 ----
    # transformers 4.x 与 5.x 的 TrainingArguments 参数有差异（例如 5.x 去掉了 warmup_ratio），
    # 这里按实际签名过滤，并做已知的重命名，保证两种版本都能跑。
    import inspect

    desired = {
        "output_dir": str(output_dir),
        "per_device_train_batch_size": int(config.get("per_device_train_batch_size", 1)),
        "gradient_accumulation_steps": int(config.get("gradient_accumulation_steps", 16)),
        "learning_rate": float(config.get("learning_rate", 2e-4)),
        "num_train_epochs": float(config.get("num_train_epochs", 3)),
        "weight_decay": float(config.get("weight_decay", 0.0)),
        "lr_scheduler_type": config.get("lr_scheduler_type", "cosine"),
        "logging_steps": int(config.get("logging_steps", 5)),
        "logging_first_step": True,
        "logging_nan_inf_filter": False,
        "save_steps": int(config.get("save_steps", 100)),
        "save_total_limit": 2,
        "max_steps": int(config.get("max_steps", -1)),
        "seed": int(config.get("seed", 42)),
        "bf16": False,
        "fp16": False,
        "use_cpu": device == "cpu",
        "gradient_checkpointing": gradient_checkpointing,
        "gradient_checkpointing_kwargs": checkpointing_options,
        "report_to": [],
        "optim": config.get("optim") or "adamw_torch",
        "remove_unused_columns": False,
        "dataloader_num_workers": 0,
    }
    warmup_ratio = float(config.get("warmup_ratio", 0.05))
    accepted = set(inspect.signature(TrainingArguments.__init__).parameters)
    if "warmup_ratio" in accepted:
        desired["warmup_ratio"] = warmup_ratio
    elif "warmup_steps" in accepted:
        # 用总步数换算成 warmup_steps
        steps_per_epoch = max(
            1,
            math.ceil(
                len(dataset)
                / max(
                    1,
                    int(desired["per_device_train_batch_size"]) * int(desired["gradient_accumulation_steps"]),
                )
            ),
        )
        total_steps = int(desired["max_steps"]) if int(desired["max_steps"]) > 0 else steps_per_epoch * max(
            1, int(desired["num_train_epochs"])
        )
        desired["warmup_steps"] = max(0, int(round(warmup_ratio * total_steps)))
        log(f"transformers 版本不提供 warmup_ratio，已换算为 warmup_steps={desired['warmup_steps']}")
    # bitsandbytes 优化器在 CPU 或未安装 bitsandbytes 时不可用：降级并如实说明
    bnb_optimizers = {"paged_adamw_8bit", "paged_adamw_32bit", "adamw_bnb_8bit", "adamw_bnb_32bit"}
    if desired.get("optim") in bnb_optimizers:
        bnb_available = False
        if device == "cuda":
            try:
                import bitsandbytes  # noqa: F401  （只探测是否可用）

                bnb_available = True
            except Exception:
                bnb_available = False
        if not bnb_available:
            desired["optim"] = "adamw_torch"
            log(
                f"优化器 {config.get('optim')} 需要 bitsandbytes（当前设备 {device}），已降级为 adamw_torch",
                level="warning",
            )

    dropped = sorted(set(desired) - accepted)
    if dropped:
        log(f"当前 transformers 不支持以下参数，已忽略：{', '.join(dropped)}")
    training_args = TrainingArguments(**{k: v for k, v in desired.items() if k in accepted})

    class LoggingTrainer(Trainer):
        def log(self, logs: dict, *a, **kw):
            for metric in ("loss", "train_loss", "grad_norm"):
                value = logs.get(metric)
                if value is not None and not math.isfinite(value):
                    raise ValueError(f"{metric} 为非有限值，训练已终止")
            super().log(logs, *a, **kw)
            payload = {"event": "step", **{k: v for k, v in logs.items() if isinstance(v, (int, float))}}
            payload["step"] = int(self.state.global_step)
            payload["total_steps"] = int(self.state.max_steps)
            epoch = float(logs.get("epoch") or 0.0)
            payload["epoch"] = round(epoch, 4)
            emit(payload)

    trainer = LoggingTrainer(
        model=model,
        args=training_args,
        train_dataset=dataset,
        data_collator=collate,
    )

    started = time.time()
    try:
        result = trainer.train()
    except Exception as exc:
        log(f"训练失败：{type(exc).__name__}: {exc}", level="error")
        emit({"event": "fatal", "message": f"{type(exc).__name__}: {exc}"})
        return 4
    duration = time.time() - started

    peak_memory = torch.cuda.max_memory_allocated() if device == "cuda" else None

    # ---- 保存适配器 ----
    adapter_dir = output_dir / "adapter"
    try:
        if used_lora:
            model.save_pretrained(str(adapter_dir))
        else:
            trainer.save_model(str(adapter_dir))
    except Exception as exc:
        log(f"保存模型失败：{exc}", level="error")
        emit({"event": "fatal", "message": f"保存模型失败：{exc}"})
        return 5
    tokenizer.save_pretrained(str(adapter_dir))

    if review_limit:
        model.eval()
        model.config.use_cache = True
        with (output_dir / "review_predictions.jsonl").open("w", encoding="utf-8") as review_file:
            for index, example_id, user, answer in reviews:
                review = {"id": example_id, "input": user, "reference": answer}
                try:
                    tokens, start = samples[index]
                    device_for_input = model.get_input_embeddings().weight.device
                    prompt = torch.tensor([tokens[:start].tolist()], dtype=torch.long, device=device_for_input)
                    context = getattr(model.config, "max_position_embeddings", None) or max_len
                    answer_length = len(tokens) - start
                    budget = min(max(384, answer_length + 64), context - start)
                    if budget < answer_length:
                        raise ValueError("审核样本超出模型上下文长度，请拆分材料后重试")
                    with torch.inference_mode():
                        output = model.generate(
                            input_ids=prompt, attention_mask=torch.ones_like(prompt),
                            max_new_tokens=budget, do_sample=False, pad_token_id=tokenizer.pad_token_id,
                        )
                    review["prediction"] = tokenizer.decode(output[0, start:], skip_special_tokens=True)
                except (ValueError, RuntimeError) as exc:
                    review["error"] = str(exc)
                    log(f"审核预测失败：{exc}", level="warning")
                review_file.write(json.dumps(review, ensure_ascii=False) + "\n")

    metrics = {
        "train_loss": float(getattr(result, "training_loss", 0.0) or 0.0),
        **stats,
        "global_step": int(trainer.state.global_step),
        "epochs": float(trainer.state.epoch or 0.0),
        "duration_seconds": round(duration, 2),
        "peak_cuda_allocated_bytes": peak_memory,
        "device": device,
        "quantization": quant_mode,
        "used_lora": used_lora,
        # 产物类型：LoRA 适配器或完整模型。
        "artifact_type": "adapter" if used_lora else "full",
        "max_seq_length": max_len,
        "seed": int(config.get("seed", 42)),
        "base_model": base_model,
        # **prompt 格式**：导出成 Ollama 模型时必须用同一个格式，
        # 否则推理时提示词与训练时不一样，模型表现会莫名其妙地差。
        # 有 chat_template = 用分词器自带的（GGUF 里也会带上）；
        # 没有 = 用 PROMPT_TEMPLATE（导出时要生成对应的 Ollama 模板）。
        "prompt_format": "chat_template" if has_chat_template else "instruct",
        "has_chat_template": bool(has_chat_template),
    }
    (output_dir / "train_metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    log(f"训练完成：{metrics}")
    emit({"event": "done", "metrics": metrics, "adapter_dir": str(adapter_dir)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
