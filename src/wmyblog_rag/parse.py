"""解析上游 wmyblog pickle 数据为规范化 JSONL。

- articles.jsonl    每行一篇文章: id / title / date / tags / url / text
- comments.jsonl    每行一条评论: article_id / author / date / content
- transcripts.jsonl 每行一期播客: episode / title / date / segments[]

用法:
    python -m wmyblog_rag.parse            # 解析并写出三个 JSONL
    python -m wmyblog_rag.parse --stats    # 只打印统计（总篇数/总字数/日期范围）
"""
import argparse
import html as html_mod
import json
import re
import sys
from pathlib import Path

import pandas as pd

# 上游数据目录（sparse clone 到仓库内被 gitignore 的 .upstream/，
# 因为本执行环境 /tmp 在命令间不持久；可用环境变量覆盖）
UPSTREAM = Path(__file__).resolve().parents[2] / ".upstream/wmyblog/data"
OUT_DIR = Path(__file__).resolve().parents[2] / "data"

# 镜像站文章页 URL（与上游 rss.xml 的链接格式一致）
SITE_URL = "https://wmyblog.site/html/{id}.html"


# ---------------------------------------------------------------- 文章正文清洗

def clean_html(post: str) -> str:
    """UDN 文章 HTML -> 纯文本：去标签/实体，保留段落结构（空行分段）。"""
    if not isinstance(post, str) or not post.strip():
        return ""
    s = post
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)                       # 换行标签
    s = re.sub(r"(?i)</(p|div|h[1-6]|li|blockquote)>", "\n\n", s)  # 块级结尾分段
    s = re.sub(r"<[^>]+>", "", s)                               # 其余标签全去
    s = html_mod.unescape(s)                                    # &nbsp; &mdash; 等实体
    # 规范空白：去行首尾空白，压缩 3+ 连续空行为 2
    lines = [ln.strip() for ln in s.splitlines()]
    s = "\n".join(lines)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def title_tags(title: str) -> list[str]:
    """从标题的【】标记提取主题标签，如【防空】【當前新聞】-> ["防空", "當前新聞"]。"""
    return re.findall(r"【([^】]+)】", title or "")


# ---------------------------------------------------------------- 播客逐字稿

