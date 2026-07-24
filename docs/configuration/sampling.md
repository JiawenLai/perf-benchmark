# Sampling 配置

`[sampling]` 作用于 dataset 已标准化并构建出的 workload unit。处理顺序固定为：

```text
token 长度过滤 → selector 选取 → orderer 排序 → workload / sweep 消费
```

省略整个 `[sampling]` 时，默认选择所有 unit 并保持原始顺序。

```toml
[sampling]
selector = "random-without-replacement"
orderer = "random"
count = 1000
seed = 2024
input_tokens_min = 128
input_tokens_max = 8192
output_tokens_min = 32
output_tokens_max = 1024
```

## 字段

| 字段 | 类型 | 默认值 | 作用和效果 |
|---|---|---|---|
| `selector` | 枚举 | `all` | 决定从过滤后的候选 unit 中选哪些数据。取值见下表。 |
| `orderer` | 枚举 | `preserve` | 决定选中 unit 的最终消费顺序，不改变选中集合。 |
| `count` | 正整数/null | `null` | `first`、`historical-earliest` 和 `random-without-replacement` 要选取的总数；这三种 selector 必填。超过过滤后可用数量会报错；低于 sweep 预估的最差需求也会在配置校验阶段报错。 |
| `seed` | 整数/null | `null` | 随机抽样或随机排序的种子。相关模式必填；相同数据和种子会得到稳定结果。 |
| `per_group_count` | 正整数/null | `null` | `per-group-quota` 中每个分组最多抽取的 unit 数。 |
| `group_field` | `user_key`/`group_key`/null | `null` | `per-group-quota` 的分组字段。字段为空的 unit 不会进入分组配额结果。 |
| `input_tokens_min` | 非负整数/null | `null` | 仅保留输入 token 数大于等于该值的 unit。 |
| `input_tokens_max` | 正整数/null | `null` | 仅保留输入 token 数小于等于该值的 unit。 |
| `output_tokens_min` | 非负整数/null | `null` | 仅保留预期/记录输出 token 数大于等于该值的 unit。 |
| `output_tokens_max` | 正整数/null | `null` | 仅保留预期/记录输出 token 数小于等于该值的 unit。 |

长度字段来自 adapter 标准化结果；如果源数据没有可靠 token 统计，应先确认
adapter 是否能提供它们，必要时配置 dataset tokenizer。

## `selector` 取值

| 取值 | 必需字段 | 选取效果 |
|---|---|---|
| `all` | 无 | 选择所有通过长度过滤的 unit。`count` 不用于限制数量。 |
| `first` | `count` | 按源顺序选前 N 个。适合快速冒烟，但可能有数据位置偏差。 |
| `historical-earliest` | `count` | 只从有历史开始时间的 unit 中按 `(historical_start_ns, unit_id)` 选最早 N 个；时间字段不足 N 条时失败。 |
| `random-without-replacement` | `count`、`seed` | 稳定地随机选 N 个，不重复。适合构造可复现样本。 |
| `per-group-quota` | `per_group_count`、`group_field`、`seed` | 每个用户或分组最多随机选 N 个，降低大分组对结果的支配。 |

## `orderer` 取值

| 取值 | 必需字段 | 排序效果 |
|---|---|---|
| `preserve` | 无 | 保持 selector 产生的顺序；`all`/`first` 时通常就是源顺序。 |
| `historical-start-time` | 无 | 按历史开始时间升序，缺少历史时间的 unit 排在后面。历史回放通常应使用该值。 |
| `random` | `seed` | 对已经选中的 unit 做稳定随机排序。 |

## 示例

### 前 100 条用于快速验证

```toml
[sampling]
selector = "first"
count = 100
```

### 可复现的随机样本

```toml
[sampling]
selector = "random-without-replacement"
count = 1000
seed = 2024
orderer = "random"
```

### 选择历史最早的 1000 条

```toml
[sampling]
selector = "historical-earliest"
count = 1000
orderer = "preserve"
```

这与 `selector = "first"` 不同：`first` 使用 prepared dataset 的 source order；
`historical-earliest` 直接按历史时间选择，缺失历史时间的 unit 不会被静默补入。

### 每个用户最多 20 个会话

```toml
[sampling]
selector = "per-group-quota"
per_group_count = 20
group_field = "user_key"
seed = 2024
orderer = "random"
```

### 只测指定输入/输出长度

```toml
[sampling]
selector = "all"
input_tokens_min = 1024
input_tokens_max = 2048
output_tokens_min = 128
output_tokens_max = 256
```

注意：`sampling.count` 是整个 Run 选出的 unit 数；配置 sweep 后，每个 trial 实际消费多少由 `sweep.units_per_trial` 决定。
