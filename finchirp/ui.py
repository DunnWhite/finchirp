"""终端显示小工具：ANSI 颜色、工具调用摘要和预览。"""
import os
import sys

# 只有 stdout 是终端才输出颜色码，被重定向到文件时不输出
TTY = sys.stdout.isatty()
if os.name == "nt":
    os.system("")  # Windows 下执行一个空命令，开启终端对 ANSI 转义码的支持


def _c(code, text):
    """用 ANSI 颜色码包裹文本；非终端环境原样返回。"""
    return "\033[%sm%s\033[0m" % (code, text) if TTY else text


# 以下是常用颜色的快捷函数：code 含义见 ANSI 标准（1 加粗，2 暗淡，31~36 前景色）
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
    """把任意文本压成一行并截断到 limit 字符，用于日志打印。"""
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit] + "..."


def describe_tool(name, args):
    """返回一次工具调用的一行人类可读摘要，例如 'read_file a.py'。"""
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
    """在权限确认前展示改动内容：写文件显示前 12 行，编辑显示 -/+ 对比。"""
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
    return ""  # 其他工具不需要额外预览
