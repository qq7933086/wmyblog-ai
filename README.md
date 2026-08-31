# wmyblog-ai

本地 RAG 问答系统：基于《王孟源的博客》镜像语料（340 篇文章 + 9871 条评论 + 80 期播客逐字稿，约 300 万字），支持中文自然语言提问、带来源引用回答。零云端依赖（嵌入与检索全本地），生成层走 GLM-5.3 API。

## 架构

```mermaid
flowchart TB
    subgraph S1["阶段 1 · 数据解析"]
        A["上游 repo<br/>taizihuang/wmyblog<br/>data/*.pkl (sparse clone)"] --> B["pickletools 安全检查<br/>scripts/inspect_pkl.py"]
        B --> C["parse.py<br/>articles / comments / transcripts<br/>→ JSONL (340+9871+80)"]
    end

    subgraph S2["阶段 2 · 索引构建"]
        C --> D["chunk.py<br/>目标600字/重叠100<br/>14252 块"]
        D --> E["index.py<br/>bge-small-zh-v1.5 (512维)<br/>断点续跑 (progress 表)"]
        E --> F[("index.db<br/>sqlite-vec + FTS5 trigram<br/>173.7MB")]
    end

    subgraph S3["阶段 3 · 检索与生成"]
        Q["用户提问"] --> R["retrieve.py<br/>向量 KNN top-8 + FTS5 top-8<br/>RRF (k=60) 融合 → top-5"]
        F --> R
        R --> G["generate.py<br/>GLM-5.3 (bigmodel.cn)<br/>系统提示: 中文/逐论断引用/拒答"]
        G --> O["rag ask 输出<br/>带 [来源: 标题, 日期] 的回答"]
    end

    K[".env<br/>ZAI_RAG_KEY"] -.-> G
```

## 示例：RAG 实测 "李克强在金融改革中的错误"

```mermaid
flowchart TB
    ROOT["王孟源评：李克强主政经济的系统性问题"] --> CAUSE

    CAUSE["根源：教育与经验未给予正确的经济认知<br/>与足够的执行能力（能力问题，非品行）"]

    CAUSE -->|自由化崇拜| E1["错误1：对经济自由化过度崇拜<br/>幕僚群体系统性倾向"]
    CAUSE -->|2015 股灾| E2["错误2：吹泡沫是更高层责任；<br/>破裂后应对虚弱无力、乱无章法；<br/>朱镕基数次谏言被无视"]
    CAUSE -->|供给侧改革| E3["错误3：阳奉阴违<br/>（胡春华表态后仍消极执行）"]
    CAUSE -->|人事布局| E4["错误4：用错政策、用错人<br/>例：陈政高 → 辽宁 GDP 造假"]

    E1 --> O1["政策方向偏差：<br/>市场化路线与治理能力脱节"]
    E2 --> O2["股灾后仍无为而治，<br/>最终纪委介入"]
    E3 --> O3["高层经济路线矛盾公开化"]
    E4 --> O4["地方数据造假与追责"]

    O1 --> FINAL
    O2 --> FINAL
    O3 --> FINAL
    O4 --> FINAL

    FINAL["总评（原话）：不认为邪恶，<br/>但教育和经验没给他正确的经济了解<br/>和足够的执行能力"]

    style ROOT fill:#d0bfff
    style CAUSE fill:#fff3bf
    style E1 fill:#ffc9c9
    style E2 fill:#ffc9c9
    style E3 fill:#ffc9c9
    style E4 fill:#ffc9c9
    style O1 fill:#ffd8a8
    style O2 fill:#ffd8a8
    style O3 fill:#ffd8a8
    style O4 fill:#ffd8a8
    style FINAL fill:#b2f2bb
```

> 回答生成自语料：《【金融】三談股市》(2015-09-17)、《【經濟】漫談近來的經濟態勢》(2016-06-09)。
> 完整 Excalidraw 版：`docs/likaiqiang_financial_errors.excalidraw`

## Project Structure

- `src/wmyblog_rag/` — parse / chunk / index / retrieve / generate / cli 六模块
- `scripts/` — inspect_pkl.py（pickle 安全检查）、bench_embed.py（嵌入基准）
- `data/` — JSONL 与 index.db（gitignored，可用 `parse.py` + `index.py` 重建）
- `docs/` — PLAN.md（执行计划）、NOTES.md（15 节执行档案）、Excalidraw 图
- `.upstream/` — 上游数据 sparse clone（gitignored）

## Setup

```sh
uv venv && uv sync
uv pip install -e .

# 生成层 API key（GLM-5.3，bigmodel.cn）
echo 'ZAI_RAG_KEY=你的key' > .env    # 已 gitignore

set -a && source .env && set +a
```

## Usage

```sh
rag ask "王孟源怎么看中国的半导体产业"   # 带引用回答
rag ask "黑神话悟空" --no-llm           # 只看检索结果
rag ask "…" --top-k 8                   # 调整检索块数
rag stats                               # 库统计
rag reindex                             # 重建/续建索引（断点续跑）
```

## 已知限制

- 生成层内容审查：GLM API 对个别敏感词返回 1301（如"台积电"），换等价问法即可
- FTS5 trigram 最短查询 3 字符（retrieve.py 已做滑窗 OR 展开）
- 块文本超 512 token 尾部截断（bge-small 限制；换机器可升级 bge-m3）
- 生成层走云端 API；嵌入与检索全本地

## Development

- 数据更新：重跑 `python -m wmyblog_rag.parse` → `rag reindex`（断点续跑，中断安全）
- 执行方法论：`docs/PLAN.md` + `docs/NOTES.md`（DSH headless 委托 + Hermes 验收）
