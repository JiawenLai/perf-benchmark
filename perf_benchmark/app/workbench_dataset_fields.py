"""Form descriptions for dataset-owned Normalization settings in the workbench."""

from perf_benchmark.plugins.normalization.aya import LANGUAGE_CODES as AYA_LANGUAGES
from perf_benchmark.plugins.normalization.belebele import LANGUAGES as BELEBELE_LANGUAGES
from perf_benchmark.plugins.normalization.global_mmlu import LANGUAGES as MMLU_LANGUAGES
from perf_benchmark.plugins.normalization.mooncake_hf import MAPPING_TARGETS


def _choice(label, help_text, choices, *, required=False, default=None):
    field = {"kind": "choice", "label": label, "help": help_text, "choices": list(choices)}
    if required:
        field["required"] = True
    if default is not None:
        field["default"] = default
    return field


def _config(*choices, required=False):
    return _choice(
        "数据子集",
        "选择这批原始记录所属的子集。",
        choices,
        required=required,
        default=None if required else choices[0],
    )


def _split(*choices, required=False):
    return _choice(
        "来源分区",
        "选择原始记录所属的分区，例如训练数据对应 train。"
        if "train" in choices
        else "选择原始记录所属的分区。",
        choices,
        required=required,
        default=None if required else choices[0],
    )


def _integer(label, help_text, example, *, required=True, minimum=1, **options):
    return {
        "kind": "integer",
        "label": label,
        "help": help_text,
        "example": example,
        "min": minimum,
        "required": required,
        **options,
    }


def _text(label, help_text, example, *, required=False):
    return {
        "kind": "text",
        "label": label,
        "help": help_text if required else help_text + "留空时不按此项筛选。",
        "example": example,
        "required": required,
        "nullable": not required,
    }


def _rows(*, required=False, help_text="", **options):
    return _integer(
        "最多读取行数",
        "按原始顺序取这批数据的前几行。" + help_text,
        100,
        required=required,
        nullable=not required,
        **options,
    )


def _train_rows():
    return _rows(
        help_text="训练分区需要指定行数。", requiredWhen={"key": "split", "values": ["train"]}
    )


def _context(example, help_text):
    return _integer("上下文字符上限", help_text, example)


_FIXED_TRAIN = {
    "config": _config("default"),
    "split": _split("train"),
    "max_rows": _rows(required=True),
}
_WRITER_LIMIT = "行数和回答长度至少需要设置一项。"

