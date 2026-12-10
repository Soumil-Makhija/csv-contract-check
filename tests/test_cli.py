import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from csv_contract_check import Contract
from csv_contract_check.cli import _scan


ROOT = Path(__file__).resolve().parents[1]


class CliTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.schema = self.root / "contract.json"
        self.schema.write_text(json.dumps({
            "version": 1,
            "columns": [{"name": "id", "type": "integer"}],
        }), encoding="utf-8")

    def run_cli(self, *arguments, content=None):
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        return subprocess.run(
            [sys.executable, "-m", "csv_contract_check", "--contract", str(self.schema), *map(str, arguments)],
            input=content,
            text=True,
            encoding="utf-8",
            capture_output=True,
            cwd=self.root,
            env=env,
            timeout=10,
        )

    def test_stdin_default_and_dash_produce_json(self):
        for arguments in [[], ["-"]]:
            with self.subTest(arguments=arguments):
                result = self.run_cli("--format", "json", *arguments, content="id\n42\n")
                self.assertEqual(result.returncode, 0, result.stderr)
                data = json.loads(result.stdout)
                self.assertEqual(data["schema_version"], 1)
                self.assertTrue(data["valid"])
                self.assertEqual(data["rows_checked"], 1)
                self.assertEqual(len(data["files"]), 1)

    def test_stdin_bom_before_quoted_header_is_not_a_cell_character(self):
        fixtures = [('\ufeff"id"\n1\n', 0), ('"\ufeffid"\n1\n', 1), ('\ufeff\ufeffid\n1\n', 1)]
        for content, expected in fixtures:
            with self.subTest(content=content):
                result = self.run_cli("--format", "json", content=content)
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertEqual(json.loads(result.stdout)["valid"], expected == 0)

    def test_multiple_files_preserve_inputs_and_aggregate_status(self):
        good = self.root / "good.csv"
        bad = self.root / "bad.csv"
        good.write_bytes(b"id\r\n1\r\n")
        bad.write_bytes(b"id\nsecret-invalid-value\n2\n")
        before = [(path.read_bytes(), path.stat().st_mtime_ns) for path in (good, bad)]
        result = self.run_cli("--format", "json", good, bad)
        self.assertEqual(result.returncode, 1, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["rows_checked"], 3)
        self.assertEqual(data["error_count"], 1)
        self.assertEqual(len(data["files"]), 2)
        self.assertNotIn("secret-invalid-value", result.stdout + result.stderr)
        after = [(path.read_bytes(), path.stat().st_mtime_ns) for path in (good, bad)]
        self.assertEqual(before, after)

    def test_missing_file_has_io_exit_precedence_and_keeps_other_results(self):
        bad = self.root / "bad.csv"
        bad.write_text("id\nwrong\n", encoding="utf-8")
        result = self.run_cli("--format", "json", self.root / "missing.csv", bad)
        self.assertEqual(result.returncode, 2, result.stderr)
        data = json.loads(result.stdout)
        self.assertFalse(data["valid"])
        self.assertEqual(data["rows_checked"], 1)
        self.assertGreater(data["io_error_count"], 0)
        self.assertNotIn("Traceback", result.stderr)

    def test_invalid_utf8_is_data_error(self):
        path = self.root / "bad-encoding.csv"
        path.write_bytes(b"id\n\xff\n")
        result = self.run_cli("--format", "json", path)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertFalse(json.loads(result.stdout)["valid"])
        self.assertNotIn("Traceback", result.stderr)

    def test_invalid_contract_and_arguments_exit_two(self):
        self.schema.write_text('{"version":1,"columns":[]}', encoding="utf-8")
        result = self.run_cli(content="id\n1\n")
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("Traceback", result.stderr)
        for arguments in [("--max-errors", "-1"), ("--format", "xml")]:
            with self.subTest(arguments=arguments):
                result = self.run_cli(*arguments, content="id\n1\n")
                self.assertEqual(result.returncode, 2)
                self.assertNotIn("Traceback", result.stderr)

    def test_error_limit_json_counts_include_omitted_issues(self):
        result = self.run_cli("--format", "json", "--max-errors", "1", content="id\nwrong\nnope\ninvalid\n")
        self.assertEqual(result.returncode, 1, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["error_count"], 3)
        self.assertEqual(len(data["errors"]), 1)
        self.assertEqual(data["truncated_errors"], 2)

    def test_retained_error_limit_is_shared_across_files(self):
        paths = [self.root / "first.csv", self.root / "second.csv"]
        for path in paths:
            path.write_text("id\nwrong\ninvalid\n", encoding="utf-8")
        result = self.run_cli("--format", "json", "--max-errors", "1", *paths)
        self.assertEqual(result.returncode, 1, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["error_count"], 4)
        self.assertEqual(len(data["errors"]), 1)
        self.assertEqual(data["truncated_errors"], 3)
        self.assertEqual([len(item["errors"]) for item in data["files"]], [1, 0])

    def test_input_close_failure_preserves_data_counts_and_io_precedence(self):
        class FailingCloseStream(io.StringIO):
            def close(self):
                super().close()
                raise OSError("private injected close failure")

        specification = Contract.from_dict({
            "version": 1,
            "columns": [{"name": "id", "type": "integer"}],
        })
        stream = FailingCloseStream("id\nwrong\n2\n")
        with patch("csv_contract_check.cli.open", return_value=stream, create=True):
            report = _scan("fixture.csv", specification, 1)
        self.assertEqual(report.rows_checked, 2)
        self.assertEqual(report.error_count, 2)
        self.assertEqual(report.io_error_count, 1)
        self.assertEqual(report.exit_code, 2)
        self.assertEqual(len(report.errors), 1)
        self.assertEqual(report.truncated_errors, 1)
        self.assertNotIn("private injected close failure", str(report.to_dict()))

    def test_closed_output_pipe_returns_two_without_traceback(self):
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        process = subprocess.Popen(
            [sys.executable, "-m", "csv_contract_check", "--contract", str(self.schema)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", cwd=self.root, env=env,
        )
        process.stdout.close()
        process.stdout = None
        _, error = process.communicate("id\n1\n", timeout=10)
        self.assertEqual(process.returncode, 2, error)
        self.assertNotIn("Traceback", error)

    @unittest.skipIf(os.name == "nt", "requires POSIX file descriptor semantics")
    def test_closed_stdin_descriptor_is_reported_as_io_error(self):
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        result = subprocess.run(
            [sys.executable, "-m", "csv_contract_check", "--contract", str(self.schema), "--format", "json"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", cwd=self.root, env=env,
            preexec_fn=lambda: os.close(0), timeout=10,
        )
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertGreater(json.loads(result.stdout)["io_error_count"], 0)


if __name__ == "__main__":
    unittest.main()
