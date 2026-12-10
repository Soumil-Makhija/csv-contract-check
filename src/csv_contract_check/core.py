"""Streaming CSV validation. Input cells are never included in diagnostics."""

from __future__ import annotations

import csv
from dataclasses import asdict, dataclass, field
from datetime import date
import json
from pathlib import Path
import re
import threading
from typing import TextIO


MAX_CONTRACT_BYTES = 1024 * 1024
MAX_FIELD_CHARS = 1024 * 1024
_CSV_LOCK = threading.RLock()
_INTEGER = re.compile(r"[+-]?[0-9]+\Z")
_NUMBER = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?\Z")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
_TYPES = frozenset({"integer", "number", "boolean", "date", "string"})


class ContractError(ValueError):
    """The supplied contract does not match the supported version 1 schema."""


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    nullable: bool = False


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ContractError("contract contains a duplicate JSON key")
        obj[key] = value
    return obj


def _reject_constant(value):
    raise ContractError("contract must contain only standard JSON values")


@dataclass(frozen=True)
class Contract:
    columns: tuple[Column, ...]
    allow_extra_columns: bool = False

    @classmethod
    def from_dict(cls, value: dict) -> Contract:
        """Parse a strict version 1 contract; all listed columns are required."""
        if type(value) is not dict:
            raise ContractError("contract must be a JSON object")
        if set(value) - {"version", "columns", "allow_extra_columns"}:
            raise ContractError("contract contains an unknown property")
        if type(value.get("version")) is not int or value["version"] != 1:
            raise ContractError("contract version must be integer 1")
        columns = value.get("columns")
        if type(columns) is not list or not columns:
            raise ContractError("contract columns must be a nonempty array")
        extra = value.get("allow_extra_columns", False)
        if type(extra) is not bool:
            raise ContractError("allow_extra_columns must be a boolean")
        parsed = []
        names = set()
        for index, column in enumerate(columns, 1):
            prefix = f"contract column {index}"
            if type(column) is not dict:
                raise ContractError(f"{prefix} must be an object")
            if set(column) - {"name", "type", "nullable"}:
                raise ContractError(f"{prefix} contains an unknown property")
            name = column.get("name")
            if type(name) is not str or not name:
                raise ContractError(f"{prefix} name must be a nonempty string")
            if name in names:
                raise ContractError(f"{prefix} has a duplicate name")
            kind = column.get("type")
            if type(kind) is not str or kind not in _TYPES:
                raise ContractError(f"{prefix} type must be integer, number, boolean, date or string")
            nullable = column.get("nullable", False)
            if type(nullable) is not bool:
                raise ContractError(f"{prefix} nullable must be a boolean")
            names.add(name)
            parsed.append(Column(name, kind, nullable))
        return cls(tuple(parsed), extra)

    @classmethod
    def load(cls, path: str | Path) -> Contract:
        """Read a UTF-8 JSON contract, at most 1 MiB. I/O errors propagate."""
        with open(path, "rb") as stream:
            raw = stream.read(MAX_CONTRACT_BYTES + 1)
        if len(raw) > MAX_CONTRACT_BYTES:
            raise ContractError("contract exceeds 1 MiB")
        try:
            value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                               parse_constant=_reject_constant)
        except (UnicodeError, json.JSONDecodeError, RecursionError, ValueError) as exc:
            if isinstance(exc, ContractError):
                raise
            raise ContractError("contract must be valid UTF-8 JSON") from exc
        return cls.from_dict(value)


@dataclass(frozen=True)
class Issue:
    source: str
    code: str
    message: str
    line: int | None = None
    row: int | None = None
    column: str | None = None


@dataclass
class ValidationReport:
    source: str
    rows_checked: int = 0
    error_count: int = 0
    io_error_count: int = 0
    errors: list[Issue] = field(default_factory=list)
    _max_errors: int = field(default=50, repr=False)

    @property
    def valid(self) -> bool:
        return self.error_count == 0

    @property
    def exit_code(self) -> int:
        return 2 if self.io_error_count else (0 if self.valid else 1)

    @property
    def truncated_errors(self) -> int:
        return self.error_count - len(self.errors)

    def add_error(self, code: str, message: str, *, line: int | None = None,
                  row: int | None = None, column: str | None = None,
                  io_error: bool = False) -> None:
        self.error_count += 1
        if io_error:
            self.io_error_count += 1
        if len(self.errors) < self._max_errors:
            self.errors.append(Issue(self.source, code, message, line, row, column))

    def to_dict(self) -> dict:
        return {"source": self.source, "valid": self.valid,
                "rows_checked": self.rows_checked, "error_count": self.error_count,
                "io_error_count": self.io_error_count,
                "errors": [asdict(issue) for issue in self.errors],
                "truncated_errors": self.truncated_errors}


