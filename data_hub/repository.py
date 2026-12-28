import json
import uuid
from datetime import datetime, timezone


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def init_data_hub_schema(db):
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS data_hub_records (
            id TEXT PRIMARY KEY,
            entity_type TEXT NOT NULL,
            source TEXT NOT NULL,
            external_id TEXT NOT NULL,
            title TEXT,
            name TEXT,
            email TEXT,
            phone TEXT,
            company TEXT,
            status TEXT,
            source_status TEXT,
            source_detail TEXT,
            source_created_at TEXT,
            source_updated_at TEXT,
            raw_data_json TEXT NOT NULL,
            normalized_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(source, entity_type, external_id)
        );

        CREATE INDEX IF NOT EXISTS idx_data_hub_records_entity_source
        ON data_hub_records(entity_type, source);

        CREATE INDEX IF NOT EXISTS idx_data_hub_records_email
        ON data_hub_records(email);

        CREATE INDEX IF NOT EXISTS idx_data_hub_records_updated
        ON data_hub_records(updated_at DESC);
        """
    )


def save_normalized_record(db, record):
    """Insere ou atualiza por origem + tipo + ID externo. Retorna created/updated/skipped."""
    now = utc_now()
    raw_json = json.dumps(record["raw_data"], ensure_ascii=False, sort_keys=True, default=str)
    existing = db.execute(
        """SELECT id, title, name, email, phone, company, status, source_status,
                  source_detail, source_created_at, source_updated_at, raw_data_json
           FROM data_hub_records
           WHERE source = ? AND entity_type = ? AND external_id = ?""",
        (record["source"], record["entity_type"], record["external_id"]),
    ).fetchone()

    values = (
        record.get("title"), record.get("name"), record.get("email"),
        record.get("phone"), record.get("company"), record.get("status"),
        record.get("source_status"), record.get("source_detail"),
        record.get("source_created_at"), record.get("source_updated_at"), raw_json,
    )

    if existing:
        current_values = tuple(existing[key] for key in (
            "title", "name", "email", "phone", "company", "status", "source_status",
            "source_detail", "source_created_at", "source_updated_at", "raw_data_json",
        ))
        if current_values == values:
            return "skipped"
        db.execute(
            """UPDATE data_hub_records
               SET title=?, name=?, email=?, phone=?, company=?, status=?, source_status=?,
                   source_detail=?, source_created_at=?, source_updated_at=?, raw_data_json=?,
                   normalized_at=?, updated_at=?
               WHERE id=?""",
            values + (now, now, existing["id"]),
        )
        return "updated"

    db.execute(
        """INSERT INTO data_hub_records
           (id, entity_type, source, external_id, title, name, email, phone, company,
            status, source_status, source_detail, source_created_at, source_updated_at,
            raw_data_json, normalized_at, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            str(uuid.uuid4()), record["entity_type"], record["source"], record["external_id"],
            *values[:-1], values[-1], now, now, now,
        ),
    )
    return "created"


def list_recent_records(db, limit=50):
    rows = db.execute(
        """SELECT id, entity_type, source, external_id, title, name, email, phone,
                  company, status, source_status, source_detail, source_created_at,
                  source_updated_at, normalized_at, created_at, updated_at
           FROM data_hub_records
           ORDER BY updated_at DESC, source, external_id
           LIMIT ?""",
        (max(1, min(int(limit), 200)),),
    ).fetchall()
    return [dict(row) for row in rows]
