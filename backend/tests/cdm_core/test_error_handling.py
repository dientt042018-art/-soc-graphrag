import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from soc_graphrag.cdm_core.schema_registry import SchemaRegistry


class ErrorHandlingTests(unittest.TestCase):
    def test_R21_missing_schema_file(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "missing.json"
            with self.assertRaises(FileNotFoundError) as error:
                SchemaRegistry(path)
            self.assertEqual(error.exception.filename, str(path))

    def test_R22_invalid_schema_json(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "malformed.json"
            path.write_text("{ malformed", encoding="utf-8")
            with self.assertRaisesRegex(
                ValueError, r"Invalid JSON.*malformed\.json.*line 1 column 3"
            ):
                SchemaRegistry(path)
