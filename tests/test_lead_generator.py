import importlib
from fastapi.testclient import TestClient

def load(monkeypatch,tmp_path):
    monkeypatch.setenv("ADMIN_USERNAME","admin"); monkeypatch.setenv("ADMIN_PASSWORD","SenhaForteDeTeste123!"); monkeypatch.setenv("SECRET_KEY","x"*40); monkeypatch.setenv("COOKIE_SECURE","false"); monkeypatch.setenv("DATABASE_PATH",str(tmp_path/"db.sqlite"))
    import app as m
    return importlib.reload(m)

def test_create_both_partial_failure_history_and_targeted_import(monkeypatch,tmp_path):
    m=load(monkeypatch,tmp_path); created=[]
    class SF:
        def create_lead(self,fields):
            created.append(("sf",fields)); return "SF-TEST-100"
        def get_lead(self,lead_id):
            return {"Id":lead_id,"FirstName":"Alex","LastName":"Teste","Company":"Empresa Demo","Email":"alex@example.test","Phone":"+1-202-555-1001","Status":"New","Description":"LEANTTRO_CONNECT_TEST"}
    class BX:
        def create_lead(self,fields): raise m.Bitrix24Error("falha simulada")
        def get_lead(self,lead_id): raise AssertionError("não deve consultar item que falhou")
    with TestClient(m.app) as c:
        c.post("/login",data={"username":"admin","password":"SenhaForteDeTeste123!"})
        monkeypatch.setattr(m,"SalesforceClient",SF); monkeypatch.setattr(m,"Bitrix24Client",BX)
        r=c.post("/api/admin/lead-generator/generate",json={"quantity":2,"destinations":["salesforce","bitrix24"]}); assert r.status_code==200
        d=r.json(); assert d["totals"]=={"created":2,"failed":2}; assert d["status"]=="partial"
        assert all("LEANTTRO_CONNECT_TEST" in x[1].get("Description","") for x in created)
        h=c.get("/api/admin/lead-generator/history").json()["runs"]; assert len(h)==1 and len(h[0]["items"])==4
        imp=c.post(f"/api/admin/lead-generator/{d['run_id']}/import"); assert imp.status_code==200; assert imp.json()["results"]["created"]==1
        again=c.post(f"/api/admin/lead-generator/{d['run_id']}/import"); assert again.json()["imported"]==0

def test_generation_validation_and_auth(monkeypatch,tmp_path):
    m=load(monkeypatch,tmp_path)
    with TestClient(m.app) as c:
        assert c.post("/api/admin/lead-generator/generate",json={"quantity":1,"destinations":["salesforce"]}).status_code==401
        c.post("/login",data={"username":"admin","password":"SenhaForteDeTeste123!"})
        assert c.post("/api/admin/lead-generator/generate",json={"quantity":99,"destinations":["salesforce"]}).status_code==422

def test_successful_bitrix_creation_and_persistent_history(monkeypatch,tmp_path):
    m=load(monkeypatch,tmp_path); sent=[]
    class SF:
        def __init__(self): pass
    class BX:
        def create_lead(self,fields):
            sent.append(fields); return "BX-REAL-987"
    with TestClient(m.app) as c:
        c.post("/login",data={"username":"admin","password":"SenhaForteDeTeste123!"})
        monkeypatch.setattr(m,"Bitrix24Client",BX)
        r=c.post("/api/admin/lead-generator/generate",json={"quantity":1,"destinations":["bitrix24"]})
        assert r.status_code==200 and r.json()["totals"]["created"]==1
        assert r.json()["destinations"]["bitrix24"]["items"][0]["external_id"]=="BX-REAL-987"
        assert "LEANTTRO_CONNECT_TEST" in sent[0]["COMMENTS"]
        history=c.get("/api/admin/lead-generator/history").json()["runs"]
        assert history[0]["items"][0]["external_id"]=="BX-REAL-987"
    m2=importlib.reload(m)
    with TestClient(m2.app) as c2:
        c2.post("/login",data={"username":"admin","password":"SenhaForteDeTeste123!"})
        assert c2.get("/api/admin/lead-generator/history").json()["runs"][0]["id"]==1

def test_connector_create_methods_use_official_endpoints(monkeypatch):
    from integrations.salesforce import SalesforceClient
    from integrations.bitrix24 import Bitrix24Client
    class Resp:
        is_error=False
        status_code=200
        def json(self): return {"success":True,"id":"SF-HTTP-1"}
    monkeypatch.setattr(SalesforceClient,"authenticate",lambda self:("token","https://instance.example"))
    calls=[]
    monkeypatch.setattr("integrations.salesforce.httpx.post",lambda *a,**k:(calls.append((a,k)) or Resp()))
    sf=SalesforceClient.__new__(SalesforceClient); sf.api_version="v68.0"
    assert sf.create_lead({"LastName":"Teste","Company":"Empresa Teste"})=="SF-HTTP-1"
    assert "/sobjects/Lead/" in calls[0][0][0]
    bx=Bitrix24Client.__new__(Bitrix24Client); bx.call=lambda method,payload:{"result":1234} if method=="crm.lead.add" else {}
    assert bx.create_lead({"TITLE":"[TESTE] Lead"})=="1234"

def test_both_crms_success_and_generator_page(monkeypatch,tmp_path):
    m=load(monkeypatch,tmp_path)
    class SF:
        def create_lead(self,fields): return "SF-BOTH-1"
        def get_lead(self,lead_id):
            return {"Id":lead_id,"FirstName":"Alex","LastName":"Martins","Company":"Empresa Demo Aurora","Email":"pair@example.test","Phone":"+1-202-555-0100","Status":"New","Description":"LEANTTRO_CONNECT_TEST"}
    class BX:
        def create_lead(self,fields): return "BX-BOTH-1"
        def get_lead(self,lead_id):
            return {"ID":lead_id,"NAME":"Alex","LAST_NAME":"Martins","COMPANY_TITLE":"Empresa Demo Aurora","EMAIL":[{"VALUE":"pair@example.test"}],"PHONE":[{"VALUE":"+1-202-555-0100"}],"STATUS_ID":"NEW","COMMENTS":"LEANTTRO_CONNECT_TEST"}
    with TestClient(m.app) as c:
        c.post("/login",data={"username":"admin","password":"SenhaForteDeTeste123!"})
        monkeypatch.setattr(m,"SalesforceClient",SF); monkeypatch.setattr(m,"Bitrix24Client",BX)
        assert c.get("/admin/lead-generator").status_code==200
        d=c.post("/api/admin/lead-generator/generate",json={"quantity":1,"destinations":["salesforce","bitrix24"]}).json()
        assert d["status"]=="success" and d["totals"]=={"created":2,"failed":0}
        assert d["destinations"]["salesforce"]["items"][0]["external_id"]=="SF-BOTH-1"
        assert d["destinations"]["bitrix24"]["items"][0]["external_id"]=="BX-BOTH-1"
        imported=c.post(f"/api/admin/lead-generator/{d['run_id']}/import").json()
        assert imported["results"]["created"]==2
        dupes=c.get("/api/admin/data-hub/duplicates").json()
        assert len(dupes["matches"]) >= 1
