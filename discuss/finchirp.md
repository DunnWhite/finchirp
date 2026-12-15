# finchirp

极简的终端编码 agent。极简实现：Python 3.8+，唯一依赖 requests，参考 nanoGPT 的单文件风格。

## 结构
- `finchirp/cli.py`：参数解析、REPL、斜杠命令（/help /clear /model /continue /exit）、-p 单次模式
- `finchirp/agent.py`：系统提示词、工具循环、权限确认（y/n/a/q）、中断后清理不完整轮次
- `finchirp/llm.py`：流式客户端，两套协议：openai（OpenAI 兼容，DeepSeek 等）、anthropic
- `finchirp/tools.py`：read_file / write_file / edit_file / bash / glob / grep，输出截断 30000 字符
- `finchirp/config.py`：配置读取，~/.finchirp/config.json + FINCHIRP_* 环境变量覆盖
- `finchirp/ui.py`：ANSI 颜色、工具摘要、权限提示

## 工作流程
用户输入 -> 追加 user 消息 -> 流式请求 -> 文本边收边打印 -> 若有 tool_calls 则逐个检查权限并执行 -> 结果作为 tool 消息回填 -> 循环直到无工具调用或达到 max_turns(50)。

## 配置
~/.finchirp/config.json（当前填的是 DeepSeek：provider=openai, base_url=https://api.deepseek.com/v1, model=deepseek-chat）。key 不写进仓库和文档。

## 安装与启动
`pip install -e .` -> 命令行直接输入 `finchirp`。
