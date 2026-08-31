"""rag 命令行入口（计划阶段 3）：ask / stats / reindex。

用法:
    rag ask "王孟源怎么看中国的芯片产业"       # 检索 + 生成（带引用）
    rag ask "黑神话悟空" --no-llm              # 只看检索结果
    rag ask "问题" --top-k 3                   # 融合后取前 3 块送生成
    rag stats                                  # 索引库统计
    rag reindex [--rebuild] [--limit N] ...    # 薄封装转发 python -m wmyblog_rag.index
"""
import argparse
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

# 模型加载的 HF 进度条噪音抑制（须在 sentence-transformers import 前设置）
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")


def _load_env() -> None:
    """把仓库 .env 的键值注入环境（已存在的环境变量优先，不覆盖）。"""
    env = REPO / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


# ---------------------------------------------------------------- 子命令

def cmd_ask(args) -> int:
    from wmyblog_rag.retrieve import retrieve

    print("检索中（加载嵌入模型 + KNN + FTS + RRF）……", file=sys.stderr, flush=True)
    results = retrieve(args.question, top_k=args.top_k)

    if args.no_llm:                       # 只看检索结果，不调 LLM
        if not results:
            print("（无检索结果）")
            return 0
        for i, r in enumerate(results, 1):
            print(f"[{i}] ({r['source']}) {r['title']} | {r['date']} | "
                  f"rrf={r['score']:.4f} vec={r['vec_rank']} fts={r['fts_rank']}")
            text = r["text"].replace("\n", " ")
            print(f"    {text[:150]}{'……' if len(text) > 150 else ''}")
        return 0

    from wmyblog_rag.generate import answer
    print(f"检索到 {len(results)} 块，调 GLM 生成中……", file=sys.stderr, flush=True)
    print(answer(args.question, results))
    if results:
        print("\n引用来源:")
        for i, r in enumerate(results, 1):
            print(f"  [{i}] {r['title']}（{r['date']}，{r['source']}）id={r['id']}")
    return 0


def cmd_stats(args) -> int:
    from wmyblog_rag.retrieve import connect

    db = Path(args.db)
    if not db.exists():
        print(f"错误: 索引库不存在（{db}），先运行 rag reindex", file=sys.stderr)
        return 1
    con = connect(db)
    meta = dict(con.execute("SELECT k, v FROM meta"))
    by_src = dict(con.execute(
        "SELECT source, COUNT(*) FROM chunks GROUP BY source"))
    n = sum(by_src.values())
    dmin, dmax = con.execute("SELECT min(date), max(date) FROM chunks").fetchone()
    con.close()

    print(f"索引库: {db}（{db.stat().st_size / 1e6:.1f}MB）")
    print(f"块总数: {n}（article {by_src.get('article', 0)} / "
          f"comment {by_src.get('comment', 0)} / "
          f"transcript {by_src.get('transcript', 0)}）")
    print(f"日期范围: {dmin} ~ {dmax}")
    print(f"嵌入模型: {meta.get('model')}（{meta.get('dim')} 维）")
    print(f"构建时间: {meta.get('built_at')}，嵌入耗时 {meta.get('embed_seconds')}s")
    return 0


def cmd_reindex(args, passthrough: list[str]) -> int:
    from wmyblog_rag import index
    return index.main(passthrough)     # 薄封装：参数原样转发 index 模块


# ---------------------------------------------------------------- 入口

def main(argv=None) -> int:
    _load_env()
    ap = argparse.ArgumentParser(
        prog="rag", description="王孟源博客本地 RAG")
    sub = ap.add_subparsers(dest="command", required=True)

    p_ask = sub.add_parser("ask", help="提问（检索 + 生成）")
    p_ask.add_argument("question", help="问题")
    p_ask.add_argument("--top-k", type=int, default=5,
                       help="RRF 融合后送入生成的块数（默认 5）")
    p_ask.add_argument("--no-llm", action="store_true",
                       help="只打印检索结果，不调生成模型")
    p_ask.set_defaults(func=cmd_ask)

    p_stats = sub.add_parser("stats", help="索引库统计")
    p_stats.add_argument("--db", default=str(REPO / "data" / "index.db"),
                         help="索引库路径")
    p_stats.set_defaults(func=cmd_stats)

    p_re = sub.add_parser("reindex", help="重建/续建索引（转发 wmyblog_rag.index）")

    # reindex 的剩余参数透传给 index 模块（parse_known_args 收集）
    args, extra = ap.parse_known_args(argv)
    if args.command == "reindex":
        return cmd_reindex(args, extra)
    if extra:
        ap.error(f"unrecognized arguments: {' '.join(extra)}")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
