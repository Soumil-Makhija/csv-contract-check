import json
from pathlib import Path
import tempfile
import unittest

from csv_contract_check import Contract, ContractError


def schema(**changes):
    value = {"version": 1, "columns": [{"name": "id", "type": "integer"}]}
    value.update(changes)
    return value


class ContractTests(unittest.TestCase):
    def test_minimal_and_full_contracts(self):
        Contract.from_dict(schema())
        Contract.from_dict(schema(
            columns=[{"name": "notes", "type": "string", "nullable": True}],
            allow_extra_columns=True,
        ))

    def test_rejects_invalid_root_and_unknown_keys(self):
        invalid = [
            None, [], {}, schema(version=2), schema(version=True),
            schema(version=1.0), schema(extra="ignored?"),
            schema(allow_extra_columns="false"), schema(allow_extra_columns=0),
            schema(columns=[]), schema(columns={"id": "integer"}),
        ]
        for value in invalid:
            with self.subTest(value=value):
                with self.assertRaises(ContractError):
                    Contract.from_dict(value)

    def test_rejects_bad_or_duplicate_column_definitions(self):
        columns = [
            [None], [{}], [{"name": "", "type": "string"}],
            [{"name": 7, "type": "integer"}],
            [{"name": "id", "type": "float"}],
            [{"name": "id", "type": "integer", "nullable": 1}],
            [{"name": "id", "type": "integer", "optional": True}],
            [{"name": "id", "type": "integer"}, {"name": "id", "type": "string"}],
        ]
        for definitions in columns:
            with self.subTest(columns=definitions):
                with self.assertRaises(ContractError):
                    Contract.from_dict(schema(columns=definitions))

    def test_load_reads_utf8_contract(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "contract.json"
            path.write_text(json.dumps(schema(columns=[{"name": "café", "type": "string"}])), encoding="utf-8")
            Contract.load(path)

    def test_load_rejects_duplicate_json_keys_at_every_level(self):
        fixtures = [
            '{"version":1,"version":1,"columns":[{"name":"id","type":"integer"}]}',
            '{"version":1,"columns":[{"name":"id","type":"integer","type":"string"}]}',
            '{"version":1,"columns":[{"name":"id","na\\u006de":"other","type":"string"}]}',
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "contract.json"
            for content in fixtures:
                with self.subTest(content=content):
                    path.write_text(content, encoding="utf-8")
                    with self.assertRaises(ContractError):
                        Contract.load(path)

    def test_load_rejects_malformed_and_nonfinite_json(self):
        fixtures = ["{", "[]", '{"version":NaN,"columns":[]}', '{"version":Infinity,"columns":[]}']
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "contract.json"
            for content in fixtures:
                with self.subTest(content=content):
                    path.write_text(content, encoding="utf-8")
                    with self.assertRaises(ContractError):
                        Contract.load(path)


if __name__ == "__main__":
    unittest.main()
