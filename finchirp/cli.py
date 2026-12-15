"""Command line entry: `finchirp` interactive REPL, or `finchirp -p "..."` one-shot."""
import argparse
import os
import sys

from . import __version__, ui
from .agent import Agent
from .config import CONFIG_PATH, load_config
from .llm import LLMError

HELP = """Commands:
  /help             show this help
  /clear            clear conversation history
  /model [name]     show or switch model
  /continue         resume after hitting the tool-turn limit
  /exit             quit
Anything else is sent to the agent."""


def build_parser():
    p = argparse.ArgumentParser(prog="finchirp", description="A tiny coding agent.")
    p.add_argument("-p", "--prompt", help="Run one task non-interactively and exit")
    p.add_argument("-y", "--yes", action="store_true", help="Auto-approve all tool calls (use with care)")
    p.add_argument("-m", "--model", help="Model name (overrides config)")
    p.add_argument("--provider", choices=["openai", "anthropic"], help="API wire format")
    p.add_argument("--base-url", help="API base URL (e.g. https://api.deepseek.com/v1)")
    p.add_argument("-C", "--cwd", help="Working directory (default: current)")
    p.add_argument("--version", action="version", version="finchirp " + __version__)
    return p


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args()
    if args.cwd:
        os.chdir(args.cwd)
    try:
        cfg = load_config()
    except RuntimeError as e:
        print(ui.red(str(e)), file=sys.stderr)
        sys.exit(1)
    if args.model:
        cfg["model"] = args.model
    if args.provider:
        cfg["provider"] = args.provider
    if args.base_url:
        cfg["base_url"] = args.base_url

    agent = Agent(cfg)

    if args.prompt:
        try:
            agent.run(args.prompt, auto_approve=args.yes)
        except LLMError as e:
            print(ui.red("\nAPI error: " + str(e)), file=sys.stderr)
            sys.exit(1)
        except KeyboardInterrupt:
            print("\n(interrupted)")
        return

    print(ui.bold("finchirp %s" % __version__) + ui.dim("  model=%s provider=%s cwd=%s" % (cfg["model"], cfg["provider"], os.getcwd())))
    print(ui.dim("Type /help for commands, /exit to quit. Config: %s" % CONFIG_PATH))
    while True:
        try:
            text = input(ui.cyan("\nyou> ")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text:
            continue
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
                    cfg["model"] = rest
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
