import importlib
from fastapi.testclient import TestClient


def _load_app(monkeypatch, tmp_path):
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "SenhaForteDeTeste123!")
    monkeypatch.setenv("SECRET_KEY", "s" * 40)
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "connect.db"))
    import app as app_module
    return importlib.reload(app_module)


def test_manual_import_idempotence_update_and_raw_preservation(monkeypatch, tmp_path):
    mod = _load_app(monkeypatch, tmp_path)
    sf_state = {"company": "Empresa A"}

    class SF:
        def get_recent_leads(self, limit=100):
            return {"records": [{
                "Id": "SF-API-1", "Name": "Pessoa Teste",
                "Company": sf_state["company"], "Email": "pessoa@teste.com",
                "Phone": "5511999999999", "Status": "New"
            }]}

    class BX:
        def list_leads(self, limit=100):
            return {"result": [{
                "ID": "BX-API-1", "NAME": "Outra Pessoa",
                "COMPANY_TITLE": "Empresa B",
                "EMAIL": [{"VALUE": "outra@teste.com"}],
                "PHONE": [{"VALUE": "5511888888888"}], "STATUS_ID": "NEW"
            }]}

    with TestClient(mod.app) as client:
        client.post("/login", data={"username": "admin", "password": "SenhaForteDeTeste123!"})
        monkeypatch.setattr(mod, "SalesforceClient", SF)
        monkeypatch.setattr(mod, "Bitrix24Client", BX)
        first = client.post("/api/admin/data-hub/import").json()
        assert first["totals"]["created"] == 2
        second = client.post("/api/admin/data-hub/import").json()
        assert second["totals"]["skipped"] == 2
        sf_state["company"] = "Empresa Atualizada"
        third = client.post("/api/admin/data-hub/import").json()
        assert third["totals"]["updated"] == 1
        records = client.get("/api/admin/data-hub/records").json()["records"]
        sf_record = next(r for r in records if r["source"] == "salesforce")
        assert sf_record["company"] == "Empresa Atualizada"
        detail=client.get("/api/admin/data-hub/records/"+sf_record["id"]).json()["record"]
        assert detail["raw_data"]["Company"] == "Empresa Atualizada"
        assert len({r["id"] for r in records}) == 2
        assert client.get("/api/admin/data-hub/history").status_code == 200


def test_import_survives_one_connector_failure(monkeypatch, tmp_path):
    mod = _load_app(monkeypatch, tmp_path)

    class SF:
        def get_recent_leads(self, limit=100):
            raise mod.SalesforceError("serviço indisponível")

    class BX:
        def list_leads(self, limit=100):
            return {"result": [{
                "ID": "BX-OK", "NAME": "Lead Bitrix", "COMPANY_TITLE": "B",
                "EMAIL": [{"VALUE": "lead@b.com"}], "PHONE": [],
                "STATUS_ID": "NEW"
            }]}

    with TestClient(mod.app) as client:
        client.post("/login", data={"username": "admin", "password": "SenhaForteDeTeste123!"})
        monkeypatch.setattr(mod, "SalesforceClient", SF)
        monkeypatch.setattr(mod, "Bitrix24Client", BX)
        response = client.post("/api/admin/data-hub/import")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "partial"
        assert data["sources"]["salesforce"]["error"]
        assert data["totals"]["created"] == 1
