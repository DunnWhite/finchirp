"""The agent loop: send messages -> stream reply -> run tools -> repeat until done."""
import os
import platform
import sys

from . import ui
from .llm import LLM
from .tools import TOOLS, execute_tool

SYSTEM_PROMPT = """You are finchirp, a coding agent running in the user's terminal.
You help with software engineering tasks: reading, writing and fixing code, running commands, debugging.

Environment:
- Working directory: {cwd}
- OS: {os}
- Shell: {shell}

Rules:
- Use the tools to inspect the workspace; never guess file contents or command output.
- Prefer edit_file for small changes and write_file for new files or full rewrites.
- Paths are relative to the working directory.
- Be concise. After finishing, briefly state what you did and anything you could not verify.
- If a tool fails, read the error and try another approach instead of repeating the same call.
"""


class Agent:
    def __init__(self, cfg):
        self.cfg = cfg
        self.llm = LLM(cfg)
        self.cwd = os.getcwd()
        self.messages = []
        self.auto_tools = set()  # tools the user allowed with "always"
        self.system = SYSTEM_PROMPT.format(
            cwd=self.cwd,
            os=platform.platform(),
            shell="cmd.exe" if os.name == "nt" else os.environ.get("SHELL", "sh"),
        )

    def _confirm(self, name, args):
        key = name  # approval is per tool name
        if key in self.auto_tools:
            return True
        desc = ui.describe_tool(name, args)
        body = ui.preview_tool(name, args)
        print(ui.yellow("\n[permission] " + desc))
        if body:
            print(body)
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
        """Process one user message through the full tool loop. Returns final text."""
        self.messages.append({"role": "user", "content": user_text})
        final_text = ""

        for _ in range(int(self.cfg["max_turns"])):
            assistant = None
            wrote_text = False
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
            self.messages.append(assistant)
            final_text = assistant["content"]

            tool_calls = assistant.get("tool_calls") or []
            if not tool_calls:
                return final_text

            for tc in tool_calls:
                name, args = tc["name"], tc["input"]
                print(ui.cyan("\n> " + ui.describe_tool(name, args)))
                allowed = auto_approve or not _needs_permission(name) or self._confirm(name, args)
                if allowed:
                    result, is_error = execute_tool(name, args, self.cwd, self.cfg["bash_timeout"])
                else:
                    result, is_error = "Permission denied by user.", True
                if is_error:
                    print(ui.red(ui.one_line(result, 300)))
                else:
                    print(ui.dim(ui.one_line(result, 300)))
                self.messages.append({
                    "role": "tool",
                    "id": tc["id"],
                    "name": name,
                    "content": result,
                    "is_error": is_error,
                })
            print()

        msg = "Stopped: reached max_turns (%s). Send /continue to keep going." % self.cfg["max_turns"]
        print(ui.yellow(msg))
        return final_text

    def drop_incomplete_turn(self):
        """After an interrupt/API error, remove everything from the last user message on,
        so the history never contains tool_calls without matching tool results."""
        while self.messages and self.messages[-1]["role"] != "user":
            self.messages.pop()
        if self.messages and self.messages[-1]["role"] == "user":
            self.messages.pop()


def _needs_permission(name):
    return name in ("write_file", "edit_file", "bash")
