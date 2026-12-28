import re
from datetime import datetime, timezone


class DataHubValidationError(ValueError):
    """Registro de origem que não pode ser convertido em Lead canônico."""


# Os mapeamentos são explícitos. Valores desconhecidos são preservados em minúsculas
# para não descartar informação nem presumir equivalências entre os CRMs.
STATUS_MAP = {
    "salesforce": {
        "new": "new",
        "working": "working",
        "nurturing": "nurturing",
        "qualified": "qualified",
        "unqualified": "unqualified",
    },
    "bitrix24": {
        "new": "new",
        "in_process": "in_progress",
        "processed": "processed",
        "converted": "converted",
        "junk": "unqualified",
    },
}


def clean_text(value):
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return None
    text = str(value).strip()
    return text or None


def normalize_email(value):
    text = clean_text(value)
    return text.lower() if text else None


def normalize_phone(value):
    text = clean_text(value)
    if not text:
        return None
    digits = re.sub(r"\D", "", text)
    return digits or None


def normalize_datetime(value):
    text = clean_text(value)
    if not text:
        return None
    candidate = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
        if parsed.tzinfo is not None:
            return parsed.astimezone(timezone.utc).isoformat()
        return parsed.isoformat()
    except ValueError:
        # Preserva o valor original quando o formato da origem não é ISO reconhecido.
        return text


def _bitrix_multifield_value(value):
    """Extrai o primeiro valor de EMAIL/PHONE do formato multifield do Bitrix24."""
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                found = clean_text(item.get("VALUE"))
                if found:
                    return found
            else:
                found = clean_text(item)
                if found:
                    return found
    if isinstance(value, dict):
        return clean_text(value.get("VALUE"))
    return clean_text(value)


def normalize_lead(provider, record):
    provider = clean_text(provider)
    if provider not in {"salesforce", "bitrix24"}:
        raise DataHubValidationError("Origem de Lead não reconhecida.")
    if not isinstance(record, dict):
        raise DataHubValidationError("A API retornou um Lead em formato inválido.")

    if provider == "salesforce":
        external_id = clean_text(record.get("Id"))
        name = clean_text(record.get("Name"))
        title = None
        email = record.get("Email")
        phone = record.get("Phone")
        company = record.get("Company")
        source_status = clean_text(record.get("Status"))
        source_detail = clean_text(record.get("LeadSource"))
        source_created_at = record.get("CreatedDate")
        source_updated_at = record.get("LastModifiedDate")
    else:
        external_id = clean_text(record.get("ID"))
        first_name = clean_text(record.get("NAME"))
        last_name = clean_text(record.get("LAST_NAME"))
        name = " ".join(part for part in (first_name, last_name) if part) or None
        title = clean_text(record.get("TITLE"))
        email = _bitrix_multifield_value(record.get("EMAIL"))
        phone = _bitrix_multifield_value(record.get("PHONE"))
        company = record.get("COMPANY_TITLE")
        source_status = clean_text(record.get("STATUS_ID"))
        source_detail = clean_text(record.get("SOURCE_ID"))
        source_created_at = record.get("DATE_CREATE")
        source_updated_at = record.get("DATE_MODIFY")

    if not external_id:
        raise DataHubValidationError("Lead sem identificador externo; registro ignorado.")

    status_key = (source_status or "").strip().lower()
    normalized_status = STATUS_MAP[provider].get(status_key, status_key or None)

    return {
        "entity_type": "lead",
        "source": provider,
        "external_id": external_id,
        "title": clean_text(title),
        "name": clean_text(name),
        "email": normalize_email(email),
        "phone": normalize_phone(phone),
        "company": clean_text(company),
        "status": normalized_status,
        "source_status": source_status,
        "source_detail": clean_text(source_detail),
        "source_created_at": normalize_datetime(source_created_at),
        "source_updated_at": normalize_datetime(source_updated_at),
        "raw_data": record,
    }
