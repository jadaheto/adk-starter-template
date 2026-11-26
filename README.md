# ADK Starter Template

Plantilla base para los agentes Google ADK de la Fábrica de Software CUN:
agentes que reciben un ticket de Zoho Desk por Pub/Sub, lo clasifican, ejecutan
un flujo de pasos y responden el ticket.

Trae lo mínimo para la primera prueba de punta a punta: el agente de ejemplo
(`agents/agente_ejemplo/`) **recibe el ticket**, lo deja normalizado en el
**contexto de la sesión** (`state["ticket_context"]`) y **responde el ticket**
con un comentario interno y una plantilla HTML de ejemplo (con firma
institucional y encuesta).

Flujo de la plantilla:

1. **Ingesta**: normaliza el ticket en `state["ticket_context"]`.
2. **Router** (LLM): ejecuta el flujo que aplica y escribe su
   **interpretación de la solicitud** en `state["interpretacion_solicitud"]`.
3. **Cierre**: **siempre** envía la plantilla HTML al estudiante y deja un
   **comentario interno con la interpretación**. Solo si el envío falla llama
   `marcar_para_revision` (nota interna con el error). Nunca reasigna el ticket.

## Arquitectura

```
agents/agente_ejemplo/
├── agent.py                 root_agent
├── orchestrator.py          PipelineGuard → [ingesta, router, cierre]
├── pipeline/                etapas comunes a todo ticket
│   ├── ingesta.py           normaliza el ticket → state["ticket_context"] + lock de idempotencia
│   ├── router.py            LLM: ejecuta el flujo (AgentTool) + interpretación de la solicitud
│   ├── cierre.py            plantilla HTML + comentario con la interpretación (+ revisión si falla)
│   └── prompts/router.md
├── flows/                   un paquete por tipo de solicitud
│   ├── __init__.py          registro FLOW_BUILDERS
│   └── consulta_estudiante/ EJEMPLO
│       ├── flow.py          orden de los pasos
│       ├── keys.py          claves de state del flujo
│       ├── steps/           validar_ticket.py (gate), redactar_respuesta.py (LLM)
│       └── prompts/         redactar_respuesta.md
├── tools/                   tools de Zoho Desk (siempre presentes)
│   ├── zoho_actions.py      comentar, responder, reasignar, cerrar (MCP)
│   │                        + build_watermark_html() y _build_survey_template()
│   ├── zoho_attachments.py  token del webhook + adjuntos (REST)
│   └── zoho_tools.py        estado de la integración MCP y orgId
├── services/                clientes HTTP de APIs externas (vacío: se agregan por proyecto)
├── schemas/                 modelos Pydantic (ticket, resultado de flujo)
├── core/                    deps, settings, state, guards, gates, pipeline_guard,
│                            idempotency, pii, http, prompts, templates, integrations/mcp
└── templates/               HTML de respuesta (respuesta_estudiante.html)
```

Reglas, regla de dependencias y guías paso a paso: **[AGENTS.md](AGENTS.md)**.
Por qué esta estructura: **[docs/adr/0001-arquitectura-por-flujos.md](docs/adr/0001-arquitectura-por-flujos.md)**.

## Responder un ticket desde cualquier flujo

El flujo solo deja en el state un `ResultadoFlujo` (`plantilla`, `mensaje`,
`cerrar_ticket`); si no lo deja, el cierre usa `RESPUESTA_POR_DEFECTO`.
`pipeline/cierre.py` hace el resto con `tools/zoho_actions.py`:

| Método | Qué hace |
|---|---|
| `comentar_ticket(...)` | comentario (interno por defecto) sin mover el ticket |
| `responder_ticket_y_correo(...)` | respuesta en el hilo + correo al estudiante. Remitente: buzón del departamento del ticket o, si no tiene, `ZOHO_REPLY_FROM_EMAIL` |
| `cerrar_ticket(...)` | pasa el ticket a `Closed` |
| `comentar_y_reasignar(...)` / `reasignar_ticket_a_departamento` (tool LLM) | comentario + traslado a `ZOHO_ESCALATION_DEPARTMENT_ID`. **La base no lo usa**: cada agente decide cuándo escalar |
| `build_watermark_html()` | firma institucional → `{{ watermark_html }}` en la plantilla |
| `_build_survey_template()` | botón de encuesta → `{{ survey_html }}` (vacío si `SURVEY_URL` no es http/https) |

