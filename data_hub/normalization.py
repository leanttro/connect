import re
from datetime import date, datetime, time, timezone

from data_hub.mapping import mapping_for


class DataHubValidationError(ValueError):
    """Registro de origem que não pode ser convertido em Lead canônico."""


# Status padrão conhecidos. Status customizados são preservados no campo
# source_status e recebem o estado canônico "other" até existir mapeamento.
STATUS_MAP = {
    "salesforce": {
        "new": "new",
        "open - not contacted": "new",
        "working": "in_progress",
        "working - contacted": "in_progress",
        "nurturing": "nurturing",
        "qualified": "qualified",
        "unqualified": "unqualified",
        "closed - converted": "converted",
        "closed - not converted": "closed_unconverted",
    },
    "bitrix24": {
        "new": "new",
        "in_process": "in_progress",
        "processed": "processed",
        "converted": "converted",
        "junk": "unqualified",
    },
}

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def clean_text(value):
    if value is None or isinstance(value, (dict, list, tuple)):
        return None
    text = " ".join(str(value).strip().split())
    return text or None


def _mapped_value(record, field_map, canonical_name):
    source_field = field_map.get(canonical_name)
    return record.get(source_field) if source_field else None


def _multifield_values(value):
    """Extrai os valores do formato multifield do Bitrix preservando a ordem da API."""
    if isinstance(value, list):
        values = []
        for item in value:
            candidate = clean_text(item.get("VALUE")) if isinstance(item, dict) else clean_text(item)
            if candidate:
                values.append(candidate)
        return values
    if isinstance(value, dict):
        found = clean_text(value.get("VALUE"))
        return [found] if found else []
    found = clean_text(value)
    return [found] if found else []


def _first_multifield(value):
    values = _multifield_values(value)
    return values[0] if values else None


def normalize_email(value):
    text = clean_text(value)
    if not text:
        return None, False
    normalized = text.casefold()
    if not EMAIL_RE.fullmatch(normalized):
        return None, True
    return normalized, False


def normalize_phone(value):
    text = clean_text(value)
    if not text:
        return None, False
    digits = re.sub(r"\D", "", text)
    # Não inventa DDI/DDD. Apenas padroniza dígitos e valida tamanho plausível.
    if not 7 <= len(digits) <= 15:
        return None, True
    return digits, False


def normalize_datetime(value):
    text = clean_text(value)
    if not text:
        return None, False
    candidate = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        try:
            parsed_date = date.fromisoformat(candidate)
            parsed = datetime.combine(parsed_date, time.min)
        except ValueError:
            return None, True
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(), False


