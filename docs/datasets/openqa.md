## 输入与适配

准备 JSONL，每行至少有 `question` 和非空的 `chatgpt_answers` 字符串数组。每行发一条 user；第一个参考答案用于计算参考输出长度。可选 `id` 区分会话。

```json
{"id":"qa-1","question":"一年有几个月？","chatgpt_answers":["12 个月"]}
```

这是自有数据格式，使用自己的问答文件。内置单轮场景可做并发扫描、开环或 SLO 搜索。
