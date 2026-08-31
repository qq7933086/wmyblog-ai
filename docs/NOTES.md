# 阶段 1 执行笔记（数据获取与解析）
> 执行日期：2026-08-31；执行者：DSH（glm-5.3）
> 本文件记录 pickle 实际结构（计划第 4 节约定）、与计划的差异、验证结果与处理决策。

## 1. pickle 实际结构（pickletools 干跑 + 安全加载核实）

**所有 7 个 pkl 都是 pandas DataFrame pickle**（`pd.to_pickle` 产物）。
干跑（`scripts/inspect_pkl.py`）确认 GLOBAL 引用全部指向 pandas/numpy 官方模块
（`pandas.DataFrame`、`pandas.core.internals.managers.BlockManager`、
`pandas._libs.internals._unpickle_block`、`numpy.ndarray` 等），无恶意代码迹象，
在安装 pandas 的环境下 `pd.read_pickle` 安全。

| 文件 | shape | 列 | 说明 |
|---|---|---|---|
| article.pkl | (340, 4) | id, title, art_date, post | post = 文章 HTML 正文字符串 |
| comment.pkl | (10848, 9) | md5, comment_date, id, comment, reply, nickname, first_reply_date, latest_reply_date, deleted | id = 文章 id；reply = 博主回复；deleted = 软删除标记 |
| transcript.pkl | (76, 3) | url, response, status | response = **bytes**，Google Docs 页面原始 HTML |
| transcript_data.pkl | (80, 3) | 同上 | 76 期是 80 期的子集（url 交集 76），**以本文件为准** |
| tag.pkl | (22150, 2) | md5, tag | 20641 行 md5 列是**评论的 md5 哈希**，1509 行是播客集名（如 `260717[龙行天下]_…`） |
| guest.pkl | (325, 10) | comment, reply, nickname, …, id='guestbook' | UDN 访客簿评论（阶段 1 未解析） |
| guestbook.pkl | (40, 3) | url, response, status | 访客簿 ajax 页面原始 HTML（阶段 1 未解析） |

播客逐字稿正文**不在 DOM 里**，分散在页面多个 `<script>` 的
`DOCS_modelChunk = {"chunk":[{"ty":"is","ibi":…,"s":"文本"}, …]}` JSON 中，
需按括号平衡提取 JSON 后拼接各 chunk 的 `s`（`src/wmyblog_rag/parse.py` 的
`extract_transcript_text`，80/80 期提取成功）。
集名映射：response 的 url 中 doc-id ↔ `transcript_info.json`（80 项，含 name/id）。

## 2. 与计划描述不符之处（按第 4 节约定记录）

1. **文章数 340，非"约 4500 篇"**。计划第 0 节的"约 4500 篇文章+评论+播客"与实际不符：
   实际为文章 340 + 评论 10848 + 播客逐字稿 80 期（合计约 1.1 万条记录，"4500"可能
   曾把评论也算进去了）。语料量级不影响后续阶段（块数约数千）。
2. **`html/*.html` 在上游仓库根目录**（不在 `data/` 下，sparse checkout 只拉 data/ 时不可见）。
   其内容与 article.pkl 的 post 列重复（静态站渲染版），且计划已定"数据以 pickle 为准"，
   解析直接用 post 列，无需检出 html/。
3. **tag.pkl 的标签不挂在文章上**：挂在评论 md5 / 播客集名上。文章的主题标签实际编码在
   标题的【】中（如【防空】【當前新聞】），articles.jsonl 的 tags 字段从标题提取。
4. 阶段 1 需要提前引入 **pandas 依赖**（计划把加依赖放在阶段 2；pkl 是 DataFrame，
   不装 pandas 无法反序列化）。
5. 评论的博主回复（reply 列）有语义价值，计划字段无 reply → 以 `[博主回复]` 标记
   追加进 content 字段，保持 4 字段结构。
