import json
import uuid
import re
import unicodedata
from difflib import SequenceMatcher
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
    "last_import_run_id": "INTEGER",
    "display_order": "INTEGER NOT NULL DEFAULT 0",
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
    # Ordem manual da lista administrativa; migração aditiva e segura.
    if "display_order" not in existing_columns:
        rows = db.execute("SELECT id FROM data_hub_records ORDER BY updated_at DESC, source, external_id").fetchall()
        for position, row in enumerate(rows):
            db.execute("UPDATE data_hub_records SET display_order=? WHERE id=?", (position, row["id"]))


def save_normalized_record(db, record, run_id=None):
    """Insere/atualiza por origem + tipo + ID externo; nunca mescla CRMs."""
    now = utc_now()
    raw_json = json.dumps(record["raw_data"], ensure_ascii=False, sort_keys=True, default=str)
    quality_json = json.dumps(record.get("quality_flags", []), ensure_ascii=False)
    fields = [
        "title", "name", "first_name", "middle_name", "last_name", "job_title", "email", "phone",
        "mobile_phone", "company", "website", "industry", "rating", "owner_external_id",
        "city", "state", "country", "postal_code", "description", "status", "source_status",
        "source_detail", "source_status_semantic", "is_converted", "converted_at", "source_created_at", "source_updated_at",
        "quality_flags_json", "quality_score", "raw_data_json", "last_import_run_id",
    ]
    values_by_field = {field: record.get(field) for field in fields}
    values_by_field["is_converted"] = (
        int(values_by_field["is_converted"]) if values_by_field["is_converted"] is not None else None
    )
    values_by_field["quality_flags_json"] = quality_json
    values_by_field["raw_data_json"] = raw_json
    values_by_field["last_import_run_id"] = run_id

    existing = db.execute(
        """SELECT id, """ + ", ".join(fields) + """
           FROM data_hub_records
           WHERE source = ? AND entity_type = ? AND external_id = ?""",
        (record["source"], record["entity_type"], record["external_id"]),
    ).fetchone()

    if existing:
        compared_fields=[field for field in fields if field != "last_import_run_id"]
        if all(existing[field] == values_by_field[field] for field in compared_fields):
            if run_id is not None:
                db.execute("UPDATE data_hub_records SET last_import_run_id=? WHERE id=?",(run_id,existing["id"]))
            return "skipped"
        assignments = ", ".join(f"{field}=?" for field in fields)
        db.execute(
            f"UPDATE data_hub_records SET {assignments}, normalized_at=?, updated_at=? WHERE id=?",
            [values_by_field[field] for field in fields] + [now, now, existing["id"]],
        )
        return "updated"

    next_order = db.execute("SELECT COALESCE(MAX(display_order),-1)+1 FROM data_hub_records").fetchone()[0]
    columns = ["id", "entity_type", "source", "external_id"] + fields + ["display_order", "normalized_at", "created_at", "updated_at"]
    placeholders = ", ".join("?" for _ in columns)
    values = [str(uuid.uuid4()), record["entity_type"], record["source"], record["external_id"]]
    values.extend(values_by_field[field] for field in fields)
    values.extend([next_order, now, now, now])
    db.execute(
        f"INSERT INTO data_hub_records ({', '.join(columns)}) VALUES ({placeholders})",
        values,
    )
    return "created"


