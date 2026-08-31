"""把阶段 1 的三个 JSONL 切成带元数据的检索块。

数据源与块 ID 规则（块 ID = 文档ID:块序号）：
- articles.jsonl     正文按段落打包，ID = {文章id}:{n}
- comments.jsonl     同一篇文章的评论按对话顺序打包，ID = {文章id}:c{n}
                     （评论含 [博主回复]，是王孟源观点的重要来源，故入索引）
- transcripts.jsonl  播客稿按时间戳段落（阶段 1 的 segments）打包，ID = {集名}:{n}

块大小以字符数近似 token（中文约 1 字 ≈ 1 token，对应计划的 500-800 token、
重叠 100）：目标 600 字、硬上限 800 字、相邻块尾部重叠 100 字。
原子单元（段落 / 单条评论 / 单个时间戳段）不跨块，超长单元按句子切开。

单元自带前导分隔符（段间 "\\n\\n"、同段句子切片间无分隔），因此除重叠
种子外，块文本是原文的**连续子串**，便于人工核对与程序校验。

用法:
    python -m wmyblog_rag.chunk --stats    # 打印各来源块数与大小分布
"""
import argparse
import json
import re
import sys
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[2] / "data"

TARGET = 600    # 目标块大小（字符 ≈ token）
MAX_SIZE = 800  # 硬上限（含重叠种子时最多到 MAX_SIZE + OVERLAP）
OVERLAP = 100   # 相邻块尾部重叠
MIN_TAIL = 150  # 尾块真实内容小于此值且放得下时并入前一块


# ---------------------------------------------------------------- 原子单元

def _split_long(para: str, max_size: int = MAX_SIZE) -> list[str]:
    """超长段落按句子边界切成 <= max_size 的子单元；单句超长则硬切。"""
    sents = re.split(r"(?<=[。！？!?；;：:])", para)
    parts, cur = [], ""
    for s in sents:
        if not s:
            continue
        if len(cur) + len(s) <= max_size:
            cur += s
        else:
            if cur:
                parts.append(cur)
            while len(s) > max_size:      # 单句本身超长：按字符硬切
                parts.append(s[:max_size])
                s = s[max_size:]
            cur = s
    if cur:
        parts.append(cur)
    return parts


def make_units(paras: list[str], max_size: int = MAX_SIZE) -> list[str]:
    """段落列表 -> 带前导分隔符的单元列表。

    每个新段落的第一个单元前加 "\\n\\n"（首个单元除外）；同一段落被
    句子切开后的后续单元不加分隔——这样 "".join(units) 还原原文。
    """
    units: list[str] = []
    for p in paras:
        p = (p or "").strip()
        if not p:
            continue
        sep = "\n\n" if units else ""
        if len(p) <= max_size:
            units.append(sep + p)
        else:
            for piece in _split_long(p, max_size):
                units.append(sep + piece)
                sep = ""
    return units


def split_units(text: str, max_size: int = MAX_SIZE) -> list[str]:
    """整段文本（空行分段）-> 带分隔符的单元列表。"""
    return make_units(re.split(r"\n{2,}", text or ""), max_size)


# ---------------------------------------------------------------- 打包成块

def _tail(text: str, n: int) -> str:
    """取结尾 n 字符作为下一块的重叠种子；整块不足 n 时不重复。

    去掉前导换行：种子可能恰好切在单元前导分隔符 "\\n\\n" 中间，
    半截换行粘在种子头部会破坏与原文的子串对应关系。
    """
    return text[-n:].lstrip("\n") if len(text) > n else ""


def pack(units: list[str], target: int = TARGET, max_size: int = MAX_SIZE,
         overlap: int = OVERLAP) -> list[str]:
    """单元贪心打包成块文本，相邻块带尾部重叠（种子为上一块结尾原文）。"""
    chunks: list[str] = []
    seeds: list[int] = []     # seeds[i] = 第 i 块开头的重叠种子长度
    cur: list[str] = []       # 当前块（首个元素可能是种子）
    cur_len = 0
    n_real = 0                # 当前块中真实单元数（不含种子）
    cur_seed = 0              # 当前块开头的种子长度

    def close() -> None:
        nonlocal cur, cur_len, n_real, cur_seed
        chunks.append("".join(cur))
        seeds.append(cur_seed)                 # 记本块自己的种子
        seed = _tail(chunks[-1], overlap)      # 下一块的种子
        cur, cur_len, n_real = ([seed] if seed else []), len(seed), 0
        cur_seed = len(seed)

    for u in units:
        # 放不下就收块（n_real==0 时 cur 只有种子，不能单独成块）
        if cur and n_real and cur_len + len(u) > max_size:
            close()
        cur.append(u)
        cur_len += len(u)
        n_real += 1
        if cur_len >= target:
            close()
    if n_real:                # 收尾块（只剩种子时丢弃）
        chunks.append("".join(cur))
        seeds.append(cur_seed)
    # 尾块真实内容太少且前块放得下时并入（剥掉尾块的前导种子再拼接）
    if (len(chunks) >= 2
            and len(chunks[-1]) - seeds[-1] < MIN_TAIL
            and len(chunks[-2]) + len(chunks[-1]) - seeds[-1] <= max_size):
        chunks[-2] += chunks[-1][seeds[-1]:]
        chunks.pop()
        seeds.pop()
    return chunks