6. 计划未提的文件：`ct_article/`（199 个 html，对应 id_dict.json 199 项 UDN↔中时 id
   映射，疑为中时部落格时期文章）、`cntimes_data.zip`、`annotation_date.json`
   （803 条"后注"日期）、`correction.json`（13 篇正文勘误）、`podcast_url.json`（80 期 mp3）。
   均未纳入阶段 1 解析，留待后续阶段评估。
7. 数据日期范围到 **2026-08**（博客仍在更新中）。

## 3. 处理决策

- 文章 url 采用镜像站格式 `https://wmyblog.site/html/{id}.html`（与上游 rss.xml 一致；
  原始出处为 `https://blog.udn.com/MengyuanWang/{id}`）。
- comments.jsonl 滤除 `deleted=True` 且跳过评论与回复全空的行（10848 → 9871 条）。
- transcripts.jsonl 的 episode = 集名 key（如 `170906[八方论谈]`），title 取 name 中
  《》内文字，date 由 key 前 6 位 YYMMDD 解析；segments 按空行分段，
  `<h2>` 段转 `## 标题`（markdown 式，衔接阶段 2 按标题分块），"说话人 mm:ss"
  时间戳行保留在段首。

## 4. 验证结果（计划阶段 1 标准）

**--stats 输出**（`.venv/bin/python -m wmyblog_rag.parse --stats`）：

```
文章: 340 篇，正文总字数 1,292,641
  日期范围: 2014-07-21 14:25 ~ 2026-08-08 05:50
评论: 9871 条（含博主回复，已滤除 deleted）
播客逐字稿: 80 期，共 10154 段，总字数 1,704,287
```

**JSONL 行数核对**：articles.jsonl 340 行 = 文章数 ✓；comments.jsonl 9871 行 = 存留评论数 ✓；
transcripts.jsonl 80 行 = 期数 ✓；三文件逐行 `json.loads` 全部合法 ✓。

**抽样 3 篇目检**（最早/最新/随机，正文完整性人工核对）：

| 抽样 | 文章 | 日期 | 目检结论 |
|---|---|---|---|
| 最早 | 【防空】【當前新聞】對MH17事件之分析（id=108908611） | 2014-07-21 | 1998 字 5 段，开头"马航MH17班机被苏制Buk导弹撃落…"、结尾完整句收束，无残留标签/实体，段落结构保留 ✓ |
| 最新 | 望"世界對白"早日康復（id=191959809） | 2026-08-08 | 160 字 2 段（短公告+后注），内容完整 ✓ |
| 随机 | 【宣佈】哀悼朱雲漢院士（id=178299171） | 2023-02-07 | 清洗后仅 13 字，已对照原始 post（53 字符，正文即一句"台灣僅有的國際級社科學者。"），确认原文即如此短，非清洗丢失 ✓ |

## 5. 环境备注

- 本执行环境 **/tmp 在 bash 调用间不持久**，计划命令中的 `/tmp/wmyblog-upstream`
  改为 clone 到仓库内 `.upstream/wmyblog`（已加入 .gitignore，可随时删除重建）。
- `~/.cache/uv` 只读，需 `export UV_CACHE_DIR=/tmp/uv-cache` 后再 `uv add/sync`。
- 解析产物 `data/*.jsonl` 不提交（计划约定仓库只进生成代码），已加入 .gitignore。

# 阶段 2 执行笔记（索引构建）

> 执行日期：2026-08-31；执行者：DSH（glm-5.3）
> 分块 14252 块（article 2421 / comment 8618 / transcript 3213，`chunk.py --stats` 验证），
> 本阶段实测嵌入速度、选定模型、建库 `data/index.db`。

## 6. 嵌入模型选型（bench_embed.py 实测，触发计划降级条款）

**本机硬件**：Intel i5-4210U（2014 年双核四线程 1.7GHz 低压 CPU），内存 3.8Gi
（运行期 available ≈1.7Gi，swap 1Gi 已用 0.6Gi）。

