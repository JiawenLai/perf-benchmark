from __future__ import annotations


def retired_dataset_setting_error(name: str) -> ValueError:
    if name not in {"normalizer", "adapter", "builder"}:
        raise ValueError(f"unknown retired dataset setting: {name!r}")
    return ValueError(
        f"dataset.{name} is retired in the Dataset Preparation Route architecture; "
        "configure dataset.profile and let canonical unit kind select fixed Workload Construction"
    )


__all__ = ["retired_dataset_setting_error"]
