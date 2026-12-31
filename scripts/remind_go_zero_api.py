#!/usr/bin/env python3
# ==============================================================================
# go-zero .api 契约编辑提醒钩子 (PreInvocation)
# 作用: 当检测到模型刚刚编辑了 *.api 文件时，在下一次推理前动态注入 ephemeralMessage，
#       提醒 AI 使用 Makefile 命令重新生成，严禁裸跑 goctl 或手动篡改自动生成的文件。
# ==============================================================================
import json
import os
import sys

def main():
    try:
        raw_input = sys.stdin.read()
        if not raw_input.strip():
            print(json.dumps({"injectSteps": []}))
            return

        payload = json.loads(raw_input)
        transcript_path = payload.get("transcriptPath")
        if not transcript_path or not os.path.exists(transcript_path):
            print(json.dumps({"injectSteps": []}))
            return

        # 读取 transcript.jsonl 的最后若干条记录
        with open(transcript_path, "r", encoding="utf-8") as f:
            lines = f.readlines()

        # 逆序向前检索最近的模型工具调用动作
        recent_edited_api = False
        for line in reversed(lines[-15:]):
            line_str = line.strip()
            if not line_str:
                continue
            try:
                step = json.loads(line_str)
            except Exception:
                continue

            tool_calls = step.get("tool_calls", [])
            for tc in tool_calls:
                name = tc.get("name", "")
                if name in (
                    "write_file",
                    "edit_file",
                    "write_to_file",
                    "replace_file_content",
                    "multi_replace_file_content",
                ):
                    args = tc.get("args", {})
                    target_file = (
                        args.get("Path") or
                        args.get("path") or
                        args.get("TargetFile") or 
                        args.get("targetFile") or 
                        ""
                    ).strip().strip('"').strip("'")
                    
                    if target_file.endswith(".api"):
                        recent_edited_api = True
                        break
            if recent_edited_api:
                break

        if recent_edited_api:
            reminder_text = (
                "【go-zero 契约与构建提醒】检测到你刚刚编辑了 .api 契约文件。请务必遵循以下工程规范：\n"
                "1. 严禁直接手动编辑由 goctl 自动生成的代码（如 internal/types/types.go、internal/handler/*）；\n"
                "2. 严禁在终端直接裸跑 `goctl` 命令（如 `goctl api go`）；\n"
                "3. 请确认所有出入参字段已标注行尾中文/枚举注释与路由 @doc，并查阅根目录 Makefile 执行标准生成命令（如 `make api` 或 `make gen-api`）同步更新契约代码。"
            )
            print(json.dumps({
                "injectSteps": [
                    {
                        "systemMessage": {
                            "systemMessage": reminder_text
                        }
                    }
                ]
            }, ensure_ascii=False))
        else:
            print(json.dumps({"injectSteps": []}))

    except Exception:
        # 异常兜底，放行保证主流程不受阻
        print(json.dumps({"injectSteps": []}))

if __name__ == "__main__":
    main()
