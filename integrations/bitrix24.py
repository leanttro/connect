import os

import httpx


class Bitrix24Error(Exception):
    """Erro controlado de comunicação com o Bitrix24."""


class Bitrix24Client:
    PAGE_SIZE = 50
    LEAD_FIELDS = [
        "ID", "TITLE", "NAME", "LAST_NAME", "SECOND_NAME", "POST",
        "COMPANY_TITLE", "EMAIL", "PHONE", "WEB", "ASSIGNED_BY_ID",
        "ADDRESS_CITY", "ADDRESS_REGION", "ADDRESS_COUNTRY", "ADDRESS_POSTAL_CODE",
        "COMMENTS", "STATUS_ID", "STATUS_SEMANTIC_ID", "SOURCE_ID", "SOURCE_DESCRIPTION", "DATE_CREATE", "DATE_MODIFY",
    ]

    def __init__(self):
        self.webhook_url = os.getenv("BITRIX24_WEBHOOK_URL", "").strip().rstrip("/")
        if not self.webhook_url:
            raise Bitrix24Error("Variável BITRIX24_WEBHOOK_URL não configurada.")
        if not self.webhook_url.startswith("https://"):
            raise Bitrix24Error("BITRIX24_WEBHOOK_URL precisa começar com https://")

    def call(self, method: str, payload: dict | None = None):
        url = f"{self.webhook_url}/{method}.json"
        try:
            response = httpx.post(url, json=payload or {}, timeout=25.0)
        except httpx.HTTPError as exc:
            raise Bitrix24Error(
                f"Não foi possível acessar o Bitrix24: {exc.__class__.__name__}"
            ) from exc

        if response.is_error:
            raise Bitrix24Error(f"Bitrix24 HTTP {response.status_code}.")

        try:
            data = response.json()
        except ValueError as exc:
            raise Bitrix24Error("O Bitrix24 retornou uma resposta inválida.") from exc

        if not isinstance(data, dict):
            raise Bitrix24Error("O Bitrix24 retornou uma estrutura inesperada.")
        if "error" in data:
            description = data.get("error_description") or data.get("error")
            raise Bitrix24Error(f"Bitrix24: {description}")

        return data

    def list_leads(self, limit: int = 5):
        """Lista até `limit` Leads, percorrendo as páginas retornadas pela API."""
        limit = max(1, min(int(limit), 500))
        records = []
        start = 0
        total = None

        while len(records) < limit:
            data = self.call(
                "crm.lead.list",
                {
                    "order": {"ID": "DESC"},
                    "select": self.LEAD_FIELDS,
                    "start": start,
                },
            )
            page_records = data.get("result", [])
            if not isinstance(page_records, list):
                raise Bitrix24Error("O Bitrix24 retornou a lista de Leads em formato inválido.")

            if total is None:
                total = data.get("total", len(page_records))
            remaining = limit - len(records)
            records.extend(page_records[:remaining])

            next_start = data.get("next")
            if next_start is None or not page_records:
                break
            start = int(next_start)

        return {"result": records, "total": total if total is not None else len(records)}


    def create_lead(self, fields: dict):
        """Cria um Lead por crm.lead.add e retorna o ID confirmado pelo Bitrix24."""
        data = self.call("crm.lead.add", {"fields": fields, "params": {"REGISTER_SONET_EVENT": "N"}})
        lead_id = data.get("result")
        if not lead_id:
            raise Bitrix24Error("Bitrix24 não confirmou a criação do Lead.")
        return str(lead_id)

    def get_lead(self, lead_id: str):
        """Recupera um Lead específico para importação direcionada no Data Hub."""
        data = self.call("crm.lead.get", {"id": str(lead_id)})
        record = data.get("result")
        if not isinstance(record, dict):
            raise Bitrix24Error("Bitrix24 não retornou o Lead solicitado.")
        return record

    def update_lead(self, lead_id: str, fields: dict):
        """Atualiza um Lead existente usando crm.lead.update."""
        data=self.call("crm.lead.update", {"id": str(lead_id), "fields": fields, "params": {"REGISTER_SONET_EVENT": "N"}})
        if data.get("result") is False:
            raise Bitrix24Error("Bitrix24 não confirmou a atualização do Lead.")
        return True

    def delete_lead(self, lead_id: str):
        """Exclui um Lead no Bitrix24 usando crm.lead.delete."""
        data=self.call("crm.lead.delete", {"id": str(lead_id)})
        if data.get("result") is False:
            raise Bitrix24Error("Bitrix24 não confirmou a exclusão do Lead.")
        return True
