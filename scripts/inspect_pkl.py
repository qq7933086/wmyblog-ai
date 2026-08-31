#!/usr/bin/env python3
"""用 pickletools 干跑检查 pkl 的安全性与结构，绝不执行反序列化。

- 安全检查：列出 GLOBAL/STACK_GLOBAL/REDUCE/NEWOBJ 等可触发任意调用的操作码，
  只有当引用的全是标准库数据结构重建函数时才允许后续 pickle.load。
- 结构推断：打印顶层构造操作码序列 + 常见字符串常量（往往是字段名/键名），
  据此决定解析器写法，不直接 load。

用法:
    python scripts/inspect_pkl.py            # 检查默认的全部核心 pkl
    python scripts/inspect_pkl.py a.pkl b.pkl
"""
import argparse
import pickletools
import sys
from collections import Counter
from pathlib import Path

# 允许出现的 GLOBAL 目标（标准库的数据结构重建，无副作用）
SAFE_GLOBALS = {
    ("collections", "OrderedDict"),
    ("copyreg", "_reconstructor"),
    ("copyreg", "__newobj__"),
    ("_codecs", "encode"),
    ("_codecs", "decode"),
    ("builtins", "set"),
}

# 可触发代码执行的操作码（EXT*:注册表扩展，同样危险）
DANGEROUS_OPS = {"GLOBAL", "STACK_GLOBAL", "REDUCE", "NEWOBJ", "NEWOBJ_EX",
                 "EXT1", "EXT2", "EXT4"}

# 协议头之后的顶层构造操作码（据此判断顶层类型）
TOP_TYPE = {
    "EMPTY_DICT": "dict", "EMPTY_LIST": "list", "EMPTY_SET": "set",
    "EMPTY_TUPLE": "tuple", "SHORT_BINUNICODE": "str", "BINUNICODE": "str",
    "BININT": "int", "BININT1": "int", "BININT2": "int", "BINFLOAT": "float",
    "NONE": "None", "FROZENSET": "frozenset", "BYTEARRAY8": "bytes",
}

# 默认检查的 pkl（相对上游 data 目录）
DEFAULT_PKLS = ["article.pkl", "comment.pkl", "transcript.pkl",
                "transcript_data.pkl", "tag.pkl", "guest.pkl", "guestbook.pkl"]

UPSTREAM_DATA = Path(__file__).resolve().parent.parent / ".upstream/wmyblog/data"


def inspect(path: Path, head_n: int = 60, top_strings: int = 40) -> bool:
    """干跑单个 pkl，返回是否判定为可安全 load。"""
    data = path.read_bytes()
    try:
        ops = list(pickletools.genops(data))
    except Exception as e:  # pickletools 解析失败说明不是合法 pickle
        print(f"  [错误] pickletools 解析失败: {e}")
        return False

    # --- 1. 危险操作码检查 ---
    globals_found = []   # (模块, 名称) 对
    stack = []           # 模拟栈以解析 STACK_GLOBAL（模块/名在栈顶两元素）
    danger_count = Counter()
    for op, arg, _pos in ops:
        if op.name == "GLOBAL" and arg:
            parts = arg.split()
            if len(parts) == 2:
                globals_found.append((parts[0], parts[1]))
            danger_count["GLOBAL"] += 1
        elif op.name == "STACK_GLOBAL":
            if len(stack) >= 2:
                globals_found.append((stack[-2], stack[-1]))
            danger_count["STACK_GLOBAL"] += 1
        elif op.name in ("REDUCE", "NEWOBJ", "NEWOBJ_EX",
                         "EXT1", "EXT2", "EXT4"):
            danger_count[op.name] += 1
        # 维护一个只存字符串/None 的简化栈，供 STACK_GLOBAL 取参
        if op.name in ("SHORT_BINUNICODE", "BINUNICODE", "UNICODE"):
            stack.append(str(arg))
        elif op.name in ("BININT", "BININT1", "BININT2", "LONG1"):
            stack.append(str(arg))
        elif op.name == "NONE":
            stack.append(None)
        else:
            stack.append(None)
        if len(stack) > 64:
            stack = stack[-32:]

    unsafe = [g for g in globals_found if g not in SAFE_GLOBALS]
    # 只有当危险操作码全部来自白名单 GLOBAL 时才放行
    safe_to_load = (not danger_count or
                    (not unsafe and not danger_count.get("EXT1")
                     and not danger_count.get("EXT2")
                     and not danger_count.get("EXT4")))

    print(f"\n=== {path.name} ({path.stat().st_size / 1e6:.1f} MB, "
          f"{len(ops)} 个操作码) ===")

    # --- 2. 顶层类型与结构 ---
    after_proto = [(op, arg) for op, arg, _ in ops if op.name != "PROTO"]
    top = "?"
    for op, arg in after_proto:
        if op.name in TOP_TYPE:
            top = TOP_TYPE[op.name]
            break
        if op.name == "MARK":  # MARK 先于容器内容出现说明是 dict/list 的标记
            continue
        break
    print(f"顶层类型: {top}")

    print(f"操作码频次 top10: "
          f"{Counter(op.name for op, _, _ in ops).most_common(10)}")

    # --- 3. 危险操作码报告 ---
    if danger_count:
        uniq = sorted(set(globals_found))
        print(f"⚠ 全局引用 {dict(danger_count)}，涉及模块: {uniq}")
        print(f"  白名单内: {len(globals_found) - len(unsafe)}/{len(globals_found)}"
              f" -> {'✓ 可安全 load' if safe_to_load else '✗ 存在白名单外引用，禁止 load'}")
        if unsafe:
            print(f"  ✗ 白名单外: {sorted(set(unsafe))}")
    else:
        print("✓ 无任何 GLOBAL/REDUCE/NEWOBJ/EXT 操作码，纯数据 pickle，可安全 load")

    # --- 4. 字符串常量统计（推断字段名/键名） ---
    strs = Counter()
    for op, arg, _ in ops:
        if op.name in ("SHORT_BINUNICODE", "BINUNICODE") and arg:
            s = str(arg)
            if 1 < len(s) <= 40 and not s.isdigit():
                strs[s] += 1
    common = [(s, c) for s, c in strs.most_common(top_strings)
              if c >= 3]  # 出现多次的更可能是字段名
    if common:
        print(f"高频字符串（疑似字段名/键名）: {common[:20]}")

    # --- 5. 开头操作码回放（人肉核对结构用） ---
    print(f"前 {head_n} 个操作码:")
    for op, arg, pos in ops[:head_n]:
        a = f" {arg!r}" if arg is not None else ""
        print(f"  {pos:6d} {op.name}{a}")

    return safe_to_load


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("pkls", nargs="*", help="pkl 文件路径；缺省检查上游核心 pkl")
    ap.add_argument("--head", type=int, default=60, help="回放开头操作码数")
    args = ap.parse_args()

    paths = [Path(p) for p in args.pkls] if args.pkls else \
        [UPSTREAM_DATA / n for n in DEFAULT_PKLS]

    verdicts = {}
    for p in paths:
        if not p.exists():
            print(f"[跳过] 不存在: {p}")
            continue
        verdicts[p.name] = inspect(p, args.head)

    print("\n=== 安全判定汇总 ===")
    for name, ok in verdicts.items():
        print(f"  {'✓' if ok else '✗'} {name}")


if __name__ == "__main__":
    sys.exit(main())