# Presentation only. The installed plugin parses the final settings after the scenario is bound.
_FORMS = {
    "openai-responses": {
        "input_field": _choice(
            "请求内容字段",
            "Responses 记录选择 input。对话快照选择 messages，并用 token_name 和 created 分组排序。",
            ("input", "messages"),
            default="input",
        )
    },
    "longbench_v1": {"output_tokens": _integer("输出 Token 数", "每条请求的目标输出长度。", 256)},
    "bfcl": {
        "subset": _choice(
            "数据子集",
            "按原始题库选择 simple 或 live_simple。场景需启用工具发送（dataset.tool_content=send）。",
            ("simple", "live_simple"),
            required=True,
        )
    },
    "swebench_verified": {
        "max_chars": _integer("题面字符上限", "问题描述超过上限时，只保留开头的字符。", 20000)
    },
    "mooncake_hf": {
        "field_mapping": {
            "kind": "mapping",
            "label": "字段映射",
            "choices": list(MAPPING_TARGETS),
            "help": "默认读取同名字段。如果消息在 trace.messages，目标选 messages，原始路径填 trace.messages。",
        },
        "filters": {
            "kind": "filters",
            "label": "记录过滤",
            "help": "不加条件会保留所有记录。多条条件须全部匹配。路径可用点号分层，匹配文本区分大小写，数字和布尔值直接填，例如 false。",
        },
    },
    "longbench_v2": {
        "max_context_chars": _context(100000, "允许的原始上下文长度。超过这个字符数的记录会跳过。"),
        "truncate_chars": _integer(
            "保留上下文字符数",
            "每条入选记录最多保留多少个上下文字符，须小于或等于上下文字符上限。",
            50000,
        ),
    },
    "livecodebench": {
        "version_tag": _choice(
            "数据版本",
            "选择原始文件采用的发布版本。",
            [f"release_v{i}" for i in range(1, 7)],
            required=True,
        ),
        "limit": _integer("最多读取行数", "按顺序取前 100 至 200 行。", 100, minimum=100, max=200),
    },
    "instructcoder": {
        "limit": _integer("最多读取行数", "按顺序取前 200 至 500 行。", 200, minimum=200, max=500)
    },
    "mbpp": {"config": _config("sanitized", required=True)},
    "bigcodebench": {"split": _split("v0.1.4", required=True)},
    "hotpot_qa": {
        "config": _config("distractor", required=True),
        "split": _split("validation", required=True),
        "max_context_chars": _context(20000, "拼接问题前，最多保留多少个上下文字符。"),
    },
    "wildbench": {"config": _config("v2", required=True)},
    "mmlu_pro": {"split": _split("test", required=True)},
    "multihop_rag": {
        "config": _config("MultiHopRAG", required=True),
        "max_evidence_chars": _integer(
            "证据字符上限", "放进问题里的证据文本最多保留多少个字符。", 20000
        ),
    },
    "nemotron_agentic": {"split": _split("interactive_agent")},
    "terminalbench_traj": {
        "max_isl": _integer(
            "输入长度上限（Token）",
            "按记录的 input_tokens 判断，缺少时估算。超过上限的记录会跳过。",
            32768,
        )
    },
    "toucan": {
        "config": _config("SFT"),
        "max_isl": _integer(
            "输入长度上限（Token）", "根据消息和工具定义估算输入长度，跳过超过上限的记录。", 32768
        ),
        "max_rows": _rows(required=True),
    },
    "tracelab": {
        "revision": _choice("数据修订版", "选择这些轨迹对应的版本。", ("v0.0.2",), default="v0.0.2")
    },
    "ds1000": {"split": _split("test")},
    "global_mmlu": {
        "language": _choice(
            "语言", "选择记录使用的语言代码，例如中文 zh。", sorted(MMLU_LANGUAGES), default="zh"
        ),
        "split": _split("test", "dev"),
    },
    "belebele": {
        "language": _choice(
            "语言",
            "选择含书写系统的语言代码，例如简体中文 zho_Hans。",
            sorted(BELEBELE_LANGUAGES),
            default="zho_Hans",
        ),
        "split": _split("test"),
    },
    "hermes_fc": {"config": _config("func_calling_singleturn")},
    "numinamath_cot": {
        "split": _split("test", "train"),
        "max_rows": _train_rows(),
        "source": _text("来源筛选", "填写记录中 source 的原值，只保留该来源的题目。", "amc_aime"),
    },
    "frames": {"split": _split("test"), "max_rows": _rows()},
    "longwriter": {
        "split": _split("train"),
        "max_rows": _rows(help_text=_WRITER_LIMIT),
        "max_osl": _integer(
            "参考回答字符上限",
            "跳过参考回答字符数超过上限的记录。" + _WRITER_LIMIT,
            8192,
            required=False,
            nullable=True,
        ),
    },
    "helpsteer3": {
        "config": _config("preference"),
        "split": _split("validation", "train"),
        "on_tie": _choice(
            "评分相同时",
            "skip 跳过该条，response1 或 response2 选用对应的回答。",
            ("skip", "response1", "response2"),
            default="skip",
        ),
        "max_rows": _train_rows(),
    },
    "cruxeval": {
        "split": _split("test"),
        "mode": _choice(
            "预测目标",
            "predict_output 根据输入预测输出，predict_input 根据输出推断输入。",
            ("predict_output", "predict_input"),
            default="predict_output",
        ),
        "max_rows": _rows(),
    },
    "aimo_validation_aime": {"split": _split("train"), "max_rows": _rows()},
    "codeforces": {
        "config": _config("default"),
        "split": _split("test", "train"),
        "max_rows": _train_rows(),
        "max_description_chars": _integer(
            "题目描述字符上限", "跳过题目描述超过这个长度的记录。", 20000
        ),
        "include_io": {
            "kind": "boolean",
            "label": "附上输入输出说明",
            "help": "将输入格式、输出格式和样例加入题面。",
            "default": True,
        },
        "max_io_chars": _integer(
            "输入输出文本字符上限",
            "附上输入输出说明时，限制每段说明或样例文本的字符数。",
            2000,
            required=False,
            default=2000,
        ),
    },
    "aya": {
        "config": _config("default"),
        "split": _split("test", "train"),
        "language_code": _choice(
            "语言代码",
            "按记录的 ISO 语言代码筛选，例如中文 zho。",
            sorted(AYA_LANGUAGES),
            default="zho",
        ),
        "language": _text(
            "语言名称筛选", "按 language 字段的原值筛选，同时匹配所选语言代码。", "Chinese"
        ),
        "max_rows": _train_rows(),
    },
    "opencode_instruct": {
        "config": _config("train"),
        "split": _split("train"),
        "max_rows": _rows(required=True),
        "domain": _text("领域筛选", "填写记录中的 domain 原值。", "code", required=True),
    },
    "opencodereasoning": {
        "config": _config("split_0", "split_1"),
        "split": {
            **_choice(
                "来源分区", "默认跟随数据子集。手动填写时，两者必须相同。", ("split_0", "split_1")
            ),
            "sameAs": "config",
        },
        "difficulty": _text("难度筛选", "填写记录中的 difficulty 原值。", "easy", required=True),
        "max_rows": _rows(required=True),
    },
    "openr1_math": _FIXED_TRAIN,
    "openthoughts": _FIXED_TRAIN,
    "agenttrove": _FIXED_TRAIN,
    "chinese_r1": _FIXED_TRAIN,
    "pubmedqa": {
        "config": _config("pqa_labeled", "pqa_artificial", "pqa_unlabeled"),
        "split": _split("train"),
        "max_rows": _rows(
            help_text="人工生成和未标注子集需要指定行数。",
            requiredWhen={"key": "config", "values": ["pqa_artificial", "pqa_unlabeled"]},
        ),
    },
    "qasper": {
        "config": _config("qasper"),
        "split": _split("validation", "train", "test"),
        "max_rows": _rows(),
        "max_context_chars": _context(20000, "摘要与正文放进问题时，最多保留多少个上下文字符。"),
    },
    "codefeedback": {
        **_FIXED_TRAIN,
        "lang": _text("编程语言筛选", "填写记录中的编程语言名称。", "Python"),
    },
}


