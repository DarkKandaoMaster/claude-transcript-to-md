# claude-transcript-to-md

将 Claude Code 的 JSONL 会话转录转换为 Markdown，保留对话、工具摘要和子任务详情，省略思考过程。

下载 `convert_transcript.py`，安装 Python 3.8 或更高版本，无需第三方包。解压会话导出包后运行 `python convert_transcript.py transcript.jsonl [输出.md]`。默认写入当前目录的 `会话记录_逐字.md`。

如需定制，在脚本旁创建 UTF-8 的 `config.local.json`。例如 `{"title":"# 会话记录","replacements":[["项目目录前缀/",""]]}`，替换规则按顺序作用于正文。

脚本会隐去常见邮箱和部分以 `sk-` 开头的密钥。分享前请检查正文、工具参数、文件路径和子任务内容。
