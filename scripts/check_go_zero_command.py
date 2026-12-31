#!/usr/bin/env python3
# ==============================================================================
# go-zero 裸跑 goctl 命令前置硬门禁 (PreToolUse)
# 作用:
#   1. 精准识别复合 Shell 命令中的真实 goctl 代码生成调用（含全路径、环境变量前缀、子 Shell），
#      避免误杀 grep/git commit 等文本参数或 goctl --version 只读查询；
#   2. 修复顶层 payload.cwd / workspacePaths 读取，同时穿透解析命令中的 cd / -api / -dir / -src
#      及 Monorepo 子目录定位 Makefile，并自动提取可用 make 目标直接喂给 AI；
#   3. 即使未检测到 Makefile 也默认阻断提醒核对目录与模板参数，需显式 # bypass-goctl 才放行。
# ==============================================================================
from __future__ import annotations

import json
import re
import shlex
import sys
from pathlib import Path
from typing import Final

BYPASS_COMMENT_RE: Final[re.Pattern[str]] = re.compile(r"#\s*bypass-goctl\b", re.IGNORECASE)
SHELL_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"(?:&&|\|\||[;|\n`])|\$\(")
ENV_ASSIGN_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z_]\w*=.*$")
MAKE_TARGET_RE: Final[re.Pattern[str]] = re.compile(r"^([A-Za-z0-9_][A-Za-z0-9_.-]*)\s*:(?!=)")
GEN_TARGET_HINT_RE: Final[re.Pattern[str]] = re.compile(
    r"(api|rpc|proto|model|dao|gen|goctl|swagger|contract|apipost)", re.IGNORECASE
)
READONLY_GOCTL_FLAGS: Final[frozenset[str]] = frozenset({
    "-v", "--version", "version", "-h", "--help", "help", "env",
})
SHELL_WRAPPERS: Final[frozenset[str]] = frozenset({
    "env", "command", "nohup", "time", "nice",
})
IGNORED_SUBDIRS: Final[frozenset[str]] = frozenset({
    ".git", "node_modules", "vendor", ".venv", "venv", "dist", "build", "target",
})


def _strip_bypass_check(cmd: str) -> bool:
    return bool(BYPASS_COMMENT_RE.search(cmd))


def _tokenize_segment(seg: str) -> list[str]:
    cleaned = seg.strip().lstrip("(").rstrip(")").strip()
    if not cleaned or cleaned.startswith("#"):
        return []
    try:
        return shlex.split(cleaned, comments=True)
    except ValueError:
        # 引号未闭合等复杂片段退化为空格切分，宁可多检不可漏检
        return cleaned.split()


