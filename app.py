import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates


# =========================================================
# CONFIGURAÇÕES
# =========================================================

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"

DATABASE_PATH = Path(
    os.getenv(
        "DATABASE_PATH",
        str(BASE_DIR / "data" / "leanttro_connect.db")
    )
)

DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)


app = FastAPI(
    title="Leanttro Connect",
    description="Integração, inteligência de dados e IA para CRMs.",
    version="0.1.1",
)

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


# =========================================================
# CONEXÃO COM SQLITE
# =========================================================

@contextmanager
def get_db():
    connection = sqlite3.connect(
        DATABASE_PATH,
        timeout=30
    )

    connection.row_factory = sqlite3.Row

    try:
        connection.execute("PRAGMA foreign_keys=ON")
        yield connection
        connection.commit()

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


# =========================================================
# INICIALIZAÇÃO DO BANCO
# =========================================================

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
            """
        )

        db.execute(
            """
            INSERT OR IGNORE INTO integrations
            (provider, display_name, status)
            VALUES (?, ?, ?)
            """,
            ("salesforce", "Salesforce", "not_configured"),
        )

        db.execute(
            """
            INSERT OR IGNORE INTO integrations
            (provider, display_name, status)
            VALUES (?, ?, ?)
            """,
            ("bitrix24", "Bitrix24", "not_configured"),
        )


# =========================================================
# STARTUP
# =========================================================

@app.on_event("startup")
def startup():
    init_db()


# =========================================================
# DADOS DO DASHBOARD
# =========================================================

def dashboard_data():

    with get_db() as db:

        integrations = db.execute(
            """
            SELECT
                provider,
                display_name,
                status,
                last_checked_at
            FROM integrations
            ORDER BY id
            """
        ).fetchall()

        counts = {
            "integrations": db.execute(
                "SELECT COUNT(*) FROM integrations"
            ).fetchone()[0],

            "sync_runs": db.execute(
                "SELECT COUNT(*) FROM sync_runs"
            ).fetchone()[0],

            "documents": db.execute(
                "SELECT COUNT(*) FROM documents"
            ).fetchone()[0],

            "ml_models": db.execute(
                "SELECT COUNT(*) FROM ml_models"
            ).fetchone()[0],
        }

        recent_runs = db.execute(
            """
            SELECT
                provider,
                operation,
                status,
                records_read,
                started_at
            FROM sync_runs
            ORDER BY id DESC
            LIMIT 5
            """
        ).fetchall()

    return integrations, counts, recent_runs


# =========================================================
# PÁGINA INICIAL
# =========================================================

@app.get("/", response_class=HTMLResponse)
def index(request: Request):

    integrations, counts, recent_runs = dashboard_data()

    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "request": request,
            "integrations": integrations,
            "counts": counts,
            "recent_runs": recent_runs,
        },
    )


# =========================================================
# ADMINISTRAÇÃO
# =========================================================

@app.get("/admin", response_class=HTMLResponse)
def admin(request: Request):

    integrations, counts, recent_runs = dashboard_data()

    return templates.TemplateResponse(
        request=request,
        name="admin.html",
        context={
            "request": request,
            "integrations": integrations,
            "counts": counts,
            "recent_runs": recent_runs,
            "database_path": str(DATABASE_PATH),
        },
    )


# =========================================================
# HEALTH CHECK
# =========================================================

@app.get("/health")
def health():

    with get_db() as db:
        db.execute("SELECT 1").fetchone()

    return {
        "status": "ok",
        "app": "Leanttro Connect",
        "database": "connected",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# =========================================================
# EXECUÇÃO
# =========================================================

if __name__ == "__main__":

    import uvicorn

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8000,
    )