def registration_fields(plugin):
    return _FORMS.get(plugin, {})


def validate_registration_settings(plugin, settings, parser):
    """Check explicit values. A scenario can supply any omitted required setting later."""
    fields = registration_fields(plugin)
    for key, value in settings.items():
        if key not in fields:
            raise ValueError(f"{plugin} 不支持登记参数 {key}。")
        field = fields[key]
        label, kind = field["label"], field["kind"]
        if value is None and field.get("nullable"):
            continue
        if kind == "integer":
            if (
                type(value) is not int
                or value < field["min"]
                or ("max" in field and value > field["max"])
            ):
                limit = (
                    f"{field['min']} 至 {field['max']}"
                    if "max" in field
                    else f"至少为 {field['min']}"
                )
                raise ValueError(f"{label}需要填写{limit}的整数。")
        elif kind == "choice" and value not in field["choices"]:
            raise ValueError(f"请选择列表中的{label}。")
        elif kind == "boolean" and type(value) is not bool:
            raise ValueError(f"{label}需要选择是或否。")
        elif kind == "text" and (not isinstance(value, str) or not value):
            raise ValueError(f"{label}需要填写非空文本。")
        elif kind in {"mapping", "filters"}:
            try:
                parser({key: value})
            except (ValueError, TypeError) as exc:
                raise ValueError(f"请检查{label}中的字段路径和文本值。") from exc
        other = field.get("sameAs")
        if other is not None and other in settings and value != settings[other]:
            raise ValueError(f"{label}须与{fields[other]['label']}相同。")
    if plugin == "longbench_v2" and {"truncate_chars", "max_context_chars"} <= settings.keys():
        if settings["truncate_chars"] > settings["max_context_chars"]:
            raise ValueError("保留上下文字符数不能超过上下文字符上限。")