def _parse_command_context(cmd: str, base_cwd: Path | None) -> tuple[bool, list[Path]]:
    """
    解析整条 Shell 命令，返回:
      - is_mutating_goctl: 是否包含非只读的真实 goctl 命令调用
      - hinted_paths: 命令内通过 cd 或 goctl -api/-dir/-src 指向的路径列表
    """
    is_mutating_goctl = False
    hinted_paths: list[Path] = []
    current_dir = base_cwd

    def _resolve_arg_path(raw_arg: str) -> Path | None:
        if not raw_arg or raw_arg.startswith("$"):
            return None
        p = Path(raw_arg).expanduser()
        if not p.is_absolute() and current_dir is not None:
            p = current_dir / p
        return p

    for seg in SHELL_SPLIT_RE.split(cmd):
        tokens = _tokenize_segment(seg)
        if not tokens:
            continue

        # 剥离前置环境变量赋值 (如 GO111MODULE=on) 与常见包装命令 (如 env / command)
        idx = 0
        while idx < len(tokens) and (
            ENV_ASSIGN_RE.match(tokens[idx]) or tokens[idx] in SHELL_WRAPPERS
        ):
            idx += 1
        if idx >= len(tokens):
            continue

        prog = tokens[idx]
        args = tokens[idx + 1 :]
        prog_name = Path(prog).name

        # 追踪 cd <dir> 上下文切换
        if prog_name == "cd" and args:
            target = _resolve_arg_path(args[0])
            if target is not None:
                current_dir = target
                hinted_paths.append(target)
            continue

        # 递归检查 bash -c / sh -c / zsh -c 内嵌脚本中的 goctl 调用
        if prog_name in ("sh", "bash", "zsh") and len(args) >= 2 and args[0] in ("-c", "-lc"):
            sub_hit, sub_paths = _parse_command_context(args[1], current_dir)
            if sub_hit:
                is_mutating_goctl = True
            hinted_paths.extend(sub_paths)
            continue

        if prog_name == "goctl":
            # 纯只读查询（如 goctl --version / goctl env）免拦截
            if not args or (len(args) == 1 and args[0] in READONLY_GOCTL_FLAGS):
                continue
            if any(a in ("-h", "--help") for a in args):
                continue

            is_mutating_goctl = True
            if current_dir is not None:
                hinted_paths.append(current_dir)

            # 提取 -api / -dir / -src 等路径参数辅助精准定位所属子服务的 Makefile
            for i, tok in enumerate(args):
                val = ""
                if tok in ("-api", "--api", "-dir", "--dir", "-d", "-src", "--src", "-home") and i + 1 < len(args):
                    val = args[i + 1]
                elif tok.startswith(("-api=", "--api=", "-dir=", "--dir=", "-src=", "--src=")):
                    val = tok.split("=", 1)[1]
                if val:
                    rp = _resolve_arg_path(val)
                    if rp is not None:
                        hinted_paths.append(rp)

    return is_mutating_goctl, hinted_paths


def _find_makefile_in_dir(d: Path) -> Path | None:
    for name in ("Makefile", "makefile", "GNUmakefile"):
        candidate = d / name
        try:
            if candidate.is_file():
                return candidate.resolve()
        except OSError:
            continue
    return None


def _discover_makefiles(payload: dict, hinted_paths: list[Path]) -> list[Path]:
    """沿命令目标路径、Agent cwd 与 workspacePaths 双向（父级回溯 + Monorepo 子目录）搜寻 Makefile。"""
    found: list[Path] = []

    def _add(mf: Path | None) -> None:
        if mf is not None and mf not in found:
            found.append(mf)

    anchors: list[Path] = list(hinted_paths)
    raw_cwd = payload.get("cwd")
    if isinstance(raw_cwd, str) and raw_cwd.strip():
        anchors.append(Path(raw_cwd.strip()).expanduser())

    ws_roots: list[Path] = []
    for wp in payload.get("workspacePaths") or []:
        if isinstance(wp, str) and wp.strip():
            p = Path(wp.strip()).expanduser()
            ws_roots.append(p)
            anchors.append(p)

    # 1. 从所有锚点向上回溯最多 6 层父目录
    for anchor in anchors:
        curr = anchor
        try:
            if curr.exists() and curr.is_file():
                curr = curr.parent
        except OSError:
            pass
        for _ in range(6):
            _add(_find_makefile_in_dir(curr))
            if curr.parent == curr:
                break
            curr = curr.parent

    # 2. 对工作区根目录向下浅扫 2 层子目录（适配多服务 Monorepo 布局）
    for root in ws_roots:
        try:
            if not root.is_dir():
                continue
            for sub1 in sorted(root.iterdir()):
                if not sub1.is_dir() or sub1.is_symlink() or sub1.name.startswith(".") or sub1.name in IGNORED_SUBDIRS:
                    continue
                _add(_find_makefile_in_dir(sub1))
                for sub2 in sorted(sub1.iterdir()):
                    if not sub2.is_dir() or sub2.is_symlink() or sub2.name.startswith(".") or sub2.name in IGNORED_SUBDIRS:
                        continue
                    _add(_find_makefile_in_dir(sub2))
        except OSError:
            continue

    return found