| 模型 | 实测结果 |
|---|---|
| BAAI/bge-small-zh-v1.5 | 加载 4s，维度 512，**860ms/块**（batch 8，128 块实测），峰值 RSS 743MiB |
| BAAI/bge-m3 | **未跑完基准即判定不可行**（见下），不实测编码速度 |

bge-m3 判定依据：① fp32 权重 2.27Gi > 运行期 available 1.7Gi，加载必 OOM
（下载也未完成即中断）；② 参数量 560M 是 small（24M）的 23 倍，按 small 的
860ms/块 粗估 >15s/块，14252 块需 40+ 小时。**按计划">50ms/块 降级"约定选
bge-small-zh-v1.5**。

调优实测：batch 8→32 无显著差异，torch 线程 2→4 仅快 10%（979→874ms/块）——
瓶颈是 CPU 算力本身，均不值得引入配置，保持默认。

## 7. 与计划的差异与决策

1. `index.py` 的 `DEFAULT_MODEL` 由计划的 bge-m3 落定为 **bge-small-zh-v1.5**
   （降级理由见上节）。
2. **HF 模型缓存固化在仓库内 `.hf-cache`**：本机 `~/.cache` 只读（同 uv-cache 问题），
   `index.py:load_model` 内 `os.environ.setdefault("HF_HOME", 仓库/.hf-cache)`，
   在 import sentence-transformers 之前设置；阶段 3 `retrieve.py` 应复用 `load_model`。
3. sentence-transformers 6.0.1 中 `get_sentence_embedding_dimension` 已改名
   `get_embedding_dimension`（FutureWarning），代码用新名。
4. 全量索引约 **3.7 小时**（14252 块 × 0.87s），`index.py` 增加每 20 批
   （640 块）一次的进度打印。

## 8. 已知限制（供阶段 3 设计参考）

- **FTS5 trigram 的最短查询限制**：查询串须 ≥3 字符才有 trigram 可匹配。
  实测冒烟库中 `芯片`/`导弹`（2 字）命中 0，`乌克兰`/`Buk`（≥3 字符）正常命中。
  阶段 3 FTS 检索传完整问句（≥3 字）不受影响，但应避免对 2 字关键词做精确匹配依赖。
- vec0 虚表（TEXT 主键声明）不可直接 `select rowid`，点查用 `where chunk_id = ?`。
- bge-small-zh-v1.5 的 max_seq_length=512：块文本超 512 token 尾部被截断
  （块目标 600 字 ≈ 600+ token，实际截断约 100 字）。检索质量影响待阶段 3 评估，
  若有问题可考虑减小块目标或改用支持长序列的模型（换机器后 bge-m3 仍是首选）。
- KNN 自洽验证通过：块以自身向量为查询时 distance=0，最近邻为同文章相邻块
  （重叠 100 字的设计在向量空间可观测生效）。

## 9. 验证结果（计划阶段 2 标准）

（索引构建完成后填写）


## 10. 断点续跑与全量构建（Hermes 接手补充，2026-08-31）

`index.py` 已加断点续跑（原计划的"后台构建随会话退出被杀"教训）：

- **progress 表**：chunk_id 主键 + done_at；每批（32 块）INSERT 后立即 commit
- 启动时读 progress 跳过已完成块；`--rebuild` 清库重来（默认续跑）
- 三连测通过：40 → 跳40写40 → 跳80写40，四表（chunks/progress/vec/fts）计数一致
- schema 全部 `CREATE TABLE IF NOT EXISTS`（续跑不撞表）；meta 每次全量覆盖

**监控进度**：
```bash
tail -f ~/personal_proj/wmyblog-ai/logs/index_build.log
# 或查库：
sqlite3 data/index.db "select count(*) from progress"   # 需先 load sqlite_vec 扩展
```

**中断后恢复**（同一命令直接重跑）：
```bash
cd ~/personal_proj/wmyblog-ai && .venv/bin/python -m wmyblog_rag.index >> logs/index_build.log 2>&1
```

