#!/usr/bin/env python3
# ==============================================================================
# go-zero *.api 契约结构体字段行内注释强制门禁 (PreToolUse)
# 作用: 拦截往 *.api 文件写入缺少行尾注释 (// 中文含义与枚举说明) 的出入参结构体具名字段，
#       消除“看似自明的字段不写注释”导致的 Swagger/Apipost 接口字典空白问题。
# ==============================================================================
from __future__ import annotations

import json
import re
import sys
from typing import Final

API_KEYWORDS: Final[frozenset[str]] = frozenset({
    "syntax",
    "info",
    "import",
    "type",
    "struct",
    "service",
    "returns",
    "get",
    "post",
    "put",
    "delete",
    "patch",
    "head",
    "options",
})

BYPASS_RE: Final[re.Pattern[str]] = re.compile(
    r"//\s*(?:nolint:api-comment|NOTE:\s*bypass-api-comment)", re.IGNORECASE
)
# 带反引号 Struct Tag 的具名字段（覆盖全文件写入及无外层 type 上下文的局部单行 edit_file）
TAGGED_FIELD_RE: Final[re.Pattern[str]] = re.compile(
    r"^([A-Za-z_]\w*)\s+([^`]+?)\s*`[^`]+`\s*$"
)
# type 结构体花括号内部的无 Tag 具名字段（如 Total int64 / Items []OrderItem）
UNTAGGED_FIELD_RE: Final[re.Pattern[str]] = re.compile(
    r"^([A-Za-z_]\w*)\s+(\*?(?:\[\s*\]|map\[[^\]]+\])*[A-Za-z_][\w\.]*)\s*$"
)
TYPE_GROUP_OPEN_RE: Final[re.Pattern[str]] = re.compile(r"^type\s*\(\s*$")
SINGLE_STRUCT_OPEN_RE: Final[re.Pattern[str]] = re.compile(
    r"^type\s+[A-Za-z_]\w*(?:\s+struct)?\s*\{\s*$"
)
GROUP_STRUCT_OPEN_RE: Final[re.Pattern[str]] = re.compile(
    r"^[A-Za-z_]\w*(?:\s+struct)?\s*\{\s*$"
)
NON_STRUCT_PAREN_OPEN_RE: Final[re.Pattern[str]] = re.compile(r"^(?:info|@server)\s*\(\s*$")
SERVICE_OPEN_RE: Final[re.Pattern[str]] = re.compile(r"^service\s+[\w-]+\s*\{\s*$")


