"""配置加载：读 ~/.finchirp/config.json，环境变量 FINCHIRP_* 优先级更高。"""
import json
import os

# 用户主目录下的配置目录和配置文件路径
CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".finchirp")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
SYSTEM_PROMPT_PATH = os.path.join(CONFIG_DIR, "SYSTEM.md")


def load_base_prompt():
    """读取服务器端基础 prompt（~/.finchirp/SYSTEM.md）；文件不存在时返回空字符串。"""
    if not os.path.exists(SYSTEM_PROMPT_PATH):
        return ""
    with open(SYSTEM_PROMPT_PATH, "r", encoding="utf-8") as f:
        return f.read().strip()

# 所有配置项的默认值，配置文件里有同名键会覆盖这里
DEFAULTS = {
    "provider": "openai",          # 接口协议："openai"（兼容 OpenAI 的服务）或 "anthropic"
    "api_key": "",
    "base_url": "",                # 留空则用对应协议官方默认地址
    "model": "deepseek-chat",
    "max_tokens": 8192,            # 单次回答的最大输出 token 数
    "max_turns": 50,               # 一条用户消息最多做多少轮"模型->工具"循环
    "bash_timeout": 120,           # bash 工具默认超时（秒）
    "workspace": r"E:\for eni\finchirp_workspace",  # agent 可访问的根目录，所有文件工具限制在其中
    "kb_dir": r"E:\for eni\finchirp_kb",            # 知识库目录，放 kb.db 和 docs/
    "embedding_api_key": "",                        # embedding 接口的 key
    "embedding_base_url": "https://api.siliconflow.cn/v1",  # OpenAI 兼容的 embeddings 接口
    "embedding_model": "BAAI/bge-m3",
}

# 环境变量名 -> 配置项名，方便在启动时临时覆盖
ENV_KEYS = {
    "FINCHIRP_PROVIDER": "provider",
    "FINCHIRP_API_KEY": "api_key",
    "FINCHIRP_BASE_URL": "base_url",
    "FINCHIRP_MODEL": "model",
    "FINCHIRP_WORKSPACE": "workspace",
    "FINCHIRP_KB_DIR": "kb_dir",
    "FINCHIRP_EMBEDDING_API_KEY": "embedding_api_key",
    "FINCHIRP_EMBEDDING_BASE_URL": "embedding_base_url",
    "FINCHIRP_EMBEDDING_MODEL": "embedding_model",
}


def load_config():
    """返回合并后的配置字典；配置缺失或损坏时抛 RuntimeError。"""
    cfg = dict(DEFAULTS)  # 先拷一份默认值，避免修改全局 DEFAULTS
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
        except (OSError, ValueError) as e:
            raise RuntimeError("Bad config file %s: %s" % (CONFIG_PATH, e))
    # 环境变量非空时才覆盖文件里的值
    for env, key in ENV_KEYS.items():
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    # 没有 key 就没法请求模型，直接报错退出
    if not cfg["api_key"]:
        raise RuntimeError(
            "No API key. Set FINCHIRP_API_KEY or put {\"api_key\": ...} in %s" % CONFIG_PATH
        )
    return cfg
