## 输入与适配

每行提供唯一 `id`、待查询的 `query` 和待排序的 `documents` 文本数组。使用 `rerank` Executor，并提供目标重排模型的 tokenizer。

```json
{"id":"rank-1","query":"北京","documents":["北京是中国的首都","杭州位于浙江"]}
```
