"""Streaming chat clients. One interface, two wire formats:
   - "openai":    OpenAI-compatible /chat/completions (DeepSeek, OpenAI, ...)
   - "anthropic": Anthropic /messages

Canonical message format used by the agent:
   {"role": "user", "content": str}
   {"role": "assistant", "content": str, "tool_calls": [{"id", "name", "input"}]}
   {"role": "tool", "id": str, "name": str, "content": str, "is_error": bool}

stream() yields ("text", delta) events, then a final ("done", assistant_message).
"""
import json
import requests

DEFAULT_BASE = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
}


class LLMError(RuntimeError):
    pass


class LLM:
    def __init__(self, cfg):
        self.cfg = cfg

    def stream(self, messages, system, tools):
        if self.cfg["provider"] == "anthropic":
            return self._stream_anthropic(messages, system, tools)
        return self._stream_openai(messages, system, tools)

    # ---------------- OpenAI-compatible ----------------
    def _stream_openai(self, messages, system, tools):
        cfg = self.cfg
        url = (cfg["base_url"] or DEFAULT_BASE["openai"]).rstrip("/") + "/chat/completions"
        msgs = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "user":
                msgs.append({"role": "user", "content": m["content"]})
            elif m["role"] == "assistant":
                a = {"role": "assistant", "content": m.get("content") or ""}
                if m.get("tool_calls"):
                    a["tool_calls"] = [
                        {
                            "id": t["id"],
                            "type": "function",
                            "function": {
                                "name": t["name"],
                                "arguments": json.dumps(t["input"], ensure_ascii=False),
                            },
                        }
                        for t in m["tool_calls"]
                    ]
                msgs.append(a)
            else:
                msgs.append({"role": "tool", "tool_call_id": m["id"], "content": m["content"]})
        payload = {
            "model": cfg["model"],
            "messages": msgs,
            "stream": True,
            "max_tokens": cfg["max_tokens"],
        }
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t["description"],
                        "parameters": t["input_schema"],
                    },
                }
                for t in tools
            ]
        headers = {
            "Authorization": "Bearer " + cfg["api_key"],
            "Content-Type": "application/json",
        }
        resp = requests.post(url, headers=headers, json=payload, stream=True, timeout=(20, 600))
        if resp.status_code != 200:
            raise LLMError("HTTP %d: %s" % (resp.status_code, resp.text[:600]))

        text_parts = []
        calls = {}  # index -> {"id", "name", "arguments"}
        for line in resp.iter_lines(decode_unicode=False):
            if not line:
                continue
            line = line.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                obj = json.loads(data)
            except ValueError:
                continue
            if obj.get("error"):
                raise LLMError(str(obj["error"]))
            choices = obj.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}
            if delta.get("content"):
                text_parts.append(delta["content"])
                yield ("text", delta["content"])
            for tc in delta.get("tool_calls") or []:
                idx = tc.get("index", 0)
                c = calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                if tc.get("id"):
                    c["id"] = tc["id"]
                fn = tc.get("function") or {}
                if fn.get("name"):
                    c["name"] += fn["name"]
                if fn.get("arguments"):
                    c["arguments"] += fn["arguments"]

        tool_calls = []
        for i, c in sorted(calls.items()):
            tool_calls.append({
                "id": c["id"] or "call_%d" % i,
                "name": c["name"],
                "input": _parse_args(c["arguments"]),
            })
        yield ("done", {"role": "assistant", "content": "".join(text_parts), "tool_calls": tool_calls})

    # ---------------- Anthropic ----------------
    def _stream_anthropic(self, messages, system, tools):
        cfg = self.cfg
        url = (cfg["base_url"] or DEFAULT_BASE["anthropic"]).rstrip("/") + "/messages"
        msgs = []
        for m in messages:
            if m["role"] == "user":
                msgs.append({"role": "user", "content": m["content"]})
            elif m["role"] == "assistant":
                blocks = []
                if m.get("content"):
                    blocks.append({"type": "text", "text": m["content"]})
                for t in m.get("tool_calls") or []:
                    blocks.append({
                        "type": "tool_use",
                        "id": t["id"],
                        "name": t["name"],
                        "input": t["input"],
                    })
                msgs.append({"role": "assistant", "content": blocks or [{"type": "text", "text": ""}]})
            else:
                # tool results must be batched into one user message
                block = {"type": "tool_result", "tool_use_id": m["id"], "content": m["content"]}
                if m.get("is_error"):
                    block["is_error"] = True
                if msgs and msgs[-1]["role"] == "user" and isinstance(msgs[-1]["content"], list):
                    msgs[-1]["content"].append(block)
                else:
                    msgs.append({"role": "user", "content": [block]})
        payload = {
            "model": cfg["model"],
            "system": system,
            "messages": msgs,
            "max_tokens": cfg["max_tokens"],
            "stream": True,
        }
        if tools:
            payload["tools"] = [
                {"name": t["name"], "description": t["description"], "input_schema": t["input_schema"]}
                for t in tools
            ]
        headers = {
            "x-api-key": cfg["api_key"],
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        resp = requests.post(url, headers=headers, json=payload, stream=True, timeout=(20, 600))
        if resp.status_code != 200:
            raise LLMError("HTTP %d: %s" % (resp.status_code, resp.text[:600]))

        text_parts = []
        calls = {}  # index -> {"id", "name", "json"}
        for line in resp.iter_lines(decode_unicode=False):
            if not line:
                continue
            line = line.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            try:
                obj = json.loads(line[5:].strip())
            except ValueError:
                continue
            etype = obj.get("type")
            if etype == "error":
                raise LLMError(str(obj.get("error")))
            if etype == "content_block_start":
                block = obj.get("content_block") or {}
                if block.get("type") == "text" and block.get("text"):
                    text_parts.append(block["text"])
                    yield ("text", block["text"])
                elif block.get("type") == "tool_use":
                    calls[obj.get("index", 0)] = {"id": block["id"], "name": block["name"], "json": ""}
            elif etype == "content_block_delta":
                delta = obj.get("delta") or {}
                if delta.get("type") == "text_delta":
                    text_parts.append(delta["text"])
                    yield ("text", delta["text"])
                elif delta.get("type") == "input_json_delta":
                    c = calls.setdefault(obj.get("index", 0), {"id": "", "name": "", "json": ""})
                    c["json"] += delta.get("partial_json", "")
            elif etype == "message_stop":
                break

        tool_calls = []
        for i, c in sorted(calls.items()):
            tool_calls.append({
                "id": c["id"] or "toolu_%d" % i,
                "name": c["name"],
                "input": _parse_args(c["json"]),
            })
        yield ("done", {"role": "assistant", "content": "".join(text_parts), "tool_calls": tool_calls})


def _parse_args(raw):
    raw = (raw or "").strip()
    if not raw:
        return {}
    try:
        val = json.loads(raw)
    except ValueError:
        return {"_raw": raw}
    return val if isinstance(val, dict) else {"_raw": raw}
