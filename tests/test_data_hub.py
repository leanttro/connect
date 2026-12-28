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


class DataHubV2Tests(unittest.TestCase):
    def setUp(self):
        from data_hub.repository import migrate_data_hub_v2
        self.db=sqlite3.connect(":memory:")
        self.db.row_factory=sqlite3.Row
        self.db.executescript("""CREATE TABLE sync_runs(id INTEGER PRIMARY KEY,provider TEXT,operation TEXT,status TEXT,records_read INTEGER DEFAULT 0,records_created INTEGER DEFAULT 0,records_updated INTEGER DEFAULT 0,records_skipped INTEGER DEFAULT 0,error_message TEXT,started_at TEXT,finished_at TEXT);""")
        init_data_hub_schema(self.db)
        migrate_data_hub_v2(self.db)

    def test_configurable_mapping_persists(self):
        from data_hub.repository import update_mapping,get_mappings
        update_mapping(self.db,"salesforce","email","Custom_Email__c","text",True)
        item=next(x for x in get_mappings(self.db,"salesforce") if x["canonical_field"]=="email")
        self.assertEqual(item["source_field"],"Custom_Email__c")

    def test_cross_crm_duplicate_and_human_decision(self):
        from data_hub.repository import find_duplicates,save_match_decision
        a=normalize_lead("salesforce",{"Id":"A1","Name":"Ana Silva","Company":"ACME","Email":"ana@acme.com","Phone":"5511999999999","Status":"New"})
        b=normalize_lead("bitrix24",{"ID":"B1","NAME":"Ana","LAST_NAME":"Silva","COMPANY_TITLE":"ACME","EMAIL":[{"VALUE":"ANA@ACME.COM"}],"PHONE":[{"VALUE":"+55 11 99999-9999"}],"STATUS_ID":"NEW"})
        save_normalized_record(self.db,a);save_normalized_record(self.db,b)
        matches=find_duplicates(self.db)
        self.assertEqual(len(matches),1)
        self.assertGreaterEqual(matches[0]["score"],70)
        save_match_decision(self.db,matches[0]["record_a"]["id"],matches[0]["record_b"]["id"],"confirmed","admin")
        self.assertEqual(find_duplicates(self.db)[0]["decision"],"confirmed")

    def tearDown(self): self.db.close()


class DataHubRepositoryBehaviorTests(unittest.TestCase):
    def setUp(self):
        from data_hub.repository import migrate_data_hub_v2
        self.db=sqlite3.connect(":memory:");self.db.row_factory=sqlite3.Row
        self.db.executescript("""CREATE TABLE sync_runs(id INTEGER PRIMARY KEY,provider TEXT,operation TEXT,status TEXT,records_read INTEGER DEFAULT 0,records_created INTEGER DEFAULT 0,records_updated INTEGER DEFAULT 0,records_skipped INTEGER DEFAULT 0,error_message TEXT,started_at TEXT,finished_at TEXT);""")
        init_data_hub_schema(self.db);migrate_data_hub_v2(self.db)

    def test_update_keeps_stable_id_and_original_payload(self):
        raw={"Id":"SF-1","Name":"Ana","Company":"A","Email":"ana@a.com","Status":"New"}
        first=normalize_lead("salesforce",raw)
        self.assertEqual(save_normalized_record(self.db,first),"created")
        stable=self.db.execute("SELECT id FROM data_hub_records").fetchone()["id"]
        raw2={**raw,"Company":"Empresa Atualizada"}
        second=normalize_lead("salesforce",raw2)
        self.assertEqual(save_normalized_record(self.db,second),"updated")
        row=self.db.execute("SELECT id,company,raw_data_json FROM data_hub_records").fetchone()
        self.assertEqual(row["id"],stable)
        self.assertEqual(row["company"],"Empresa Atualizada")
        self.assertIn("Empresa Atualizada",row["raw_data_json"])

    def test_compare_identifies_unmatched_records_and_possible_pairs(self):
        from data_hub.repository import compare_sources
        sf=normalize_lead("salesforce",{"Id":"SF-2","Name":"Bruno","Company":"B","Email":"bruno@b.com","Status":"New"})
        bx=normalize_lead("bitrix24",{"ID":"BX-2","NAME":"Carla","COMPANY_TITLE":"C","EMAIL":[{"VALUE":"carla@c.com"}],"STATUS_ID":"NEW"})
        save_normalized_record(self.db,sf);save_normalized_record(self.db,bx)
        result=compare_sources(self.db)
        self.assertEqual(len(result["salesforce_only"]),1)
        self.assertEqual(len(result["bitrix24_only"]),1)
        self.assertEqual(len(result["possible_matches"]),0)

    def tearDown(self):self.db.close()


