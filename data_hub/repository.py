import json
import uuid
from datetime import datetime, timezone


CANONICAL_COLUMNS = {
    "first_name": "TEXT",
    "middle_name": "TEXT",
    "last_name": "TEXT",
    "job_title": "TEXT",
    "mobile_phone": "TEXT",
    "website": "TEXT",
    "industry": "TEXT",
    "rating": "TEXT",
    "owner_external_id": "TEXT",
    "city": "TEXT",
    "state": "TEXT",
    "country": "TEXT",
    "postal_code": "TEXT",
    "description": "TEXT",
    "is_converted": "INTEGER",
    "converted_at": "TEXT",
    "source_status_semantic": "TEXT",
    "quality_flags_json": "TEXT NOT NULL DEFAULT '[]'",
    "quality_score": "INTEGER NOT NULL DEFAULT 100",
}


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

    # Migração aditiva e segura: preserva todos os registros já existentes.
    existing_columns = {
        row["name"] for row in db.execute("PRAGMA table_info(data_hub_records)").fetchall()
    }
    for column, sql_type in CANONICAL_COLUMNS.items():
        if column not in existing_columns:
            db.execute(f"ALTER TABLE data_hub_records ADD COLUMN {column} {sql_type}")


def save_normalized_record(db, record):
    """Insere/atualiza por origem + tipo + ID externo; nunca mescla CRMs."""
    now = utc_now()
    raw_json = json.dumps(record["raw_data"], ensure_ascii=False, sort_keys=True, default=str)
    quality_json = json.dumps(record.get("quality_flags", []), ensure_ascii=False)
    fields = [
        "title", "name", "first_name", "middle_name", "last_name", "job_title", "email", "phone",
        "mobile_phone", "company", "website", "industry", "rating", "owner_external_id",
        "city", "state", "country", "postal_code", "description", "status", "source_status",
        "source_detail", "source_status_semantic", "is_converted", "converted_at", "source_created_at", "source_updated_at",
        "quality_flags_json", "quality_score", "raw_data_json",
    ]
    values_by_field = {field: record.get(field) for field in fields}
    values_by_field["is_converted"] = (
        int(values_by_field["is_converted"]) if values_by_field["is_converted"] is not None else None
    )
    values_by_field["quality_flags_json"] = quality_json
    values_by_field["raw_data_json"] = raw_json

    existing = db.execute(
        """SELECT id, """ + ", ".join(fields) + """
           FROM data_hub_records
           WHERE source = ? AND entity_type = ? AND external_id = ?""",
        (record["source"], record["entity_type"], record["external_id"]),
    ).fetchone()

    if existing:
        if all(existing[field] == values_by_field[field] for field in fields):
            return "skipped"
        assignments = ", ".join(f"{field}=?" for field in fields)
        db.execute(
            f"UPDATE data_hub_records SET {assignments}, normalized_at=?, updated_at=? WHERE id=?",
            [values_by_field[field] for field in fields] + [now, now, existing["id"]],
        )
        return "updated"

    columns = ["id", "entity_type", "source", "external_id"] + fields + ["normalized_at", "created_at", "updated_at"]
    placeholders = ", ".join("?" for _ in columns)
    values = [str(uuid.uuid4()), record["entity_type"], record["source"], record["external_id"]]
    values.extend(values_by_field[field] for field in fields)
    values.extend([now, now, now])
    db.execute(
        f"INSERT INTO data_hub_records ({', '.join(columns)}) VALUES ({placeholders})",
        values,
    )
    return "created"


def list_recent_records(db, limit=50):
    rows = db.execute(
        """SELECT * FROM data_hub_records
           ORDER BY updated_at DESC, source, external_id
           LIMIT ?""",
        (max(1, min(int(limit), 200)),),
    ).fetchall()
    records = []
    for row in rows:
        item = dict(row)
        try:
            item["quality_flags"] = json.loads(item.get("quality_flags_json") or "[]")
        except (TypeError, ValueError):
            item["quality_flags"] = []
        records.append(item)
    return records
