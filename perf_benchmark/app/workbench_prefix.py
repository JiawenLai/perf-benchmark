"""Prepare a task-local exact-token corpus for a managed web launch."""
from pathlib import Path

from perf_benchmark.core.tokenization import ModelTokenizer
from perf_benchmark.core.validation import positive_int, random_seed
from perf_benchmark.corpus.synthetic import generate_synthetic, tokenid_prefix_plan


DATA_FILE = "generated-prefix/data.parquet"


def validate_generation(config, tokenizer_root):
    recipe = config.get("generate_dataset")
    allowed = {"model", "mode", "tokenize_prompt", "input", "output_tokens", "sessions", "seed", "prefix_groups",
               "shared_prefix_ratio", "shared_prefix_tokens", "target_prefix_hit_rate", "block_size", "dp_size", "output_policy"}
    if not isinstance(recipe, dict) or recipe.keys() - allowed or recipe.get("mode") != "tokenid" or recipe.get("tokenize_prompt") is not True:
        raise ValueError("网页前缀生成仅支持单轮精确 token ID 配方。")
    model = recipe.get("model")
    if (not isinstance(model, dict) or set(model) != {"path", "context_tokens"}
            or not isinstance(model["path"], str) or not model["path"].strip()):
        raise ValueError("生成数据需要本地 tokenizer 目录和模型上下文长度。")
    tokenizer_root = tokenizer_root.resolve()
    path = (tokenizer_root / model["path"]).resolve()
    if not path.is_relative_to(tokenizer_root) or not path.is_dir():
        raise ValueError("请填写挂载的 tokenizer 根目录内的有效目录。")
    model["path"] = str(path)
    pipeline = config["pipeline"]
    loader = pipeline["loader"]
    if (loader.get("plugin") != "hf-datasets" or loader["settings"].get("dataset") != "parquet"
            or loader["settings"].get("data_files") != DATA_FILE or loader["settings"].get("split", "train") != "train"
            or pipeline["normalization"].get("plugin") != "tokenize-prompt"
            or pipeline["executor"].get("plugin") != "openai-completions"):
        raise ValueError("前缀场景需要读取 generated-prefix/data.parquet，并使用 tokenize-prompt 和 openai-completions。")
    tokenid_prefix_plan(recipe)
    output = positive_int(recipe.get("output_tokens"), "output_tokens")
    if output > 2**20 or recipe["input"] + output > positive_int(model["context_tokens"], "context_tokens"):
        raise ValueError("输入与输出 token 数之和不能超过模型上下文长度，输出不能超过 1048576。")
    random_seed(recipe.get("seed", 0))
    if recipe.get("output_policy", "fixed") != "fixed":
        raise ValueError("精确 token ID 前缀场景需要 fixed 输出策略。")
    try:
        tokenizer = ModelTokenizer(path)
        if not tokenizer.ordinary:
            raise ValueError
    except Exception:
        raise ValueError("无法加载本地 fast tokenizer，请确认目录包含完整的模型 tokenizer 文件。") from None
    return tokenizer


def prepare(config, task_directory, tokenizer_root):
    tokenizer = validate_generation(config, tokenizer_root)
    destination = task_directory / Path(DATA_FILE).parent
    destination.mkdir()
    generate_synthetic(config.pop("generate_dataset"), tokenizer, destination)
    config["pipeline"]["loader"]["settings"]["data_files"] = str(task_directory / DATA_FILE)
