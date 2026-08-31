"""生成：调 GLM-5.3（bigmodel.cn coding 端点，openai SDK）基于检索结果回答。

- API key 读环境变量 ZAI_RAG_KEY（不入代码/日志/git）
- thinking 显式 enabled（GLM-5.3 始终思考，不支持 disabled）
- 系统提示：中文、逐论断 [来源: 标题, 日期] 引用、语料不支持时明确说明、不编造

用法:
    from wmyblog_rag.generate import answer
    text = answer("问题", retrieved_chunks)
"""
import os

MODEL = "glm-5.3"
BASE_URL = "https://open.bigmodel.cn/api/coding/paas/v4"
TIMEOUT = 300  # 思考模型响应较长，放宽超时

SYSTEM_PROMPT = """你是王孟源博客语料的问答助手，只依据下面提供的检索资料回答问题。规则：
1. 用中文回答。
2. 每个论断之后必须附引用，格式为 [来源: 标题, 日期]，其中标题和日期取自所依据资料条目的标题与日期字段。
3. 如果检索资料不包含与问题相关的信息，或不足以回答问题，明确回答"语料中无相关信息"，不要编造。
4. 不要使用检索资料之外的知识补充回答。"""


def build_messages(question: str, chunks: list[dict]) -> list[dict]:
    """问题 + 检索块 -> chat messages（编号仅供资料内部标识）。"""
    parts = [f"[{i}] 标题: {c['title']} | 日期: {c['date']} | 来源类型: {c['source']}\n{c['text']}"
             for i, c in enumerate(chunks, 1)]
    user = (f"问题: {question}\n\n检索资料如下（引用时使用各条的标题与日期，不要用编号）：\n\n"
            + "\n\n".join(parts))
    return [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user}]


def answer(question: str, chunks: list[dict], model: str = MODEL) -> str:
    """检索块 -> GLM-5.3 的回答文本。无检索结果时直接短路返回。"""
    if not chunks:
        return "语料中无相关信息。"
    api_key = os.environ.get("ZAI_RAG_KEY")
    if not api_key:
        raise SystemExit("错误: 未设置环境变量 ZAI_RAG_KEY（见仓库 .env）")

    from openai import OpenAI
    client = OpenAI(base_url=BASE_URL, api_key=api_key, timeout=TIMEOUT)
    resp = client.chat.completions.create(
        model=model,
        messages=build_messages(question, chunks),
        extra_body={"thinking": {"type": "enabled"}},
    )
    return resp.choices[0].message.content
