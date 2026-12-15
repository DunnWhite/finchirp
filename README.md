# finchirp

A tiny coding agent: single small Python package, one dependency (`requests`), streaming output, tool loop, permission prompts. Inspired by nanoGPT's "keep it minimal" style.

## Install

```bash
cd D:\editing\finchirp
pip install -e .
```

This puts `finchirp` on PATH.

## Configure

Create `~/.finchirp/config.json`:

```json
{
  "provider": "openai",
  "base_url": "https://api.deepseek.com/v1",
  "api_key": "sk-...",
  "model": "deepseek-chat"
}
```

`provider` is `"openai"` (any OpenAI-compatible API) or `"anthropic"`.
Env vars override the file: `FINCHIRP_API_KEY`, `FINCHIRP_BASE_URL`, `FINCHIRP_MODEL`, `FINCHIRP_PROVIDER`.

## Use

```bash
finchirp                 # interactive REPL in current directory
finchirp -C D:\myproj    # start in another directory
finchirp -p "fix the bug in main.py" -y   # one-shot, auto-approve tools
```

REPL commands: `/help`, `/clear`, `/model [name]`, `/continue`, `/exit`.

## Tools

| tool | permission |
|---|---|
| `read_file` | auto |
| `glob` | auto |
| `grep` | auto |
| `write_file` | asks (y/n/a/q) |
| `edit_file` | asks |
| `bash` | asks |

## Layout

```
finchirp/
  cli.py      REPL and args
  agent.py    tool loop + system prompt
  llm.py      streaming clients (OpenAI-compatible & Anthropic)
  tools.py    the six tools
  config.py   ~/.finchirp/config.json + env
  ui.py       colors and permission prompts
```
