"""知识库：把文档切块、embedding 后存进 SQLite，按向量相似度检索。"""
import array
import fnmatch
import math
import os
import re
import sqlite3
import sys

import requests

from .config import load_config

CHUNK_SIZE = 800    # 每块大约多少字符
CHUNK_OVERLAP = 80  # 相邻块重叠字符数
EMBED_BATCH = 32    # 单次 embedding 请求最多文本条数


def _db_path(cfg):
    os.makedirs(cfg["kb_dir"], exist_ok=True)
    return os.path.join(cfg["kb_dir"], "kb.db")


def _connect(cfg):
    conn = sqlite3.connect(_db_path(cfg))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS chunks ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "doc TEXT NOT NULL,"
        "chunk_index INTEGER NOT NULL,"
        "text TEXT NOT NULL,"
        "embedding BLOB NOT NULL,"
        "dim INTEGER NOT NULL,"
        "model TEXT NOT NULL)"
    )
    return conn


def _vec_bytes(vec):
    return array.array("f", vec).tobytes()


def _bytes_vec(blob):
    a = array.array("f")
    a.frombytes(blob)
    return a


def _embed(cfg, texts):
    """调用 OpenAI 兼容的 embeddings 接口，分批发请求，返回向量列表。"""
    if not cfg["embedding_api_key"]:
        raise RuntimeError("No embedding API key. Set FINCHIRP_EMBEDDING_API_KEY or config embedding_api_key.")
    url = cfg["embedding_base_url"].rstrip("/") + "/embeddings"
    headers = {"Authorization": "Bearer " + cfg["embedding_api_key"], "Content-Type": "application/json"}
    vectors = []
    for i in range(0, len(texts), EMBED_BATCH):
        batch = texts[i:i + EMBED_BATCH]
        resp = requests.post(url, headers=headers, json={"model": cfg["embedding_model"], "input": batch}, timeout=60)
        if resp.status_code != 200:
            raise RuntimeError("embedding API error %d: %s" % (resp.status_code, resp.text[:300]))
        data = resp.json()["data"]
        data.sort(key=lambda d: d.get("index", 0))
        vectors.extend(d["embedding"] for d in data)
    return vectors


def chunk_text(text):
    """按字符切块，尽量在段落边界切开；相邻块保留少量重叠。"""
    text = text.replace("\r\n", "\n").strip()
    if not text:
        return []
    chunks = []
    start = 0
    while start < len(text):
        end = min(start + CHUNK_SIZE, len(text))
        if end < len(text):
            para = text.rfind("\n", start, end)
            if para > start + CHUNK_SIZE // 2:
                end = para
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(text):
            break
        start = max(end - CHUNK_OVERLAP, start + 1)
    return chunks


def ingest_file(path, cfg=None):
    """把一个文本文件切块并 embedding 入库；同名 doc 的旧块会被替换。返回块数。"""
    cfg = cfg or load_config()
    path = os.path.abspath(path)
    doc = os.path.basename(path)
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        chunks = chunk_text(f.read())
    conn = _connect(cfg)
    try:
        conn.execute("DELETE FROM chunks WHERE doc = ?", (doc,))
        if chunks:
            vectors = _embed(cfg, chunks)
            conn.executemany(
                "INSERT INTO chunks (doc, chunk_index, text, embedding, dim, model) VALUES (?, ?, ?, ?, ?, ?)",
                [(doc, i, text, _vec_bytes(vec), len(vec), cfg["embedding_model"]) for i, (text, vec) in enumerate(zip(chunks, vectors))],
            )
        conn.commit()
    finally:
        conn.close()
    return len(chunks)


def ingest_dir(docs_dir=None, cfg=None):
    """把 kb_dir/docs（或指定目录）下的所有 .md/.txt 文件入库。返回 {文件名: 块数}。"""
    cfg = cfg or load_config()
    docs_dir = docs_dir or os.path.join(cfg["kb_dir"], "docs")
    result = {}
    for name in sorted(os.listdir(docs_dir)):
        if name.lower().endswith((".md", ".txt")):
            result[name] = ingest_file(os.path.join(docs_dir, name), cfg)
    return result


def search(query, top_k=5, cfg=None):
    """按余弦相似度检索最相关的块，返回 [(相似度, 文档名, 文本), ...]。"""
    cfg = cfg or load_config()
    top_k = max(int(top_k or 5), 1)
    if not os.path.exists(os.path.join(cfg["kb_dir"], "kb.db")):
        return []
    qvec = _embed(cfg, [query])[0]
    qnorm = math.sqrt(sum(x * x for x in qvec)) or 1.0
    conn = _connect(cfg)
    try:
        rows = conn.execute(
            "SELECT doc, text, embedding FROM chunks WHERE model = ?", (cfg["embedding_model"],)
        ).fetchall()
    finally:
        conn.close()
    scored = []
    for doc, text, blob in rows:
        vec = _bytes_vec(blob)
        dot = sum(a * b for a, b in zip(qvec, vec))
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        scored.append((dot / (qnorm * norm), doc, text))
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored[:top_k]


def grep_docs(pattern, include="*", max_results=100, cfg=None):
    """不走向量，直接在 kb_dir/docs 里按正则逐行搜索原文，返回 "文件名:行号: 内容"。"""
    cfg = cfg or load_config()
    docs_dir = os.path.join(cfg["kb_dir"], "docs")
    rx = re.compile(pattern)
    hits = []
    for name in sorted(os.listdir(docs_dir)):
        if not fnmatch.fnmatch(name, include):
            continue
        path = os.path.join(docs_dir, name)
        if not os.path.isfile(path):
            continue
        try:
            if os.path.getsize(path) > 5_000_000:
                continue
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                for i, line in enumerate(f, 1):
                    if rx.search(line):
                        hits.append("%s:%d: %s" % (name, i, line.strip()[:300]))
                        if len(hits) >= max_results:
                            return "\n".join(hits) + "\n... [more matches not shown]"
        except OSError:
            continue
    return "\n".join(hits) if hits else "(no matches)"


def format_results(results):
    if not results:
        return "(no relevant knowledge base content)"
    return "\n\n".join("[%s] (score %.3f)\n%s" % (doc, score, text) for score, doc, text in results)


def main():
    """命令行重建知识库：python -m finchirp.kb [docs目录]"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    docs_dir = sys.argv[1] if len(sys.argv) > 1 else None
    counts = ingest_dir(docs_dir)
    for name, n in counts.items():
        print("%s: %d chunks" % (name, n))


if __name__ == "__main__":
    main()