def _balanced_json(s: str, start: int) -> str:
    """从 start（指向 '{'）做括号平衡扫描，返回完整 JSON 子串。"""
    depth, i, in_str, esc = 0, start, False, False
    while i < len(s):
        c = s[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        else:
            if c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return s[start : i + 1]
        i += 1
    return ""


def extract_transcript_text(doc_html: str) -> str:
    """从 Google Docs 页面提取完整逐字稿文本。

    正文不在 DOM 里，而是分散在多个 <script> 的 DOCS_modelChunk
    JSON（{"chunk":[{"ty":"is","ibi":..,"s":"文本"}, ...]}）中，
    按 chunk 顺序拼接 "s" 即得全文。
    """
    parts = []
    for m in re.finditer(r"DOCS_modelChunk\s*=\s*", doc_html):
        js = _balanced_json(doc_html, m.end())
        if not js:
            continue
        try:
            obj = json.loads(js)
        except json.JSONDecodeError:
            continue
        for c in obj.get("chunk", []):
            if isinstance(c, dict) and "s" in c:
                parts.append(c["s"])
    return "".join(parts)


def transcript_segments(text: str) -> list[dict]:
    """逐字稿全文 -> 段落列表（空行分段）。

    <h2>标题</h2> 段转为 "## 标题"（markdown 式，便于阶段 2 按标题分块）；
    "说话人 mm:ss" 时间戳行保留在段首原文中。
    """
    segs = []
    for para in re.split(r"\n{2,}", text):
        p = para.strip()
        if not p:
            continue
        p = re.sub(r"<h2>(.*?)</h2>", r"## \1", p)
        segs.append({"text": p})
    return segs


def _ep_date(key: str) -> str:
    """集名前 6 位 YYMMDD -> YYYY-MM-DD，如 170906 -> 2017-09-06。"""
    m = re.match(r"(\d{2})(\d{2})(\d{2})", key)
    if not m:
        return ""
    y, mo, d = m.groups()
    return f"20{y}-{mo}-{d}"


# ---------------------------------------------------------------- 解析主流程

def parse_articles(df: pd.DataFrame) -> list[dict]:
    rows = []
    for _, r in df.iterrows():
        rows.append({
            "id": str(r["id"]),
            "title": str(r["title"]).strip(),
            "date": pd.Timestamp(r["art_date"]).strftime("%Y-%m-%d %H:%M")
                    if pd.notna(r["art_date"]) else "",
            "tags": title_tags(str(r["title"])),
            "url": SITE_URL.format(id=r["id"]),
            "text": clean_html(r["post"]),
        })
    return rows


def parse_comments(df: pd.DataFrame) -> list[dict]:
    """评论 + 博主回复（回复有语义价值，以 [博主回复] 标记并入 content）。"""
    rows = []
    for _, r in df.iterrows():
        if bool(r.get("deleted", False)):
            continue
        content = str(r["comment"]).strip() if pd.notna(r["comment"]) else ""
        reply = str(r["reply"]).strip() if pd.notna(r["reply"]) else ""
        if not content and not reply:
            continue
        if reply:
            content = f"{content}\n\n[博主回复]\n{reply}".strip()
        rows.append({
            "article_id": str(r["id"]),
            "author": str(r["nickname"]).strip() if pd.notna(r["nickname"]) else "",
            "date": str(r["comment_date"]) if pd.notna(r["comment_date"]) else "",
            "content": content,
        })
    return rows


def parse_transcripts(tdf: pd.DataFrame, info: dict) -> list[dict]:
    """transcript_data.pkl（80 期全集；transcript.pkl 是其 76 期子集，不重复用）。"""
    id_to_ep = {v["id"]: k for k, v in info.items()}
    rows = []
    for _, r in tdf.iterrows():
        m = re.search(r"/document/d/([a-zA-Z0-9_-]+)", str(r["url"]))
        if not m:
            continue
        ep = id_to_ep.get(m.group(1))
        if ep is None:
            continue
        text = extract_transcript_text(
            r["response"].decode("utf-8", errors="replace"))
        name = info[ep]["name"]                      # 如 170906[八方论谈]《当台湾被统一》
        tm = re.search(r"《(.+?)》", name)
        rows.append({
            "episode": ep,                            # 如 170906[八方论谈]
            "title": tm.group(1) if tm else name,
            "date": _ep_date(ep),
            "segments": transcript_segments(text),
        })
    return rows


def load_upstream(upstream: Path) -> tuple:
    """安全加载上游 pickle（结构已用 scripts/inspect_pkl.py 干跑核实：
    全部是 pandas DataFrame，无恶意 GLOBAL 引用）。"""
    art = pd.read_pickle(upstream / "article.pkl")
    com = pd.read_pickle(upstream / "comment.pkl")
    tr = pd.read_pickle(upstream / "transcript_data.pkl")
    info = json.loads((upstream / "transcript_info.json").read_text(encoding="utf-8"))
    return art, com, tr, info


def run(upstream: Path = UPSTREAM, out_dir: Path = OUT_DIR) -> dict:
    art, com, tr, info = load_upstream(upstream)
    articles = parse_articles(art)
    comments = parse_comments(com)
    transcripts = parse_transcripts(tr, info)

    out_dir.mkdir(parents=True, exist_ok=True)
    for name, rows in [("articles.jsonl", articles),
                       ("comments.jsonl", comments),
                       ("transcripts.jsonl", transcripts)]:
        with (out_dir / name).open("w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"articles": articles, "comments": comments, "transcripts": transcripts}


def stats(data: dict) -> None:
    arts, coms, trs = data["articles"], data["comments"], data["transcripts"]
    dates = sorted(a["date"] for a in arts if a["date"])
    total_chars = sum(len(a["text"]) for a in arts)
    tr_chars = sum(len(s["text"]) for t in trs for s in t["segments"])
    print(f"文章: {len(arts)} 篇，正文总字数 {total_chars:,}")
    print(f"  日期范围: {dates[0]} ~ {dates[-1]}" if dates else "  无日期")
    print(f"评论: {len(coms)} 条（含博主回复，已滤除 deleted）")
    print(f"播客逐字稿: {len(trs)} 期，共 {sum(len(t['segments']) for t in trs)} 段，"
          f"总字数 {tr_chars:,}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--stats", action="store_true",
                    help="解析后打印统计（总篇数/总字数/日期范围）")
    ap.add_argument("--upstream", type=Path, default=UPSTREAM,
                    help="上游 data 目录（默认 .upstream/wmyblog/data）")
    ap.add_argument("--out", type=Path, default=OUT_DIR, help="输出目录")
    args = ap.parse_args(argv)

    if not args.upstream.exists():
        print(f"上游数据不存在: {args.upstream}\n"
              f"先执行: git clone --depth 1 --filter=blob:none --sparse "
              f"https://github.com/taizihuang/wmyblog.git .upstream/wmyblog "
              f"&& (cd .upstream/wmyblog && git sparse-checkout set data)",
              file=sys.stderr)
        return 1

    data = run(args.upstream, args.out)
    if args.stats:
        stats(data)
    print(f"已写出: {args.out}/articles.jsonl, comments.jsonl, transcripts.jsonl")
    return 0


if __name__ == "__main__":
    sys.exit(main())