实测 ~1.1s/块 × 14132 块 ≈ **4.3 小时**（今日 11:58 启动，预计 16:15 前后完成）。
构建由 Hermes 后台进程托管（proc_1836f666f3d0），完成自动通知。

已知限制补充：FTS trigram 最短 3 字符（见第 8 节）；512 token 截断约 100 字（见第 8 节）。

## 11. 阶段 2 验证结果（全量索引完成，2026-08-31 16:16）

- 四表计数一致：chunks = progress = chunks_vec = chunks_fts = **14252** ✓
  （article 2421 / comment 8618 / transcript 3213）
- 库大小 173.7MB，嵌入总耗时 12851s（~0.9s/块），构建期间 3 次 Hermes/网关重启
  均由断点续跑机制吸收（实际跨 2 个进程会话完成，验证了恢复路径）
- 抽样 2 块手查原文：文章（Trump 政策 2018）与播客（黑神话 2024-08-30）段落完整、
  与 JSONL 一致 ✓；两块的 KNN 自查 distance(self)=0、近邻为同文章/同节目相邻块 ✓

# 阶段 3 执行笔记（检索 + 生成 + CLI）

> 执行日期：2026-08-31；执行者：DSH（glm-5.3）
> 新增模块：retrieve.py（混合检索）、generate.py（GLM-5.3 调用）、cli.py（rag 入口）

## 12. 设计要点（应对第 8 节已知限制）

- **混合检索**：向量 KNN top-8 + FTS5 bm25 top-8 → RRF（k=60）→ top-5；
  每条结果带 id/article_id/source/title/date/text 及两路排名。
- **FTS 查询构造**：整句作 phrase 会要求连续出现、召回过低，改为问句滑窗取
  trigram 后 OR 展开 + `order by bm25()` 排序；问句不足 3 字符时 FTS 路置空
  （第 8 节 trigram 最短限制），仅用向量结果。
- **KNN 入参**：`embedding match ?` 接受 `json.dumps(emb.tolist())`（与建库时
  写入格式一致），实测命中自身 distance=0。
- **拒答设计**：检索结果原样送 LLM（不做阈值截断），由系统提示要求"检索资料
  不含相关信息时明确回答'语料中无相关信息'"；无检索结果时 generate 直接短路。
- **API key**：`cli._load_env()` 把仓库 `.env` 的 `ZAI_RAG_KEY` 注入环境
  （已存在的环境变量优先），key 不进代码/日志/git。
- **入口**：pyproject 注册 `[project.scripts] rag = "wmyblog_rag.cli:main"`
  （uv sync 生成 `.venv/bin/rag`）；reindex 子命令用 parse_known_args 把剩余
  参数原样转发 `wmyblog_rag.index.main`（argparse.REMAINDER 遇选项前缀
  行为不一致，弃用）。thinking 显式 `{"type": "enabled"}`。

## 13. 验证结果（计划阶段 3 标准，三例均通过）

### 例 1：`rag ask '王孟源怎么看中国的芯片产业'` → 带引用回答 ✓

