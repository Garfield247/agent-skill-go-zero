#!/usr/bin/env python3
# ==============================================================================
# Go 代码防静默吞参/吞返回值门禁钩子 (PreToolUse)
# 作用: 拦截往 .go 文件写入包含空白标识符赋值 (_ :=, _, _ := 等) 的代码，
#       驱动 AI 进行自检、规避静默吞参并按需补充防御性注释或正确消费。
# ==============================================================================
from __future__ import annotations

import json
import re
import sys
from typing import Final

EXEMPT_RE: Final[re.Pattern[str]] = re.compile(
    r"//\s*(?:NOTE|nolint|ignore|bypass|explicit|TODO)"
)
BLANK_IDENT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[^A-Za-z0-9_])_(?:[^A-Za-z0-9_]|$)"
)


def _extract_target_file(args: dict) -> str:
    for key in ("Path", "path", "TargetFile", "targetFile"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _extract_write_chunks(args: dict) -> list[str]:
    """提取所有拟写入或局部替换的代码块，统一检测多种编辑工具参数格式。"""
    chunks: list[str] = []
    for key in (
        "Content",
        "content",
        "Replacement",
        "replacement",
        "CodeContent",
        "codeContent",
        "ReplacementContent",
        "replacementContent",
    ):
        val = args.get(key)
        if isinstance(val, str) and val:
            chunks.append(val)

    for list_key, item_key in (
        ("Edits", "Replacement"),
        ("edits", "replacement"),
        ("ReplacementChunks", "ReplacementContent"),
        ("replacementChunks", "replacementContent"),
    ):
        items = args.get(list_key)
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    sub = item.get(item_key)
                    if isinstance(sub, str) and sub:
                        chunks.append(sub)
    return chunks


def find_blank_assign_violations(code: str) -> list[str]:
    """单次内存扫描拟写入代码，捕获未显式豁免的空白标识符短变量赋值。"""
    violations: list[str] = []
    for line_no, raw_line in enumerate(code.splitlines(), start=1):
        trimmed = raw_line.strip()
        if not trimmed or trimmed.startswith("//"):
            continue
        if EXEMPT_RE.search(trimmed):
            continue
        if ":=" in trimmed:
            left_part = trimmed.split(":=", 1)[0]
            if BLANK_IDENT_RE.search(left_part):
                violations.append(f"Line {line_no}: {trimmed}")
    return violations


def main() -> None:
    try:
        raw_input = sys.stdin.read()
        if not raw_input.strip():
            print(json.dumps({"decision": "allow"}))
            return

        payload = json.loads(raw_input)
        args = (payload.get("toolCall") or {}).get("args") or {}
        target_file = _extract_target_file(args)

        if not target_file.endswith(".go"):
            print(json.dumps({"decision": "allow"}))
            return

        chunks = _extract_write_chunks(args)
        if not chunks:
            print(json.dumps({"decision": "allow"}))
            return

        violations: list[str] = []
        for idx, chunk in enumerate(chunks, start=1):
            found = find_blank_assign_violations(chunk)
            if found:
                prefix = f"[Edit #{idx}] " if len(chunks) > 1 else ""
                violations.extend(f"{prefix}{item}" for item in found)

        if violations:
            sample = "\n".join(violations[:5])
            reason = (
                "【Go 代码质量门禁拦截】检测到拟写入的代码包含空白标识符赋值（存在静默吞参、吞 error 或丢弃返回值的风险）：\n"
                f"{sample}\n\n"
                "请执行以下决策之一并重新发起写入：\n"
                "1. 【修正参数】若该返回值或参数需要被消费或校验（特别是 error / context / 参数），请定义对应变量并做正确处理；\n"
                "2. 【显式豁免】若经业务评估确实无需消费该返回值，请在该行末尾补充明确注释说明丢弃原因（例如: `// NOTE: 忽略某某返回因...` 或 `// nolint`）。"
            )
            print(json.dumps({"decision": "deny", "reason": reason}, ensure_ascii=False))
            return

        print(json.dumps({"decision": "allow"}))
    except (json.JSONDecodeError, OSError, TypeError, ValueError, KeyError):
        # NOTE: PreToolUse 钩子异常必须安全放行，严禁因未知报文阻塞主流程
        print(json.dumps({"decision": "allow"}))


if __name__ == "__main__":
    main()
