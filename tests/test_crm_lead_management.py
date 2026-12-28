import importlib
from fastapi.testclient import TestClient


def _app(monkeypatch, tmp_path):
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "SenhaForteDeTeste123!")
    monkeypatch.setenv("SECRET_KEY", "s" * 40)
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "connect.db"))
    import app as app_module
    return importlib.reload(app_module)


def test_salesforce_edit_and_delete_are_remote_first(monkeypatch, tmp_path):
    mod = _app(monkeypatch, tmp_path)
    state = {"Id": "SF-1", "FirstName": "Ana", "LastName": "Silva", "Name": "Ana Silva",
             "Company": "Empresa A", "Email": "ana@empresa.test", "Phone": "5511999999999",
             "Status": "New", "Title": "Analista"}
    calls = []

    class SF:
        def get_recent_leads(self, limit=100): return {"records": [dict(state)]}
        def update_lead(self, lead_id, fields):
            calls.append(("update", lead_id, dict(fields)))
            state.update(fields)
            state["Name"] = " ".join(x for x in (state.get("FirstName"), state.get("LastName")) if x)
        def get_lead(self, lead_id): return dict(state)
        def delete_lead(self, lead_id): calls.append(("delete", lead_id))

    monkeypatch.setattr(mod, "SalesforceClient", SF)
    with TestClient(mod.app) as client:
        client.post("/login", data={"username": "admin", "password": "SenhaForteDeTeste123!"})
        assert client.post("/api/admin/data-hub/import").status_code == 200
        record = client.get("/api/admin/data-hub/records").json()["records"][0]
        response = client.put(f"/api/admin/data-hub/records/{record['id']}", json={
            "name": "Ana Souza", "title": "Gerente", "email": "ana.souza@empresa.test",
            "phone": "5511888888888", "company": "Empresa B", "status": "Working"
        })
        assert response.status_code == 200, response.text
        assert calls[0][0:2] == ("update", "SF-1")
        updated = client.get("/api/admin/data-hub/records").json()["records"][0]
        assert updated["name"] == "Ana Souza"
        assert updated["company"] == "Empresa B"
        deleted = client.delete(f"/api/admin/data-hub/records/{record['id']}")
        assert deleted.status_code == 200
        assert calls[-1] == ("delete", "SF-1")
        assert client.get("/api/admin/data-hub/records").json()["records"] == []


def test_bitrix_edit_failure_keeps_data_hub_record(monkeypatch, tmp_path):
    mod = _app(monkeypatch, tmp_path)

    class SF:
        def get_recent_leads(self, limit=100): return {"records": []}

    class BX:
        def list_leads(self, limit=100):
            return {"result": [{"ID": "BX-1", "NAME": "Bia", "LAST_NAME": "Lima",
                "COMPANY_TITLE": "Empresa C", "EMAIL": [{"VALUE": "bia@empresa.test"}],
                "PHONE": [], "STATUS_ID": "NEW"}]}
        def update_lead(self, lead_id, fields): raise mod.Bitrix24Error("sem permissão")
        def delete_lead(self, lead_id): raise mod.Bitrix24Error("sem permissão")

    monkeypatch.setattr(mod, "SalesforceClient", SF)
    monkeypatch.setattr(mod, "Bitrix24Client", BX)
    with TestClient(mod.app) as client:
        client.post("/login", data={"username": "admin", "password": "SenhaForteDeTeste123!"})
        client.post("/api/admin/data-hub/import")
        record = client.get("/api/admin/data-hub/records").json()["records"][0]
        failed_update = client.put(f"/api/admin/data-hub/records/{record['id']}", json={"name": "Bia Lima"})
        assert failed_update.status_code == 502
        failed_delete = client.delete(f"/api/admin/data-hub/records/{record['id']}")
        assert failed_delete.status_code == 502
        assert len(client.get("/api/admin/data-hub/records").json()["records"]) == 1
