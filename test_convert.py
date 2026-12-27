import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def run(tmp_path, source, *args, config=None, timeout=10):
    script = shutil.copy(Path(__file__).with_name("convert_transcript.py"), tmp_path)
    if config is not None:
        (tmp_path / "config.local.json").write_text(json.dumps(config), encoding="utf-8-sig")
    path = tmp_path / "中文 会话.jsonl"
    path.write_bytes(source if isinstance(source, bytes) else source.encode("utf-8-sig"))
    return subprocess.run([sys.executable, "-X", "utf8", script, path, *args], cwd=tmp_path, timeout=timeout,
                          encoding="utf-8", capture_output=True)


def record(role, content, **fields):
    return json.dumps({"type": role, "message": {"content": content}, **fields}, ensure_ascii=False)


def test_dialogue(tmp_path):
    data = [
        record("user", "提问", uuid="A"), record("user", "重复", uuid="A"),
        record("assistant", [{"type": "thinking", "thinking": "省略"},
                             {"type": "text", "text": "回答"},
                             {"type": "tool_use", "name": "Agent", "id": "B",
                              "input": {"description": "工作", "prompt": "指令"}}]),
        record("user", [{"type": "tool_result", "tool_use_id": "B", "content": "子任务完成"}]),
        record("user", "test@example.org " + "sk-" + "x" * 15),
    ]
    result = run(tmp_path, "\r\n".join(data), config={"replacements": [["提问", "修改后"]]})
    assert result.returncode == 0, result.stderr
    md = (tmp_path / "会话记录_逐字.md").read_text(encoding="utf-8")
    assert all(s in md for s in ["修改后", "回答", "工作", "指令", "子任务完成"])
    assert all(s not in md for s in ["重复", "thinking", "example.org", "sk-"])
    assert md.count("[已隐去]") == 2


def test_existing_output(tmp_path):
    dst = tmp_path / "会话记录_逐字.md"
    dst.write_bytes(b"original")
    result = run(tmp_path, record("user", "输入"))
    assert result.returncode != 0
    assert dst.read_bytes() == b"original"


def test_unicode_line_separator(tmp_path):
    text = "甲\u2028乙\u0085丙"
    result = run(tmp_path, record("assistant", text), "结果.md")
    assert result.returncode == 0, result.stderr
    assert text in (tmp_path / "结果.md").read_text(encoding="utf-8")


def test_long_token(tmp_path):
    text = "a" * 150000
    result = run(tmp_path, record("assistant", text + " a+b@example.org"), "long.md", timeout=3)
    assert result.returncode == 0
    assert text + " [已隐去]" in (tmp_path / "long.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("config", [[], {"replacements": ["xx"]}, {"replacements": [["", "x"]]},
                                    {"title": 3}, {"replacements": [[12, "x"]]}])
def test_bad_config(tmp_path, config):
    result = run(tmp_path, record("user", "你好"), config=config)
    assert result.returncode != 0 and "config.local.json" in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("bad", ["{", "null", record("user", 11), record("user", "x", uuid=[]),
                                 record("assistant", [{"type": "text", "text": 42}]),
                                 record("assistant", [{"type": "tool_use", "name": "Agent", "input": []}])])
def test_bad_record(tmp_path, bad):
    result = run(tmp_path, record("user", "正常") + "\n" + bad)
    assert result.returncode != 0 and "第 2 行" in result.stderr
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "会话记录_逐字.md").exists()


@pytest.mark.parametrize("data", ["", '{"type":"system"}', "会话".encode("gbk")])
def test_no_output(tmp_path, data):
    result = run(tmp_path, data)
    assert result.returncode != 0 and "Traceback" not in result.stderr
    assert not (tmp_path / "会话记录_逐字.md").exists()


def test_notification_mention(tmp_path):
    lines = [record("user", "请说明 task-notification 的用途"),
             record("user", "<task-notification>隐藏通知</task-notification>后文")]
    result = run(tmp_path, "\n".join(lines), "对话.md")
    assert result.returncode == 0, result.stderr
    text = (tmp_path / "对话.md").read_text(encoding="utf-8")
    assert "请说明" in text and "的用途" in text and "后文" in text and "隐藏通知" not in text


def test_key_boundary(tmp_path):
    result = run(tmp_path, record("user", "task-notification 密钥sk-" + "x"*16), "私密.md")
    assert result.returncode == 0
    assert "task-notification 密钥[已隐去]" in (tmp_path / "私密.md").read_text(encoding="utf-8")
