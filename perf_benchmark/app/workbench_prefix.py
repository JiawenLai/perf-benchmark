"""Prepare a task-local exact token-ID or multi-turn Chat corpus before a managed Run."""
from pathlib import Path
from tempfile import TemporaryDirectory

from perf_benchmark.core.tokenization import ModelTokenizer
from perf_benchmark.core.validation import positive_int, random_seed
from perf_benchmark.corpus.generation import generate
from perf_benchmark.corpus.synthetic import tokenid_prefix_plan


DATA_FILE = "generated-prefix/data.parquet"
_COMMON_FIELDS = {"model", "mode", "sessions", "output_tokens", "seed", "output_policy"}
_TOKEN_FIELDS = {"input", "tokenize_prompt", "prefix_groups", "shared_prefix_tokens",
                 "shared_prefix_ratio", "target_prefix_hit_rate", "block_size", "dp_size"}
_CHAT_FIELDS = {"turns", "first_input_tokens", "input_growth_tokens", "system_prompt", "user_prompt"}
# Use the exact token-ID generator's existing ceiling for managed corpus rows and per-request lengths.
_MAX_GENERATED = 2**20


def _model_path(model, tokenizer_root):
    if (not isinstance(model, dict) or set(model) != {"path", "context_tokens"}
            or not isinstance(model["path"], str) or not model["path"].strip()):
        raise ValueError("生成数据需要本地 tokenizer 目录和模型上下文长度。")
    root = tokenizer_root.resolve()
    path = (root / model["path"]).resolve()
    if not path.is_relative_to(root) or not path.is_dir():
        raise ValueError("请填写挂载的 tokenizer 根目录内的有效目录。")
    return path


def _random_recipe(recipe, context, output, *, fit_probe):
    count = positive_int(recipe.get("turns"), "turns")
    first = positive_int(recipe.get("first_input_tokens"), "first_input_tokens")
    growth = positive_int(recipe.get("input_growth_tokens"), "input_growth_tokens")
    last = first + (count - 1) * growth
    if max(recipe["sessions"] * count, last, output) > _MAX_GENERATED:
        raise ValueError("生成的请求总数、每轮输入和输出长度分别不能超过 1048576。")
    if last + output > context:
        raise ValueError("末轮的完整输入与输出 token 数之和超过模型上下文长度。")
    scenario = {"name": "random"}
    if any(not isinstance(recipe[key], str) for key in ("system_prompt", "user_prompt") if key in recipe):
        raise ValueError("系统提示和用户提示需要填写文本。")
    if system := recipe.get("system_prompt"):
        scenario["system"] = [system]
    if user := recipe.get("user_prompt"):
        scenario["user"] = [{"prefix": user + "\n"}]
    # Probe the first request and the first continuation before allocating a long session.
    turns = [{"input_tokens": first + turn * growth, "output_tokens": output}
             for turn in range(min(count, 2) if fit_probe else count)]
    return {**{key: recipe[key] for key in _COMMON_FIELDS if key in recipe},
            "sessions": 1 if fit_probe else recipe["sessions"], "lengths": [{"turns": turns}], "scenarios": [scenario]}


def _generation_plan(config, tokenizer_root, *, fit_probe):
    recipe = config.get("generate_dataset")
    if not isinstance(recipe, dict) or recipe.get("mode") not in ("tokenid", "random"):
        raise ValueError("网页生成数据支持 tokenid 和 random 两种配方。")
    chat = recipe["mode"] == "random"
    if recipe.keys() - (_COMMON_FIELDS | (_CHAT_FIELDS if chat else _TOKEN_FIELDS)):
        raise ValueError("生成配方包含当前模式不支持的字段。")
    pipeline = config["pipeline"]
    loader, normalization = pipeline["loader"], pipeline["normalization"]
    source = loader.get("settings", {})
    if (loader.get("plugin") != "hf-datasets" or source.get("dataset") != "parquet"
            or source.get("data_files") != DATA_FILE or source.get("split", "train") != "train"):
        raise ValueError(f"生成数据需要用 hf-datasets 读取任务内的 {DATA_FILE}。")
    executor = pipeline["executor"].get("plugin")
    if chat:
        if (normalization.get("plugin") != "openai-messages"
                or normalization.get("settings", {}).get("multi_turn") is not True or executor != "openai-chat"):
            raise ValueError("随机多轮需要 openai-messages 的 multi_turn 和 openai-chat 执行器。")
    elif (recipe.get("tokenize_prompt") is not True or normalization.get("plugin") != "tokenize-prompt"
            or executor != "openai-completions"):
        raise ValueError("精确 token ID 需要 tokenize_prompt、tokenize-prompt 和 openai-completions。")

    path = _model_path(recipe.get("model"), tokenizer_root)
    recipe = {**recipe, "model": {**recipe["model"], "path": str(path)}}
    context = positive_int(recipe["model"]["context_tokens"], "context_tokens")
    output = positive_int(recipe.get("output_tokens"), "output_tokens")
    positive_int(recipe.get("sessions"), "sessions")
    random_seed(recipe.get("seed", 0))
    if recipe.get("output_policy", "fixed") != "fixed":
        raise ValueError("网页生成数据需要 fixed 输出策略。")
    if chat:
        recipe = _random_recipe(recipe, context, output, fit_probe=fit_probe)
    else:
        tokenid_prefix_plan(recipe)
        if output > _MAX_GENERATED or recipe["input"] + output > context:
            raise ValueError("输入与输出 token 数之和不能超过模型上下文长度，输出不能超过 1048576。")
    try:
        tokenizer = ModelTokenizer(path)
        if not tokenizer.ordinary or (chat and not tokenizer.template):
            raise ValueError
    except Exception:
        raise ValueError("无法加载本地 fast tokenizer；多轮 Chat 还需要模型的对话模板。") from None
    return recipe, tokenizer


def validate_generation(config, tokenizer_root):
    recipe, tokenizer = _generation_plan(config, tokenizer_root, fit_probe=True)
    if recipe["mode"] == "random":
        # See whether the chosen tokenizer can actually fit the initial prompt and
        # the growth after its first recorded answer. Full generation checks every turn.
        with TemporaryDirectory(prefix="workbench-chat-fit-") as probe:
            try:
                generate(recipe, tokenizer, Path(probe))
            except ValueError:
                raise ValueError("无法按所选对话模板生成指定长度，请检查首轮输入、每轮输入增量、输出长度和固定提示。") from None


def prepare(config, task_directory, tokenizer_root):
    recipe, tokenizer = _generation_plan(config, tokenizer_root, fit_probe=False)
    data_file = task_directory / DATA_FILE
    with TemporaryDirectory(dir=task_directory) as scratch:
        corpus = Path(scratch) / "corpus"
        corpus.mkdir()
        generate(recipe, tokenizer, corpus)
        corpus.rename(data_file.parent)
    del config["generate_dataset"]
    config["pipeline"]["loader"]["settings"]["data_files"] = str(data_file)
