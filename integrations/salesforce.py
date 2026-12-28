import os
from urllib.parse import urlencode

import httpx


class SalesforceError(Exception):
    """Erro controlado de comunicação com a Salesforce."""


class SalesforceClient:
    def __init__(self):
        self.client_id = os.getenv("SALESFORCE_CLIENT_ID", "").strip()
        self.client_secret = os.getenv("SALESFORCE_CLIENT_SECRET", "").strip()
        self.instance_url = os.getenv("SALESFORCE_INSTANCE_URL", "").strip().rstrip("/")
        self.api_version = os.getenv("SALESFORCE_API_VERSION", "v68.0").strip()

        missing = [
            name for name, value in (
                ("SALESFORCE_CLIENT_ID", self.client_id),
                ("SALESFORCE_CLIENT_SECRET", self.client_secret),
                ("SALESFORCE_INSTANCE_URL", self.instance_url),
            ) if not value
        ]
        if missing:
            raise SalesforceError(
                "Variáveis Salesforce ausentes: " + ", ".join(missing)
            )

        if not self.instance_url.startswith("https://"):
            raise SalesforceError("SALESFORCE_INSTANCE_URL precisa começar com https://")

        if not self.api_version.startswith("v"):
            self.api_version = "v" + self.api_version

    def authenticate(self):
        token_url = f"{self.instance_url}/services/oauth2/token"
        data = {
            "grant_type": "client_credentials",
            "client_id": self.client_id,
            "client_secret": self.client_secret,
        }

        try:
            response = httpx.post(
                token_url,
                data=data,
                headers={"Accept": "application/json"},
                timeout=25.0,
            )
        except httpx.HTTPError as exc:
            raise SalesforceError(
                f"Não foi possível acessar o endpoint OAuth da Salesforce: {exc.__class__.__name__}"
            ) from exc

        if response.is_error:
            # Não devolver corpo bruto: pode conter informações sensíveis.
            try:
                payload = response.json()
                message = payload.get("error_description") or payload.get("error") or "Falha OAuth"
            except ValueError:
                message = "Falha OAuth (resposta HTTP não reconhecida)"
            raise SalesforceError(f"Salesforce OAuth HTTP {response.status_code}: {message}")

        try:
            payload = response.json()
        except ValueError as exc:
            raise SalesforceError("A Salesforce retornou uma resposta OAuth inválida.") from exc

        access_token = payload.get("access_token")
        returned_instance = (payload.get("instance_url") or self.instance_url).rstrip("/")
        if not access_token:
            raise SalesforceError("A Salesforce não retornou access_token.")

        return access_token, returned_instance

    def query(self, soql: str):
        access_token, instance_url = self.authenticate()
        query_url = f"{instance_url}/services/data/{self.api_version}/query/"
        try:
            response = httpx.get(
                query_url,
                params={"q": soql},
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
                timeout=25.0,
            )
        except httpx.HTTPError as exc:
            raise SalesforceError(
                f"Falha ao consultar a API Salesforce: {exc.__class__.__name__}"
            ) from exc

        if response.is_error:
            try:
                payload = response.json()
                if isinstance(payload, list) and payload:
                    message = payload[0].get("message", "Erro na consulta SOQL")
                else:
                    message = payload.get("message", "Erro na consulta SOQL")
            except (ValueError, AttributeError):
                message = "Erro na consulta SOQL"
            raise SalesforceError(f"Salesforce API HTTP {response.status_code}: {message}")

        try:
            return response.json()
        except ValueError as exc:
            raise SalesforceError("A Salesforce retornou JSON inválido na consulta.") from exc

    def get_recent_leads(self, limit: int = 5):
        limit = max(1, min(int(limit), 200))
        soql = (
            "SELECT Id, FirstName, LastName, Name, Title, Company, Email, Phone, MobilePhone, "
            "Website, Industry, Rating, OwnerId, City, State, Country, PostalCode, Description, "
            "Status, LeadSource, IsConverted, ConvertedDate, CreatedDate, LastModifiedDate "
            f"FROM Lead ORDER BY CreatedDate DESC LIMIT {limit}"
        )
        return self.query(soql)


    def create_lead(self, fields: dict):
        """Cria um Lead no Salesforce e retorna o ID externo confirmado pela API."""
        access_token, instance_url = self.authenticate()
        url = f"{instance_url}/services/data/{self.api_version}/sobjects/Lead/"
        try:
            response = httpx.post(url, json=fields, headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"}, timeout=25.0)
        except httpx.HTTPError as exc:
            raise SalesforceError(f"Falha ao criar Lead no Salesforce: {exc.__class__.__name__}") from exc
        if response.is_error:
            try:
                payload = response.json()
                detail = "; ".join(str(item.get("message", "Erro de validação")) for item in payload if isinstance(item, dict)) if isinstance(payload, list) else "Erro da API"
            except ValueError:
                detail = "Resposta de erro não reconhecida"
            raise SalesforceError(f"Salesforce API HTTP {response.status_code}: {detail[:350]}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise SalesforceError("Salesforce retornou confirmação inválida de criação.") from exc
        if not payload.get("success") or not payload.get("id"):
            raise SalesforceError("Salesforce não confirmou a criação do Lead.")
        return payload["id"]

    def get_lead(self, lead_id: str):
        """Recupera um Lead específico para importação direcionada no Data Hub."""
        access_token, instance_url = self.authenticate()
        url = f"{instance_url}/services/data/{self.api_version}/sobjects/Lead/{lead_id}"
        try:
            response = httpx.get(url, headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"}, timeout=25.0)
        except httpx.HTTPError as exc:
            raise SalesforceError(f"Falha ao consultar Lead Salesforce: {exc.__class__.__name__}") from exc
        if response.is_error:
            raise SalesforceError(f"Salesforce API HTTP {response.status_code} ao consultar Lead.")
        try:
            return response.json()
        except ValueError as exc:
            raise SalesforceError("Salesforce retornou Lead em formato inválido.") from exc

    def update_lead(self, lead_id: str, fields: dict):
        """Atualiza somente os campos enviados em um Lead existente."""
        access_token, instance_url = self.authenticate()
        url = f"{instance_url}/services/data/{self.api_version}/sobjects/Lead/{lead_id}"
        try:
            response = httpx.patch(url, json=fields, headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"}, timeout=25.0)
        except httpx.HTTPError as exc:
            raise SalesforceError(f"Falha ao atualizar Lead no Salesforce: {exc.__class__.__name__}") from exc
        if response.status_code not in (200, 204):
            try:
                payload=response.json()
                detail="; ".join(str(x.get("message", "Erro de validação")) for x in payload if isinstance(x,dict)) if isinstance(payload,list) else str(payload.get("message", "Erro da API"))
            except (ValueError, AttributeError): detail="Resposta de erro não reconhecida"
            raise SalesforceError(f"Salesforce API HTTP {response.status_code}: {detail[:350]}")
        return True

    def delete_lead(self, lead_id: str):
        """Exclui um Lead no Salesforce pela API REST."""
        access_token, instance_url = self.authenticate()
        url = f"{instance_url}/services/data/{self.api_version}/sobjects/Lead/{lead_id}"
        try:
            response = httpx.delete(url, headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"}, timeout=25.0)
        except httpx.HTTPError as exc:
            raise SalesforceError(f"Falha ao excluir Lead no Salesforce: {exc.__class__.__name__}") from exc
        if response.status_code not in (200, 204):
            raise SalesforceError(f"Salesforce API HTTP {response.status_code} ao excluir Lead.")
        return True
