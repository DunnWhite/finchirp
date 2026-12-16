"""流式 LLM 客户端。对外只暴露一个接口 LLM.stream()，内部支持两种协议：
   - "openai":    OpenAI 兼容的 /chat/completions（DeepSeek 等）
   - "anthropic": Anthropic 的 /messages

Agent 内部统一使用的规范消息格式：
   {"role": "user", "content": str}
   {"role": "assistant", "content": str, "tool_calls": [{"id", "name", "input"}]}
   {"role": "tool", "id": str, "name": str, "content": str, "is_error": bool}

stream() 先不断产出 ("text", 文本增量)，最后产出一次 ("done", 完整 assistant 消息)。
"""
import json
import requests

# 配置文件没填 base_url 时各协议使用的官方默认地址
DEFAULT_BASE = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
}


class LLMError(RuntimeError):
    """接口返回错误状态码或流里出现 error 时抛出。"""
    pass


class LLM:
    def __init__(self, cfg):
        self.cfg = cfg

    def stream(self, messages, system, tools):
        """按 provider 选择协议，返回一个生成器。"""
        if self.cfg["provider"] == "anthropic":
            return self._stream_anthropic(messages, system, tools)
        return self._stream_openai(messages, system, tools)

    # ---------------- OpenAI 兼容协议 ----------------
    def _stream_openai(self, messages, system, tools):
        cfg = self.cfg
        url = (cfg["base_url"] or DEFAULT_BASE["openai"]).rstrip("/") + "/chat/completions"
        # 第 1 步：把规范消息翻译成 OpenAI 的 messages 格式
        msgs = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "user":
                msgs.append({"role": "user", "content": m["content"]})
            elif m["role"] == "assistant":
                a = {"role": "assistant", "content": m.get("content") or ""}
                if m.get("tool_calls"):
                    # OpenAI 里工具调用的参数是 JSON 字符串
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
                # tool 结果消息：用 tool_call_id 关联到上面的 tool_call
                msgs.append({"role": "tool", "tool_call_id": m["id"], "content": m["content"]})
        payload = {
            "model": cfg["model"],
            "messages": msgs,
            "stream": True,
            "max_tokens": cfg["max_tokens"],
        }
        if tools:
            # 把 Anthropic 风格的 input_schema 转成 OpenAI 的 function.parameters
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
        # timeout=(连接超时 20 秒, 读取超时 600 秒)，stream=True 让响应体按行慢慢到达
        resp = requests.post(url, headers=headers, json=payload, stream=True, timeout=(20, 600))
        if resp.status_code != 200:
            raise LLMError("HTTP %d: %s" % (resp.status_code, resp.text[:600]))

        # 第 2 步：解析 SSE 流。响应是逐行的 "data: {json}"，以 "data: [DONE]" 结束
        text_parts = []
        calls = {}  # index -> {"id", "name", "arguments"}，流式 tool_call 分片按 index 收集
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
                yield ("text", delta["content"])  # 文本增量立刻吐给上层
            # 工具调用也是流式到达的：id/name 可能只在第一片出现，arguments 也是逐段拼接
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

        # 第 3 步：把收集到的分片整理成规范的 tool_calls，发出最终 done 事件
        tool_calls = []
        for i, c in sorted(calls.items()):
            tool_calls.append({
                "id": c["id"] or "call_%d" % i,
                "name": c["name"],
                "input": _parse_args(c["arguments"]),
            })
        yield ("done", {"role": "assistant", "content": "".join(text_parts), "tool_calls": tool_calls})

    # ---------------- Anthropic 协议 ----------------
    def _stream_anthropic(self, messages, system, tools):
        cfg = self.cfg
        url = (cfg["base_url"] or DEFAULT_BASE["anthropic"]).rstrip("/") + "/messages"
        # 第 1 步：规范消息 -> Anthropic 的 content blocks 格式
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
                # content 不能为空，没有内容时放一个空文本块占位
                msgs.append({"role": "assistant", "content": blocks or [{"type": "text", "text": ""}]})
            else:
                # 工具结果在 Anthropic 里是 user 消息里的 tool_result 块；
                # 连续多个工具结果必须合并进同一个 user 消息里
                block = {"type": "tool_result", "tool_use_id": m["id"], "content": m["content"]}
                if m.get("is_error"):
                    block["is_error"] = True
                if msgs and msgs[-1]["role"] == "user" and isinstance(msgs[-1]["content"], list):
                    msgs[-1]["content"].append(block)
                else:
                    msgs.append({"role": "user", "content": [block]})
        payload = {
            "model": cfg["model"],
            "system": system,                 # Anthropic 的系统提示是顶层字段
            "messages": msgs,
            "max_tokens": cfg["max_tokens"],
            "stream": True,
        }
        if tools:
            # Anthropic 工具定义直接用 input_schema，不用转换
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

        # 第 2 步：解析 Anthropic 的 SSE 事件流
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
                # 一个内容块开始：要么是 text，要么是 tool_use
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
                    # 工具参数的 JSON 字符串分片，按 index 拼起来
                    c = calls.setdefault(obj.get("index", 0), {"id": "", "name": "", "json": ""})
                    c["json"] += delta.get("partial_json", "")
            elif etype == "message_stop":
                break

        # 第 3 步：整理 tool_calls 并发出 done 事件
        tool_calls = []
        for i, c in sorted(calls.items()):
            tool_calls.append({
                "id": c["id"] or "toolu_%d" % i,
                "name": c["name"],
                "input": _parse_args(c["json"]),
            })
        yield ("done", {"role": "assistant", "content": "".join(text_parts), "tool_calls": tool_calls})


def _parse_args(raw):
    """解析工具参数的 JSON 字符串。解析失败或不是对象时返回 {"_raw": 原文}，
    tools.py 看到 _raw 会当作无效参数报错给模型。"""
    raw = (raw or "").strip()
    if not raw:
        return {}
    try:
        val = json.loads(raw)
    except ValueError:
        return {"_raw": raw}
    return val if isinstance(val, dict) else {"_raw": raw}
