# 最新 master 审查与修复验证

## 修复交付（用户确认后）

两项问题均已修复，以下原审查记录保留为修复依据。

- S1/F1：缓存复核保留原 `fully_observed=True` 前提，同时规范化并核对 Attempt/Turn 缓存值。缺失、非整数、不一致或原完整性检查未通过时保持 indeterminate。
- F2：先验证所有已提供戳点为整数纳秒且按声明顺序单调，再处理缺失；缺少中间点或端点不能掩盖已知异常。
- 增加 16 个参数化回归用例，覆盖被测 case / none 基线的缓存缺陷，以及缺失戳点与倒序、浮点、布尔值的组合。修复前 16 项全部失败，修复后相关两文件共 37 项通过。
- 同步更新缓存验证与 TTFT 来源说明文档，没有新增依赖、兼容层或迁移。
- `uv lock --check` 通过；完整 `uv run pytest`：**3120 passed，51 skipped，2 deselected，524.55 秒**，未报告 warning；`git diff --check` 通过。
- 未启用真实服务和实时性能验收；这两处修改不涉及执行热路径、正式指标公式或 Rust 扩展。
- 未 commit、未 push；原有三个未跟踪脚本保留。

## 原审查记录

日期：2026-10-29。已 fetch origin 并执行 `git rebase origin/master`。
本地原来就在 master，没有待重放的本地提交，因此本次实际是快进更新：`f6b385db` → `da0e3f72`，无冲突。
初次审查时，原有三个 `scripts/_tmp_backfill_*.py` 未跟踪脚本未修改，只新增此报告，未修复代码、commit 或 push。用户随后确认修复，交付状态见上文。

审查范围为此次同步的四个提交，共 18 个文件：

| 提交 | 内容 |
| --- | --- |
| aec9f7d1 / #101 | RS-4：Qwen3.5 服务 tokenizer 固定到 Transformers 5.19.0 |
| e64be75d / #102 | RS-5：SGLang 输入 token 总数按来源分别保留 |
| 66ad6fa0 / #103 | RS-8：缺失 cached tokens 保持不可判定 |
| da0e3f72 / #104 | RS-1：跨工具 TTFT 时钟与首输出语义标注 |

确认两个不同问题，均已用边界输入复现。规范轴和需求轴独立审查，同一个缓存问题同时出现在两个轴，不能相加算作三个缺陷。

## Standards

### S1 — [P1] 缓存复核丢弃上游完整性校验

位置：`benchmarks/real_serving_validation_2026_10_28/cache_validation.py:364–368`，引入于 #103。

`cache_values()` 在第 297–300 行要求 Attempt 与 Turn 的缓存 usage 一致，才设置 `fully_observed=True`。新增 `reverify_cache_effect()` 却只看 Attempt 数值是否为四个整数，重写该标志，忽略 Turn 值及原来的 False。

触发条件：transport 已通过，但 Turn 缓存 usage 缺失或与 Attempt 不一致。transport 成功不能证明缓存证据完整。

实测复现：none 基线的两个 Trial 都有 Attempt/Turn `[10,10,10,10]`；salt 两个 Trial 的 Attempt 是 `[0,0,0,0]`，Turn 是 `[100,100,100,100]`，且 `fully_observed=False`。

- 原 `interpret()`：`indeterminate`。
- 新 `reverify_cache_effect()`：`isolation_observed`，`reverify=soft_ok`。
- Turn 改为全 None 时也能触发；独立审查已复现。

影响：验证脚本可能把矛盾或不完整的证据报告成缓存隔离有效。没有证据表明历史正式指标已被改写；这是验收结论的可靠性问题。

违反 AGENTS.md 对实测、估算、不可观测的区分，以及不能伪造缺失事实的要求。

建议确认后修复：保留已有完整性判定，并检查规范化后的 Attempt/Turn 两组值一致；增加 Turn 缺失、两组不一致、原标志为 False 的回归测试。无需兼容层、迁移或新抽象。

