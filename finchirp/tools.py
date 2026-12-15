"""The agent's tools. Each is a tiny pure function; execute_tool() dispatches by name
and returns (output_text, is_error)."""
import glob as _glob
import os
import re
import subprocess

MAX_OUTPUT = 30000
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".idea", ".mypy_cache"}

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
]


def _rel(path, cwd):
    try:
        r = os.path.relpath(path, cwd)
        return path if r.startswith("..") else r
    except ValueError:
        return path


def _resolve(path, cwd):
    path = os.path.expanduser(path)
    return path if os.path.isabs(path) else os.path.join(cwd, path)


def _truncate(text):
    if len(text) > MAX_OUTPUT:
        return text[:MAX_OUTPUT] + "\n... [truncated %d chars]" % (len(text) - MAX_OUTPUT)
    return text


def execute_tool(name, args, cwd, bash_timeout=120):
    if not isinstance(args, dict) or "_raw" in args:
        return "Invalid tool arguments: %s" % (args.get("_raw") if isinstance(args, dict) else args), True
    fn = globals().get("_tool_" + name)
    if fn is None:
        return "Unknown tool: %s" % name, True
    try:
        out = fn(args, cwd, bash_timeout)
        err = False
    except Exception as e:  # tool failures go back to the model, not crash the CLI
        out = "%s: %s" % (type(e).__name__, e)
        err = True
    return _truncate(out), err


def _require(args, *keys):
    missing = [k for k in keys if k not in args]
    if missing:
        raise ValueError("missing argument(s): " + ", ".join(missing))


def _tool_read_file(args, cwd, _t):
    _require(args, "path")
    path = _resolve(args["path"], cwd)
    offset = max(int(args.get("offset") or 1), 1)
    limit = int(args.get("limit") or 2000)
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    if not lines:
        return "(empty file)"
    chunk = lines[offset - 1: offset - 1 + limit]
    width = len(str(offset + len(chunk)))
    body = "".join("%*d\t%s" % (width, offset + i, l) for i, l in enumerate(chunk))
    if offset - 1 + len(chunk) < len(lines):
        body += "\n... [%d more lines, use offset=%d]" % (len(lines) - (offset - 1 + len(chunk)), offset + len(chunk))
    return body.rstrip("\n")


def _tool_write_file(args, cwd, _t):
    _require(args, "path", "content")
    path = _resolve(args["path"], cwd)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(args["content"])
    return "Wrote %d chars to %s" % (len(args["content"]), _rel(path, cwd))


def _tool_edit_file(args, cwd, _t):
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
        raise ValueError("old_string occurs %d times; add surrounding context or set replace_all" % count)
    text = text.replace(old, new) if args.get("replace_all") else text.replace(old, new, 1)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return "Edited %s (%d replacement%s)" % (_rel(path, cwd), count if args.get("replace_all") else 1, "s" if args.get("replace_all") and count != 1 else "")


def _decode(data):
    if not data:
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        enc = "mbcs" if os.name == "nt" else "utf-8"
        return data.decode(enc, "replace")


def _tool_bash(args, cwd, default_timeout):
    _require(args, "command")
    timeout = min(int(args.get("timeout") or default_timeout), 600)
    try:
        p = subprocess.run(
            args["command"],
            shell=True,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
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
    _require(args, "pattern")
    base = _resolve(args.get("path") or ".", cwd)
    hits = [p for p in _glob.glob(os.path.join(base, args["pattern"]), recursive=True) if os.path.isfile(p)]
    hits.sort(key=os.path.getmtime, reverse=True)
    hits = hits[:200]
    if not hits:
        return "(no matches)"
    return "\n".join(_rel(p, cwd) for p in hits)


def _tool_grep(args, cwd, _t):
    _require(args, "pattern")
    rx = re.compile(args["pattern"])
    target = _resolve(args.get("path") or ".", cwd)
    include = args.get("include") or "*"
    files = [target] if os.path.isfile(target) else []
    if not files:
        for root, dirs, names in os.walk(target):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for n in names:
                if _glob.fnmatch.fnmatch(n, include):
                    files.append(os.path.join(root, n))
    hits = []
    for fp in files:
        try:
            if os.path.getsize(fp) > 2_000_000:
                continue
            with open(fp, "rb") as f:
                raw = f.read()
            if b"\x00" in raw:
                continue
            for i, line in enumerate(raw.decode("utf-8", "replace").splitlines(), 1):
                if rx.search(line):
                    hits.append("%s:%d: %s" % (_rel(fp, cwd), i, line.strip()[:300]))
                    if len(hits) >= 200:
                        return "\n".join(hits) + "\n... [more matches not shown]"
        except OSError:
            continue
    return "\n".join(hits) if hits else "(no matches)"
