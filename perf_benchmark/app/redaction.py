"""Credential detection for body-free application projections."""

import builtins
import json
import re
from perf_benchmark.pipeline.registry import StageRegistry

DIAGNOSTIC_EXCEPTION_TYPES = frozenset(
    name for name, value in vars(builtins).items()
    if isinstance(value, type) and issubclass(value, BaseException)
) | {"PipelineError", "PluginNotFound", "HookNotFound", "PreparationFailed", "ResultArchiveError", "YAMLError"}

# Only these fixed validator messages can cross from a managed CLI into task history.
DIAGNOSTIC_CAUSES = {
    "configuration root must be an object": "场景 YAML 顶层必须是对象。",
    "pipeline must be an object": "场景缺少有效的 pipeline 配置。",
    "managed run requires a printable, credential-free --task-name": "任务名称含不支持的字符或凭据。",
    "managed run requires --task-id and --output-database": "启动参数缺少任务 ID 或结果路径。",
    "managed database must be runs/<task-id>/results.sqlite": "结果路径与任务目录不匹配。",
    "managed run does not match its task registration": "启动参数与任务登记不匹配。",
    "managed output paths must be unused at launch": "任务输出路径已被占用。",
    "tokenizer path is required": "数据准备需要本地 tokenizer 计算 token 数。请在场景中选择与模型匹配的 Tokenizer。",
    "tokenizer path must be an existing local directory": "配置的 tokenizer 路径未指向现有本地目录。",
    "Couldn't instantiate the backend tokenizer from one of:": "本地 tokenizer 无法加载。请检查文件是否齐全并与模型匹配。",
    "local tokenizer must provide a chat template": "本地 tokenizer 缺少对话模板。",
    "hf-datasets data_files is required for a file builder": "数据加载配置缺少 data_files。",
    "unsupported or missing dataset path": "数据集路径不存在或格式不受支持。",
    "dataset is empty": "数据集为空。",
    "dataset contains no supported files": "数据集目录中没有受支持的文件。",
    **{f"pipeline.{stage}.plugin is required": f"场景缺少 {stage} 插件配置。" for stage in StageRegistry.STAGES},
    **{f"KeyError: {stage!r}": f"读取配置时找不到 {stage} 字段。" for stage in StageRegistry.STAGES},
}


def diagnostic_cause(kind, message):
    if kind == "KeyError" and (cause := f"KeyError: {message}") in DIAGNOSTIC_CAUSES:
        return cause
    if message.startswith("unsupported or missing dataset path: "):
        return "unsupported or missing dataset path"
    return message if message in DIAGNOSTIC_CAUSES else None

_LEAK = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|[a-z][a-z0-9+.-]*://[^\s/@]+:[^\s/@]+@"
    r"|\bbearer\s+\S+"
    r"|\bauthorization\b"
    r"|\bsk-[A-Za-z0-9_-]{8,}\b",
    re.IGNORECASE,
)


def contains_secret(value) -> bool:
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False)
        except TypeError:
            return False
    return _LEAK.search(text) is not None
