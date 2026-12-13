"""训练后端实现。

- `local`：自有 PEFT/transformers 训练脚本（backend=local）。
- `llamafactory`：LLaMA-Factory CLI 适配器（backend=llamafactory）。

两者都只负责"给出可执行命令 + 解析日志"，实际执行由 runner 统一处理，
这样取消、超时、资源锁、日志落库的行为完全一致。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

from .base import BackendCapabilities, PreflightCheck, TrainingBackend, TrainingConfig

STEP_RE = re.compile(r"^\{.*\}$")


class LocalBackend(TrainingBackend):
    """自有训练脚本（transformers + peft）。"""

    name = "local"
    description = "自有 SFT 脚本（transformers + PEFT，可用 QLoRA；CPU 也能跑）"

    def capabilities(self) -> BackendCapabilities:
        executable = TrainingBackend.python_executable()
        versions = {}
        for module in ("torch", "transformers", "peft"):
            try:
                imported = __import__(module)
                versions[module] = getattr(imported, "__version__", "unknown")
            except Exception:
                versions[module] = ""
        device = "cpu"
        if versions.get("torch"):
            try:
                import torch

                device = "cuda" if torch.cuda.is_available() else "cpu"
            except Exception:
                device = "cpu"
        available = bool(versions.get("torch") and versions.get("transformers"))
        return BackendCapabilities(
            name=self.name,
            available=available,
            description=self.description,
            supports_qlora=True,
            supports_resume=False,
            device=device,
            executable=executable,
            version=f"torch {versions.get('torch', '?')} / transformers {versions.get('transformers', '?')} / peft {versions.get('peft', '?')}",
            notes=(
                "未检测到 CUDA。可关闭 4bit 后执行 CPU 试跑。"
                if device == "cpu"
                else "检测到 CUDA。提交前请检查 4bit 依赖与基座文件。"
            ),
        )

    def preflight(self, config: TrainingConfig) -> list[PreflightCheck]:
        checks: list[PreflightCheck] = []
        required = ["torch", "transformers", "accelerate"]
        if config.use_lora:
            required.append("peft")
        dependencies = {}
        for name in required:
            try:
                dependencies[name] = __import__(name)
            except Exception as exc:
                checks.append(PreflightCheck(
                    f"训练依赖 {name}", False, f"{exc}。请按 README 安装训练环境。",
                    code=f"dependency.{name}",
                ))
        if len(dependencies) == len(required):
            versions = " / ".join(f"{name} {getattr(module, '__version__', '?')}" for name, module in dependencies.items())
            checks.append(PreflightCheck("训练依赖", True, versions, code="dependencies"))

        base = Path(config.base_model) if config.base_model else None
        if base is None or not base.is_dir():
            checks.append(PreflightCheck(
                "基座模型", False, f"目录不存在：{config.base_model or '（未指定）'}", code="base_model",
            ))
        else:
            has_model = (base / "config.json").is_file() and any(base.glob("*.safetensors"))
            checks.append(PreflightCheck(
                "基座模型", has_model,
                str(base) if has_model else "目录须包含 config.json 与 safetensors 权重。",
                code="base_model",
            ))

        torch = dependencies.get("torch")
        cuda_available = torch is not None and torch.cuda.is_available()
        wants_cuda = config.device == "cuda" or config.load_in_4bit
        uses_cuda = cuda_available and config.device != "cpu"
        checks.append(PreflightCheck(
            "训练设备", not wants_cuda or uses_cuda,
            torch.cuda.get_device_name(0) if uses_cuda else (
                "4bit 或显式 CUDA 需要可用的 NVIDIA CUDA。请安装与显卡兼容的 PyTorch，CPU 试跑需关闭 4bit。"
                if wants_cuda else "CPU"
            ),
            code="device",
        ))
        if config.load_in_4bit and not config.use_lora:
            checks.append(PreflightCheck("4bit 与 LoRA", False, "4bit 训练需要启用 LoRA。", code="qlora.lora"))
        if config.load_in_4bit and uses_cuda:
            try:
                from bitsandbytes.cextension import lib

                if not getattr(lib, "compiled_with_cuda", False):
                    raise RuntimeError("bitsandbytes 的 CUDA 库未加载")
            except Exception as exc:
                checks.append(PreflightCheck(
                    "4bit 依赖", False, f"{exc}。请安装匹配的 bitsandbytes。", code="qlora.bitsandbytes",
                ))
            else:
                checks.append(PreflightCheck("4bit 依赖", True, code="qlora.bitsandbytes"))
        return checks

    def build_command(
        self,
        config: TrainingConfig,
        *,
        dataset_dir: Path,
        output_dir: Path,
        config_path: Path,
    ) -> list[str]:
        self.write_backend_config(config, config_path, dataset_dir, output_dir)
        return [
            TrainingBackend.python_executable(),
            "-m",
            "godfather.training.scripts.train_local",
            "--config",
            str(config_path),
        ]

    def parse_log_line(self, line: str) -> dict | None:
        line = line.strip()
        if not line.startswith("{"):
            return None
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            return None
        event = payload.get("event")
        if event == "step":
            message = f"step {payload.get('step')}"
            # Trainer 最后一条记录包含整轮平均损失，不能当作最后一步的损失。
            for key in ("loss", "train_loss"):
                if payload.get(key) is not None:
                    message += f" {key}={payload[key]}"
            return {"level": "info", "message": message, "metrics": payload}
        if event == "log":
            return {"level": payload.get("level", "info"), "message": payload.get("message", "")}
        if event == "fatal":
            return {"level": "error", "message": payload.get("message", "训练失败")}
        if event == "done":
            return {"level": "info", "message": "训练完成", "metrics": payload.get("metrics", {})}
        return None


class LlamaFactoryBackend(TrainingBackend):
    """LLaMA-Factory CLI 适配器（设计文档指定的优先实现）。"""

    name = "llamafactory"
    description = "LLaMA-Factory CLI（SFT + LoRA/QLoRA，多种训练流程）"

    def _executable(self) -> str:
        found = shutil.which("llamafactory-cli") or shutil.which("llamafactory")
        return found or ""

    def capabilities(self) -> BackendCapabilities:
        executable = self._executable()
        version = ""
        if executable:
            try:
                proc = subprocess.run(
                    [executable, "version"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=30,
                    check=False,
                )
                version = (proc.stdout or proc.stderr or "").strip().splitlines()[-1] if (proc.stdout or proc.stderr) else ""
            except Exception:
                version = ""
        return BackendCapabilities(
            name=self.name,
            available=bool(executable),
            description=self.description,
            supports_qlora=True,
            supports_resume=False,
            device="external",
            executable=executable,
            version=version,
            notes="需要先安装 LLaMA-Factory（pip install llamafactory）",
        )

    def preflight(self, config: TrainingConfig) -> list[PreflightCheck]:
        caps = self.capabilities()
        checks = [
            PreflightCheck(
                name="llamafactory-cli",
                ok=caps.available,
                detail=caps.executable or "未找到（pip install llamafactory）",
            )
        ]
        base = Path(config.base_model) if config.base_model else None
        checks.append(
            PreflightCheck(
                name="基座模型",
                ok=bool(base and base.exists()),
                detail=str(base) if base else "(未指定)",
            )
        )
        return checks

    def write_backend_config(self, config: TrainingConfig, config_path: Path, dataset_dir: Path, output_dir: Path) -> None:
        import yaml

        train_split = config.train_split
        payload = {
            "model_name_or_path": config.base_model,
            "stage": "sft",
            "do_train": True,
            "finetuning_type": "lora" if config.use_lora else "full",
            "dataset": f"godfather_{train_split}",
            "dataset_dir": str(dataset_dir),
            "template": config.chat_template or "qwen",
            "cutoff_len": config.max_seq_length,
            "overwrite_cache": True,
            "preprocessing_num_workers": 4,
            "output_dir": str(output_dir / "adapter"),
            "logging_steps": config.logging_steps,
            "save_steps": config.save_steps,
            "plot_loss": True,
            "overwrite_output_dir": True,
            "per_device_train_batch_size": config.per_device_train_batch_size,
            "gradient_accumulation_steps": config.gradient_accumulation_steps,
            "learning_rate": config.learning_rate,
            "num_train_epochs": config.num_train_epochs,
            "max_steps": config.max_steps,
            "warmup_ratio": config.warmup_ratio,
            "lr_scheduler_type": config.lr_scheduler_type,
            "weight_decay": config.weight_decay,
            "seed": config.seed,
            "bf16": False,
            "fp16": False,
            "report_to": "none",
            "trust_remote_code": False,
        }
        if config.use_lora:
            payload.update(
                {
                    "lora_rank": config.lora_rank,
                    "lora_alpha": config.lora_alpha,
                    "lora_dropout": config.lora_dropout,
                    "lora_target": "all",
                }
            )
        if config.load_in_4bit:
            payload["quantization_bit"] = 4
        if config.base_revision:
            payload["model_revision"] = config.base_revision
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(yaml.safe_dump(payload, allow_unicode=True, sort_keys=False), encoding="utf-8")

    def build_command(
        self,
        config: TrainingConfig,
        *,
        dataset_dir: Path,
        output_dir: Path,
        config_path: Path,
    ) -> list[str]:
        config_path = config_path.with_suffix(".yaml")
        self.write_backend_config(config, config_path, dataset_dir, output_dir)
        executable = self._executable()
        if not executable:
            raise RuntimeError("未找到 llamafactory-cli")
        return [executable, "train", str(config_path)]

    def parse_log_line(self, line: str) -> dict | None:
        stripped = line.strip()
        if "'loss':" in stripped or "'loss': " in stripped:
            return {"level": "info", "message": stripped[:300]}
        if stripped.startswith("{'loss'") or stripped.startswith('{"loss"'):
            return {"level": "info", "message": stripped[:300]}
        return None


BACKENDS: dict[str, TrainingBackend] = {
    LocalBackend.name: LocalBackend(),
    LlamaFactoryBackend.name: LlamaFactoryBackend(),
}


def register_backend(backend: TrainingBackend):
    """动态注册训练后端，返回 Cordis 兼容注销闭包。"""
    BACKENDS[backend.name] = backend

    def _unregister() -> None:
        if BACKENDS.get(backend.name) is backend:
            BACKENDS.pop(backend.name, None)

    return _unregister


def get_backend(name: str) -> TrainingBackend:
    if name not in BACKENDS:
        raise KeyError(f"未知训练后端：{name}（可用：{', '.join(BACKENDS)}）")
    return BACKENDS[name]


def list_backends() -> list[dict]:
    return [backend.capabilities().to_dict() for backend in BACKENDS.values()]
