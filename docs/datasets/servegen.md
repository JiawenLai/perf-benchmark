## 输入与适配

用 `source: servegen` 准备参数目录或 hashed conversations。参数目录产出的 `data.parquet` 可直接用于上方时间线场景。hashed conversations 则使用准备产物 `input.yaml` 指定的 selector 和 scheduler，以保留对话依赖。

生成 Parquet 的步骤与配置见[生产轨迹准备](../production-traces.md#准备与运行)。

## 上游发布说明

[发布者资料](https://github.com/alibaba/ServeGen/tree/d70c8b2d5bc45f4b60a146fbc43dc5523f871c8b/data)。