def _extract_target_file(args: dict) -> str:
    for key in ("Path", "path", "TargetFile", "targetFile"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _extract_write_chunks(args: dict) -> list[str]:
    """独立提取每次写入或局部替换的代码块，避免跨不相邻 Edits 拼接造成括号错位。"""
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


def _split_code_and_comment(line: str, in_block_comment: bool) -> tuple[str, str, bool]:
    """剥离代码与行内注释，严格屏蔽反引号 Tag (如 default=https://...) 与引号内的 // 干扰。"""
    code_chars: list[str] = []
    comment_parts: list[str] = []
    in_backtick = False
    in_double = False
    in_single = False
    i = 0
    n = len(line)

    while i < n:
        ch = line[i]
        nxt = line[i + 1] if i + 1 < n else ""

        if in_block_comment:
            end_idx = line.find("*/", i)
            if end_idx == -1:
                comment_parts.append(line[i:])
                return "".join(code_chars), " ".join(comment_parts).strip(), True
            comment_parts.append(line[i:end_idx])
            in_block_comment = False
            i = end_idx + 2
            continue

        if in_backtick:
            code_chars.append(ch)
            if ch == "`":
                in_backtick = False
            i += 1
            continue

        if in_double:
            code_chars.append(ch)
            if ch == "\\" and i + 1 < n:
                code_chars.append(nxt)
                i += 2
                continue
            if ch == '"':
                in_double = False
            i += 1
            continue

        if in_single:
            code_chars.append(ch)
            if ch == "\\" and i + 1 < n:
                code_chars.append(nxt)
                i += 2
                continue
            if ch == "'":
                in_single = False
            i += 1
            continue

        if ch == "`":
            in_backtick = True
            code_chars.append(ch)
            i += 1
            continue
        if ch == '"':
            in_double = True
            code_chars.append(ch)
            i += 1
            continue
        if ch == "'":
            in_single = True
            code_chars.append(ch)
            i += 1
            continue

        if ch == "/" and nxt == "/":
            comment_parts.append(line[i + 2 :])
            break

        if ch == "/" and nxt == "*":
            end_idx = line.find("*/", i + 2)
            if end_idx == -1:
                comment_parts.append(line[i + 2 :])
                in_block_comment = True
                break
            comment_parts.append(line[i + 2 : end_idx])
            i = end_idx + 2
            continue

        code_chars.append(ch)
        i += 1

    return "".join(code_chars), " ".join(comment_parts).strip(), in_block_comment


def find_uncommented_fields(chunk: str) -> list[str]:
    """扫描单个写入块中缺失行内注释的 .api 结构体具名字段。"""
    if BYPASS_RE.search(chunk):
        return []

    violations: list[str] = []
    in_block_comment = False
    in_non_struct_paren = False
    service_brace_depth = 0
    in_type_group = False
    in_struct = False

    for line_no, raw_line in enumerate(chunk.splitlines(), start=1):
        code_raw, comment_text, in_block_comment = _split_code_and_comment(raw_line, in_block_comment)
        code = code_raw.strip()
        if not code:
            continue

        # 1. 排除 info(...) 与 @server(...) 圆括号配置块
        if in_non_struct_paren:
            if code == ")" or code.endswith(")"):
                in_non_struct_paren = False
            continue
        if NON_STRUCT_PAREN_OPEN_RE.match(code):
            in_non_struct_paren = True
            continue

        # 2. 排除 service xxx { ... } 路由声明块
        if service_brace_depth > 0:
            service_brace_depth = max(service_brace_depth + code.count("{") - code.count("}"), 0)
            continue
        if SERVICE_OPEN_RE.match(code):
            service_brace_depth = 1
            continue

        # 3. 维护 type (...) 与结构体 { ... } 状态机
        if not in_struct:
            if TYPE_GROUP_OPEN_RE.match(code):
                in_type_group = True
                continue
            if in_type_group and code == ")":
                in_type_group = False
                continue
            if SINGLE_STRUCT_OPEN_RE.match(code):
                in_struct = True
                continue
            if GROUP_STRUCT_OPEN_RE.match(code):
                first_tok = code.split()[0]
                if first_tok not in API_KEYWORDS:
                    in_struct = True
                    continue
        else:
            if code == "}" or code.startswith("}"):
                in_struct = False
                continue

        # 4. 检测带反引号 Struct Tag 的具名字段（即使局部 edit_file 无外层 type { 也能精准捕获）
        tagged_match = TAGGED_FIELD_RE.match(code)
        if tagged_match:
            field_name = tagged_match.group(1)
            if field_name not in API_KEYWORDS and not comment_text:
                violations.append(f"Line {line_no}: {raw_line.strip()}")
            continue

        # 5. 检测处于结构体块内部的无 Tag 具名字段（自动豁免单标识符匿名嵌入如 PageReq）
        if in_struct:
            untagged_match = UNTAGGED_FIELD_RE.match(code)
            if untagged_match:
                field_name = untagged_match.group(1)
                if field_name not in API_KEYWORDS and not comment_text:
                    violations.append(f"Line {line_no}: {raw_line.strip()}")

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

        if not target_file.endswith(".api"):
            print(json.dumps({"decision": "allow"}))
            return

        chunks = _extract_write_chunks(args)
        if not chunks:
            print(json.dumps({"decision": "allow"}))
            return

        all_violations: list[str] = []
        for idx, chunk in enumerate(chunks, start=1):
            found = find_uncommented_fields(chunk)
            if found:
                prefix = f"[Edit #{idx}] " if len(chunks) > 1 else ""
                all_violations.extend(f"{prefix}{item}" for item in found)

        if all_violations:
            sample = "\n".join(all_violations[:8])
            more_hint = f"\n...（另有 {len(all_violations) - 8} 处字段未列出）" if len(all_violations) > 8 else ""
            reason = (
                f"【go-zero API 契约字段注释门禁拦截】检测到拟写入 `{target_file}` 的出入参结构体存在缺少行内注释的字段：\n"
                f"{sample}{more_hint}\n\n"
                "根据 go-zero 契约规范（SSOT 接口文档生成红线）：\n"
                "1. `.api` 出入参结构体的**每一个具名字段行尾**必须携带 `// <中文业务含义>` 行内注释（不受“自明性免注释”豁免）；\n"
                "2. 状态/类型/布尔等枚举字段必须列明完整取值映射（如 `// 状态: 0停用 1启用`），时间与金额/时长字段须注明格式或量纲（如 `// 创建时间(YYYY-MM-DD HH:MM:SS)`、`// 金额(单位:分)`）；\n"
                "3. 请补齐上述缺失字段的行尾注释后重新发起写入（特殊三方透传结构确需豁免可添加 `// nolint:api-comment`）。"
            )
            print(json.dumps({"decision": "deny", "reason": reason}, ensure_ascii=False))
            return

        print(json.dumps({"decision": "allow"}))
    except (json.JSONDecodeError, OSError, TypeError, ValueError, KeyError):
        # NOTE: PreToolUse 钩子异常必须安全放行，严禁因未知报文阻塞主流程
        print(json.dumps({"decision": "allow"}))


if __name__ == "__main__":
    main()