## Crear un agente nuevo desde la plantilla

1. En GitHub: **Use this template → Create a new repository**.
2. Renombra la carpeta `agents/agente_ejemplo/` al nombre del agente
   (snake_case) y actualiza:
   - `ROOT_AGENT_NAME` en `orchestrator.py` (igual al nombre de la carpeta),
   - `known-first-party` en `pyproject.toml`,
   - los imports `agente_ejemplo` en `tests/`,
   - `IMAGE_NAME` en `.github/workflows/deploy.yml`.

   La colección de idempotencia en Firestore toma el nombre de la carpeta
   (`<agente>_idempotency`), no hay que configurarla.
3. Reemplaza el flujo de ejemplo `flows/consulta_estudiante/` por los flujos reales.
4. Ajusta el mapeo de campos `cf_*` en `pipeline/ingesta.py → normalizar_ticket`.
5. Configura las Variables de `.env.example` en los environments `develop` y `main` de GitHub.

## Desarrollo local

```bash
python -m venv .venv
```

```bash
pip install -r requirements.txt -r requirements-dev.txt
```

```bash
cp .env.example .env
```

```bash
pytest
```

```bash
cd agents && adk web .
```

En la Dev UI selecciona el agente y pega el contenido de
`examples/ticket_ejemplo.json` como mensaje. En la pestaña **State** verás
`ticket_context`, `solicitante`, `resultado_flujo` y `cierre`. Con Docker:
`docker compose up --build adk-dev`.

## Interruptor de escrituras

`ZOHO_WRITE_ENABLED` (default `false`): sin `true` ninguna acción escribe en
Zoho (comentar, responder, reasignar, cerrar); se registran en el log y el
cierre reporta `skipped`. Enciéndela cuando la prueba en local se vea bien.

En el log lo verás así (las tools de Zoho sí se llaman, pero no escriben):

```
PIPELINE_RESPUESTA_SKIPPED  ticket_id=... motivo=ZOHO_WRITE_ENABLED
PIPELINE_COMENTARIO_SKIPPED ticket_id=... motivo=ZOHO_WRITE_ENABLED
```

Con `ZOHO_WRITE_ENABLED=true`, un envío exitoso de la plantilla se ve así:

```
PIPELINE_RESPUESTA_START     ticket_id=... to=<correo estudiante> dept=...
PIPELINE_RESPUESTA_REMITENTE ticket_id=... from=<buzón> origen=departamento|ZOHO_REPLY_FROM_EMAIL
PIPELINE_RESPUESTA_END       ticket_id=... status=ok from=... to=...
```

Si el departamento no aporta buzón, `PIPELINE_RESPUESTA_BUZON` muestra la
respuesta de Zoho (enmascarada) y se usa `ZOHO_REPLY_FROM_EMAIL`. Sin ninguno
de los dos aparece `PIPELINE_RESPUESTA_SIN_REMITENTE` y no se envía nada.

La idempotencia (Firestore) queda **apagada en local**: solo se activa con
`IDEMPOTENCY_ENABLED=true`, que el deploy fija en Cloud Run. Así la prueba
local no necesita credenciales de Google.

## CI/CD

`.github/workflows/deploy.yml`: **security** (gitleaks, detect-secrets,
bandit, semgrep, pip-audit, NO-SQL, pins) → **tests** (cobertura ≥ 80 %) →
**deploy** a Cloud Run (`develop` → dev, `main` → prod; solo en push).
El deploy envía exactamente las variables de `.env.example`, más las de
idempotencia (`GOOGLE_CLOUD_PROJECT`, `IDEMPOTENCY_ENABLED`,
`FIRESTORE_DATABASE`), que van fijas en el workflow.
`scripts/check_env_vars.py` verifica que `env:` y `--set-env-vars` estén sincronizados.
