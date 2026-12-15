"""Config: ~/.finchirp/config.json, overridable by FINCHIRP_* env vars."""
import json
import os

CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".finchirp")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")

DEFAULTS = {
    "provider": "openai",          # "openai" (OpenAI-compatible) or "anthropic"
    "api_key": "",
    "base_url": "",                # empty -> provider default
    "model": "deepseek-chat",
    "max_tokens": 8192,
    "max_turns": 50,               # max tool-loop iterations per user message
    "bash_timeout": 120,           # seconds
}

ENV_KEYS = {
    "FINCHIRP_PROVIDER": "provider",
    "FINCHIRP_API_KEY": "api_key",
    "FINCHIRP_BASE_URL": "base_url",
    "FINCHIRP_MODEL": "model",
}


def load_config():
    cfg = dict(DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
        except (OSError, ValueError) as e:
            raise RuntimeError("Bad config file %s: %s" % (CONFIG_PATH, e))
    for env, key in ENV_KEYS.items():
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    if not cfg["api_key"]:
        raise RuntimeError(
            "No API key. Set FINCHIRP_API_KEY or put {\"api_key\": ...} in %s" % CONFIG_PATH
        )
    return cfg
