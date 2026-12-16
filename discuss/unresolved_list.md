# Unresolved List

| 任务项 | 是否完成 | 进度 | 说明 |
| --- | --- | --- | --- |
| 知识库 RAG 检索 | 否 | 待填 key 和实测 search_kb | grep_kb 已测通；docs 已有 txt；待填 SiliconFlow embedding_api_key、跑 `python -m finchirp.kb` 建索引并实测 search_kb |
| 基础 prompt（服务端） | 否 | 加载已接入，待做对话内修改 | `~/.finchirp/SYSTEM.md` 已在 finchirp 与 web_agent 启动时拼入系统提示词；C 端 prompt/对话中改设定待做 |
| KB 扫描版 PDF 支持 | 否 | 待定方案 | docs 中 5 个 PDF 是扫描图片无文字层，当前 grep_kb/入库只能处理 md/txt（及带文字层 PDF）；需加解析 + OCR（本机有 tesseract chi_sim）或转文本 |