def normalize_boolean(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    normalized = str(value).strip().casefold()
    if normalized in {"true", "1", "y", "yes", "sim"}:
        return True
    if normalized in {"false", "0", "n", "no", "não", "nao"}:
        return False
    return None


def normalize_lead(provider, record, mapping_override=None):
    provider = clean_text(provider)
    if provider not in {"salesforce", "bitrix24"}:
        raise DataHubValidationError("Origem de Lead não reconhecida.")
    if not isinstance(record, dict):
        raise DataHubValidationError("A API retornou um Lead em formato inválido.")

    fields = mapping_for(provider)
    if mapping_override:
        fields.update({k: v for k, v in mapping_override.items() if k in fields})
    external_id = clean_text(_mapped_value(record, fields, "external_id"))
    if not external_id:
        raise DataHubValidationError("Lead sem identificador externo; registro ignorado.")

    first_name = clean_text(_mapped_value(record, fields, "first_name"))
    middle_name = clean_text(_mapped_value(record, fields, "middle_name"))
    last_name = clean_text(_mapped_value(record, fields, "last_name"))
    full_name = clean_text(_mapped_value(record, fields, "full_name"))
    name = full_name or " ".join(part for part in (first_name, middle_name, last_name) if part) or None

    raw_email = _first_multifield(_mapped_value(record, fields, "email")) if provider == "bitrix24" else _mapped_value(record, fields, "email")
    raw_phone = _first_multifield(_mapped_value(record, fields, "phone")) if provider == "bitrix24" else _mapped_value(record, fields, "phone")
    raw_mobile = _mapped_value(record, fields, "mobile_phone")
    raw_website = _first_multifield(_mapped_value(record, fields, "website")) if provider == "bitrix24" else _mapped_value(record, fields, "website")

    email, invalid_email = normalize_email(raw_email)
    phone, invalid_phone = normalize_phone(raw_phone)
    mobile_phone, invalid_mobile = normalize_phone(raw_mobile)
    created_at, invalid_created = normalize_datetime(_mapped_value(record, fields, "source_created_at"))
    updated_at, invalid_updated = normalize_datetime(_mapped_value(record, fields, "source_updated_at"))
    converted_at, invalid_converted = normalize_datetime(_mapped_value(record, fields, "converted_at"))

    source_status = clean_text(_mapped_value(record, fields, "source_status"))
    source_status_semantic = clean_text(_mapped_value(record, fields, "source_status_semantic"))
    status_key = (source_status or "").strip().casefold()
    canonical_status = STATUS_MAP[provider].get(status_key)
    if not canonical_status and provider == "bitrix24":
        semantic_map = {"P": "in_progress", "S": "successful", "F": "unsuccessful"}
        canonical_status = semantic_map.get((source_status_semantic or "").upper())
    if not canonical_status:
        canonical_status = "other" if status_key else None

    is_converted = normalize_boolean(_mapped_value(record, fields, "is_converted"))
    if provider == "bitrix24" and canonical_status == "converted":
        is_converted = True

    title = clean_text(_mapped_value(record, fields, "title"))
    company = clean_text(_mapped_value(record, fields, "company"))
    job_title = clean_text(_mapped_value(record, fields, "job_title"))
    source_detail = clean_text(_mapped_value(record, fields, "source_detail"))

    quality_flags = []
    if not name:
        quality_flags.append("missing_name")
    if not company:
        quality_flags.append("missing_company")
    if not email:
        quality_flags.append("missing_email")
    if invalid_email:
        quality_flags.append("invalid_email")
    if not phone and not mobile_phone:
        quality_flags.append("missing_phone")
    if invalid_phone or invalid_mobile:
        quality_flags.append("invalid_phone")
    if not source_status:
        quality_flags.append("missing_status")
    elif canonical_status == "other":
        quality_flags.append("unmapped_status")
    if invalid_created:
        quality_flags.append("invalid_created_at")
    if invalid_updated:
        quality_flags.append("invalid_updated_at")
    if invalid_converted:
        quality_flags.append("invalid_converted_at")

    quality_flags = sorted(set(quality_flags))
    quality_score = max(0, 100 - (10 * len(quality_flags)))

    return {
        "entity_type": "lead",
        "source": provider,
        "external_id": external_id,
        "title": title,
        "name": name,
        "first_name": first_name,
        "middle_name": middle_name,
        "last_name": last_name,
        "job_title": job_title,
        "email": email,
        "phone": phone,
        "mobile_phone": mobile_phone,
        "company": company,
        "website": clean_text(raw_website),
        "industry": clean_text(_mapped_value(record, fields, "industry")),
        "rating": clean_text(_mapped_value(record, fields, "rating")),
        "owner_external_id": clean_text(_mapped_value(record, fields, "owner_external_id")),
        "city": clean_text(_mapped_value(record, fields, "city")),
        "state": clean_text(_mapped_value(record, fields, "state")),
        "country": clean_text(_mapped_value(record, fields, "country")),
        "postal_code": clean_text(_mapped_value(record, fields, "postal_code")),
        "description": clean_text(_mapped_value(record, fields, "description")),
        "status": canonical_status,
        "source_status": source_status,
        "source_status_semantic": source_status_semantic,
        "source_detail": source_detail,
        "is_converted": is_converted,
        "converted_at": converted_at,
        "source_created_at": created_at,
        "source_updated_at": updated_at,
        "quality_flags": quality_flags,
        "quality_score": quality_score,
        "raw_data": record,
    }
