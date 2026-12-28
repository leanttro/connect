import os

import httpx


class Bitrix24Error(Exception):
    """Erro controlado de comunicação com o Bitrix24."""


class Bitrix24Client:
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

        if "error" in data:
            description = data.get("error_description") or data.get("error")
            raise Bitrix24Error(f"Bitrix24: {description}")

        return data

    def list_leads(self, limit: int = 5):
        limit = max(1, min(int(limit), 50))
        data = self.call(
            "crm.lead.list",
            {
                "order": {"ID": "DESC"},
                "select": ["ID", "TITLE", "NAME", "LAST_NAME", "COMPANY_TITLE"],
                "start": 0,
            },
        )
        data["result"] = data.get("result", [])[:limit]
        return data
