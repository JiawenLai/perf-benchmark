# 最终HF环境真实E2E补验准备

当前仅准备，未发送HTTP。此次只验证官方HF资源关闭修复及新公开tokenizer API栈能否通过已有真实E2E，不重跑先前缓存矩阵或覆盖4.87s的gate。

新目录`.scratch/real-serving-2026-10-28/vllm-final-modern-hf-e2e/`包含Run.yaml、prepared-provenance.json、independent-dependency-review.json、run-gate-once.sh。绑定实际最终DEV0容器`980879a408a0a0fd7c466bbab7fb3424fb7e9d7b04d7f76e7bc14488727b31e1`，实际Docker inspect来自remote/20261027T212121378646.json，既有最终service-probe已健康通过。这里没有另发健康或推理请求。

配置复用既有test_real_serving.py：盐隔离、并发1、1warmup+1正式请求、输出预算16。静态核对表明ServicePreparation仅检查GET /v1/models、通过已有Executor发送warmup，并在vLLM adapter下采集GET /metrics；prefix cache observation只执行GET，没有reset/flush。因而不依赖最终DEV0已删除的开发reset接口。gate只能证明准备和可靠结果合同，不证明后端缓存隔离。

独立只读review未发现阻断项：官方固定datasets commit684c57e及installed file_utils SHA与独立下载源一致；Transformers5.21、tokenizers0.23.3、Hub2.3满足新依赖链。两处return_dict=False仅明确要求既有token ID列表返回值，没有版本分支、wrapper或fallback。32条冻结Qwen输入的新旧IDs/rendered hash/count一致是已有证据，未自行重新运行测试。

锁文件有14个版本/来源发生变化的包；连同anyio平台marker和本项目依赖metadata，共16个完整package条目有差异。原TF4约束与新hub互斥已通过明确升级处理，没有ignore-dependencies或override。native仍为6741f0714a689aaf9d468211cad64055b9cb9d2887291fff7e99da08724ebb72。全量测试由root负责，准备报告不能替代其结果。

仅在root确认全量检查通过并明确放行后执行一次：

```bash
sh .scratch/real-serving-2026-10-28/vllm-final-modern-hf-e2e/run-gate-once.sh
```

脚本先检查新目录没有既有执行产物，核对冻结配置、输入、依赖/源码、native SHA和实际版本，再使用uv --no-sync运行既有gate，并把warning视为错误。失败保留原日志，不重试到通过。执行后先报告HTTP完成，再离线整理正式SQLite/Parquet；prepared-only来源记录保留为历史准备事实。
