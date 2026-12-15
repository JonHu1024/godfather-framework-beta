"""固定版本的学生基座。文件逐个校验后原子安装，训练时无需联网。"""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import httpx

STUDENT = "qwen2.5:1.5b"
REPO = "Qwen/Qwen2.5-1.5B-Instruct"
REVISION = "989aa7980e4cf806f80c7fef2b1adb7bc71aa306"
# HF 小文件使用 Git blob ID，大权重使用 LFS SHA-256。
FILES = {
    "LICENSE": (11343, "6634c8cc3133b3848ec74b9f275acaaa1ea618ab"),
    "config.json": (660, "f81ead14ab072d65a07817f83a3ee0e5a1890d10"),
    "generation_config.json": (242, "dfc11073787daf1b0f9c0f1499487ab5f4c93738"),
    "merges.txt": (1671839, "20024bfe7c83998e9aeaf98a0cd6a2ce6306c2f0"),
    "tokenizer.json": (7031645, "443909a61d429dff23010e5bddd28ff530edda00"),
    "tokenizer_config.json": (7305, "07bfe0640cb5a0037f9322287fbfc682806cf672"),
    "vocab.json": (2776833, "4783fe10ac3adce15ac8f358ef5462739852c569"),
    "model.safetensors": (3087467144, "dd924a11b4c220f385b51ffa522daea7c9f3d850e31b162bb5661df483c6d3ee"),
}


def directory(settings) -> Path:
    return settings.data_dir / "models" / REPO.split("/")[-1] / REVISION[:12]


def _present(path: Path, size: int) -> bool:
    return path.is_file() and path.stat().st_size == size


def ready(settings) -> bool:
    root = directory(settings)
    return all(_present(root / name, size) for name, (size, _) in FILES.items())


def _digest(size: int, expected: str):
    return hashlib.sha256() if len(expected) == 64 else hashlib.sha1(f"blob {size}\0".encode())


CHUNK = 32 << 20


def _download_weights(client, dest, size, expected, progress):
    """分段重试并记录已完成范围。完整 SHA-256 通过后才替换目标。"""
    partial = dest.with_suffix(".part")
    journal = dest.with_suffix(".ranges")
    url = f"https://huggingface.co/{REPO}/resolve/{REVISION}/{dest.name}?download=true"
    offsets = range(0, size, CHUNK)
    finished = set()
    if partial.exists() and journal.exists():
        finished = {int(s) for s in journal.read_text().splitlines() if s.isdecimal()} & set(offsets)
    else:
        journal.write_text("")
        partial.write_bytes(b"")
    completed = sum(min(CHUNK, size - start) for start in finished)
    if shutil.disk_usage(dest.parent).free < size - partial.stat().st_size:
        raise RuntimeError("训练目录剩余空间不足")

    def fetch(start):
        stop = min(start + CHUNK, size)
        span = f"{start}-{stop - 1}"
        for attempt in range(6):
            try:
                with client.stream("GET", url, headers={"Range": f"bytes={span}"}) as r:
                    r.raise_for_status()
                    if r.status_code != 206 or r.headers.get("content-range") != f"bytes {span}/{size}":
                        raise ValueError("下载服务未返回请求的文件范围，请检查代理设置")
                    with partial.open("r+b") as out:
                        out.seek(start)
                        for data in r.iter_bytes(1 << 20):
                            if out.tell() + len(data) > stop:
                                raise ValueError("下载范围超长")
                            out.write(data)
                        if out.tell() != stop:
                            raise httpx.ReadError("分段下载中断")
                return start
            except httpx.HTTPError:
                if attempt == 5:
                    raise
                time.sleep(2 ** attempt)

    with ThreadPoolExecutor(max_workers=6) as pool:
        tasks = [pool.submit(fetch, start) for start in offsets if start not in finished]
        try:
            for task in as_completed(tasks):
                start = task.result()
                with journal.open("a") as log:
                    log.write(f"{start}\n")
                completed += min(CHUNK, size - start)
                progress(completed)
        finally:
            for task in tasks:
                task.cancel()
    digest = hashlib.sha256()
    with partial.open("rb") as fh:
        for chunk in iter(lambda: fh.read(4 << 20), b""):
            digest.update(chunk)
    if digest.hexdigest() != expected:
        partial.unlink()
        journal.unlink()
        raise ValueError("学生权重 SHA-256 校验失败，请重新准备")
    os.replace(partial, dest)
    journal.unlink(missing_ok=True)


def install(settings, progress=None) -> dict:
    root = directory(settings)
    root.mkdir(parents=True, exist_ok=True)
    total = sum(size for size, _ in FILES.values())
    done = 0
    with httpx.Client(follow_redirects=True, timeout=90) as client:
        for name, (size, expected) in FILES.items():
            dest = root / name
            if _present(dest, size):
                digest = _digest(size, expected)
                with dest.open("rb") as existing:
                    for chunk in iter(lambda: existing.read(4 << 20), b""):
                        digest.update(chunk)
                if digest.hexdigest() == expected:
                    done += size
                    continue
            if size >= CHUNK and len(expected) == 64:
                def report(n, base=done, filename=name):
                    if progress:
                        progress(base + n, total, filename)

                _download_weights(client, dest, size, expected, report)
                done += size
                continue
            if shutil.disk_usage(root).free < size:
                raise RuntimeError(f"磁盘空间不足，下载 {name} 需要 {size} 字节")
            digest = _digest(size, expected)
            with tempfile.NamedTemporaryFile(dir=root, suffix=".part", delete=False) as tmp:
                path = Path(tmp.name)
            try:
                with client.stream("GET", f"https://huggingface.co/{REPO}/resolve/{REVISION}/{name}") as r:
                    r.raise_for_status()
                    with path.open("wb") as out:
                        for chunk in r.iter_bytes(4 << 20):
                            out.write(chunk)
                            digest.update(chunk)
                            if out.tell() > size:
                                raise ValueError(f"{name} 超出预期大小")
                            if progress:
                                progress(done + out.tell(), total, name)
                if not _present(path, size) or digest.hexdigest() != expected:
                    raise ValueError(f"{name} 校验失败，请重新下载")
                os.replace(path, dest)
            finally:
                path.unlink(missing_ok=True)
            done += size
    if progress:
        progress(total, total, "校验完成")
    return {"base_model": str(root), "student": STUDENT, "revision": REVISION}
