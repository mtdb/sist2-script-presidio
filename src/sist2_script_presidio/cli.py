"""Command-line entry point for sist2-script-presidio."""

from __future__ import annotations

import argparse
import json
import signal
import sqlite3
import sys
import threading
from pathlib import Path

from sist2_script_presidio.config import ConfigurationError, load_config
from sist2_script_presidio.pipeline import IndexError, run_pipeline


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Add local Presidio PII tags to a sist2 scan index"
    )
    parser.add_argument("index", type=Path, help="existing sist2 scan-index file")
    parser.add_argument("--config", type=Path, help="YAML configuration file")
    parser.add_argument(
        "--force", action="store_true", help="ignore cached analysis results"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="analyze a private SQLite backup only"
    )
    parser.add_argument(
        "--stats", action="store_true", help="print aggregate processing counters"
    )
    return parser


def _run_with_signal_handlers(
    index: Path,
    config_path: Path | None,
    force: bool,
    dry_run: bool,
) -> dict[str, int | float]:
    stop_event = threading.Event()

    def request_stop(_signal_number: int, _frame: object) -> None:
        stop_event.set()

    signals = (signal.SIGINT, signal.SIGTERM)
    old_handlers = {signum: signal.signal(signum, request_stop) for signum in signals}
    try:
        config = load_config(config_path)
        return run_pipeline(
            index,
            config,
            force=force,
            dry_run=dry_run,
            stop_event=stop_event,
        )
    finally:
        for signum, handler in old_handlers.items():
            signal.signal(signum, handler)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        stats = _run_with_signal_handlers(
            args.index, args.config, args.force, args.dry_run
        )
    except ConfigurationError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    except IndexError as exc:
        print(f"index error: {exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError):
        print(
            "setup or model error; check index permissions, configuration, "
            "and installed local models",
            file=sys.stderr,
        )
        return 2
    except (RuntimeError, sqlite3.Error):
        print(
            "adapter or database error while processing the scan index", file=sys.stderr
        )
        return 2
    except KeyboardInterrupt:
        print(
            "interrupted between documents; committed batches are retained",
            file=sys.stderr,
        )
        return 1
    if args.stats:
        print(json.dumps(stats, sort_keys=True), file=sys.stderr)
    else:
        print(
            "visited={visited} analyzed={analyzed} cache_hits={cache_hits} "
            "no_text={no_text} "
            "partial={partial} tagged={tagged_documents} failures={failed} "
            "interrupted={interrupted}".format(
                visited=stats.get("visited", 0),
                analyzed=stats.get("analyzed", 0),
                cache_hits=stats.get("cache_hits", 0),
                no_text=stats.get("no_text", 0),
                partial=stats.get("partial", 0),
                tagged_documents=stats.get("tagged_documents", 0),
                failed=stats.get("failed", 0),
                interrupted=stats.get("interrupted", 0),
            ),
            file=sys.stderr,
        )
    return 1 if stats.get("failed", 0) or stats.get("interrupted", 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())
