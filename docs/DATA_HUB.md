# Data Hub — Fase 2

## Escopo entregue

- Entidade Lead operacional; o armazenamento suporta `entity_type` e a tabela de mapeamentos já é segmentada por entidade.
- Contratos declarativos preparados para Contact, Company e Opportunity em `data_hub/mapping.py`. Não há importadores dessas entidades nesta fase.
- Identidade interna UUID estável e chave externa única `(source, entity_type, external_id)`.
- `raw_data_json` preserva o payload recebido; campos canônicos são armazenados em colunas próprias.
- Importação manual; nenhuma rotina agenda sincronização ou executa escrita nos CRMs.
- Histórico de execução, resumo por conector, duração e erros sem credenciais.
- Mapeamentos de Lead por CRM persistidos em `data_hub_mappings`; mapeamentos padrão correspondem aos campos efetivamente selecionados pelos conectores.
- Qualidade: nome/empresa/e-mail/telefone ausentes, e-mail/telefone inválidos, status ausente ou não mapeado e timestamps inválidos.
- Deduplicação assistida entre origens, com score heurístico explicável. Decisões confirmadas/descartadas são persistidas e auditadas.
- Comparador apresenta pares candidatos e registros sem par; divergências são exibidas lado a lado.
- Detalhe mostra campos canônicos, payload original, qualidade, execução da última importação e pares relacionados.

## Mapeamentos reais de Lead

### Salesforce — objeto Lead

`Id`, `FirstName`, `LastName`, `Name`, `Title`, `Company`, `Email`, `Phone`, `MobilePhone`, `Website`, `Industry`, `Rating`, `OwnerId`, `City`, `State`, `Country`, `PostalCode`, `Description`, `Status`, `LeadSource`, `IsConverted`, `ConvertedDate`, `CreatedDate`, `LastModifiedDate`.

### Bitrix24 — método crm.lead.list

`ID`, `TITLE`, `NAME`, `LAST_NAME`, `SECOND_NAME`, `POST`, `COMPANY_TITLE`, `EMAIL`, `PHONE`, `WEB`, `ASSIGNED_BY_ID`, `ADDRESS_CITY`, `ADDRESS_REGION`, `ADDRESS_COUNTRY`, `ADDRESS_POSTAL_CODE`, `COMMENTS`, `STATUS_ID`, `STATUS_SEMANTIC_ID`, `SOURCE_DESCRIPTION`, `DATE_CREATE`, `DATE_MODIFY`.

Não se presume equivalência para campos sem correspondência explícita. Por exemplo, `COMPANY_TITLE` é o texto do nome da empresa no Lead Bitrix24, não um ID de Company; `COMPANY` no Salesforce também é texto no Lead. Campos ausentes ficam nulos e os alertas de qualidade são mantidos.

## Score de duplicidade

O score é uma heurística determinística, não uma probabilidade. Correspondência exata de e-mail soma 60; telefone 45; nome exato 25 ou muito semelhante 18; empresa exata 15 ou muito semelhante 10. O total é limitado a 100. A lista mostra os motivos. Nada é apagado ou mesclado automaticamente.

## Migrações

A inicialização cria tabelas novas e adiciona colunas faltantes com `ALTER TABLE`. Não apaga tabelas, não recria IDs e não substitui os registros existentes. O índice único existente por CRM/tipo/ID externo continua protegendo a idempotência.

## Limitações conscientes

- A importação atual é de Leads, limitada a 100 por conector por execução.
- Comparação e deduplicação trabalham com até 500 registros por consulta de painel; ampliar paginação/volume exige evolução posterior.
- Mapeamento de campos customizados depende de o campo estar presente no payload retornado pelo conector. O campo não é adicionado automaticamente à consulta SOQL/seleção Bitrix.
- Contatos, empresas e oportunidades têm contratos canônicos preparados, mas não são importados nesta fase.
- Testes reais nas contas conectadas precisam ser executados no ambiente de deploy com credenciais válidas e janela controlada; a suíte local usa mocks e não toca contas reais.
