# -*- coding: utf-8 -*-
"""
把 Claude Code 会话的 JSONL 转录文件转换成逐字 Markdown 对话记录。

用法：python convert_transcript.py <transcript.jsonl> [输出.md]
transcript.jsonl 来自会话导出的 zip 包（解压后根目录里的那个文件）。
"""
import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

CONFIG = Path(__file__).with_name("config.local.json")
TITLE = "# 会话逐字记录"
INTRO = (
    "本记录由会话转录文件自动生成：用户与 Claude 的文字逐字保留；"
    "省略思考过程和一般工具返回结果，保留工具摘要、错误信息及子任务详情。"
)


def shorten(s, n=80):
    if s is None:
        s = ""
    s = " ".join(str(s).split())
    if len(s) > n:
        s = s[: n - 1].rstrip() + "…"
    return s


def get_text(content):
    """从 tool_result / message content 中提取纯文本"""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for b in content:
            if isinstance(b, dict):
                if b.get("type") == "text":
                    parts.append(b.get("text", ""))
                elif b.get("type") == "tool_reference":
                    parts.append("[tool: %s]" % b.get("tool_name"))
                elif b.get("type") == "image":
                    parts.append("[图片]")
        return "\n".join(parts)
    return str(content)


PASTED_RE = re.compile(r'<pasted_content[^>]*>(.*?)</pasted_content[^>]*>', re.DOTALL)
SYS_REMINDER_RE = re.compile(r'<system-reminder>.*?</system-reminder>', re.DOTALL)
TASK_NOTIF_RE = re.compile(r'<task-notification>.*?</task-notification>', re.DOTALL)
SYS_NOTIF_RE = re.compile(r'\[SYSTEM NOTIFICATION.*?(?:\n\n|$)', re.DOTALL)
TOOL_LOADED_RE = re.compile(r'^\s*Tool loaded\.\s*$', re.MULTILINE)


def pasted_to_blockquote(m):
    inner = m.group(1).strip("\n")
    lines = inner.split("\n")
    return "\n".join("> " + ln for ln in lines)


def process_user_text(text):
    """去掉用户消息里的注入内容，pasted_content 转成引用块"""
    text = PASTED_RE.sub(pasted_to_blockquote, text)
    text = SYS_REMINDER_RE.sub("", text)
    text = TASK_NOTIF_RE.sub("", text)
    text = SYS_NOTIF_RE.sub("", text)
    text = TOOL_LOADED_RE.sub("", text)
    return text.strip("\n")


def tool_summary(name, inp):
    inp = inp or {}
    if name == "Agent":
        return inp.get("description", "")
    if name in ("Bash", "PowerShell"):
        desc = inp.get("description")
        if desc:
            return desc
        return shorten(inp.get("command", ""))
    if name in ("Read", "Write", "Edit", "NotebookEdit"):
        return inp.get("file_path", "")
    if name == "WebSearch":
        return inp.get("query", "")
    if name == "WebFetch":
        url = inp.get("url", "")
        prompt = inp.get("prompt", "")
        return shorten((url + "  " + prompt).strip())
    if name == "ToolSearch":
        return inp.get("query", "")
    if name == "SendUserFile":
        files = inp.get("files", [])
        cap = inp.get("caption", "")
        s = ", ".join(files)
        if cap:
            s += "  " + cap
        return shorten(s, 100)
    if name == "ListAgents":
        return "查看当前可用的 agent 列表"
    if name == "SendMessage":
        return "to=%s：%s" % (inp.get("to", ""), inp.get("summary") or shorten(inp.get("message", ""), 50))
    if name == "TaskStop":
        return shorten(json.dumps(inp, ensure_ascii=False))
    if name == "Glob":
        return inp.get("pattern", "")
    if name == "Grep":
        return shorten(inp.get("pattern", ""))
    # 通用兜底
    return shorten(json.dumps(inp, ensure_ascii=False))


def load_config():
    if not CONFIG.exists():
        return {}
    config = json.loads(CONFIG.read_text(encoding="utf-8-sig"))
    if not isinstance(config, dict) or not isinstance(config.get("title", TITLE), str):
        raise ValueError("配置应为对象，title 应为字符串")
    rules = config.get("replacements", [])
    if not isinstance(rules, list) or not all(
        isinstance(pair, list) and len(pair) == 2 and all(isinstance(x, str) for x in pair)
        and pair[0] for pair in rules
    ):
        raise ValueError("replacements 应为字符串对的列表，原字符串不能为空")
    return config


