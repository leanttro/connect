import os
import sqlite3
import hmac
import hashlib
import base64
import secrets
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates

from integrations.salesforce import SalesforceClient, SalesforceError
from integrations.bitrix24 import Bitrix24Client, Bitrix24Error
from data_hub.normalization import DataHubValidationError, normalize_lead
from data_hub.repository import (
    init_data_hub_schema, list_recent_records, save_normalized_record,
    migrate_data_hub_v2, list_records, get_mappings, update_mapping,
    find_duplicates, compare_sources, save_match_decision, get_record
)


# =========================================================
# CONFIGURAÇÕES
# =========================================================

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"
DATABASE_PATH = Path(os.getenv("DATABASE_PATH", str(BASE_DIR / "data" / "leanttro_connect.db")))
DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)

ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "").strip()
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
SECRET_KEY = os.getenv("SECRET_KEY", "")
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "true").lower() in {"1", "true", "yes", "on"}
SESSION_COOKIE = "leanttro_connect_session"
SESSION_DURATION = 12 * 60 * 60

app = FastAPI(
    title="Leanttro Connect",
    description="Integração, inteligência de dados e IA para CRMs.",
    version="0.2.0",
)
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


# =========================================================
# BANCO DE DADOS
# =========================================================

@contextmanager
def get_db():
    connection = sqlite3.connect(str(DATABASE_PATH), timeout=30)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def write_audit(actor, action, resource_type=None, resource_id=None, details=None):
    with get_db() as db:
        db.execute(
            """INSERT INTO audit_logs
               (actor, action, resource_type, resource_id, details)
               VALUES (?, ?, ?, ?, ?)""",
            (actor, action, resource_type, resource_id, details),
        )