class ConnectorReadOnlyTests(unittest.TestCase):
    def test_salesforce_uses_query_endpoint_and_only_select(self):
        from unittest.mock import patch, Mock
        from integrations.salesforce import SalesforceClient
        token=Mock(is_error=False);token.json.return_value={"access_token":"fake","instance_url":"https://example.my.salesforce.com"}
        data=Mock(is_error=False);data.json.return_value={"records":[],"totalSize":0}
        with patch("integrations.salesforce.httpx.post",return_value=token) as post, patch("integrations.salesforce.httpx.get",return_value=data) as get, patch.dict("os.environ",{"SALESFORCE_CLIENT_ID":"id","SALESFORCE_CLIENT_SECRET":"secret","SALESFORCE_INSTANCE_URL":"https://example.my.salesforce.com"}):
            SalesforceClient().get_recent_leads(5)
            self.assertIn("/services/oauth2/token",post.call_args.args[0])
            soql=get.call_args.kwargs["params"]["q"]
            self.assertTrue(soql.startswith("SELECT "))
            self.assertIn("FROM Lead",soql)
            self.assertNotRegex(soql,r"(?i)\b(INSERT|UPDATE|DELETE|UPSERT)\b")

    def test_bitrix_uses_only_list_method_and_api_failure_is_controlled(self):
        from unittest.mock import patch, Mock
        from integrations.bitrix24 import Bitrix24Client,Bitrix24Error
        response=Mock(is_error=False);response.json.return_value={"result":[],"total":0}
        with patch("integrations.bitrix24.httpx.post",return_value=response) as post, patch.dict("os.environ",{"BITRIX24_WEBHOOK_URL":"https://portal.example/rest/1/token"}):
            Bitrix24Client().list_leads(5)
            self.assertTrue(post.call_args.args[0].endswith("/crm.lead.list.json"))
        failed=Mock(is_error=True,status_code=500)
        with patch("integrations.bitrix24.httpx.post",return_value=failed), patch.dict("os.environ",{"BITRIX24_WEBHOOK_URL":"https://portal.example/rest/1/token"}):
            with self.assertRaises(Bitrix24Error):Bitrix24Client().list_leads(5)


class MappingAndQualityEdgeTests(unittest.TestCase):
    def test_custom_source_field_and_unknown_status_are_handled(self):
        raw={"Id":"SF-CUSTOM","Name":"Campo Custom","Company":"C",
             "Custom_Email__c":"CUSTOM@EXEMPLO.COM","Status":"Status Especial"}
        result=normalize_lead("salesforce",raw,mapping_override={"email":"Custom_Email__c"})
        self.assertEqual(result["email"],"custom@exemplo.com")
        self.assertEqual(result["status"],"other")
        self.assertIn("unmapped_status",result["quality_flags"])


class AdditiveMigrationTests(unittest.TestCase):
    def test_existing_record_survives_schema_expansion(self):
        db=sqlite3.connect(":memory:");db.row_factory=sqlite3.Row
        db.execute("""CREATE TABLE data_hub_records (
          id TEXT PRIMARY KEY,entity_type TEXT NOT NULL,source TEXT NOT NULL,
          external_id TEXT NOT NULL,title TEXT,name TEXT,email TEXT,phone TEXT,
          company TEXT,status TEXT,source_status TEXT,source_detail TEXT,
          source_created_at TEXT,source_updated_at TEXT,raw_data_json TEXT NOT NULL,
          normalized_at TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,
          UNIQUE(source,entity_type,external_id))""")
        db.execute("""INSERT INTO data_hub_records
          (id,entity_type,source,external_id,raw_data_json,normalized_at,created_at,updated_at)
          VALUES ('stable-id','lead','salesforce','SF-OLD','{}','n','c','u')""")
        init_data_hub_schema(db)
        row=db.execute("SELECT id,external_id,quality_flags_json FROM data_hub_records").fetchone()
        self.assertEqual(row["id"],"stable-id")
        self.assertEqual(row["external_id"],"SF-OLD")
        self.assertEqual(row["quality_flags_json"],"[]")
        db.close()
