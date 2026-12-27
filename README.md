# claude-transcript-to-md

把 Claude Code 的 JSONL 会话转成 Markdown，保留对话、工具摘要和子任务，省略思考过程。

安装 Python 3.8+，把解压得到的 UTF-8 `transcript.jsonl` 放在脚本旁，在该目录运行（无需安装依赖）。

```sh
python convert_transcript.py transcript.jsonl "会议 记录.md"
```

省略输出名时写入当前目录的 `会话记录_逐字.md`。已有文件会保留。可在脚本旁的 `config.local.json` 写入 `{"replacements":[["项目路径/",""]]}` 替换正文。

只自动遮盖常见邮箱和部分 `sk-` 密钥。分享前请检查路径、工具参数和子任务内容。
