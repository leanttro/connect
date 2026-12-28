import sqlite3
import unittest

from data_hub.normalization import normalize_lead
from data_hub.repository import init_data_hub_schema, save_normalized_record, list_recent_records


class DataHubNormalizationTests(unittest.TestCase):
    def test_salesforce_normalization(self):
        raw = {
            "Id": "00Q0001", "FirstName": " Ana  ", "LastName": "Silva",
            "Name": "Ana Silva", "Company": "Empresa X", "Email": " ANA@EXEMPLO.COM ",
            "Phone": "+55 (11) 99999-0000", "Status": "Open - Not Contacted",
            "CreatedDate": "2026-12-28T10:00:00.000+0000", "IsConverted": False,
        }
        result = normalize_lead("salesforce", raw)
        self.assertEqual(result["email"], "ana@exemplo.com")
        self.assertEqual(result["phone"], "5511999990000")
        self.assertEqual(result["status"], "new")
        self.assertEqual(result["source_status"], "Open - Not Contacted")
        self.assertEqual(result["quality_flags"], [])

    def test_bitrix_multifields_and_status(self):
        raw = {
            "ID": "15", "NAME": "João", "SECOND_NAME": "Carlos", "LAST_NAME": "Souza",
            "TITLE": "Lead de teste", "COMPANY_TITLE": "Empresa Y",
            "EMAIL": [{"VALUE": "JOAO@EXEMPLO.COM", "VALUE_TYPE": "WORK"}],
            "PHONE": [{"VALUE": "+55 (11) 3333-4444", "VALUE_TYPE": "WORK"}],
            "STATUS_ID": "CONVERTED", "STATUS_SEMANTIC_ID": "S",
            "DATE_CREATE": "2026-12-28T10:00:00-03:00",
        }
        result = normalize_lead("bitrix24", raw)
        self.assertEqual(result["name"], "João Carlos Souza")
        self.assertEqual(result["email"], "joao@exemplo.com")
        self.assertEqual(result["status"], "converted")
        self.assertTrue(result["is_converted"])
        self.assertEqual(result["source_created_at"], "2026-12-28T13:00:00+00:00")

    def test_invalid_and_missing_fields_are_quality_flags_not_fake_values(self):
        result = normalize_lead("salesforce", {"Id": "00Q0002", "Email": "email-invalido", "Phone": "123"})
        self.assertIsNone(result["email"])
        self.assertIsNone(result["phone"])
        self.assertIn("invalid_email", result["quality_flags"])
        self.assertIn("invalid_phone", result["quality_flags"])
        self.assertIn("missing_name", result["quality_flags"])
        self.assertIn("missing_company", result["quality_flags"])

    def test_reimport_is_idempotent_and_schema_migration_is_additive(self):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE data_hub_records (
            id TEXT PRIMARY KEY, entity_type TEXT NOT NULL, source TEXT NOT NULL,
            external_id TEXT NOT NULL, title TEXT, name TEXT, email TEXT, phone TEXT,
            company TEXT, status TEXT, source_status TEXT, source_detail TEXT,
            source_created_at TEXT, source_updated_at TEXT, raw_data_json TEXT NOT NULL,
            normalized_at TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            UNIQUE(source, entity_type, external_id))""")
        init_data_hub_schema(db)
        record = normalize_lead("salesforce", {
            "Id": "00Q0003", "Name": "Teste", "Company": "Empresa", "Status": "New",
        })
        self.assertEqual(save_normalized_record(db, record), "created")
        self.assertEqual(save_normalized_record(db, record), "skipped")
        rows = list_recent_records(db)
        self.assertEqual(len(rows), 1)
        self.assertIn("quality_flags", rows[0])
        self.assertIn("middle_name", rows[0])
        db.close()


if __name__ == "__main__":
    unittest.main()
