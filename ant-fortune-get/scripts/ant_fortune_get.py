#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Callable, Sequence

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from guardrail import format_error, format_snapshots, plan_queries
from models import OutputFormat, QueryResult, QuerySpec, SkillError

QueryExecutor = Callable[[list[QuerySpec]], list[QueryResult]]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ant-fortune-get",
        description="Forward agent-generated read-only queries to Ma Xiaocai in Ant Fortune via implicit iPhone Mirroring.",
    )
    parser.add_argument(
        "--query",
        "-q",
        action="append",
        default=[],
        help="Read-only question to send to Ma Xiaocai (repeatable; runs sequentially in one session).",
    )
    parser.add_argument(
        "--format",
        dest="output_format",
        choices=["markdown", "json"],
        default="markdown",
        help="Output format for stdout (default: markdown).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional file path to persist the formatted Data Snapshot.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=45.0,
        help="Per-query reply timeout in seconds (default: 45).",
    )
    parser.add_argument(
        "--keep-session",
        action="store_true",
        help="Keep the iPhone Mirroring session open after completion instead of tearing it down.",
    )
    parser.add_argument(
        "--no-virtual-display",
        action="store_true",
        help="Run iPhone Mirroring on an existing physical display instead of isolating it on a temporary virtual display.",
    )
    parser.add_argument(
        "--debug-trace",
        action="store_true",
        help="Emit non-sensitive stage timings to stderr.",
    )
    return parser


def _default_executor(
    queries: list[QuerySpec],
    *,
    timeout_s: float,
    keep_session: bool,
    use_virtual_display: bool,
    debug_trace: bool,
) -> list[QueryResult]:
    from cua_client import ImplicitSessionGuard, SubprocessCuaDriver
    from state_machine import AntFortuneStateMachine
    from vision_ocr import run_ocr

    driver = SubprocessCuaDriver()
    guard = ImplicitSessionGuard(
        driver=driver,
        ocr_fn=run_ocr,
        use_virtual_display=use_virtual_display,
        keep_session=keep_session,
        debug_trace=debug_trace,
    )
    with guard as session:
        machine = AntFortuneStateMachine(
            session=session,
            reply_timeout_s=timeout_s,
            debug_trace=debug_trace,
        )
        return machine.run_queries(queries)


def run_cli(
    argv: Sequence[str],
    *,
    executor: QueryExecutor | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv))
    fmt: OutputFormat = args.output_format

    try:
        queries = plan_queries(args.query)
        if executor is not None:
            results = executor(queries)
        else:
            results = _default_executor(
                queries,
                timeout_s=float(args.timeout),
                keep_session=bool(args.keep_session),
                use_virtual_display=not bool(args.no_virtual_display),
                debug_trace=bool(args.debug_trace),
            )
    except SkillError as err:
        rendered_err = format_error(err, fmt)
        print(rendered_err, file=sys.stdout if fmt == "json" else sys.stderr)
        return 1
    except Exception as exc:
        fallback = SkillError("ui_navigation_failed", f"Unexpected automation error: {exc}")
        rendered_err = format_error(fallback, fmt)
        print(rendered_err, file=sys.stdout if fmt == "json" else sys.stderr)
        return 1

    rendered = format_snapshots(results, fmt)
    print(rendered)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered + "\n", encoding="utf-8")
    return 0


def main() -> int:
    return run_cli(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
