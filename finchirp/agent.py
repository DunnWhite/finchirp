"""agent 主循环：发消息给模型 -> 流式收回复 -> 有工具调用就执行 -> 结果回填 -> 直到模型不再调工具。"""
import os
import platform
import sys

from . import ui
from .config import load_base_prompt
from .llm import LLM
from .tools import TOOLS, execute_tool

# 给模型的系统提示词，告诉它身份、运行环境和工作规则
SYSTEM_PROMPT = """You are finchirp, running in the user's terminal.

Environment:
- Working directory: {cwd}
- OS: {os}
- Shell: {shell}

Rules:
- Use the tools to inspect the workspace; never guess file contents or command output.
- Use search_kb to look up administrator-provided knowledge base content when relevant.
- Prefer edit_file for small changes and write_file for new files or full rewrites.
- Paths are relative to the working directory.
- Be concise. After finishing, briefly state what you did and anything you could not verify.
- If a tool fails, read the error and try another approach instead of repeating the same call.
"""


class Agent:
    def __init__(self, cfg):
        self.cfg = cfg
        self.llm = LLM(cfg)
        root = os.path.expanduser(cfg["workspace"])
        os.makedirs(root, exist_ok=True)
        self.cwd = os.path.realpath(root)    # 工具操作的根目录，所有路径限制在其中
        self.messages = []                   # 完整对话历史（规范消息格式，见 llm.py）
        self.auto_tools = set()              # 用户选了"总是允许"的工具名集合
        # 把当前环境填进系统提示词；服务器端基础 prompt 放在最前面
        self.system = SYSTEM_PROMPT.format(
            cwd=self.cwd,
            os=platform.platform(),
            shell="cmd.exe" if os.name == "nt" else os.environ.get("SHELL", "sh"),
        )
        base = load_base_prompt()
        if base:
            self.system = base + "\n\n" + self.system

    def _confirm(self, name, args):
        """敏感工具执行前询问用户。返回 True 允许 / False 拒绝；输入 q 直接退出程序。"""
        key = name  # 权限按工具名记忆，不是按具体参数
        if key in self.auto_tools:
            return True
        desc = ui.describe_tool(name, args)
        body = ui.preview_tool(name, args)
        print(ui.yellow("\n[permission] " + desc))
        if body:
            print(body)
        # 非交互环境（没有终端）没法问人，默认拒绝
        if not sys.stdin.isatty():
            print(ui.red("  denied (no tty for confirmation; use -y to auto-approve)"))
            return False
        while True:
            try:
                ans = input("  allow? [y]es / [n]o / [a]lways / [q]uit: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                print()
                return False
            if ans in ("y", "yes"):
                return True
            if ans in ("n", "no", ""):
                return False
            if ans in ("a", "always"):
                self.auto_tools.add(key)
                return True
            if ans in ("q", "quit"):
                raise SystemExit(0)

    def run(self, user_text, auto_approve=False):
        """处理一条用户消息，走完整个工具循环，返回最后的文本回复。"""
        self.messages.append({"role": "user", "content": user_text})
        final_text = ""

        # 最多循环 max_turns 轮，防止模型无限调工具
        for _ in range(int(self.cfg["max_turns"])):
            assistant = None
            wrote_text = False
            # 流式请求：文本片段边收边打印，结束时拿到完整的 assistant 消息
            for kind, val in self.llm.stream(self.messages, self.system, TOOLS):
                if kind == "text":
                    sys.stdout.write(val)
                    sys.stdout.flush()
                    wrote_text = True
                elif kind == "done":
                    assistant = val
            if wrote_text:
                sys.stdout.write("\n")
                sys.stdout.flush()
            # assistant 消息（可能带 tool_calls）必须原样入历史
            self.messages.append(assistant)
            final_text = assistant["content"]

            tool_calls = assistant.get("tool_calls") or []
            if not tool_calls:
                return final_text  # 模型没要调工具，说明回答完了

            # 逐个执行工具调用，每个调用都要有对应的 tool 消息回填
            for tc in tool_calls:
                name, args = tc["name"], tc["input"]
                print(ui.cyan("\n> " + ui.describe_tool(name, args)))
                # 允许条件：全局 -y 自动批准 / 只读工具无需确认 / 用户当场确认
                allowed = auto_approve or not _needs_permission(name) or self._confirm(name, args)
                if allowed:
                    result, is_error = execute_tool(name, args, self.cwd, self.cfg["bash_timeout"])
                else:
                    result, is_error = "Permission denied by user.", True
                # 终端上只打印前 300 字符，完整结果给模型
                if is_error:
                    print(ui.red(ui.one_line(result, 300)))
                else:
                    print(ui.dim(ui.one_line(result, 300)))
                self.messages.append({
                    "role": "tool",
                    "id": tc["id"],       # 对应 assistant 里那个 tool_call 的 id
                    "name": name,
                    "content": result,
                    "is_error": is_error,
                })
            print()

        # 达到轮数上限还没结束
        msg = "Stopped: reached max_turns (%s). Send /continue to keep going." % self.cfg["max_turns"]
        print(ui.yellow(msg))
        return final_text

    def drop_incomplete_turn(self):
        """中断或 API 报错后调用：删掉最后一个 user 消息及之后的全部内容。
        目的：历史里不能出现有 tool_calls 却没有对应 tool 结果的残缺轮次，否则下次请求会被 API 拒绝。"""
        while self.messages and self.messages[-1]["role"] != "user":
            self.messages.pop()
        if self.messages and self.messages[-1]["role"] == "user":
            self.messages.pop()


def _needs_permission(name):
    """会改文件或执行命令的工具需要用户确认；read_file / glob / grep 自动放行。"""
    return name in ("write_file", "edit_file", "bash")