# ---------------------------------------------------------------- 三种文档

def _mk(texts: list[str], prefix: str, source: str, article_id: str,
        title: str, date: str) -> list[dict]:
    return [{
        "id": f"{prefix}:{i}",
        "article_id": article_id,
        "source": source,
        "title": title,
        "date": date,
        "text": t,
    } for i, t in enumerate(texts)]


def _iter_jsonl(path: Path):
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                yield json.loads(line)


def chunk_article(art: dict) -> list[dict]:
    """文章正文：段落为单元。"""
    return _mk(pack(split_units(art["text"])), art["id"], "article",
               art["id"], art["title"], art["date"])


def chunk_comments(comments: list[dict], article_id: str, title: str,
                   date: str) -> list[dict]:
    """一篇文章的评论：单条评论为单元，按对话顺序打包。"""
    paras = [(c.get("content") or "").strip() for c in comments]
    return _mk(pack(make_units(paras)), f"{article_id}:c", "comment",
               article_id, title, date)


def chunk_transcript(tr: dict) -> list[dict]:
    """播客逐字稿：时间戳段落（segments）为单元，超长段按句子切。"""
    paras = [(s.get("text") or "").strip() for s in tr.get("segments", [])]
    return _mk(pack(make_units(paras)), tr["episode"], "transcript",
               tr["episode"], tr["title"], tr["date"])


# ---------------------------------------------------------------- 主流程

def build_chunks(data_dir: Path = DATA_DIR) -> tuple[list[dict], dict]:
    """读三个 JSONL -> (全部块, 统计信息)。"""
    data_dir = Path(data_dir)
    arts = list(_iter_jsonl(data_dir / "articles.jsonl"))
    meta = {a["id"]: (a["title"], a["date"]) for a in arts}

    chunks: list[dict] = []
    for a in arts:                                   # 1) 文章正文
        chunks.extend(chunk_article(a))

    by_article: dict[str, list[dict]] = {}           # 2) 评论（按文章分组）
    orphan = 0
    for c in _iter_jsonl(data_dir / "comments.jsonl"):
        by_article.setdefault(c["article_id"], []).append(c)
    for aid, coms in by_article.items():
        title, date = meta.get(aid, ("", ""))
        if aid not in meta:
            orphan += len(coms)
        chunks.extend(chunk_comments(coms, aid, title, date))

    for t in _iter_jsonl(data_dir / "transcripts.jsonl"):   # 3) 播客稿
        chunks.extend(chunk_transcript(t))

    stats = {"orphan_comments": orphan}
    for src in ("article", "comment", "transcript"):
        stats[src] = sum(1 for c in chunks if c["source"] == src)
    stats["total"] = len(chunks)
    return chunks, stats


def size_summary(chunks: list[dict]) -> str:
    """块大小分布（字符数）一行摘要。"""
    lens = sorted(len(c["text"]) for c in chunks)
    n = len(lens)
    if not n:
        return "无块"
    return (f"块大小(字符): min={lens[0]} p50={lens[n // 2]} "
            f"p90={lens[9 * n // 10]} max={lens[-1]}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", type=Path, default=DATA_DIR, help="JSONL 目录")
    ap.add_argument("--stats", action="store_true", help="打印块数与大小分布")
    args = ap.parse_args(argv)

    chunks, st = build_chunks(args.data)
    print(f"文章块: {st['article']}  评论块: {st['comment']}  "
          f"播客块: {st['transcript']}  合计: {st['total']}")
    if st["orphan_comments"]:
        print(f"警告: {st['orphan_comments']} 条评论的文章不在 articles.jsonl，"
              f"title/date 为空", file=sys.stderr)
    if args.stats:
        print(size_summary(chunks))
    return 0


if __name__ == "__main__":
    sys.exit(main())