def _extract_make_targets(makefile: Path) -> tuple[list[str], list[str]]:
    """提取 Makefile 中定义的构建目标，优先拆分契约生成相关目标与常规目标。"""
    gen_targets: list[str] = []
    other_targets: list[str] = []
    try:
        with makefile.open("rb") as f:
            text = f.read(65536).decode("utf-8", errors="ignore")
    except OSError:
        return gen_targets, other_targets

    for line in text.splitlines():
        m = MAKE_TARGET_RE.match(line)
        if not m:
            continue
        target = m.group(1)
        if target == ".PHONY" or target.startswith("."):
            continue
        if GEN_TARGET_HINT_RE.search(target):
            if target not in gen_targets:
                gen_targets.append(target)
        elif target not in other_targets:
            other_targets.append(target)
    return gen_targets, other_targets


def main() -> None:
    try:
        raw_input = sys.stdin.read()
        if not raw_input.strip():
            print(json.dumps({"decision": "allow"}))
            return

        payload = json.loads(raw_input)
        args = (payload.get("toolCall") or {}).get("args") or {}
        cmd = args.get("CommandLine") or args.get("commandLine") or ""
        if not isinstance(cmd, str) or "goctl" not in cmd:
            print(json.dumps({"decision": "allow"}))
            return

        if _strip_bypass_check(cmd):
            print(json.dumps({"decision": "allow"}))
            return

        raw_cwd = payload.get("cwd") or args.get("Cwd") or args.get("cwd") or ""
        base_cwd = Path(raw_cwd).expanduser() if isinstance(raw_cwd, str) and raw_cwd.strip() else None

        is_mutating_goctl, hinted_paths = _parse_command_context(cmd, base_cwd)
        if not is_mutating_goctl:
            print(json.dumps({"decision": "allow"}))
            return

        makefiles = _discover_makefiles(payload, hinted_paths)
        if makefiles:
            mf_summaries: list[str] = []
            for mf in makefiles[:3]:
                gen_t, other_t = _extract_make_targets(mf)
                shown = gen_t[:10] if gen_t else other_t[:8]
                target_desc = f"（检测到标准目标: {', '.join(f'`make {t}`' for t in shown)}）" if shown else ""
                mf_summaries.append(f"- `{mf}` {target_desc}".strip())

            reason = (
                f"【go-zero 构建门禁刚性拦截】严禁在终端直接裸跑 `goctl` 生成命令：`{cmd.strip()}`！\n\n"
                "裸跑 `goctl` 会遗漏项目定制的本地 `template/` 模板、`--style` 蛇形命名规约及生成后处理脚本，产生违规脏代码。\n"
                "已在当前工作区定位到以下 `Makefile`：\n"
                f"{chr(10).join(mf_summaries)}\n\n"
                "请直接切入对应服务目录执行上述 `make <target>`（如 `make gen-api` / `make gen-model`）；"
                "若 `Makefile` 确无所需子目标，请先向用户确认并在 `Makefile` 中补齐封装，严禁绕过 `Makefile` 手敲 `goctl`。"
            )
            print(json.dumps({"decision": "deny", "reason": reason}, ensure_ascii=False))
            return

        # 未找到 Makefile 时也不再静默放行，防止因工作目录偏移导致漏拦或无规范模板裸生成
        reason_no_mf = (
            f"【go-zero 构建门禁安全拦截】检测到尝试直接执行 `goctl` 命令：`{cmd.strip()}`，且在当前路径未定位到 `Makefile`！\n\n"
            "请先核查：\n"
            "1. 是否未切入正确的微服务子项目根目录（请先在仓库内检索是否存在 `Makefile`）；\n"
            "2. 若确属全新初始化且尚无 `Makefile` 的独立项目，经用户确认需直调 `goctl` 时，请核对齐全 `--style` 与 `-home` 模板参数，"
            "并在命令末尾显式附加 `# bypass-goctl` 豁免注释后重试。"
        )
        print(json.dumps({"decision": "deny", "reason": reason_no_mf}, ensure_ascii=False))
    except (json.JSONDecodeError, OSError, TypeError, ValueError, KeyError):
        # NOTE: PreToolUse 钩子异常必须安全放行，防止未知报文卡死终端调用
        print(json.dumps({"decision": "allow"}))


if __name__ == "__main__":
    main()