def list_recent_records(db, limit=50):
    rows = db.execute(
        """SELECT * FROM data_hub_records
           ORDER BY display_order ASC, updated_at DESC, source, external_id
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


def migrate_data_hub_v2(db):
    """Migrações aditivas do Data Hub. Não remove nem reescreve registros existentes."""
    db.executescript("""
    CREATE TABLE IF NOT EXISTS data_hub_mappings (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      provider TEXT NOT NULL,
      entity_type TEXT NOT NULL DEFAULT 'lead',
      canonical_field TEXT NOT NULL,
      source_field TEXT,
      value_type TEXT NOT NULL DEFAULT 'text',
      enabled INTEGER NOT NULL DEFAULT 1,
      updated_at TEXT NOT NULL,
      UNIQUE(provider, entity_type, canonical_field)
    );
    CREATE TABLE IF NOT EXISTS data_hub_match_decisions (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      record_a TEXT NOT NULL REFERENCES data_hub_records(id) ON DELETE CASCADE,
      record_b TEXT NOT NULL REFERENCES data_hub_records(id) ON DELETE CASCADE,
      decision TEXT NOT NULL CHECK(decision IN ('confirmed','dismissed')),
      reason TEXT,
      actor TEXT NOT NULL,
      created_at TEXT NOT NULL,
      UNIQUE(record_a, record_b)
    );
    CREATE TABLE IF NOT EXISTS data_hub_import_errors (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      run_id INTEGER NOT NULL REFERENCES sync_runs(id) ON DELETE CASCADE,
      provider TEXT NOT NULL,
      external_id TEXT,
      message TEXT NOT NULL,
      created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_dh_external ON data_hub_records(source,entity_type,external_id);
    CREATE INDEX IF NOT EXISTS idx_dh_phone ON data_hub_records(phone);
    CREATE INDEX IF NOT EXISTS idx_dh_company ON data_hub_records(company);
    CREATE INDEX IF NOT EXISTS idx_dh_quality ON data_hub_records(quality_score);
    CREATE INDEX IF NOT EXISTS idx_dh_decisions ON data_hub_match_decisions(record_a,record_b);
    """)
    # duration and explicit ignored/error counters on older sync_runs.
    cols={r["name"] for r in db.execute("PRAGMA table_info(sync_runs)").fetchall()}
    for name, typ in (("records_ignored","INTEGER NOT NULL DEFAULT 0"),
                      ("records_errors","INTEGER NOT NULL DEFAULT 0"),
                      ("duration_ms","INTEGER"),
                      ("records_total","INTEGER NOT NULL DEFAULT 0"),
                      ("source_summary_json","TEXT")):
        if name not in cols:
            db.execute(f"ALTER TABLE sync_runs ADD COLUMN {name} {typ}")
    # Seed only the actual, documented standard API fields. Existing user mappings win.
    from data_hub.mapping import FIELD_MAPPINGS
    now=utc_now()
    for provider, fields in FIELD_MAPPINGS.items():
        for canonical, source in fields.items():
            db.execute("""INSERT OR IGNORE INTO data_hub_mappings
                  (provider,entity_type,canonical_field,source_field,value_type,enabled,updated_at)
                  VALUES (?,'lead',?,?, 'text',1,?)""",
                  (provider,canonical,source,now))


def list_records(db, *, source=None, quality=None, search=None, limit=200):
    sql="SELECT * FROM data_hub_records WHERE 1=1"
    args=[]
    if source in ("salesforce","bitrix24"):
        sql+=" AND source=?"; args.append(source)
    if quality == "issues":
        sql+=" AND quality_flags_json <> '[]'"
    elif quality == "clean":
        sql+=" AND quality_flags_json = '[]'"
    if search:
        sql+=" AND (name LIKE ? OR email LIKE ? OR company LIKE ? OR external_id LIKE ?)"
        q=f"%{search}%"; args += [q,q,q,q]
    sql+=" ORDER BY display_order ASC, updated_at DESC LIMIT ?"; args.append(max(1,min(int(limit),500)))
    rows=db.execute(sql,args).fetchall()
    out=[]
    for row in rows:
        item=dict(row)
        try:item["quality_flags"]=json.loads(item.get("quality_flags_json") or "[]")
        except Exception:item["quality_flags"]=[]
        out.append(item)
    return out


def get_record(db, record_id):
    row=db.execute("SELECT * FROM data_hub_records WHERE id=?",(record_id,)).fetchone()
    if not row:return None
    item=dict(row)
    try:item["quality_flags"]=json.loads(item.get("quality_flags_json") or "[]")
    except Exception:item["quality_flags"]=[]
    try:item["raw_data"]=json.loads(item.get("raw_data_json") or "{}")
    except Exception:item["raw_data"]={}
    return item


def get_mappings(db, provider=None):
    sql="SELECT * FROM data_hub_mappings"
    args=[]
    if provider:
        sql+=" WHERE provider=?";args.append(provider)
    return [dict(r) for r in db.execute(sql+" ORDER BY provider,canonical_field",args).fetchall()]


def update_mapping(db, provider, canonical_field, source_field, value_type, enabled):
    now=utc_now()
    db.execute("""INSERT INTO data_hub_mappings
      (provider,entity_type,canonical_field,source_field,value_type,enabled,updated_at)
      VALUES (?,'lead',?,?,?,?,?)
      ON CONFLICT(provider,entity_type,canonical_field) DO UPDATE SET
      source_field=excluded.source_field,value_type=excluded.value_type,
      enabled=excluded.enabled,updated_at=excluded.updated_at""",
      (provider,canonical_field,source_field,value_type,int(enabled),now))


def find_duplicates(db):
    records=list_records(db,limit=500)
    decisions={}
    for d in db.execute("SELECT record_a,record_b,decision FROM data_hub_match_decisions").fetchall():
        decisions[frozenset((d["record_a"],d["record_b"]))]=d["decision"]
    matches=[]
    for i,a in enumerate(records):
        for b in records[i+1:]:
            if a["source"]==b["source"]: continue
            reasons=[]; score=0
            ae=(a.get("email") or "").casefold(); be=(b.get("email") or "").casefold()
            if ae and be and ae==be: reasons.append("E-mail normalizado idêntico");score+=60
            ap="".join(c for c in (a.get("phone") or a.get("mobile_phone") or "") if c.isdigit())
            bp="".join(c for c in (b.get("phone") or b.get("mobile_phone") or "") if c.isdigit())
            if ap and bp and ap==bp: reasons.append("Telefone normalizado idêntico");score+=45
            an=(a.get("name") or "").casefold().strip();bn=(b.get("name") or "").casefold().strip()
            if an and bn:
                ratio=SequenceMatcher(None,an,bn).ratio()
                if an==bn: reasons.append("Nome idêntico");score+=25
                elif ratio>=0.88: reasons.append(f"Nome muito semelhante ({ratio:.0%})");score+=18
            ac=(a.get("company") or "").casefold().strip();bc=(b.get("company") or "").casefold().strip()
            if ac and bc:
                ratio_company=SequenceMatcher(None,ac,bc).ratio()
                if ac==bc: reasons.append("Empresa idêntica");score+=15
                elif ratio_company>=0.90: reasons.append(f"Empresa muito semelhante ({ratio_company:.0%})");score+=10
            if score>=25:
                key=frozenset((a["id"],b["id"]))
                matches.append({"record_a":a,"record_b":b,"score":min(score,100),
                  "classification":"alta" if score>=70 else "média" if score>=40 else "baixa",
                  "reasons":reasons,"decision":decisions.get(key)})
    return sorted(matches,key=lambda x:x["score"],reverse=True)


def compare_sources(db):
    sf={r["external_id"]:r for r in list_records(db,source="salesforce",limit=500)}
    bx=list_records(db,source="bitrix24",limit=500)
    duplicate_pairs=find_duplicates(db)
    active_pairs=[p for p in duplicate_pairs if p.get("decision") != "dismissed"]
    paired_a={p["record_a"]["id"] for p in active_pairs}
    paired_b={p["record_b"]["id"] for p in active_pairs}
    return {"salesforce_only":[r for r in sf.values() if r["id"] not in paired_a],
            "bitrix24_only":[r for r in bx if r["id"] not in paired_b],
            "possible_matches":duplicate_pairs}


def save_match_decision(db, a, b, decision, actor, reason=None):
    if a==b or decision not in ("confirmed","dismissed"):
        raise ValueError("Decisão de correspondência inválida.")
    left,right=sorted((a,b))
    db.execute("""INSERT INTO data_hub_match_decisions
      (record_a,record_b,decision,reason,actor,created_at) VALUES (?,?,?,?,?,?)
      ON CONFLICT(record_a,record_b) DO UPDATE SET decision=excluded.decision,
      reason=excluded.reason,actor=excluded.actor,created_at=excluded.created_at""",
      (left,right,decision,reason,actor,utc_now()))
