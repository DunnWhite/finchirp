"""Tiny terminal UI: colors, tool previews, permission prompts."""
import os
import sys

TTY = sys.stdout.isatty()
if os.name == "nt":
    os.system("")  # enables ANSI escape codes in Windows terminals


def _c(code, text):
    return "\033[%sm%s\033[0m" % (code, text) if TTY else text


def dim(t):
    return _c("2", t)


def bold(t):
    return _c("1", t)


def cyan(t):
    return _c("36", t)


def yellow(t):
    return _c("33", t)


def green(t):
    return _c("32", t)


def red(t):
    return _c("31", t)


def one_line(text, limit):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit] + "..."


def describe_tool(name, args):
    if name in ("read_file", "write_file", "edit_file"):
        return "%s %s" % (name, args.get("path", "?"))
    if name == "bash":
        return "bash: %s" % one_line(args.get("command", ""), 200)
    if name == "glob":
        return "glob %s in %s" % (args.get("pattern", ""), args.get("path", "."))
    if name == "grep":
        return "grep /%s/ in %s" % (args.get("pattern", ""), args.get("path", "."))
    return "%s %s" % (name, one_line(args, 160))


def preview_tool(name, args):
    if name == "write_file":
        content = args.get("content", "")
        lines = content.splitlines()
        head = "\n".join("    " + l for l in lines[:12])
        more = "\n    ... (%d lines total)" % len(lines) if len(lines) > 12 else ""
        return "  content:\n" + dim(head + more)
    if name == "edit_file":
        old = one_line(args.get("old_string", ""), 160)
        new = one_line(args.get("new_string", ""), 160)
        return dim("  - " + old + "\n  + " + new)
    return ""
