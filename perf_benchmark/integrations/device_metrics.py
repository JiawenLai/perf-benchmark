"""Prometheus hardware gauges, their native units and exporter device labels."""

from typing import NamedTuple


class DeviceGauge(NamedTuple):
    field: str
    title: str
    unit: str


DCGM = {
    "DCGM_FI_DEV_GPU_UTIL": DeviceGauge("utilization", "GPU 利用率", "%"),
    "DCGM_FI_DEV_FB_USED": DeviceGauge("memory_mib", "GPU 显存使用", "MiB"),
    "DCGM_FI_DEV_POWER_USAGE": DeviceGauge("power_watts", "GPU 功耗", "W"),
}
ASCEND = {
    "npu_chip_info_utilization": DeviceGauge("ai_core_percent", "AI Core 利用率", "%"),
    "npu_chip_info_hbm_used_memory": DeviceGauge("hbm_used_mb", "HBM 已用容量", "MB"),
    "npu_chip_info_power": DeviceGauge("power_watts", "NPU 功耗", "W"),
}
DEVICE_GAUGES = DCGM | ASCEND


class DeviceKey(NamedTuple):
    target: str
    instance: str
    id_label: str
    number: str

    @property
    def label(self):
        kind = "NPU" if self.id_label == "id" else "GPU"
        return " · ".join(filter(None, (self.target, self.instance, f"{kind} {self.number}")))


def device_identity(metric, labels):
    ascend = metric in ASCEND
    id_label = "id" if ascend else "gpu"
    target = labels.get("gpu_target_id", "") if labels.get("job") == "gpu-shared" else ""
    key = DeviceKey(target, labels.get("instance", ""), id_label, labels.get(id_label, ""))
    reason = None
    if not ascend and any(labels.get(name) for name in ("GPU_I_ID", "GPU_CI_ID", "GPU_I_PROFILE")):
        reason = "unsupported_scope"
    elif not key.instance.strip() or not key.number.strip():
        reason = "invalid_identity"
    return key, labels.get("vdie_id" if ascend else "UUID"), reason
