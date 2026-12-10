# CSV Contract Check

Check CSV headers and values against a small JSON contract before importing data.
The dependency-free Python CLI reads files or stdin and produces text or JSON
diagnostics without printing cell contents. It never changes the input files or
makes network requests.

Requires Python 3.11 or newer. Supports macOS, Linux and Windows.

## Try it

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .

csv-contract-check --contract examples/contract.json examples/valid.csv
csv-contract-check --contract examples/contract.json --format json examples/invalid.csv
# The invalid example exits with status 1.
```

On Windows, activate the environment with `.venv\Scripts\Activate.ps1` in
PowerShell. `python -m csv_contract_check` accepts the same arguments as the
console command.

```sh
# Validate several files with one contract.
csv-contract-check --contract examples/contract.json first.csv second.csv

# Omit filenames or use - to read stdin. The stream must reach EOF.
cat examples/valid.csv | csv-contract-check --contract examples/contract.json -

# Keep at most five diagnostics while continuing to count errors.
csv-contract-check --contract examples/contract.json --max-errors 5 data.csv
```

Exit codes are **0** for valid data, **1** for invalid CSV data, and **2** for
invalid arguments or contracts, I/O failures, or output failures. An I/O failure
takes precedence over data errors. JSON output includes a schema version, overall
counts, per-file results and retained diagnostics. A diagnostic cap limits stored
messages, not how many rows are checked; `--max-errors 0` keeps counts only.

## Define a contract

```json
{
  "version": 1,
  "allow_extra_columns": false,
  "columns": [
    {"name": "id", "type": "integer"},
    {"name": "amount", "type": "number"},
    {"name": "active", "type": "boolean"},
    {"name": "date", "type": "date"},
    {"name": "note", "type": "string", "nullable": true}
  ]
}
```

Contracts are UTF-8 JSON without a BOM, at most 1 MiB, with `version: 1` and a
nonempty `columns` list. Each column requires a unique nonempty `name` and a
supported `type`. Unknown keys,
duplicate JSON keys, unsupported types, and incorrectly typed options are rejected.
`nullable` and `allow_extra_columns` default to `false` and must be JSON booleans.

Every declared column must appear exactly once in the CSV header, in any order.
Unexpected columns fail unless `allow_extra_columns` is `true`; extra columns
still count toward the expected row width. Empty or duplicate header names fail.
Names and cell contents are case-sensitive and are never trimmed. A nullable
column permits an empty cell; it does not permit an absent column or missing cell.

| Type | Accepted nonempty values |
| --- | --- |
| `string` | Any text, including whitespace and quoted newlines. |
| `integer` | ASCII digits with an optional leading `+` or `-`, such as `42`, `-7`, `+03`. |
| `number` | Integer syntax, optionally followed by a fractional part and/or a scientific exponent, such as `12.50`, `-3e2`, `+0.25`. |
| `boolean` | Exactly `true` or `false`. |
| `date` | A valid calendar date written exactly as `YYYY-MM-DD`, such as `2024-02-29`. |

The number grammar requires digits before the decimal point and after it when
present. It rejects `.5`, `1.`, `NaN`, `Infinity`, surrounding whitespace and
thousands separators. Numeric checks validate the written form; they do not
convert values to machine floats or impose a numeric range. Nonnullable empty
cells fail for every type.

## CSV behavior and limits

Inputs use UTF-8 with an optional initial BOM, comma delimiters and standard
double-quote escaping. LF, CRLF, quoted commas, quoted multiline fields and a
final row without a newline are supported. Empty files, malformed headers, ragged
rows, invalid values, invalid UTF-8 and CSV parser errors are data failures.
CSV syntax follows Python's `csv.reader(strict=True)`: it rejects unterminated
quoted fields and invalid text after a closing quote, but accepts a quote within
an unquoted field as literal text.
Parsing stops for a file after an invalid header, encoding error or CSV parser
error; later files are still checked. Counts describe the rows actually examined.
Diagnostic line numbers identify the last physical line consumed for a logical
row, so a multiline field points to its ending line. Data row numbers start at 1
after the header; header diagnostics use row 0.

CSV fields are limited to 1 MiB of characters. Retained diagnostics default to 50.
These bounds do not provide process-memory isolation: a row with many fields,
decoded text, the contract and report serialization also consume memory. There is
no total byte, row-count or time budget. Paths may refer to blocking streams, and
the scan is not a consistent filesystem snapshot. Reading can update access times.

Reports include supplied filenames and column names, but never the offending
cell contents. Names and paths can themselves contain sensitive information.
There is no schema inference, uniqueness checking, custom delimiter, compressed
input, numeric range or string-pattern support in this milestone. Ranges and
patterns are possible future additions.

## Python API

```python
from pathlib import Path
from csv_contract_check import Contract, ContractError, validate_stream

contract = Contract.load(Path("examples/contract.json"))
with Path("examples/valid.csv").open(encoding="utf-8", newline="") as stream:
    report = validate_stream(stream, contract, source="examples/valid.csv")
print(report.valid)
print(report.to_dict())
```

`Contract.from_dict()` accepts an already decoded contract. `ContractError`
identifies invalid contract definitions. `validate_stream()` accepts a text stream;
open files with `newline=""` so the CSV parser can handle quoted newlines.

## Validate the project

```sh
python -m pip install .
python -m unittest discover -s tests -v
python -m pip check
```

CI runs the tests and installed CLI examples on Linux and Windows with Python
3.11 and 3.14. All example data is synthetic.