def read_lines(path, parser):
    try:
        with path.open(encoding="utf-8-sig") as source:
            yield from source
    except UnicodeDecodeError:
        parser.error(f"{path} 需要 UTF-8 编码，请先转换再导出")
    except OSError as exc:
        parser.error(str(exc))


def main():
    parser = argparse.ArgumentParser(description="把 Claude Code 的 JSONL 转录转换为 Markdown")
    parser.add_argument("src", type=Path)
    parser.add_argument("dst", type=Path, nargs="?", default=Path("会话记录_逐字.md"))
    args = parser.parse_args()
    try:
        if args.dst.exists() and args.src.samefile(args.dst):
            parser.error("输出路径与输入文件相同")
    except OSError as exc:
        parser.error(str(exc))
    try:
        config = load_config()
    except (OSError, ValueError) as exc:
        parser.error(f"{CONFIG.name}：{exc}")
    stats = Counter()

    seen_uuid = set()
    tool_map = {}  # tool_use_id -> name

    out = []
    current_role = [None]  # 用 list 包一层方便闭包里修改

    def ensure_heading(role):
        if role != current_role[0]:
            out.append("")
            if role == "user":
                out.append("## 🧑 用户")
                stats["user_headings"] += 1
            else:
                out.append("## 🤖 Claude")
                stats["assistant_headings"] += 1
            out.append("")
            current_role[0] = role

    dropped = Counter()

    def add_record(obj):
        if not isinstance(obj, dict):
            raise ValueError("记录应为 JSON 对象")
        t = obj.get("type")
        if t not in ("user", "assistant"):
            dropped["type:" + str(t)] += 1
            return

        u = obj.get("uuid")
        if u is not None and not isinstance(u, str):
            raise ValueError("uuid 应为字符串")
        if u:
            if u in seen_uuid:
                dropped["dup_uuid"] += 1
                return
            seen_uuid.add(u)

        if obj.get("isSidechain"):
            dropped["sidechain"] += 1
            return

        if obj.get("isMeta"):
            dropped["isMeta_image_companion"] += 1
            return

        msg = obj.get("message")
        if not isinstance(msg, dict):
            raise ValueError("缺少 message 对象")
        content = msg.get("content")
        if not isinstance(content, (str, list)):
            raise ValueError("message.content 应为文本或列表")

        if t == "assistant":
            stats["assistant_lines_raw"] += 1
            if isinstance(content, str):
                content = [{"type": "text", "text": content}]
            for b in content:
                if not isinstance(b, dict):
                    raise ValueError("消息块应为对象")
                btype = b.get("type")
                if btype == "thinking":
                    dropped["thinking_block"] += 1
                    continue
                if btype == "text":
                    text = b.get("text", "")
                    if not text.strip():
                        continue
                    ensure_heading("assistant")
                    out.append(text.strip())
                    out.append("")
                    stats["assistant_text_blocks"] += 1
                elif btype == "tool_use":
                    name = b.get("name", "?")
                    tid = b.get("id")
                    tinput = b.get("input", {})
                    if not isinstance(tinput, dict):
                        raise ValueError("工具 input 应为对象")
                    if tid:
                        tool_map[tid] = name
                    ensure_heading("assistant")
                    summ = tool_summary(name, tinput)
                    out.append("> 🔧 %s：%s" % (name, summ))
                    out.append("")
                    stats["tool_calls"] += 1
                    stats["tool:" + name] += 1
                    if name == "Agent":
                        prompt = tinput.get("prompt", "")
                        out.append("<details><summary>派给 subagent 的任务</summary>")
                        out.append("")
                        out.append("```")
                        out.append(str(prompt))
                        out.append("```")
                        out.append("")
                        out.append("</details>")
                        out.append("")
                else:
                    dropped["assistant_block:" + str(btype)] += 1

        elif t == "user":
            stats["user_lines_raw"] += 1
            if isinstance(content, str):
                origin_kind = (obj.get("origin") or {}).get("kind")
                if origin_kind == "human":
                    text = process_user_text(content)
                    if text.strip():
                        ensure_heading("user")
                        out.append(text.strip())
                        out.append("")
                        stats["user_text_messages"] += 1
                    else:
                        dropped["user_text_emptied_after_strip"] += 1
                elif "task-notification" in content or origin_kind == "task-notification":
                    dropped["task_notification"] += 1
                else:
                    # 其它未知来源的字符串消息，做一次清洗，若还有内容则保留
                    text = process_user_text(content)
                    if text.strip():
                        ensure_heading("user")
                        out.append(text.strip())
                        out.append("")
                        stats["user_text_messages"] += 1
                    else:
                        dropped["user_text_unknown_origin_empty"] += 1
            elif isinstance(content, list):
                for b in content:
                    if not isinstance(b, dict):
                        continue
                    btype = b.get("type")
                    if btype == "tool_result":
                        tid = b.get("tool_use_id")
                        name = tool_map.get(tid)
                        is_error = bool(b.get("is_error"))
                        if is_error:
                            if obj.get("toolDenialKind") == "user-rejected":
                                reason = "用户拒绝该操作"
                            else:
                                reason = shorten(get_text(b.get("content")), 60)
                            ensure_heading("assistant")
                            out.append("（工具报错：%s）" % reason)
                            out.append("")
                            stats["tool_errors"] += 1
                        elif name == "Agent":
                            report = get_text(b.get("content"))
                            if report.strip():
                                ensure_heading("assistant")
                                out.append("<details><summary>subagent 返回结果</summary>")
                                out.append("")
                                out.append("```")
                                out.append(report)
                                out.append("```")
                                out.append("")
                                out.append("</details>")
                                out.append("")
                                stats["agent_reports"] += 1
                        else:
                            dropped["tool_result_dropped"] += 1
                    elif btype == "text":
                        text = b.get("text", "")
                        if "[Request interrupted by user" in text:
                            out.append("*%s*" % text.strip())
                            out.append("")
                            stats["interrupted_notes"] += 1
                        else:
                            cleaned = process_user_text(text)
                            if cleaned.strip():
                                ensure_heading("user")
                                out.append(cleaned.strip())
                                out.append("")
                                stats["user_text_messages"] += 1
                            else:
                                dropped["user_list_text_empty"] += 1
                    elif btype == "image":
                        ensure_heading("user")
                        out.append("*[图片]*")
                        out.append("")
                    else:
                        dropped["user_block:" + str(btype)] += 1

    for number, line in enumerate(read_lines(args.src, parser), 1):
        stats["total_lines"] = number
        if not line.strip():
            continue
        try:
            add_record(json.loads(line))
        except ValueError as exc:
            parser.error(f"第 {number} 行：{exc}")
        except (TypeError, AttributeError):
            parser.error(f"第 {number} 行：消息或工具参数类型错误")

    if not out:
        parser.error("没有找到可导出的对话，请检查 JSONL 内容")

    # 组装最终文档
    body = "\n".join(out).strip("\n") + "\n"

    # 路径替换（按顺序，先长后短）
    for a, b in config.get("replacements", []):
        body = body.replace(a, b)

    final_text = config.get("title", TITLE) + "\n\n" + INTRO + "\n\n" + body

    # 安全检查：sk- 开头的 key，以及邮箱地址
    safety_notes = []
    sk_pattern = re.compile(r"sk-[A-Za-z0-9_\-]{10,}")
    email_pattern = re.compile(r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")

    sk_matches = sk_pattern.findall(final_text)
    if sk_matches:
        final_text = sk_pattern.sub("[已隐去]", final_text)
        safety_notes.append("发现并隐去 %d 处疑似 API key（sk- 开头）" % len(sk_matches))

    email_matches = email_pattern.findall(final_text)
    if email_matches:
        final_text = email_pattern.sub("[已隐去]", final_text)
        safety_notes.append("发现并隐去 %d 处邮箱地址" % len(email_matches))

    try:
        with args.dst.open("x", encoding="utf-8") as output:
            output.write(final_text)
    except FileExistsError:
        parser.error(f"输出已存在，请另选路径：{args.dst}")
    except OSError as exc:
        parser.error(str(exc))

    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print("=== 输出文件 ===")
    print(args.dst, args.dst.stat().st_size, "字节")
    print()
    print("=== 统计 ===")
    for k in sorted(stats.keys()):
        print(k, "=", stats[k])
    print()
    print("=== 丢弃的记录类型 ===")
    for k in sorted(dropped.keys()):
        print(k, "=", dropped[k])
    print()
    print("=== 安全检查 ===")
    if safety_notes:
        for n in safety_notes:
            print(n)
    else:
        print("未发现 sk- key 或邮箱地址")


if __name__ == "__main__":
    main()
