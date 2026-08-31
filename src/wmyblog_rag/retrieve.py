"""混合检索：向量 KNN + FTS5 BM25 -> RRF 融合（计划阶段 3）。

流程：
1. 向量检索：问题 -> bge-small-zh-v1.5 归一化嵌入 -> chunks_vec KNN top-8
2. FTS 检索：问句滑窗取 trigram OR 展开 -> chunks_fts bm25 top-8
   （trigram 限制：问句 <3 字符时无 trigram 可查，此路置空，仅用向量结果，
   见 docs/NOTES.md 第 8 节）
3. RRF 融合（k=60）：score = Σ 1/(60+rank)，取 top-top_k

每条结果带完整块元数据（id/article_id/source/title/date/text）。

用法:
    from wmyblog_rag.retrieve import retrieve
    results = retrieve("王孟源怎么看中国的芯片产业")
"""
import json
import re
import sqlite3
from pathlib import Path

from wmyblog_rag.index import DB_PATH, load_model

K_EACH = 8    # 两路检索各自的取数
RRF_K = 60    # RRF 平滑常数（计划既定）


def connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    """打开索引库并加载 sqlite-vec 扩展（只读用途，不改写）。"""
    con = sqlite3.connect(db_path)
    con.enable_load_extension(True)
    import sqlite_vec
    sqlite_vec.load(con)
    con.enable_load_extension(False)
    return con


def fts_query(question: str) -> str:
    """问句 -> FTS5 trigram OR 查询表达式。

    按非中英文数字字符切分段，每段滑窗取 3 字符 trigram，OR 连接
    （整句作 phrase 会要求连续出现，召回过低）。无 trigram 时返回空串。
    """
    terms: list[str] = []
    for seg in re.split(r"[^\w\u4e00-\u9fff]+", question):
        seg = seg.strip("_")
        terms.extend(seg[i:i + 3] for i in range(len(seg) - 2))
    return " OR ".join(f'"{t}"' for t in dict.fromkeys(terms))


def vec_search(con: sqlite3.Connection, model, question: str,
               k: int = K_EACH) -> list[str]:
    """向量 KNN：返回按距离升序的 chunk_id 列表。"""
    emb = model.encode([question], normalize_embeddings=True)[0]
    rows = con.execute(
        "SELECT chunk_id FROM chunks_vec WHERE embedding MATCH ? AND k = ?",
        (json.dumps(emb.tolist()), k)).fetchall()
    return [r[0] for r in rows]


def fts_search(con: sqlite3.Connection, question: str,
               k: int = K_EACH) -> list[str]:
    """FTS5 bm25：返回按相关性降序的 chunk_id 列表。问句过短时返回空。"""
    expr = fts_query(question)
    if not expr:
        return []
    rows = con.execute(
        "SELECT c.id FROM chunks_fts f JOIN chunks c ON c.rowid = f.rowid "
        "WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts) LIMIT ?",
        (expr, k)).fetchall()
    return [r[0] for r in rows]


def rrf_fuse(rankings: list[list[str]], top: int,
             k: int = RRF_K) -> list[tuple[str, float]]:
    """多路排名 -> RRF 融合分数，返回 (chunk_id, score) 降序 top 条。"""
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, cid in enumerate(ranking, 1):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    ranked = sorted(scores.items(), key=lambda x: (-x[1], x[0]))
    return ranked[:top]


def retrieve(question: str, top_k: int = 5, db_path: Path = DB_PATH,
             model=None, con: sqlite3.Connection = None) -> list[dict]:
    """混合检索入口：返回按 RRF 分数降序的块列表（含元数据与排名信息）。

    结果字段：id/article_id/source/title/date/text/score
    以及 vec_rank / fts_rank（None 表示未出现在该路）。
    """
    own_con = con is None
    if own_con:
        con = connect(db_path)
    try:
        if model is None:
            model_name = con.execute(
                "SELECT v FROM meta WHERE k = 'model'").fetchone()[0]
            model = load_model(model_name)   # 与库一致的嵌入模型

        rankings = [vec_search(con, model, question),
                    fts_search(con, question)]
        fused = rrf_fuse(rankings, top_k)
        if not fused:
            return []

        ids = [cid for cid, _ in fused]
        placeholders = ",".join("?" * len(ids))
        meta = {r[0]: r for r in con.execute(
            "SELECT id, article_id, source, title, date, text FROM chunks "
            f"WHERE id IN ({placeholders})", ids)}

        results = []
        for cid, score in fused:
            m = meta.get(cid)
            if m is None:
                continue
            results.append({
                "id": m[0], "article_id": m[1], "source": m[2],
                "title": m[3], "date": m[4], "text": m[5], "score": score,
                "vec_rank": rankings[0].index(cid) + 1 if cid in rankings[0] else None,
                "fts_rank": rankings[1].index(cid) + 1 if cid in rankings[1] else None,
            })
        return results
    finally:
        if own_con:
            con.close()