本轴确认 1 项，最高 P1；没有值得单独列出的代码气味问题。

## Spec

### F1 — [P2] 缓存复验不满足明确的一致性要求

同 S1，需求轴独立评估为 P2。`benchmarks/real_serving_validation_2026_10_28/cache_validation.md:40` 明确规定 Attempt 与 Turn usage 不一致时，cache effect 一律 indeterminate。上述已复现结果直接违背该要求。建议与 S1 合并修复。

### F2 — [P2] 缺少一个中间戳点会掩盖其他时钟异常

位置：`benchmarks/ttft_cross_tool_provenance.py:272–276`，引入于 #104。

`segment_send_to_first_output()` 发现任意中间点缺失就返回 observed，跳过第 277–284 行对其他已提供中间点的类型和顺序校验。

实测输入：

```python
order = ("send", "bad", "missing", "first_output")
stamps = {"send": 10, "bad": 5, "missing": None, "first_output": 40}
```

`bad=5` 早于 send，却得到 `status=observed`、跨度 30 ns、`decomposition=unobserved`。把 bad 换成浮点数 1.5 仍被放行。经 `classify_same_request()` 调用也不会拒绝，并填入 `our_trial_ttft_ms='0.00003'`；这只是离线报告字段，不是写回正式 Trial。

违反 `docs/research/ttft-cross-tool-provenance-2026-10-29.md:56` 的“时钟倒序、或不是整数纳秒：拒绝”。

建议确认后修复：先验证所有已提供戳点均为整数纳秒、按声明顺序单调，最后判断中间点是否齐全。缺失仍保留为 unobserved，但不能掩盖已知错误。增加“缺失 + 倒序”和“缺失 + 浮点”的组合测试。

本轴确认 2 项，最高 P2；没有确认其他需求缺失或范围扩大。F2 只涉及新增离线诊断，不影响核心请求计时。

## 验证与审查边界

- `uv lock --check` 通过。
- 此次新增/修改的五个测试文件：31 passed，未报告 warning。
- 另外执行独立边界输入，复现 S1/F1 和 F2；这些组合未被现有通过的测试覆盖。
- 一次追加复现被 uv 用户缓存权限阻止，改用已有 `.venv/bin/python` 完成，不影响上述结果。
- 没有修改生产实现，因此未跑全量 pytest；未执行真实模型服务 E2E、GPU 性能或 C1000 校准，不据此声称服务部署或性能已验收。
- #101 的客户端测试不能证明实际服务容器已安装该 pin；本次仅审查仓库内变更。
- #102 明确保留 official / server usage / template 三个来源，当前测试有意允许三者不同；本次未把该明确设计误报为错误。
- 本次“最近改动”只指同步进来的四个提交，不涵盖更早历史或用户未跟踪脚本。

## TypeSafe 适用边界

按照提供的 TypeSafe 技能要求，检查了其[官方文档索引](https://docs.typesafe.ai/llms.txt)。索引把语义判断、引用核验与候选值选择列为适用方向；详细构建指南本次未能读取，因此不据此提出具体 SDK/API 集成。

此次两个缺陷都是确定性的完整性校验，不适合引入模型判断。时间戳顺序、缓存一致性、token 数量、协议解析和指标公式应保留在普通代码中。

一个可选机会是离线报告审查：对各工具文档与已提取的证据，辅助判断“某段说明是否支持首输出语义一致”的文字主张，输出待人工确认的标注。它不能修改正式数值或自动把 unmapped 提升成可比，也不应进入压测热路径。现有 TTFT Markdown 表解析较脆弱，但本轮没有证据说明需要 AI 替代；应优先复用结构化结果与现有库。本次不新增依赖或实现该能力。

## 原建议修复范围（已确认并完成）

用户已确认 S1/F1 和 F2 两项最小修复及对应回归测试；历史结果、现有指标公式与来源分列规则保持不变。
