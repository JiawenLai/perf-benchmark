"""Argument registration and dispatch for offline dataset commands."""

from perf_benchmark.config import load_effective_config
from perf_benchmark.cli.commands.generation_profile import create_generation_profile
from perf_benchmark.cli.commands.dataset_tools import (
    convert_longbench,
    convert_zhuge_to_loogle,
    export_openai_messages,
    match_system_prompts,
    profile_system_prompts,
    resample_xlsx,
)

DATASET_TOOL_COMMANDS = {
    "normalize",
    "convert-longbench",
    "convert-zhuge-loogle",
    "profile-system-prompts",
    "profile-generation",
    "match-system-prompts",
    "resample-xlsx",
    "run-plan",
    "discover-comparisons",
}


def add_dataset_tool_arguments(subparsers) -> None:
    parser = subparsers.add_parser("normalize")
    parser.add_argument("--config", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--assign-token-name", action="store_true")
    parser.add_argument("--skip-tools", action="store_true")
    parser.add_argument("--desensitize-system", action="store_true")
    parser.add_argument("--limit", type=int)
    longbench = subparsers.add_parser("convert-longbench")
    longbench.add_argument("--input-dir", required=True)
    longbench.add_argument("--templates", required=True)
    longbench.add_argument("--output", required=True)
    longbench.add_argument("--min-chars", type=int, default=20_000)
    longbench.add_argument("--max-chars", type=int, default=50_000)
    zhuge = subparsers.add_parser("convert-zhuge-loogle")
    zhuge.add_argument("--input-dir", required=True)
    zhuge.add_argument("--output", required=True)
    zhuge.add_argument("--merge")
    zhuge.add_argument("--deduplicate", action="store_true")
    profile = subparsers.add_parser("profile-system-prompts")
    profile.add_argument("--reference", required=True)
    profile.add_argument("--target", required=True)
    profile.add_argument("--output", required=True)
    generation = subparsers.add_parser("profile-generation")
    generation.add_argument("--config", required=True)
    generation.add_argument("--output", required=True)
    generation.add_argument("--tokenizer-path")
    generation.add_argument("--trust-remote-code", action="store_true")
    generation.add_argument("--max-samples", type=int, default=100_000)
    generation.add_argument("--max-shapes", type=int, default=10_000)
    match = subparsers.add_parser("match-system-prompts")
    match.add_argument("--input-dir", required=True)
    match.add_argument("--output-dir", required=True)
    match.add_argument("--distribution", required=True)
    match.add_argument("--seed", type=int, default=42)
    resample = subparsers.add_parser("resample-xlsx")
    resample.add_argument("--input", required=True)
    resample.add_argument("--output", required=True)
    resample.add_argument("--sheet", default="详细数据")
    resample.add_argument("--rows", type=int, required=True)
    resample.add_argument("--seed", type=int, default=42)
    resample.add_argument("--jitter-percent", type=float, default=0.15)
    plan = subparsers.add_parser("run-plan")
    plan.add_argument("--file", required=True)
    plan.add_argument("--dry-run", action="store_true")
    discover = subparsers.add_parser("discover-comparisons")
    discover.add_argument("--db", required=True)
    discover.add_argument("--output", required=True)
    discover.add_argument("--report-dir", required=True)
    discover.add_argument("--focus-backend", required=True)
    discover.add_argument("--baseline-backend", required=True)


def run_dataset_tool(args) -> int:
    if args.command == "convert-longbench":
        convert_longbench(
            args.input_dir, args.templates, args.output, args.min_chars, args.max_chars
        )
        return 0
    if args.command == "convert-zhuge-loogle":
        convert_zhuge_to_loogle(args.input_dir, args.output, args.merge, args.deduplicate)
        return 0
    if args.command == "profile-system-prompts":
        profile_system_prompts(args.reference, args.target, args.output)
        return 0
    if args.command == "profile-generation":
        create_generation_profile(
            load_effective_config(args.config),
            args.output,
            tokenizer_path=args.tokenizer_path,
            trust_remote_code=args.trust_remote_code,
            max_samples=args.max_samples,
            max_shapes=args.max_shapes,
        )
        return 0
    if args.command == "match-system-prompts":
        match_system_prompts(args.input_dir, args.output_dir, args.distribution, args.seed)
        return 0
    if args.command == "resample-xlsx":
        resample_xlsx(
            args.input, args.output, args.sheet, args.rows, args.seed, args.jitter_percent
        )
        return 0
    if args.command == "run-plan":
        from perf_benchmark.cli.commands.run_plan import run_plan

        return run_plan(args)
    if args.command == "discover-comparisons":
        from perf_benchmark.cli.commands.comparison_discovery import discover_comparison_plan

        discover_comparison_plan(
            args.db, args.output, args.report_dir, args.focus_backend, args.baseline_backend
        )
        return 0
    export_openai_messages(
        load_effective_config(args.config),
        args.output,
        assign_token_name=args.assign_token_name,
        skip_tools=args.skip_tools,
        desensitize_system=args.desensitize_system,
        limit=args.limit,
    )
    return 0
