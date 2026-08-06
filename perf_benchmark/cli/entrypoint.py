from __future__ import annotations

import argparse
import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Sequence

from perf_benchmark.cli import main


LOG_FILE_NAME = "perf-benchmark.log"


LOGO = r""",-.----.                                                                          ,--.                   ,--,
\    /  \      ,---,.,-.----.       ,---,.              ,---,.     ,---,.       ,--.'|  ,----..        ,--.'|
|   :    \   ,'  .' |\    /  \    ,'  .' |            ,'  .'  \  ,'  .' |   ,--,:  : | /   /   \    ,--,  | :
|   |  .\ :,---.'   |;   :    \ ,---.'   |    ,---,.,---.' .' |,---.'   |,`--.'`|  ' :|   :     :,---.'|  : '
.   :  |: ||   |   .'|   | .\ : |   |   .'  ,'  .' ||   |  |: ||   |   .'|   :  :  | |.   |  ;. /|   | : _' |
|   |   \ ::   :  |-,.   : |: | :   :  :  ,---.'   ,:   :  :  /:   :  |-,:   |   \ | :.   ; /--` :   : |.'  |
|   : .   /:   |  ;/||   |  \ : :   |  |-,|   |    |:   |    ; :   |  ;/||   : '  '; |;   | ;    |   ' '  ; :
;   | |`-' |   :   .'|   : .  / |   :  ;/|:   :  .' |   :     \|   :   .''   ' ;.    ;|   : |    '   |  .'. |
|   | ;    |   |  |-,;   | |  \ |   |   .':   |.'   |   |   . ||   |  |-,|   | | \   |.   | '___ |   | :  | '
:   ' |    '   :  ;/||   | ;\  \'   :  '  `---'     '   :  '; |'   :  ;/|'   : |  ; .''   ; : .'|'   : |  : ;
:   : :    |   |    \:   ' | \.'|   |  |            |   |  | ; |   |    \|   | '`--'  '   | '/  :|   | '  ,/
|   | :    |   :   .':   : :-'  |   :  \            |   :   /  |   :   .''   : |      |   :    / ;   : ;--'
`---'.|    |   | ,'  |   |.'    |   | ,'            |   | ,'   |   | ,'  ;   |.'       \   \ .'  |   ,/
  `---`    `----'    `---'      `----'              `----'     `----'    '---'          `---`    '---'"""


def console_main() -> int:
    print(LOGO, file=sys.stderr, flush=True)
    options, remaining = _logging_arguments(sys.argv[1:])
    if options.log_file:
        _configure_logging(
            options.log_file,
            debug="--debug" in remaining,
            max_bytes=options.log_max_bytes,
            backup_count=options.log_backup_count,
        )
    original = sys.argv
    try:
        sys.argv = [original[0], *remaining]
        return main()
    finally:
        sys.argv = original


def _logging_arguments(argv: Sequence[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument(
        "--log-file",
        default=_default_log_file(),
        metavar="PATH",
        help="log file path (defaults to $PERF_LOG_DIR/perf-benchmark.log when set)",
    )
    parser.add_argument("--log-max-bytes", type=int, default=10 * 1024 * 1024)
    parser.add_argument("--log-backup-count", type=int, default=5)
    options, remaining = parser.parse_known_args(argv)
    if options.log_max_bytes <= 0:
        parser.error("--log-max-bytes must be positive")
    if options.log_backup_count < 0:
        parser.error("--log-backup-count must not be negative")
    return options, remaining


def _default_log_file() -> str | None:
    log_dir = os.environ.get("PERF_LOG_DIR")
    if not log_dir:
        return None
    return str(Path(log_dir).expanduser() / LOG_FILE_NAME)


def _configure_logging(
    log_file: str,
    *,
    debug: bool,
    max_bytes: int,
    backup_count: int,
) -> None:
    path = Path(log_file).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    console = logging.StreamHandler()
    rotating = RotatingFileHandler(
        path,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    console.setFormatter(formatter)
    rotating.setFormatter(formatter)
    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        handlers=[console, rotating],
        force=True,
    )
