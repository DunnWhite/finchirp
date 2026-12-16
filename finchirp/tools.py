"""agent 可用的工具：每个工具是一个小函数，execute_tool() 按名字分发并返回 (输出文本, 是否出错)。"""
import glob as _glob
import os
import re
import subprocess

MAX_OUTPUT = 30000  # 单个工具返回值最多 30000 字符，超出截断，避免撑爆上下文
# grep 递归搜索时跳过的目录（依赖包/缓存等，没必要搜）
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".idea", ".mypy_cache"}

# 发给模型的工具声明列表（Anthropic 风格的 input_schema，llm.py 发 OpenAI 请求时会转格式）
TOOLS = [
    {
        "name": "read_file",
        "description": "Read a text file. Output lines are prefixed with line numbers.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "File path, relative to cwd or absolute"},
                "offset": {"type": "integer", "description": "1-indexed first line to read"},
                "limit": {"type": "integer", "description": "Max lines to read (default 2000)"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": "Create or overwrite a file with the given content. Parent dirs are created.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "File path"},
                "content": {"type": "string", "description": "Full file content"},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "edit_file",
        "description": "Replace an exact string in a file. old_string must occur exactly once unless replace_all is true.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "old_string": {"type": "string", "description": "Exact text to replace"},
                "new_string": {"type": "string", "description": "Replacement text"},
                "replace_all": {"type": "boolean", "description": "Replace every occurrence"},
            },
            "required": ["path", "old_string", "new_string"],
        },
    },
    {
        "name": "bash",
        "description": "Run a shell command in cwd and return stdout+stderr and exit code.",
        "input_schema": {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "timeout": {"type": "integer", "description": "Seconds (default 120, max 600)"},
            },
            "required": ["command"],
        },
    },
    {
        "name": "glob",
        "description": "Find files matching a glob pattern (supports **), sorted by mtime.",
        "input_schema": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "e.g. **/*.py"},
                "path": {"type": "string", "description": "Directory to search in (default cwd)"},
            },
            "required": ["pattern"],
        },
    },
    {
        "name": "grep",
        "description": "Regex search across files. Returns path:line: text matches.",
        "input_schema": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Python regex"},
                "path": {"type": "string", "description": "File or directory (default cwd)"},
                "include": {"type": "string", "description": "Glob filter on filename, e.g. *.py"},
            },
            "required": ["pattern"],
        },
    },
    {
        "name": "search_kb",
        "description": "Semantic search over the knowledge base (vector similarity). Best for conceptual questions, explanations, or when the exact wording is unknown.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Natural language search query"},
                "top_k": {"type": "integer", "description": "Number of excerpts to return (default 5)"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "grep_kb",
        "description": "Literal/regex keyword search directly in knowledge base source documents. Best for exact strings, titles, names, or locating a file/section.",
        "input_schema": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Python regex or literal keyword to search for"},
                "include": {"type": "string", "description": "Glob filter on filename, e.g. *.md"},
                "max_results": {"type": "integer", "description": "Max matches to return (default 100)"},
            },
            "required": ["pattern"],
        },
    },
]


def _rel(path, cwd):
    """把绝对路径转成相对 cwd 的路径，方便展示；在 cwd 之外或跨盘符则原样返回。"""
    try:
        r = os.path.relpath(path, cwd)
        return path if r.startswith("..") else r
    except ValueError:
        return path


def _resolve(path, cwd):
    """把工具参数里的路径解析成绝对路径（展开 ~、相对路径拼到 cwd），并确保结果在 cwd 内。"""
    path = os.path.expanduser(path)
    full = path if os.path.isabs(path) else os.path.join(cwd, path)
    root = os.path.realpath(cwd)
    real = os.path.realpath(full)
    # 用 normcase 兼容 Windows 大小写，用 commonpath 判断是否在根目录下
    try:
        inside = os.path.commonpath([os.path.normcase(real), os.path.normcase(root)]) == os.path.normcase(root)
    except ValueError:  # Windows 下不同盘符
        inside = False
    if not inside:
        raise PermissionError("path is outside the workspace: %s" % path)
    return real


def _truncate(text):
    """超过 MAX_OUTPUT 就截断并附上被截掉的字符数。"""
    if len(text) > MAX_OUTPUT:
        return text[:MAX_OUTPUT] + "\n... [truncated %d chars]" % (len(text) - MAX_OUTPUT)
    return text


def execute_tool(name, args, cwd, bash_timeout=120):
    """统一执行入口。任何异常都转成错误文本返回给模型，而不是让程序崩溃。"""
    # 模型偶尔会给出无法解析的参数 JSON，llm.py 会包成 {"_raw": ...}
    if not isinstance(args, dict) or "_raw" in args:
        return "Invalid tool arguments: %s" % (args.get("_raw") if isinstance(args, dict) else args), True
    # 工具函数统一命名为 _tool_<name>，按名字查找
    fn = globals().get("_tool_" + name)
    if fn is None:
        return "Unknown tool: %s" % name, True
    try:
        out = fn(args, cwd, bash_timeout)
        err = False
    except Exception as e:  # 工具失败也要回给模型，让它自己看错误换办法
        out = "%s: %s" % (type(e).__name__, e)
        err = True
    return _truncate(out), err


def _require(args, *keys):
    """检查必填参数，缺了就抛 ValueError，由 execute_tool 捕获。"""
    missing = [k for k in keys if k not in args]
    if missing:
        raise ValueError("missing argument(s): " + ", ".join(missing))