def _matches(value: str, kind: str) -> bool:
    if kind == "string":
        return True
    if kind == "integer":
        return _INTEGER.fullmatch(value) is not None
    if kind == "number":
        # Validate decimal notation directly: no float rounding/overflow or int limits.
        return _NUMBER.fullmatch(value) is not None
    if kind == "boolean":
        return value in {"true", "false"}
    if kind == "date":
        if not _DATE.fullmatch(value):
            return False
        try:
            date.fromisoformat(value)
        except ValueError:
            return False
        return True
    return False


def _csv_lines(stream: TextIO):
    # Remove a single BOM before CSV parsing, including before a quoted header.
    for index, line in enumerate(stream):
        yield line.removeprefix("\ufeff") if index == 0 else line


def _validate(stream: TextIO, contract: Contract, report: ValidationReport) -> None:
    reader = csv.reader(_csv_lines(stream), strict=True)
    header_read = False
    try:
        header = next(reader, None)
        if header is None:
            report.add_error("missing_header", "CSV is empty; a header is required", line=1, row=0)
            return
        header_read = True
        seen = set()
        for name in header:
            if not name:
                report.add_error("empty_header", "header names must be nonempty", line=reader.line_num, row=0)
            elif name in seen:
                report.add_error("duplicate_header", "header names must be unique", line=reader.line_num, row=0)
            seen.add(name)
        required = {column.name for column in contract.columns}
        for column in contract.columns:
            if column.name not in seen:
                report.add_error("missing_column", "required column is absent", line=reader.line_num,
                                 row=0, column=column.name)
        if not contract.allow_extra_columns and set(header) - required:
            # Do not echo unexpected header contents, which can contain input data.
            report.add_error("unexpected_column", "CSV contains undeclared columns", line=reader.line_num, row=0)
        if report.error_count:
            return
        positions = [(header.index(column.name), column) for column in contract.columns]
        for cells in reader:
            report.rows_checked += 1
            row = report.rows_checked
            if len(cells) != len(header):
                report.add_error("row_width", "row field count differs from the header", line=reader.line_num, row=row)
                continue
            for index, column in positions:
                value = cells[index]
                if value == "":
                    if not column.nullable:
                        report.add_error("null_not_allowed", "empty value requires nullable: true",
                                         line=reader.line_num, row=row, column=column.name)
                elif not _matches(value, column.type):
                    report.add_error("invalid_type", f"expected {column.type}", line=reader.line_num,
                                     row=row, column=column.name)
    except csv.Error:
        report.add_error("csv_parse", "malformed CSV or field exceeds 1 MiB; file validation stopped",
                         line=max(reader.line_num, 1), row=report.rows_checked + 1 if header_read else 0)
    except UnicodeError:
        report.add_error("encoding", "input must be valid UTF-8; file validation stopped",
                         line=max(reader.line_num, 1), row=report.rows_checked + 1 if header_read else 0)
    except OSError:
        report.add_error("io_error", "could not read input; file validation stopped",
                         line=max(reader.line_num, 1), row=report.rows_checked + 1 if header_read else 0,
                         io_error=True)


def validate_stream(stream: TextIO, contract: Contract, *, source: str = "<stdin>",
                    max_errors: int = 50) -> ValidationReport:
    """Validate a text stream without closing it. Open files with newline=''.

    Diagnostics are capped while counts continue. A bad header, parsing failure,
    decoding failure or I/O failure stops the file. Lines refer to the last
    physical line consumed for a logical row; rows start at 1 after the header.
    Package calls serialize changes to Python's process-global CSV field limit.
    """
    if type(max_errors) is not int or max_errors < 0:
        raise ValueError("max_errors must be a nonnegative integer")
    report = ValidationReport(str(source), _max_errors=max_errors)
    with _CSV_LOCK:
        previous_limit = csv.field_size_limit()
        try:
            csv.field_size_limit(MAX_FIELD_CHARS)
            _validate(stream, contract, report)
        finally:
            csv.field_size_limit(previous_limit)
    return report
