"""命令行入口：`finchirp` 进入交互式 REPL，`finchirp -p "..."` 跑一次就退出。"""
import argparse
import sys

from . import __version__, ui
from .agent import Agent
from .config import CONFIG_PATH, load_config
from .llm import LLMError

# REPL 里 /help 显示的内容
HELP = """Commands:
  /help             show this help
  /clear            clear conversation history
  /model [name]     show or switch model
  /continue         resume after hitting the tool-turn limit
  /exit             quit
Anything else is sent to the agent."""


def build_parser():
    """定义命令行参数。"""
    p = argparse.ArgumentParser(prog="finchirp", description="A tiny coding agent.")
    p.add_argument("-p", "--prompt", help="Run one task non-interactively and exit")
    p.add_argument("-y", "--yes", action="store_true", help="Auto-approve all tool calls (use with care)")
    p.add_argument("-m", "--model", help="Model name (overrides config)")
    p.add_argument("--provider", choices=["openai", "anthropic"], help="API wire format")
    p.add_argument("--base-url", help="API base URL (e.g. https://api.deepseek.com/v1)")
    p.add_argument("-C", "--cwd", help="Agent workspace root (default from config)")
    p.add_argument("--version", action="version", version="finchirp " + __version__)
    return p


def main():
    # Windows 控制台默认编码可能不是 UTF-8，统一切成 UTF-8 避免打印中文/符号时报错
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args()
    try:
        cfg = load_config()
    except RuntimeError as e:
        print(ui.red(str(e)), file=sys.stderr)
        sys.exit(1)
    # 命令行参数临时覆盖配置文件
    if args.cwd:
        cfg["workspace"] = args.cwd
    if args.model:
        cfg["model"] = args.model
    if args.provider:
        cfg["provider"] = args.provider
    if args.base_url:
        cfg["base_url"] = args.base_url

    agent = Agent(cfg)

    # ---------- 一次性模式：finchirp -p "..." ----------
    if args.prompt:
        try:
            agent.run(args.prompt, auto_approve=args.yes)
        except LLMError as e:
            print(ui.red("\nAPI error: " + str(e)), file=sys.stderr)
            sys.exit(1)
        except KeyboardInterrupt:
            print("\n(interrupted)")
        return

    # ---------- 交互式 REPL ----------
    print(ui.bold("finchirp %s" % __version__) + ui.dim("  model=%s provider=%s cwd=%s" % (cfg["model"], cfg["provider"], agent.cwd)))
    print(ui.dim("Type /help for commands, /exit to quit. Config: %s" % CONFIG_PATH))
    while True:
        try:
            text = input(ui.cyan("\nyou> ")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text:
            continue
        # 以 / 开头的是本地命令，不发给模型
        if text.startswith("/"):
            cmd, _, rest = text.partition(" ")
            rest = rest.strip()
            if cmd in ("/exit", "/quit"):
                break
            if cmd == "/help":
                print(HELP)
            elif cmd == "/clear":
                agent.messages.clear()
                print("History cleared.")
            elif cmd == "/model":
                if rest:
                    cfg["model"] = rest  # 只改内存里的配置，不写回文件
                print("model = %s" % cfg["model"])
            elif cmd == "/continue":
                if not agent.messages:
                    print("Nothing to continue.")
                else:
                    try:
                        agent.run("Continue from where you stopped.", auto_approve=args.yes)
                    except KeyboardInterrupt:
                        agent.drop_incomplete_turn()
                        print("\n(interrupted)")
                    except LLMError as e:
                        agent.drop_incomplete_turn()
                        print(ui.red("\nAPI error: " + str(e)))
            else:
                print("Unknown command. " + HELP)
            continue
        # 普通文本交给 agent；出错时清理不完整轮次，保证历史仍然合法
        try:
            agent.run(text, auto_approve=args.yes)
        except KeyboardInterrupt:
            agent.drop_incomplete_turn()
            print("\n(interrupted)")
        except LLMError as e:
            agent.drop_incomplete_turn()
            print(ui.red("\nAPI error: " + str(e)))
        except Exception as e:
            agent.drop_incomplete_turn()
            print(ui.red("\nError: %s: %s" % (type(e).__name__, e)))
