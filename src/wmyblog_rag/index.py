"""建索引：块 -> bge-small-zh-v1.5 向量 -> data/index.db（sqlite-vec 向量库 + FTS5 全文）。

库结构：
- meta(k, v)        模型名/维度/块数/构建时间等元信息
- chunks(rowid, id, article_id, source, title, date, text)   块正文与元数据
- chunks_vec        sqlite-vec vec0 虚表（chunk_id TEXT 主键, embedding float[维度]）
- chunks_fts        FTS5 trigram 虚表（title, text），rowid 与 chunks 对齐，
                    供阶段 3 BM25 检索

向量用归一化嵌入（bge 系列），默认 L2 距离与余弦相似度单调等价。
每次运行整库重建（增量更新属阶段 4）。

用法:
    python -m wmyblog_rag.index                # 全量建索引
    python -m wmyblog_rag.index --limit 100    # 只索引前 100 块（冒烟测试）
    python -m wmyblog_rag.index --model BAAI/bge-small-zh-v1.5
"""
import argparse
import json
import sys
import time
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
DB_PATH = DATA_DIR / "index.db"

DEFAULT_MODEL = "BAAI/bge-small-zh-v1.5"  # 实测降级（bge-m3 内存/速度不可行，见 docs/NOTES.md）
BATCH = 32                        # 嵌入批大小（内存受限，不宜大）


def load_model(model_name: str):
    """加载 sentence-transformers 模型（CPU）。

    模型缓存固化在仓库内 .hf-cache（本机 ~/.cache 只读/不可靠，
    与 uv-cache 同理），须在 import huggingface_hub 之前设置。
    """
    import os

    os.environ.setdefault(
        "HF_HOME", str(Path(__file__).resolve().parents[2] / ".hf-cache"))
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(model_name)


def create_schema(con, dim: int) -> None:
    con.executescript(f"""
    CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS chunks(
        id TEXT PRIMARY KEY,
        article_id TEXT NOT NULL,
        source TEXT NOT NULL,
        title TEXT NOT NULL,
        date TEXT NOT NULL,
        text TEXT NOT NULL
    );
    CREATE VIRTUAL TABLE IF NOT EXISTS chunks_vec USING vec0(
        chunk_id TEXT PRIMARY KEY,
        embedding float[{dim}]
    );
    CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(title, text, tokenize='trigram');
    CREATE INDEX IF NOT EXISTS idx_chunks_article ON chunks(article_id);
    CREATE TABLE IF NOT EXISTS progress(
        chunk_id TEXT PRIMARY KEY,
        done_at  TEXT NOT NULL DEFAULT (datetime('now'))
    );
    """)


def build(chunks: list[dict], model_name: str = DEFAULT_MODEL,
          db_path: Path = DB_PATH, batch: int = BATCH,
          resume: bool = True) -> dict:
    """块列表 -> 构建/续建索引库。resume=True 时跳过 progress 表已完成的块。
    返回统计信息。"""
    import sqlite3

    import sqlite_vec

    model = load_model(model_name)
    dim = model.get_embedding_dimension()

    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists() and not resume:     # 仅显式要求重建时清库
        db_path.unlink()
    con = sqlite3.connect(db_path)
    con.enable_load_extension(True)
    sqlite_vec.load(con)
    con.enable_load_extension(False)
    create_schema(con, dim)

    # 断点续跑：过滤掉 progress 表已完成的块
    done = {r[0] for r in con.execute("SELECT chunk_id FROM progress")}
    pending = [c for c in chunks if c["id"] not in done]
    if resume and done:
        print(f"断点续跑：已完成 {len(done)} 块，本次待处理 {len(pending)} 块",
              flush=True)

    t0 = time.perf_counter()
    t_embed = 0.0
    for i in range(0, len(pending), batch):
        sub = pending[i:i + batch]
        t1 = time.perf_counter()
        embs = model.encode([c["text"] for c in sub],
                            normalize_embeddings=True)
        t_embed += time.perf_counter() - t1

        # chunks_vec 的 rowid 隐式对应插入顺序；FTS 的 rowid 用 chunks 表
        # 自增 rowid（lastrowid 连续取），保证三表对得上
        rowids = []
        for c in sub:
            cur = con.execute(
                "INSERT INTO chunks(id, article_id, source, title, date, text) "
                "VALUES (:id, :article_id, :source, :title, :date, :text)", c)
            rowids.append(cur.lastrowid)
        con.executemany(
            "INSERT INTO chunks_vec(chunk_id, embedding) VALUES (?, ?)",
            [(c["id"], json.dumps(e.tolist())) for c, e in zip(sub, embs)])
        con.executemany(
            "INSERT INTO chunks_fts(rowid, title, text) VALUES (?, ?, ?)",
            [(rid, c["title"], c["text"]) for rid, c in zip(rowids, sub)])
        con.executemany(
            "INSERT INTO progress(chunk_id) VALUES (?)",
            [(c["id"],) for c in sub])
        con.commit()    # 每批落盘：中断后可从 progress 断点恢复

        done_n = len(done) + min(i + batch, len(pending))
        if i // batch % 20 == 19 or i + batch >= len(pending):
            print(f"  进度 {done_n}/{len(chunks)} 块，"
                  f"嵌入累计 {t_embed:.0f}s", flush=True)

    # 逐块源统计（含此前已入库的块）；meta 全量覆盖（每次运行刷新）
    n_total = con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    by_src = dict(con.execute(
        "SELECT source, COUNT(*) FROM chunks GROUP BY source"))
    con.execute("DELETE FROM meta")
    con.executemany("INSERT INTO meta(k, v) VALUES (?, ?)", [
        ("model", model_name), ("dim", str(dim)),
        ("n_chunks", str(n_total)), ("by_source", json.dumps(by_src)),
        ("built_at", time.strftime("%Y-%m-%d %H:%M:%S")),
        ("embed_seconds", f"{t_embed:.1f}"),
    ])
    con.commit()
    con.close()

    elapsed = time.perf_counter() - t0
    return {"n": n_total, "dim": dim, "by_source": by_src,
            "embed_s": t_embed, "elapsed_s": elapsed,
            "db_mb": db_path.stat().st_size / 1e6}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", default=DEFAULT_MODEL,
                    help=f"嵌入模型（默认 {DEFAULT_MODEL}）")
    ap.add_argument("--db", type=Path, default=DB_PATH, help="索引库路径")
    ap.add_argument("--limit", type=int, default=0,
                    help="只索引前 N 块（冒烟测试用）")
    ap.add_argument("--batch", type=int, default=BATCH, help="嵌入批大小")
    ap.add_argument("--rebuild", action="store_true",
                    help="清库重建（默认断点续跑）")
    args = ap.parse_args(argv)

    from wmyblog_rag.chunk import build_chunks
    chunks, _ = build_chunks()
    if args.limit:
        chunks = chunks[:args.limit]
    print(f"模型: {args.model}，待索引块数: {len(chunks)}", flush=True)

    st = build(chunks, args.model, args.db, args.batch,
               resume=not args.rebuild)

    # 计划阶段 2 验证标准：完成日志打印块总数与耗时
    print(f"索引完成：共 {st['n']} 块 "
          f"(article {st['by_source'].get('article', 0)} / "
          f"comment {st['by_source'].get('comment', 0)} / "
          f"transcript {st['by_source'].get('transcript', 0)})，"
          f"维度 {st['dim']}，"
          f"嵌入耗时 {st['embed_s']:.0f}s，总耗时 {st['elapsed_s']:.0f}s，"
          f"库大小 {st['db_mb']:.1f}MB -> {args.db}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