def _tool_read_file(args, cwd, _t):
    """读文本文件，输出每行带行号；支持从 offset 行开始最多读 limit 行。"""
    _require(args, "path")
    path = _resolve(args["path"], cwd)
    offset = max(int(args.get("offset") or 1), 1)
    limit = int(args.get("limit") or 2000)
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    if not lines:
        return "(empty file)"
    chunk = lines[offset - 1: offset - 1 + limit]
    width = len(str(offset + len(chunk)))  # 行号列宽，对齐用
    body = "".join("%*d\t%s" % (width, offset + i, l) for i, l in enumerate(chunk))
    if offset - 1 + len(chunk) < len(lines):
        # 后面还有内容，提示模型可以用 offset 继续读
        body += "\n... [%d more lines, use offset=%d]" % (len(lines) - (offset - 1 + len(chunk)), offset + len(chunk))
    return body.rstrip("\n")


def _tool_write_file(args, cwd, _t):
    """新建或整体覆盖文件；父目录不存在会自动创建。"""
    _require(args, "path", "content")
    path = _resolve(args["path"], cwd)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    # newline="" 保留传入内容里的原始换行符，不做转换
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(args["content"])
    return "Wrote %d chars to %s" % (len(args["content"]), _rel(path, cwd))


def _tool_edit_file(args, cwd, _t):
    """精确字符串替换：old_string 必须在文件里出现且只出现一次（除非 replace_all）。"""
    _require(args, "path", "old_string", "new_string")
    path = _resolve(args["path"], cwd)
    with open(path, "r", encoding="utf-8", newline="") as f:
        text = f.read()
    old, new = args["old_string"], args["new_string"]
    if old == "":
        raise ValueError("old_string must not be empty")
    count = text.count(old)
    if count == 0:
        raise ValueError("old_string not found in %s" % _rel(path, cwd))
    if count > 1 and not args.get("replace_all"):
        # 出现多次时要求模型给更多上下文，避免改错位置
        raise ValueError("old_string occurs %d times; add surrounding context or set replace_all" % count)
    text = text.replace(old, new) if args.get("replace_all") else text.replace(old, new, 1)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return "Edited %s (%d replacement%s)" % (_rel(path, cwd), count if args.get("replace_all") else 1, "s" if args.get("replace_all") and count != 1 else "")


def _decode(data):
    """把子进程输出的字节解码成文本：优先 UTF-8，Windows 下失败则用本地编码 mbcs。"""
    if not data:
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        enc = "mbcs" if os.name == "nt" else "utf-8"
        return data.decode(enc, "replace")


def _tool_bash(args, cwd, default_timeout):
    """在 cwd 下用 shell 执行命令，合并 stdout/stderr 一起返回，并附退出码。"""
    _require(args, "command")
    timeout = min(int(args.get("timeout") or default_timeout), 600)  # 上限 600 秒
    try:
        p = subprocess.run(
            args["command"],
            shell=True,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,  # 错误输出合到 stdout，一起返回
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return "Command timed out after %ds" % timeout
    out = _decode(p.stdout).rstrip()
    if not out:
        out = "(no output)"
    if p.returncode != 0:
        out += "\n[exit code %d]" % p.returncode
    return out


def _tool_glob(args, cwd, _t):
    """按 glob 模式找文件（支持 ** 递归），按修改时间从新到旧排序，最多返回 200 条。"""
    _require(args, "pattern")
    base = _resolve(args.get("path") or ".", cwd)
    hits = [p for p in _glob.glob(os.path.join(base, args["pattern"]), recursive=True) if os.path.isfile(p)]
    hits.sort(key=os.path.getmtime, reverse=True)
    hits = hits[:200]
    if not hits:
        return "(no matches)"
    return "\n".join(_rel(p, cwd) for p in hits)


def _tool_search_kb(args, cwd, _t):
    """在知识库中按向量相似度检索相关文档块。"""
    _require(args, "query")
    from . import kb
    results = kb.search(args["query"], args.get("top_k") or 5)
    return kb.format_results(results)


def _tool_grep_kb(args, cwd, _t):
    """直接搜索知识库原始文档里的关键词。"""
    _require(args, "pattern")
    from . import kb
    return kb.grep_docs(args["pattern"], args.get("include") or "*", int(args.get("max_results") or 100))


def _tool_grep(args, cwd, _t):
    """按正则搜索文件内容，返回 路径:行号: 内容；最多 200 条匹配。"""
    _require(args, "pattern")
    rx = re.compile(args["pattern"])
    target = _resolve(args.get("path") or ".", cwd)
    include = args.get("include") or "*"
    # path 可以是单个文件，也可以是目录（目录则递归遍历）
    files = [target] if os.path.isfile(target) else []
    if not files:
        for root, dirs, names in os.walk(target):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]  # 原地修改 dirs，跳过无关目录
            for n in names:
                if _glob.fnmatch.fnmatch(n, include):  # 文件名过滤，如 *.py
                    files.append(os.path.join(root, n))
    hits = []
    for fp in files:
        try:
            if os.path.getsize(fp) > 2_000_000:  # 跳过 2MB 以上的大文件
                continue
            with open(fp, "rb") as f:
                raw = f.read()
            if b"\x00" in raw:  # 含 NUL 字节的当作二进制文件跳过
                continue
            for i, line in enumerate(raw.decode("utf-8", "replace").splitlines(), 1):
                if rx.search(line):
                    hits.append("%s:%d: %s" % (_rel(fp, cwd), i, line.strip()[:300]))
                    if len(hits) >= 200:
                        return "\n".join(hits) + "\n... [more matches not shown]"
        except OSError:
            continue  # 读不了的单个文件直接跳过，不影响整体搜索
    return "\n".join(hits) if hits else "(no matches)"