def init_db():
    with get_db() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS integrations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'not_configured',
                last_checked_at TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS sync_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL,
                operation TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                records_read INTEGER NOT NULL DEFAULT 0,
                records_created INTEGER NOT NULL DEFAULT 0,
                records_updated INTEGER NOT NULL DEFAULT 0,
                records_skipped INTEGER NOT NULL DEFAULT 0,
                error_message TEXT,
                started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                finished_at TEXT
            );

            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'uploaded',
                page_count INTEGER,
                chunk_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS ml_models (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                version TEXT,
                status TEXT NOT NULL DEFAULT 'draft',
                metrics_json TEXT,
                artifact_path TEXT,
                trained_at TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor TEXT NOT NULL DEFAULT 'system',
                action TEXT NOT NULL,
                resource_type TEXT,
                resource_id TEXT,
                details TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at
            ON audit_logs(created_at DESC);

            CREATE INDEX IF NOT EXISTS idx_sync_runs_started_at
            ON sync_runs(started_at DESC);
            """
        )
        # Evolução aditiva: cria somente as tabelas do Data Hub, sem recriar
        # nem apagar as tabelas e os registros já existentes.
        init_data_hub_schema(db)
        migrate_data_hub_v2(db)

        db.execute(
            "INSERT OR IGNORE INTO integrations (provider, display_name, status) VALUES (?, ?, ?)",
            ("salesforce", "Salesforce", "not_configured"),
        )
        db.execute(
            "INSERT OR IGNORE INTO integrations (provider, display_name, status) VALUES (?, ?, ?)",
            ("bitrix24", "Bitrix24", "not_configured"),
        )


@app.on_event("startup")
def startup():
    init_db()
    missing = [name for name, value in {
        "ADMIN_USERNAME": ADMIN_USERNAME,
        "ADMIN_PASSWORD": ADMIN_PASSWORD,
        "SECRET_KEY": SECRET_KEY,
    }.items() if not value]
    if missing:
        raise RuntimeError("Configure no ambiente as variáveis obrigatórias: " + ", ".join(missing))
    if len(ADMIN_PASSWORD) < 12:
        raise RuntimeError("ADMIN_PASSWORD precisa ter pelo menos 12 caracteres.")
    if len(SECRET_KEY) < 32:
        raise RuntimeError("SECRET_KEY precisa ter pelo menos 32 caracteres.")


# =========================================================
# AUTENTICAÇÃO POR COOKIE ASSINADO
# =========================================================

def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def create_session(username: str) -> str:
    expires = int(datetime.now(timezone.utc).timestamp()) + SESSION_DURATION
    payload = f"{username}|{expires}".encode("utf-8")
    encoded = _b64encode(payload)
    signature = hmac.new(SECRET_KEY.encode(), encoded.encode(), hashlib.sha256).hexdigest()
    return f"{encoded}.{signature}"


def read_session(token: str | None):
    if not token or "." not in token:
        return None
    try:
        encoded, supplied_signature = token.rsplit(".", 1)
        expected_signature = hmac.new(
            SECRET_KEY.encode(), encoded.encode(), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(supplied_signature, expected_signature):
            return None
        username, expires = _b64decode(encoded).decode("utf-8").rsplit("|", 1)
        if int(expires) < int(datetime.now(timezone.utc).timestamp()):
            return None
        if not hmac.compare_digest(username, ADMIN_USERNAME):
            return None
        return username
    except (ValueError, UnicodeDecodeError, TypeError):
        return None


def current_user(request: Request):
    return read_session(request.cookies.get(SESSION_COOKIE))


def login_redirect():
    return RedirectResponse(url="/login", status_code=303)


# =========================================================
# CONSULTAS DO PAINEL
# =========================================================

def dashboard_data():
    with get_db() as db:
        integrations = db.execute(
            """SELECT provider, display_name, status, last_checked_at
               FROM integrations ORDER BY id"""
        ).fetchall()
        counts = {
            "integrations": db.execute("SELECT COUNT(*) FROM integrations").fetchone()[0],
            "sync_runs": db.execute("SELECT COUNT(*) FROM sync_runs").fetchone()[0],
            "documents": db.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
            "ml_models": db.execute("SELECT COUNT(*) FROM ml_models").fetchone()[0],
            "data_hub_records": db.execute("SELECT COUNT(*) FROM data_hub_records").fetchone()[0],
        }
        recent_runs = db.execute(
            """SELECT provider, operation, status, records_read, started_at
               FROM sync_runs ORDER BY id DESC LIMIT 5"""
        ).fetchall()
        recent_data_records = list_recent_records(db, limit=50)
    return integrations, counts, recent_runs, recent_data_records


# =========================================================
# ROTAS PÚBLICAS
# =========================================================

@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    integrations, counts, _, _ = dashboard_data()
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"request": request, "integrations": integrations, "counts": counts},
    )


@app.get("/health")
def health():
    with get_db() as db:
        db.execute("SELECT 1").fetchone()
    return {"status": "ok", "app": "Leanttro Connect", "database": "connected", "timestamp": utc_now()}


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    if current_user(request):
        return RedirectResponse(url="/admin", status_code=303)
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"request": request, "error": None},
    )


@app.post("/login", response_class=HTMLResponse)
async def login(request: Request):
    body = (await request.body()).decode("utf-8", errors="replace")
    form = parse_qs(body, keep_blank_values=True)
    username = form.get("username", [""])[0].strip()
    password = form.get("password", [""])[0]

    username_ok = hmac.compare_digest(username, ADMIN_USERNAME)
    password_ok = hmac.compare_digest(password, ADMIN_PASSWORD)

    if not (username_ok and password_ok):
        write_audit("anonymous", "login_failed", "authentication", None, f"ip={request.client.host if request.client else 'unknown'}")
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={"request": request, "error": "Usuário ou senha inválidos."},
            status_code=401,
        )

    response = RedirectResponse(url="/admin", status_code=303)
    response.set_cookie(
        key=SESSION_COOKIE,
        value=create_session(username),
        max_age=SESSION_DURATION,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax",
        path="/",
    )
    write_audit(username, "login_success", "authentication")
    return response


@app.post("/logout")
def logout(request: Request):
    username = current_user(request) or "anonymous"
    write_audit(username, "logout", "authentication")
    response = RedirectResponse(url="/login", status_code=303)
    response.delete_cookie(SESSION_COOKIE, path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")
    return response


# =========================================================
# ROTAS ADMINISTRATIVAS PROTEGIDAS
# =========================================================

@app.get("/admin", response_class=HTMLResponse)
def admin(request: Request):
    username = current_user(request)
    if not username:
        return login_redirect()

    integrations, counts, recent_runs, recent_data_records = dashboard_data()
    with get_db() as db:
        recent_audit = db.execute(
            """SELECT actor, action, resource_type, details, created_at
               FROM audit_logs ORDER BY id DESC LIMIT 12"""
        ).fetchall()

    return templates.TemplateResponse(
        request=request,
        name="admin.html",
        context={
            "request": request,
            "username": username,
            "integrations": integrations,
            "counts": counts,
            "recent_runs": recent_runs,
            "recent_audit": recent_audit,
            "data_hub_records": recent_data_records,
            "database_path": str(DATABASE_PATH),
        },
    )


@app.get("/api/admin/status")
def admin_status(request: Request):
    if not current_user(request):
        return JSONResponse({"detail": "Não autenticado."}, status_code=401)
    integrations, counts, _, _ = dashboard_data()
    return {"integrations": [dict(item) for item in integrations], "counts": counts}


# =========================================================
# DATA HUB — IMPORTAÇÃO MANUAL DE LEADS
# =========================================================

@app.post("/api/admin/data-hub/import")
def import_data_hub_leads(request: Request):
    username = current_user(request)
    if not username:
        return JSONResponse({"detail": "Não autenticado."}, status_code=401)

    started_at = utc_now()
    with get_db() as db:
        cursor = db.execute(
            """INSERT INTO sync_runs
               (provider, operation, status, started_at)
               VALUES (?, ?, ?, ?)""",
            ("data_hub", "manual_lead_import", "running", started_at),
        )
        run_id = cursor.lastrowid

    source_results = {
        "salesforce": {"records_read": 0, "created": 0, "updated": 0, "skipped": 0, "error": None},
        "bitrix24": {"records_read": 0, "created": 0, "updated": 0, "skipped": 0, "error": None},
    }
    source_clients = (
        ("salesforce", SalesforceClient, SalesforceError, "get_recent_leads"),
        ("bitrix24", Bitrix24Client, Bitrix24Error, "list_leads"),
    )
    successful_sources = 0
    validation_errors = []
    error_count = 0
    quality_records = 0
    quality_issue_counts = {}

    for provider, client_class, error_class, method_name in source_clients:
        try:
            client = client_class()
            result = getattr(client, method_name)(limit=100)
            if provider == "salesforce":
                records = result.get("records", [])
            else:
                records = result.get("result", [])
            if not isinstance(records, list):
                raise error_class("A integração retornou uma lista de Leads inválida.")
            successful_sources += 1
            source_results[provider]["records_read"] = len(records)

            for raw_record in records:
                try:
                    with get_db() as db:
                        configured = get_mappings(db, provider)
                    override = {m["canonical_field"]: (m["source_field"] if m["enabled"] else None)
                                for m in configured}
                    normalized = normalize_lead(provider, raw_record, mapping_override=override)
                    flags = normalized.get("quality_flags", [])
                    if flags:
                        quality_records += 1
                    for flag in flags:
                        quality_issue_counts[flag] = quality_issue_counts.get(flag, 0) + 1
                    with get_db() as db:
                        outcome = save_normalized_record(db, normalized, run_id=run_id)
                    source_results[provider][outcome] += 1
                except DataHubValidationError as exc:
                    error_count += 1
                    source_results[provider]["skipped"] += 1
                    with get_db() as db:
                        db.execute("INSERT INTO data_hub_import_errors (run_id,provider,external_id,message,created_at) VALUES (?,?,?,?,?)",
                                   (run_id,provider,str(raw_record.get("Id") or raw_record.get("ID") or "")[:120],str(exc)[:500],utc_now()))
                    if len(validation_errors) < 10:
                        validation_errors.append(f"{provider}: {str(exc)}")
        except error_class as exc:
            error_count += 1
            source_results[provider]["error"] = str(exc)[:300]
            with get_db() as db:
                db.execute("INSERT INTO data_hub_import_errors (run_id,provider,external_id,message,created_at) VALUES (?,?,?,?,?)",
                           (run_id,provider,None,str(exc)[:500],utc_now()))

    totals = {
        key: sum(result[key] for result in source_results.values())
        for key in ("records_read", "created", "updated", "skipped")
    }
    errors = [
        f"{provider}: {result['error']}"
        for provider, result in source_results.items() if result["error"]
    ] + validation_errors

    if successful_sources == 0:
        run_status = "error"
    elif errors:
        run_status = "partial"
    else:
        run_status = "success"

    error_summary = " | ".join(errors)[:1500] if errors else None
    finished_at = utc_now()
    with get_db() as db:
        db.execute(
            """UPDATE sync_runs
               SET status=?, records_read=?, records_created=?, records_updated=?,
                   records_skipped=?, records_errors=?, records_total=?, duration_ms=?, source_summary_json=?, error_message=?, finished_at=?
               WHERE id=?""",
            (
                run_status, totals["records_read"], totals["created"], totals["updated"],
                totals["skipped"], error_count, totals["records_read"], max(0,int((datetime.fromisoformat(finished_at)-datetime.fromisoformat(started_at)).total_seconds()*1000)), __import__("json").dumps(source_results,ensure_ascii=False), error_summary, finished_at, run_id,
            ),
        )
        recent_records = list_recent_records(db, limit=50)
        total_data_hub_records = db.execute("SELECT COUNT(*) FROM data_hub_records").fetchone()[0]

    write_audit(
        username,
        "data_hub_manual_lead_import",
        "data_hub",
        str(run_id),
        (
            f"status={run_status}; read={totals['records_read']}; "
            f"created={totals['created']}; updated={totals['updated']}; "
            f"skipped={totals['skipped']}"
        ),
    )

    message = {
        "success": "Importação concluída.",
        "partial": "Importação concluída parcialmente. Confira os avisos por integração.",
        "error": "Não foi possível importar Leads de nenhuma integração.",
    }[run_status]
    return {
        "status": run_status,
        "message": message,
        "totals": totals,
        "sources": source_results,
        "errors": errors,
        "total_records": total_data_hub_records,
        "quality": {
            "records_with_issues": quality_records,
            "issue_counts": quality_issue_counts,
        },
        "records": recent_records,
    }




# =========================================================
# DATA HUB — EXPLORAÇÃO, MAPEAMENTO, QUALIDADE E AUDITORIA
# =========================================================

@app.get("/admin/data-hub", response_class=HTMLResponse)
def data_hub_page(request: Request):
    username=current_user(request)
    if not username: return login_redirect()
    return templates.TemplateResponse(request=request,name="data_hub.html",
        context={"request":request,"username":username})


@app.get("/api/admin/data-hub/records")
def api_dh_records(request: Request, source: str|None=None, quality: str|None=None,
                   search: str|None=None, limit: int=200):
    if not current_user(request): return JSONResponse({"detail":"Não autenticado."},status_code=401)
    with get_db() as db: return {"records":list_records(db,source=source,quality=quality,search=search,limit=limit)}


@app.get("/api/admin/data-hub/records/{record_id}")
def api_dh_record(request: Request, record_id: str):
    if not current_user(request): return JSONResponse({"detail":"Não autenticado."},status_code=401)
    with get_db() as db:
        record=get_record(db,record_id)
        if not record: return JSONResponse({"detail":"Registro não encontrado."},status_code=404)
        history=db.execute("""SELECT id,provider,operation,status,records_read,records_created,
            records_updated,records_skipped,records_errors,source_summary_json,started_at,finished_at,duration_ms
            FROM sync_runs WHERE id=?""",(record.get("last_import_run_id"),)).fetchall()
        related=[m for m in find_duplicates(db) if record_id in (m["record_a"]["id"],m["record_b"]["id"])]
        field_mappings=get_mappings(db,record["source"])
    return {"record":record,"field_mappings":field_mappings,
            "import_history":[dict(x) for x in history],"possible_duplicates":related}


@app.get("/api/admin/data-hub/mappings")
def api_dh_mappings(request: Request, provider: str|None=None):
    if not current_user(request): return JSONResponse({"detail":"Não autenticado."},status_code=401)
    with get_db() as db:return {"mappings":get_mappings(db,provider)}


@app.put("/api/admin/data-hub/mappings")
async def api_dh_update_mapping(request: Request):
    username=current_user(request)
    if not username:return JSONResponse({"detail":"Não autenticado."},status_code=401)
    payload=await request.json()
    provider=payload.get("provider"); canonical=payload.get("canonical_field")
    if provider not in ("salesforce","bitrix24") or not canonical:
        return JSONResponse({"detail":"Mapeamento inválido."},status_code=400)
    from data_hub.mapping import mapping_for
    if canonical not in mapping_for(provider):
        return JSONResponse({"detail":"Campo canônico não permitido."},status_code=400)
    source_field=payload.get("source_field")
    if source_field is not None and (not isinstance(source_field,str) or len(source_field)>120):
        return JSONResponse({"detail":"Campo de origem inválido."},status_code=400)
    with get_db() as db:update_mapping(db,provider,canonical,source_field,payload.get("value_type","text"),payload.get("enabled",True))
    write_audit(username,"data_hub_mapping_updated","data_hub",f"{provider}:{canonical}",
                f"source_field={source_field}; enabled={bool(payload.get('enabled',True))}")
    return {"status":"saved"}


@app.get("/api/admin/data-hub/duplicates")
def api_dh_duplicates(request: Request):
    if not current_user(request):return JSONResponse({"detail":"Não autenticado."},status_code=401)
    with get_db() as db:return {"matches":find_duplicates(db)}


@app.post("/api/admin/data-hub/duplicates/decision")
async def api_dh_duplicate_decision(request: Request):
    username=current_user(request)
    if not username:return JSONResponse({"detail":"Não autenticado."},status_code=401)
    payload=await request.json()
    try:
        with get_db() as db:save_match_decision(db,payload["record_a"],payload["record_b"],payload["decision"],username,payload.get("reason"))
    except (KeyError,ValueError,sqlite3.IntegrityError) as exc:
        return JSONResponse({"detail":str(exc)},status_code=400)
    write_audit(username,"data_hub_duplicate_decision","data_hub",
                f"{payload.get('record_a')}:{payload.get('record_b')}",
                f"decision={payload.get('decision')}; reason={payload.get('reason','')}")
    return {"status":"saved"}


@app.get("/api/admin/data-hub/compare")
def api_dh_compare(request: Request):
    if not current_user(request):return JSONResponse({"detail":"Não autenticado."},status_code=401)
    with get_db() as db:return compare_sources(db)


@app.get("/api/admin/data-hub/quality")
def api_dh_quality(request: Request):
    if not current_user(request):return JSONResponse({"detail":"Não autenticado."},status_code=401)
    with get_db() as db:
        rows=list_records(db,limit=500)
    counts={}
    for r in rows:
        for flag in r.get("quality_flags",[]):counts[flag]=counts.get(flag,0)+1
    return {"total":len(rows),"with_issues":sum(bool(r.get("quality_flags")) for r in rows),
            "issue_counts":counts,"records":[r for r in rows if r.get("quality_flags")]}


@app.get("/api/admin/data-hub/history")
def api_dh_history(request: Request, limit: int=100):
    if not current_user(request):return JSONResponse({"detail":"Não autenticado."},status_code=401)
    with get_db() as db:
        runs=db.execute("""SELECT id,provider,operation,status,records_read,records_created,
            records_updated,records_skipped,records_ignored,records_errors,error_message,
            source_summary_json,started_at,finished_at,duration_ms FROM sync_runs
            ORDER BY id DESC LIMIT ?""",(max(1,min(limit,300)),)).fetchall()
        errors=db.execute("SELECT run_id,provider,external_id,message,created_at FROM data_hub_import_errors ORDER BY id DESC LIMIT 300").fetchall()
    run_items=[]
    for row in runs:
        item=dict(row)
        try:item["sources"]=__import__("json").loads(item.get("source_summary_json") or "{}")
        except (TypeError,ValueError):item["sources"]={}
        run_items.append(item)
    return {"runs":run_items,"errors":[dict(e) for e in errors]}


# =========================================================
# API SALESFORCE (ROTAS ADMINISTRATIVAS)
# =========================================================

@app.post("/api/admin/salesforce/test")
def test_salesforce_connection(request: Request):
    username = current_user(request)
    if not username:
        return JSONResponse({"detail": "Não autenticado."}, status_code=401)

    started_at = utc_now()
    try:
        client = SalesforceClient()
        result = client.get_recent_leads(limit=5)
        records = result.get("records", [])
        total_size = result.get("totalSize", len(records))

        with get_db() as db:
            db.execute(
                """UPDATE integrations
                   SET status = 'connected', last_checked_at = ?, updated_at = CURRENT_TIMESTAMP
                   WHERE provider = 'salesforce'""",
                (utc_now(),),
            )
            db.execute(
                """INSERT INTO sync_runs
                   (provider, operation, status, records_read, started_at, finished_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                ("salesforce", "connection_test", "success", len(records), started_at, utc_now()),
            )

        write_audit(
            username,
            "salesforce_connection_test",
            "integration",
            "salesforce",
            f"success; records_read={len(records)}",
        )

        safe_records = [
            {
                "id": item.get("Id"),
                "name": item.get("Name"),
                "company": item.get("Company"),
                "email": item.get("Email"),
                "status": item.get("Status"),
            }
            for item in records
        ]
        return {
            "status": "connected",
            "message": "Conexão OAuth e consulta SOQL realizadas com sucesso.",
            "total_size": total_size,
            "records": safe_records,
        }

    except SalesforceError as exc:
        error_message = str(exc)[:500]
        with get_db() as db:
            db.execute(
                """UPDATE integrations
                   SET status = 'error', last_checked_at = ?, updated_at = CURRENT_TIMESTAMP
                   WHERE provider = 'salesforce'""",
                (utc_now(),),
            )
            db.execute(
                """INSERT INTO sync_runs
                   (provider, operation, status, records_read, error_message, started_at, finished_at)
                   VALUES (?, ?, ?, 0, ?, ?, ?)""",
                ("salesforce", "connection_test", "error", error_message, started_at, utc_now()),
            )
        write_audit(
            username,
            "salesforce_connection_test_failed",
            "integration",
            "salesforce",
            error_message,
        )
        return JSONResponse(
            {"status": "error", "message": error_message},
            status_code=400,
        )


# =========================================================
# API BITRIX24 (ROTAS ADMINISTRATIVAS)
# =========================================================

@app.post("/api/admin/bitrix24/test")
def test_bitrix24_connection(request: Request):
    username = current_user(request)
    if not username:
        return JSONResponse({"detail": "Não autenticado."}, status_code=401)

    started_at = utc_now()
    try:
        client = Bitrix24Client()
        result = client.list_leads(limit=5)
        records = result.get("result", [])
        total_size = result.get("total", len(records))

        with get_db() as db:
            db.execute(
                """UPDATE integrations
                   SET status = 'connected', last_checked_at = ?, updated_at = CURRENT_TIMESTAMP
                   WHERE provider = 'bitrix24'""",
                (utc_now(),),
            )
            db.execute(
                """INSERT INTO sync_runs
                   (provider, operation, status, records_read, started_at, finished_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                ("bitrix24", "connection_test", "success", len(records), started_at, utc_now()),
            )

        write_audit(
            username, "bitrix24_connection_test", "integration", "bitrix24",
            f"success; records_read={len(records)}",
        )
        safe_records = [
            {
                "id": item.get("ID"),
                "title": item.get("TITLE"),
                "name": " ".join(filter(None, [item.get("NAME"), item.get("LAST_NAME")])),
                "company": item.get("COMPANY_TITLE"),
            }
            for item in records
        ]
        return {
            "status": "connected",
            "message": "Conexão Bitrix24 e consulta de Leads realizadas com sucesso.",
            "total_size": total_size,
            "records": safe_records,
        }

    except Bitrix24Error as exc:
        error_message = str(exc)[:500]
        with get_db() as db:
            db.execute(
                """UPDATE integrations
                   SET status = 'error', last_checked_at = ?, updated_at = CURRENT_TIMESTAMP
                   WHERE provider = 'bitrix24'""",
                (utc_now(),),
            )
            db.execute(
                """INSERT INTO sync_runs
                   (provider, operation, status, records_read, error_message, started_at, finished_at)
                   VALUES (?, ?, ?, 0, ?, ?, ?)""",
                ("bitrix24", "connection_test", "error", error_message, started_at, utc_now()),
            )
        write_audit(
            username, "bitrix24_connection_test_failed", "integration", "bitrix24",
            error_message,
        )
        return JSONResponse(
            {"status": "error", "message": error_message},
            status_code=400,
        )