```
根据语料，王孟源对中国芯片产业的看法主要有以下几点：

**1. 芯片战的战略地位已经改变**

王孟源指出，他八年前刚写博客时认为产业升级是真正的战线、也是一切内外大战略的最终目标，但这一判断的前提是全球化的环境。在 Trump 2017-2018 年挑起贸易战后，这个前提被打上问号；拜登继续加码封锁中国后变成两个问号；俄乌战争发生后，全球化已经死亡。因此产业升级已不再是主要战线，现在的主要战线在于外交（争取盟友）、军事（保障不受直接打击）和货币 [来源: 「习拜会」后的大国政治！, 2022-07-29]。

**2. 中国已全力建立自主芯片工业**

他认为，在昂萨系与第三世界之间的裂缝已无可弥补的情况下，中国不可能再依靠美国提供的芯片软件与设备，现在是百分之百地投入建立自己的芯片工业。而且在整个第三世界中，中国的芯片技术远远领先——因为排名第二的俄国，其最弱的科技恰恰就是芯片 [来源: 「习拜会」后的大国政治！, 2022-07-29]。

**3. 技术上 EUV 突破需约 10 年，但战略重要性已下降**

从纯技术角度看，他认为中国要解决 EUV 制程（即荷兰 ASML 控制的最先进光刻机），估计需要大约 10 年的数量级才能自制。但在战略上，其重要性一下子不见了：在新冷战、两个阵营对立的格局下，俄国、伊朗的芯片要跟谁买？即使中国只有 14 纳米制程，他们还是会抢着要。有了这么大的世界市场，最先进的制程就不再那么重要了 [来源: 「习拜会」后的大国政治！, 2022-07-29]。

**4. 关于成熟制程的主导权**

在同一对话中，主持人唐湘龙基于王孟源"全球化已崩解"的视角进一步指出：中国对最先进制程芯片的需求其实并不大（如华为被美国打压的例子所示），真正的关键在成熟制程芯片，而中国正在快速取得主导性 [来源: 「习拜会」后的大国政治！, 2022-07-29]。

（注：检索资料中另一条《预测中国半导体、AI及金融的未来》主要讨论金融界及产业结构话题，未包含王孟源对中国芯片产业的具体论述。）

引用来源:
  [1] 「习拜会」后的大国政治！（2022-07-29，transcript）id=220729[龙行天下]:30
  [2] 「习拜会」后的大国政治！（2022-07-29，transcript）id=220729[龙行天下]:34
  [3] 「习拜会」后的大国政治！（2022-07-29，transcript）id=220729[龙行天下]:29
  [4] 「习拜会」后的大国政治！（2022-07-29，transcript）id=220729[龙行天下]:33
  [5] 預測中國半導體、AI及金融的未來（2025-01-17，transcript）id=250117[龙行天下]:42
```

（引用格式、日期均取自检索块 title/date 字段；答案按引用列表逐条可溯源 ✓）

### 例 2：`rag ask '今天天气怎么样'` → 明确拒答 ✓

```
语料中无相关信息。检索资料均为王孟源博客的文章及访谈记录，涉及环保与全球暖化、俄乌冲突、欧洲能源等主题，不包含当日的实时天气信息。[来源: 【基礎科研】有關環保和全球暖化的幾點想法, 2017-08-11 23:48]
```

### 例 3：`rag ask '黑神话悟空' --no-llm` → 检索命中播客块 ✓

```
[1] (transcript) 小澤快逃啊！那是普丁的陷阱！ | 2024-08-30 | rrf=0.0320 vec=4 fts=1
[2] (transcript) 中國知識界的幾個嚴重問題！ | 2024-06-28 | rrf=0.0315 vec=2 fts=5
[3] (transcript) 中國知識界的幾個嚴重問題！ | 2024-06-28 | rrf=0.0311 vec=7 fts=2
[4] (transcript) 小澤快逃啊！那是普丁的陷阱！ | 2024-08-30 | rrf=0.0299 vec=6 fts=8
[5] (transcript) 小澤快逃啊！那是普丁的陷阱！ | 2024-08-30 | rrf=0.0164 vec=1 fts=None
    这个讲的其实就是他们自己的经历。……这个《黑神话：悟空》不但变成了隐性自传，……
```

（5 条全为 transcript 来源，[5] 直接命中提及《黑神话：悟空》的块，与阶段 2
抽样一致；RRF 两路排名互补可见——[5] 向量第 1 但 FTS 未命中）

### 其他

- `rag stats`：14252 块（article 2421 / comment 8618 / transcript 3213）、
  日期范围 2014-07-21 ~ 2026-08-21、库 173.7MB，与 meta 表一致 ✓
- `rag reindex --db /tmp/test_index.db --limit 5`：转发正常，临时库建 5 块 ✓
  （真库 data/index.db 未动）
