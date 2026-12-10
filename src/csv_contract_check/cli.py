"""Command-line reporting for CSV Contract Check."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import io
import json
import os
import sys

from . import __version__
from .core import Contract, ContractError, ValidationReport, validate_stream


def _nonnegative(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a nonnegative integer") from None
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be a nonnegative integer")
    return parsed


def _scan(path: str, contract: Contract, max_errors: int) -> ValidationReport:
    report = ValidationReport(path, _max_errors=max_errors)
    if path == "-":
        if sys.stdin is None or getattr(sys.stdin, "closed", False):
            report.add_error("io_error", "could not read stdin", io_error=True)
            return report
        # Decode stdin as UTF-8 even on platforms whose default encoding differs.
        # Detach the wrapper afterwards so it cannot close the process's stdin.
        buffer = getattr(sys.stdin, "buffer", None)
        if buffer is None:
            return validate_stream(sys.stdin, contract, source=path, max_errors=max_errors)
        try:
            stream = io.TextIOWrapper(buffer, encoding="utf-8", newline="")
        except (OSError, ValueError):
            report.add_error("io_error", "could not read stdin", io_error=True)
            return report
        try:
            return validate_stream(stream, contract, source=path, max_errors=max_errors)
        finally:
            stream.detach()
    stream = None
    try:
        stream = open(path, "r", encoding="utf-8", newline="")
        report = validate_stream(stream, contract, source=path, max_errors=max_errors)
    except OSError:
        report.add_error("io_error", "could not open input", io_error=True)
    finally:
        if stream is not None:
            try:
                stream.close()
            except OSError:
                report.add_error("io_error", "could not close input", io_error=True)
    return report


def _combine(reports: list[ValidationReport], max_errors: int) -> dict:
    errors = [asdict(issue) for report in reports for issue in report.errors][:max_errors]
    count = sum(report.error_count for report in reports)
    return {"schema_version": 1, "valid": count == 0,
            "rows_checked": sum(report.rows_checked for report in reports),
            "error_count": count,
            "io_error_count": sum(report.io_error_count for report in reports),
            "errors": errors, "truncated_errors": count - len(errors),
            "files": [report.to_dict() for report in reports]}


def _text(report: dict) -> str:
    lines = []
    for item in report["files"]:
        status = "PASS" if item["valid"] else "FAIL"
        # JSON quoting keeps paths/control characters from creating fake report lines.
        name = json.dumps(item["source"], ensure_ascii=True)
        lines.append(f"{status} {name}: {item['rows_checked']} rows, {item['error_count']} errors")
    for issue in report["errors"]:
        location = json.dumps(issue["source"], ensure_ascii=True)
        if issue["line"] is not None:
            location += f":{issue['line']}"
        if issue["column"] is not None:
            location += " column " + json.dumps(issue["column"], ensure_ascii=True)
        lines.append(f"{location}: {issue['code']}: {issue['message']}")
    if report["truncated_errors"]:
        lines.append(f"{report['truncated_errors']} additional errors omitted")
    lines.append(f"Total: {report['rows_checked']} rows, {report['error_count']} errors")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate UTF-8 CSV against a JSON column contract.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--contract", required=True, help="version 1 JSON contract")
    parser.add_argument("--format", choices=("text", "json"), default="text", help="report format")
    parser.add_argument("--max-errors", type=_nonnegative, default=50, help="maximum retained diagnostics (default: 50)")
    parser.add_argument("files", nargs="*", metavar="FILE", help="CSV files; '-' or no files reads stdin")
    args = parser.parse_args(argv)
    paths = args.files or ["-"]
    if paths.count("-") > 1:
        parser.error("stdin ('-') can only be used once")
    try:
        contract = Contract.load(args.contract)
    except ContractError as exc:
        print(f"csv-contract-check: {exc}", file=sys.stderr)
        return 2
    except OSError:
        print("csv-contract-check: could not read contract", file=sys.stderr)
        return 2
    reports = []
    retained = 0
    for path in paths:
        report = _scan(path, contract, args.max_errors - retained)
        retained += len(report.errors)
        reports.append(report)
    combined = _combine(reports, args.max_errors)
    try:
        output = json.dumps(combined, indent=2, ensure_ascii=True) if args.format == "json" else _text(combined)
        print(output)
        sys.stdout.flush()
    except (OSError, UnicodeError):
        # Prevent a second broken-pipe exception during interpreter shutdown.
        try:
            sys.stdout = open(os.devnull, "w")
        except OSError:
            pass
        return 2
    return max((report.exit_code for report in reports), default=0)
