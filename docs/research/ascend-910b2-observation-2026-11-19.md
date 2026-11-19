# Ascend 910B2 双机 Observation 实测

2026-11-19 在两台各装有 8 张 910B2 的机器上验证了设备采集。两端均为 NPU Exporter v26.0.0_linux-aarch64、npu-smi 26.0.rc1。工作台和 Grafana 均能按来源实例和设备编号区分 16 张卡。工作台历史窗口中三项指标都有有效点，实时视图因时钟偏差显示过期。

## 采集与恢复

两台机器的 `/usr/local/metricConfiguration.json` 初始均为 `npu=ON`、`hbm=OFF`，组采样间隔 10 秒。下表为隔离 Prometheus 3.2.1 使用仓库 direct 抓取配置时，三个 Grafana 面板查询实际返回的设备序列数，两机合计。

| 验证阶段 | AI Core 利用率 | HBM 已用容量 | 功耗 |
| --- | ---: | ---: | ---: |
| 初始配置 | 16 | 0 | 16 |
| 临时将 hbm 改为 ON，原 Exporter 进程继续运行 | 16 | 0 | 16 |
| 逐台重启 npu-exporter，加载临时配置 | 16 | 16 | 16 |
| 恢复原配置并重启 npu-exporter | 16 | 0 | 16 |

逐台比较恢复后的配置与各自的备份，字节完全一致，两个 systemd 服务均为 active。恢复后的实测端点继续提供利用率和功耗，HBM 已停止上报。

## 指标与设备身份

验收使用已有 Exporter 的私网 HTTP 端点。通过 SSH 转发采集原始 Prometheus 文本，保留显式样本时间戳。临时 Run 仅用于关联设备观测；验证期间未向模型发起压测请求。

工作台 Results API 按卡选择设备后，每张卡均读到 `npu_chip_info_utilization`（%）、`npu_chip_info_hbm_used_memory`（MB）和 `npu_chip_info_power`（W）。16 个 `vdie_id` 各不相同；两台机器的卡号均为 0–7，每张卡的 `pcie_bus_info` 与同机 npu-smi 一致。对比相邻采样的 Exporter HBM 已用容量和 npu-smi HBM-Usage 已用值，16 张卡绝对差均为 0 或 1 MB。

| 节点 | 8 张卡 AI Core 利用率 | HBM 已用容量 | 功耗 | 节点时钟落后验证客户端 |
| --- | ---: | ---: | ---: | ---: |
| A | 63–100% | 63818–63904 MB | 137.8–162.5 W | 约 35 秒 |
| B | 72–100% | 63813–63902 MB | 143.0–166.2 W | 约 85 秒 |

表中范围取自每卡工作台的「上次观测」，表示这次检查的设备读数。工作台按 15 秒新鲜度门槛判定，两机 48 条序列在客户端当前时刻均为 `stale`，主值为空。Observer 也返回 `stale`。要在该客户端获得实时读数，需要使 Exporter 样本时间与查询端时钟对齐，并计入设备采样本身的间隔。

在 Grafana 11.6.11 和 Chrome 中加载仓库的三个 NPU 面板与设备筛选变量。选中两机的 0 号卡时，每个面板均出现两个不同来源的设备图例；限定节点 B 的 7 号卡后，三个面板均只出现该卡图例。
