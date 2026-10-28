# Responses失败事实保留：独立只读复核

复核结论：通过，无需调整实现。实现方已重建并冻结native SHA6741f0714a689aaf9d468211cad64055b9cb9d2887291fff7e99da08724ebb72；完整冻结记录在.scratch/real-serving-2026-10-28/responses-fact-preserve-freeze.json。本复核没有修改生产、测试或native。

## 对照真实故障

vLLM唯一外部探针观察到HTTP200，event/SSE名response.completed，response.status=incomplete，原因max_output_tokens，error字段缺席，usage75/32/107、cached0，32个reasoning增量。原协议矛盾仍应失败；bug是完整已类型化的终态usage/标量在校验前被丢弃。原失败Run保持原结果，不用探针或修复回填。

## 实现边界

Responses decoder的私有absorb_response_facts复用原有usage验证与标量提取。正确终态走既有response路径；type/status矛盾只调用该helper后返回ProtocolError。该分支不markdone，不处理完整output快照，不生成新输出事件，也不吸收完整终态文本为output_chars。没有移动raw bytes时钟、修改公共HTTP层或新增兼容分支。

保留error缺席=None、显式null=False、非null=True；安全结构化code规则不变，message不保存。只有明确报告的非负整数usage进入结果：缺失/null/空对象保持缺失，明确0保留0，负数仍严格拒绝。不能把“有效字段可保留”泛化为未成功反序列化的数据也可恢复。

HTTP200不被提升为成功。矛盾事件仍ProtocolError/protocol、不可重试，合法max_output_tokens且error:null的原v13成功政策不变；其他ResponseIncomplete/ResponseFailed/EOF边界继续使用原测试。失败usage可观测与成功人口是不同事实，失败请求仍不能进入成功cohort均值和吞吐。没有新增字段、物理列、公式、schema或v14；沿用artifact22/measurement v13的既有失败事实合同。

## 回归是否有意义

- Rust公开Decoder接口重放32个reasoning事件及真实vLLM终态形状，要求仍Protocol错误，同时保存75/32/107/cached0及error缺席。这不是只检查helper实现内部值。
- 第二个Rust行为用例检查usage缺失/空/明确0/负数，并给终态完整文本快照；要求不凭快照生成输出样本或字符数。
- 7个本地HTTP→实际Rust native→Python Attempt桥接case覆盖实际形状、null/object错误报告、缺失/空/0/负数usage。断言失败类别/来源/不可重试，32 reasoning样本、non_text、output_chars0、原始首尾ns顺序及无message泄露。
- 原合法预算终态、未知/content_filter、真正failed/error、缺EOF终态和SQLite/Parquet往返等既有回归保留。

实现方提供真正红轮：Rust实际形状失败1项，旧native桥接失败7项；重建后Rust11项与native相关31项通过。独立完整要求检查已在源码冻结后完成：pytest exit0、2961通过/50跳过/2取消选择，无warning summary；原executor覆盖配置综合95.42%；Cargo debug/release各72、fmt、clippy及uvlock全部通过。日志与汇总位于responses-fact-preserve-validation/validation.json等文件。开始及结束的464份生产/测试/构建源SHA均相同，native始终为上述6741哈希。检查进程已结束并向root明确释放正式性能对照窗口；不为本修复追加无理由全量重跑。
