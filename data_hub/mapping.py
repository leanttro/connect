"""Mapeamentos explícitos dos campos de origem para o modelo canônico do Data Hub.

Os nomes abaixo são campos padrão das APIs. Campos personalizados de cada conta
poderão ser adicionados depois, sem alterar o contrato interno.
"""

FIELD_MAPPINGS = {
    "salesforce": {
        "external_id": "Id",
        "first_name": "FirstName",
        "middle_name": None,
        "last_name": "LastName",
        "full_name": "Name",
        "title": None,
        "job_title": "Title",
        "company": "Company",
        "email": "Email",
        "phone": "Phone",
        "mobile_phone": "MobilePhone",
        "website": "Website",
        "industry": "Industry",
        "rating": "Rating",
        "owner_external_id": "OwnerId",
        "city": "City",
        "state": "State",
        "country": "Country",
        "postal_code": "PostalCode",
        "description": "Description",
        "source_detail": "LeadSource",
        "source_status": "Status",
        "source_status_semantic": None,
        "source_created_at": "CreatedDate",
        "source_updated_at": "LastModifiedDate",
        "is_converted": "IsConverted",
        "converted_at": "ConvertedDate",
    },
    "bitrix24": {
        "external_id": "ID",
        "first_name": "NAME",
        "middle_name": "SECOND_NAME",
        "last_name": "LAST_NAME",
        "full_name": None,
        "title": "TITLE",
        "job_title": "POST",
        "company": "COMPANY_TITLE",
        "email": "EMAIL",
        "phone": "PHONE",
        "mobile_phone": None,
        "website": "WEB",
        "industry": None,
        "rating": None,
        "owner_external_id": "ASSIGNED_BY_ID",
        "city": "ADDRESS_CITY",
        "state": "ADDRESS_REGION",
        "country": "ADDRESS_COUNTRY",
        "postal_code": "ADDRESS_POSTAL_CODE",
        "description": "COMMENTS",
        "source_detail": "SOURCE_DESCRIPTION",
        "source_status": "STATUS_ID",
        "source_status_semantic": "STATUS_SEMANTIC_ID",
        "source_created_at": "DATE_CREATE",
        "source_updated_at": "DATE_MODIFY",
        "is_converted": None,
        "converted_at": None,
    },
}


def mapping_for(provider: str) -> dict:
    """Retorna uma cópia do mapeamento para evitar mutações acidentais."""
    if provider not in FIELD_MAPPINGS:
        raise ValueError(f"Provedor sem mapeamento: {provider}")
    return dict(FIELD_MAPPINGS[provider])


# Contratos canônicos preparados para as próximas entidades. Os conectores atuais
# importam Leads; estes campos não afirmam equivalência automática entre CRMs.
CANONICAL_ENTITY_FIELDS = {
    "lead": tuple(FIELD_MAPPINGS["salesforce"].keys()),
    "contact": (
        "external_id", "first_name", "middle_name", "last_name", "name",
        "email", "phone", "mobile_phone", "company_external_id",
        "owner_external_id", "title", "department", "status",
        "source_created_at", "source_updated_at",
    ),
    "company": (
        "external_id", "name", "website", "industry", "phone",
        "city", "state", "country", "postal_code", "description",
        "owner_external_id", "source_created_at", "source_updated_at",
    ),
    "opportunity": (
        "external_id", "name", "amount", "currency", "stage",
        "status", "probability", "close_date", "company_external_id",
        "owner_external_id", "source_created_at", "source_updated_at",
    ),
}
