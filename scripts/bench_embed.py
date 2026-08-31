"""嵌入模型选型基准：实测候选模型在本机 CPU 上的编码速度（计划第 2 节约定
bge-m3 >50ms/块 则降级 bge-small-zh-v1.5）。

用法:
    python scripts/bench_embed.py [模型名 ...]     # 默认两个候选都测
"""
import resource
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from wmyblog_rag.chunk import build_chunks  # noqa: E402


def bench(model_name: str, texts: list[str], batch: int = 8) -> None:
    from sentence_transformers import SentenceTransformer

    t0 = time.perf_counter()
    model = SentenceTransformer(model_name)          # 含下载/加载
    load_s = time.perf_counter() - t0

    # 预热（首次推理含图编译等一次性开销）
    model.encode(texts[:batch], normalize_embeddings=True)

    t1 = time.perf_counter()
    n = 0
    for i in range(0, len(texts), batch):
        model.encode(texts[i:i + batch], normalize_embeddings=True)
        n += len(texts[i:i + batch])
    enc_s = time.perf_counter() - t1

    dim = model.get_sentence_embedding_dimension()
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024  # MiB
    print(f"[{model_name}] 加载 {load_s:.0f}s | 维度 {dim} | "
          f"{n} 块 {enc_s:.1f}s = {enc_s / n * 1000:.0f}ms/块 | "
          f"峰值RSS {rss:.0f}MiB", flush=True)


def main() -> int:
    models = sys.argv[1:] or ["BAAI/bge-small-zh-v1.5", "BAAI/bge-m3"]
    chunks, _ = build_chunks()
    texts = [c["text"] for c in chunks[:128]]        # 抽前 128 块（真实分布）
    print(f"基准样本: {len(texts)} 块，"
          f"平均长度 {sum(map(len, texts)) // len(texts)} 字符", flush=True)
    for m in models:
        bench(m, texts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
