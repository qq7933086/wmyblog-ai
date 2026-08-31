# wmyblog-ai 本地 RAG 执行计划

> 执行者：DSH（DeepSeek Harness, zai-coding-cn/glm-5.3）
> 委托方式：Hermes 写本计划 → `dsh --profile headless "读 docs/PLAN.md 执行阶段 N"` → Hermes 验证产物
> 本计划自包含：所有上游事实、路径、决策、验证标准都在此文件内，执行者无需外部上下文。

## 0. 项目背景（必读）

目标：为《王孟源的博客》镜像数据（taizihuang/wmyblog，约 4500 篇文章 + 评论 + 播客逐字稿）
建一个**本地 RAG**，支持中文自然语言提问、带来源引用回答。

- 仓库：`~/personal_proj/wmyblog-ai`（本仓库，放管线代码）
- 数据源：上游 repo `taizihuang/wmyblog` 的 `data/` 目录（sparse clone，**不要** clone 全仓库，
  全仓库 6.9GB，data/ 只有约 85MB）
- 环境：WSL，Python 3.11；venv 用 uv 管理，放仓库根 `.venv/`
- 用户偏好：最小实现，不过度设计；中文注释；surgical changes

## 1. 数据事实（已核实）

上游 `data/` 关键文件：

| 文件 | 大小 | 内容 |
|---|---|---|
| `article.pkl` | 3.7MB | 文章元数据+正文（核心） |
| `comment.pkl` | 14MB | 读者评论 |
| `transcript.pkl` / `transcript_data.pkl` | 各 30MB | 播客逐字稿 |
| `title_dict.json` / `id_dict.json` / `tag.pkl` | 小 | 标题/ID/标签映射 |
| `guest.pkl` / `guestbook.pkl` | 小 | 访客簿 |

⚠️ pickle 反序列化有任意代码执行风险。本仓库是公开数据，但仍应在解析前
先用 `python -c "import pickletools; ..."` 或 pickletools 干跑检查操作码，
确认没有 `GLOBAL`/`REDUCE` 调用可疑模块后再 `pickle.load`。

HTML 正文在 `html/*.html`（450+ 个分片文件，每篇一个 ID）。
上游主页面 `index.html` 是静态站；数据以 pickle 为准。

## 2. 架构决策（已定，不要改）

- **解析**：`data/*.pkl` → 规范化 JSONL（每行一篇：id/title/date/tags/text/comments）
- **分块**：按 markdown 标题/段落切，块 500-800 token，重叠 100；播客稿按时间戳段落切
- **嵌入**：`BAAI/bge-m3` 中文向量模型（本地 CPU/GPU 推理， sentence-transformers 加载）
  - 备选：若 bge-m3 在 WSL CPU 上太慢（>50ms/块），降级 `bge-small-zh-v1.5`
- **向量库**：`sqlite-vec`（SQLite 扩展，单文件，零服务）——不引入 Qdrant/Chroma 等重依赖
- **检索**：向量 top-k=8 + BM25（sqlite FTS5）top-k=8 → RRF 融合 → top-5 送入生成
- **生成**：GLM-5.3（bigmodel.cn API，openai-completions 协议，key 由用户提供环境变量 `ZAI_RAG_KEY`）
  - 系统提示要求：中文回答；每个论断后附 [来源: 文章标题/日期] 引用；检索不到就说不知道
- **界面**：CLI 优先（`rag ask "问题"`），Web 界面后期再议

## 3. 阶段划分与验证标准

### 阶段 1：数据获取与解析（本次执行）
- [ ] sparse clone 上游：`git clone --depth 1 --filter=blob:none --sparse
      https://github.com/taizihuang/wmyblog.git /tmp/wmyblog-upstream && cd /tmp/wmyblog-upstream
      && git sparse-checkout set data`
- [ ] 写 `scripts/inspect_pkl.py`：用 pickletools 干跑列出每个 pkl 的结构（顶层类型、
      记录数、字段名），先打印再决定解析器，**不要直接 load**
- [ ] 根据检查结果写 `src/wmyblog_rag/parse.py`：
      输出 `data/articles.jsonl`（id, title, date, tags, url, text）、
      `data/comments.jsonl`（article_id, author, date, content）、
      `data/transcripts.jsonl`（episode, title, date, segments[]）
- [ ] 正文清洗：去 HTML 标签、去广告/导航噪音、保留段落结构
- **验证**：`python -m wmyblog_rag.parse --stats` 打印总篇数、总字数、日期范围；
  抽 3 篇（最早/最新/随机）人工目检正文完整性；JSONL 行数 = 文章数

### 阶段 2：索引构建
- [ ] `uv init` 已有 pyproject → 添加依赖：sentence-transformers, sqlite-vec, openai, rich
- [ ] 写 `src/wmyblog_rag/chunk.py`：JSONL → 带元数据的块（块ID = 文章ID:块序号）
- [ ] 写 `src/wmyblog_rag/index.py`：块 → bge-m3 向量 → sqlite-vec 库 `data/index.db`
      （表：chunks(id, article_id, title, date, text, embedding vec)）+ 同库建 FTS5 虚表
- **验证**：索引完成日志打印块总数、耗时；`sqlite3 data/index.db "select count(*) from chunks"`
  与日志一致；抽 2 个块手查原文

### 阶段 3：检索 + 生成
- [ ] 写 `src/wmyblog_rag/retrieve.py`：混合检索（向量 + FTS5 BM25 + RRF）
- [ ] 写 `src/wmyblog_rag/generate.py`：GLM-5.3 调用（openai SDK，base_url=bigmodel.cn），
      系统提示模板内置引用格式
- [ ] 写 `src/wmyblog_rag/cli.py`（typer 或 argparse）：`ask` / `stats` / `reindex` 三个命令
- **验证**：`rag ask "王孟源怎么看中国的芯片产业"` 返回带引用的回答；
  `rag ask "今天天气怎么样"` 回答"语料中无相关信息"；两例都跑通

### 阶段 4（后续，本次不做）
- 增量更新脚本（拉上游新 data → diff → 增量索引）
- Hermes 接入：定义 `wmyblog` skill 触发词

## 4. 执行约定

- 每阶段结束 `git commit`（message 用中文，一行说清做了什么）
- 不要动 `diary/` 相关任何路径；不要改 `~/.dsh/` 下任何文件
- 遇到 pickle 结构与本文档描述不符：停下来，把实际结构写进 `docs/NOTES.md` 再继续
- API key 永远不进代码/日志/git：读环境变量 `ZAI_RAG_KEY`
- 上游数据仓库留在 /tmp 即可（可随时重建），本仓库只进解析产物 JSONL 的生成代码，
  不提交 .pkl / index.db / .venv（写好 .gitignore）
