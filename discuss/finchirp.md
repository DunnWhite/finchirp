# finchirp

极简的终端编码 agent。极简实现：Python 3.8+，唯一依赖 requests。

## 定位
用户在终端输入一句话 -> 调 LLM -> 模型需要看/改文件时调用工具 -> 结果回填 -> 直到模型给出最终回答。
设计原则：代码量小、不引入框架和数据库、配置就是一个 JSON 文件；把可复用的骨架和界面解耦，界面层由调用方决定（CLI 打印到 stdout，web_agent 通过事件流消费）。

## 结构
- `setup.py`：打包信息，入口 `finchirp=finchirp.cli:main`
- `finchirp/__init__.py`：版本号 `__version__`
- `finchirp/__main__.py`：支持 `python -m finchirp`
- `finchirp/cli.py`：参数解析、REPL、斜杠命令（/help /clear /model /continue /exit）、-p 单次模式
- `finchirp/agent.py`：系统提示词、工具循环、权限确认（y/n/a/q）、中断后清理不完整轮次
- `finchirp/llm.py`：流式客户端，两套协议：openai（OpenAI 兼容，DeepSeek 等）、anthropic
- `finchirp/tools.py`：read_file / write_file / edit_file / bash / glob / grep，输出截断 30000 字符
- `finchirp/config.py`：配置读取，~/.finchirp/config.json + FINCHIRP_* 环境变量覆盖
- `finchirp/ui.py`：ANSI 颜色、工具摘要、权限提示

## 模块细节

### config.py
- 读 `~/.finchirp/config.json`，环境变量 `FINCHIRP_*`（PROVIDER / API_KEY / BASE_URL / MODEL）覆盖
- 默认值：provider=openai，model=deepseek-chat，max_tokens=8192，max_turns=50，bash_timeout=120，workspace=`E:\for eni\finchirp_workspace`
- `workspace` 是 agent 根目录，文件工具的路径（含软链真实路径）必须落在其中，越界返回 PermissionError；`-C` 可临时覆盖
- 知识库配置：kb_dir=`E:\for eni\finchirp_kb`，embedding_base_url 默认 SiliconFlow，embedding_model=`BAAI/bge-m3`，embedding_api_key 填 SiliconFlow key
- 没有 api_key 时 load_config 抛 RuntimeError

### llm.py
- 核心接口 `LLM.stream(messages, system, tools)`，生成器：多个 `("text", 增量)`，最后 `("done", 完整 assistant 消息)`
- 规范消息格式：
  - user：`{role, content}`
  - assistant：`{role, content, tool_calls: [{id, name, input}]}`
  - tool：`{role, id, name, content, is_error}`
- openai 与 anthropic 两套协议各自翻译请求体和流式响应；流式 tool_calls 分片按 index 拼装
- `_parse_args` 解析工具参数 JSON，非法时返回 `{"_raw": ...}`

### tools.py
- schema 用 Anthropic 风格 `input_schema`，llm.py 发 OpenAI 请求时转 function 格式
- 统一入口 `execute_tool(name, args, cwd, bash_timeout)` -> `(输出文本, is_error)`；异常转为文本返回给模型，不崩溃
- 输出超过 30000 字符截断
- `read_file`（带行号、offset/limit）、`glob`（按 mtime 排序、最多 200）、`grep`（正则、跳过 .git/node_modules 等）、`write_file`（建父目录、全量覆盖）、`edit_file`（精确替换，默认要求唯一匹配）、`bash`（shell 执行，超时上限 600s）

### agent.py
- `Agent.__init__`：保存 cfg、LLM 实例、cwd、messages、系统提示词
- `run(user_text, auto_approve=False)`：追加 user 消息 -> 最多 max_turns 轮：
  - 流式请求，文本边收边写 stdout，assistant 消息入历史
  - 无 tool_calls 则返回最终文本
  - 有 tool_calls 则逐个处理：`_needs_permission` 判断（write_file / edit_file / bash 需要确认，其余自动）；`_confirm` 询问 y/n/a/q；执行结果作为 tool 消息回填
- `_confirm`：非 TTY 直接拒绝；a 把该工具加入 auto_tools（按工具名）
- `drop_incomplete_turn()`：出错或中断后删掉最后一个 user 消息之后的全部内容，避免历史中出现无结果的 tool_calls

### ui.py
- ANSI 颜色函数，检测 stdout 是否 TTY；Windows 下 `os.system("")` 开启 ANSI
- `describe_tool`（一行摘要）、`preview_tool`（write_file 前 12 行、edit_file 的 -/+ 对比）

### cli.py
- 参数：`-p` 一次性模式、`-y` 自动批准、`-m/--model`、`--provider`、`--base-url`、`-C` 切工作目录、`--version`
- 非 `-p` 模式进 REPL；`/model` 只改当前进程 cfg，不写回配置文件
- 异常统一捕获：LLMError / KeyboardInterrupt / Exception 均先 drop_incomplete_turn

## 工作流程
用户输入 -> 追加 user 消息 -> 流式请求 -> 文本边收边打印 -> 若有 tool_calls 则逐个检查权限并执行 -> 结果作为 tool 消息回填 -> 循环直到无工具调用或达到 max_turns(50)。

## 配置
~/.finchirp/config.json（当前填的是 DeepSeek：provider=openai, base_url=https://api.deepseek.com/v1, model=deepseek-chat）。key 不写进仓库和文档。

## 安装与启动
`pip install -e .` -> 命令行直接输入 `finchirp`。

## 与 web_agent 的关系
`D:\editing\web_agent` 是 finchirp 的下游消费方：直接 import `finchirp.llm.LLM`、`finchirp.tools.TOOLS/execute_tool`、`finchirp.config.load_config`，自己写只读循环（仅 read_file/glob/grep + realpath 路径沙箱），通过 FastAPI SSE 提供给网页聊天室。改 llm 接口或工具结构时要注意兼容。

## 已知限制
- 消息历史只在内存，进程退出即丢
- `/model` 不持久化
- 不自动加载项目说明文件（如 AGENTS.md）
- 工具输出固定截断 30000 字符
- 没有取消正在请求的机制，只能 Ctrl+C
