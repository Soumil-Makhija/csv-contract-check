import io
import unittest

from csv_contract_check import Contract, validate_stream


def contract(columns=None, **kwargs):
    return Contract.from_dict({
        "version": 1,
        "columns": columns or [{"name": "id", "type": "integer"}],
        **kwargs,
    })


def validate(text, specification=None, **kwargs):
    return validate_stream(io.StringIO(text, newline=""), specification or contract(), **kwargs)


class ValidationTests(unittest.TestCase):
    def test_bom_crlf_quoted_commas_and_multiline_records(self):
        specification = contract([
            {"name": "id", "type": "integer"},
            {"name": "notes", "type": "string"},
        ])
        report = validate('\ufeffid,notes\r\n1,"hello, café"\r\n2,"two\r\nlines"\r\n', specification)
        self.assertTrue(report.valid)
        self.assertEqual(report.rows_checked, 2)
        self.assertEqual(report.error_count, 0)

    def test_bom_is_removed_only_once_at_stream_start_before_csv_parsing(self):
        self.assertTrue(validate('\ufeff"id"\n1\n').valid)
        self.assertFalse(validate('"\ufeffid"\n1\n').valid)
        self.assertFalse(validate('\ufeff\ufeffid\n1\n').valid)

    def test_final_record_without_newline_and_header_only_are_valid(self):
        self.assertTrue(validate("id\n+001").valid)
        self.assertEqual(validate("id").rows_checked, 0)
        self.assertTrue(validate("id").valid)

    def test_headers_can_be_reordered(self):
        specification = contract([
            {"name": "id", "type": "integer"},
            {"name": "active", "type": "boolean"},
        ])
        self.assertTrue(validate("active,id\ntrue,42\n", specification).valid)

    def test_empty_missing_duplicate_and_unexpected_headers_fail(self):
        for content in ["", "wrong\n1\n", "id,id\n1,2\n", "id,extra\n1,x\n", " id\n1\n", "\n1\n"]:
            with self.subTest(content=content):
                report = validate(content)
                self.assertFalse(report.valid)
                self.assertGreater(report.error_count, 0)
                self.assertEqual(report.rows_checked, 0)

    def test_extra_columns_require_permission_and_remain_structurally_checked(self):
        specification = contract(allow_extra_columns=True)
        self.assertTrue(validate("extra,id\nanything,8\n", specification).valid)
        self.assertFalse(validate("extra\nanything\n", specification).valid)
        self.assertFalse(validate("id,extra,extra\n8,a,b\n", specification).valid)
        self.assertFalse(validate("id,extra\n8\n", specification).valid)

    def test_all_scalar_types_use_documented_lexical_rules(self):
        cases = {
            "integer": (["0", "-12", "+001"], ["1.0", "1e2", "１２", " 1", "1 "]),
            "number": (["0", "-12.5", "+01.25e-4", "1e10000"], ["NaN", "Infinity", "inf", ".5", "1.", " 1", "١"]),
            "boolean": (["true", "false"], ["True", "FALSE", "1", "0", "yes"]),
            "date": (["2024-02-29", "0001-01-01"], ["2023-02-29", "2024-2-9", "20240229", "2024-W09-4", "2024-01-01T00:00:00"]),
            "string": (["hello", "   ", "café"], []),
        }
        for kind, (good, bad) in cases.items():
            specification = contract([{"name": "value", "type": kind}])
            for value in good:
                with self.subTest(kind=kind, value=value, valid=True):
                    self.assertTrue(validate("value\n" + value + "\n", specification).valid)
            for value in bad:
                with self.subTest(kind=kind, value=value, valid=False):
                    self.assertFalse(validate("value\n" + value + "\n", specification).valid)

    def test_nullable_only_accepts_empty_cells_and_does_not_skip_type_checks(self):
        for kind in ["integer", "number", "boolean", "date", "string"]:
            with self.subTest(kind=kind):
                nullable = contract([{"name": "v", "type": kind, "nullable": True}])
                required = contract([{"name": "v", "type": kind}])
                self.assertTrue(validate('v\n""\n', nullable).valid)
                self.assertFalse(validate('v\n""\n', required).valid)
        nullable_integer = contract([{"name": "v", "type": "integer", "nullable": True}])
        self.assertFalse(validate("v\nunknown\n", nullable_integer).valid)

    def test_ragged_and_blank_records_are_counted_and_later_rows_continue(self):
        report = validate("id\n1,extra\n\n2\nwrong\n")
        self.assertFalse(report.valid)
        self.assertEqual(report.rows_checked, 4)
        self.assertEqual(report.error_count, 3)

    def test_multiple_bad_cells_are_counted_independently(self):
        specification = contract([
            {"name": "id", "type": "integer"},
            {"name": "active", "type": "boolean"},
        ])
        report = validate("id,active\nbad,yes\n", specification)
        self.assertEqual(report.rows_checked, 1)
        self.assertEqual(report.error_count, 2)

    def test_retained_error_limit_does_not_stop_validation_or_counts(self):
        report = validate("id\nwrong\nnope\n3\ninvalid\n", max_errors=1)
        self.assertEqual(report.rows_checked, 4)
        self.assertEqual(report.error_count, 3)
        self.assertEqual(len(report.errors), 1)
        self.assertEqual(report.truncated_errors, 2)
        count_only = validate("id\nwrong\nnope\n", max_errors=0)
        self.assertEqual(count_only.error_count, 2)
        self.assertEqual(count_only.errors, [])
        self.assertEqual(count_only.truncated_errors, 2)

    def test_diagnostics_locate_logical_rows_and_never_echo_cell_contents(self):
        specification = contract([
            {"name": "notes", "type": "string"},
            {"name": "id", "type": "integer"},
        ])
        secret = "private_customer_credential"
        report = validate('notes,id\n"first\nsecond",1\nok,' + secret + "\n", specification)
        self.assertEqual(report.rows_checked, 2)
        data = report.to_dict()
        self.assertNotIn(secret, str(data))
        self.assertEqual(len(report.errors), 1)
        issue = report.errors[0]
        self.assertEqual(issue.row, 2)
        self.assertEqual(issue.line, 4)
        self.assertEqual(issue.column, "id")

    def test_multiline_invalid_cell_reports_last_consumed_physical_line(self):
        report = validate('id\n"invalid\ninteger"\n')
        self.assertEqual(report.rows_checked, 1)
        self.assertEqual(report.error_count, 1)
        self.assertEqual(report.errors[0].row, 1)
        self.assertEqual(report.errors[0].line, 3)

    def test_unterminated_quoted_field_reports_parse_error_without_traceback(self):
        report = validate('id\n1\n"unfinished\n')
        self.assertFalse(report.valid)
        self.assertEqual(report.rows_checked, 1)
        self.assertGreater(report.error_count, 0)

    def test_malformed_header_parse_error_uses_header_row_zero(self):
        report = validate('"unterminated header\n')
        self.assertFalse(report.valid)
        self.assertEqual(report.rows_checked, 0)
        self.assertEqual(report.errors[0].row, 0)

    def test_oversized_field_is_reported_without_echoing_its_contents(self):
        specification = contract([{"name": "value", "type": "string"}])
        content = "value\n" + "private-marker" + "x" * (1024 * 1024) + "\n"
        report = validate(content, specification)
        self.assertFalse(report.valid)
        self.assertGreater(report.error_count, 0)
        self.assertNotIn("private-marker", str(report.to_dict()))

    def test_stream_read_failure_preserves_completed_rows_and_has_io_precedence(self):
        class FailingStream:
            def __init__(self):
                self.lines = iter(["id\n", "bad\n", "2\n"])

            def __iter__(self):
                return self

            def __next__(self):
                try:
                    return next(self.lines)
                except StopIteration:
                    raise OSError("simulated unreadable input")

        report = validate_stream(FailingStream(), contract(), source="broken.csv")
        self.assertFalse(report.valid)
        self.assertEqual(report.rows_checked, 2)
        self.assertGreater(report.io_error_count, 0)
        self.assertEqual(report.exit_code, 2)
        self.assertNotIn("simulated unreadable input", str(report.to_dict()))


if __name__ == "__main__":
    unittest.main()
