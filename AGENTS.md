# AGENTS.md — Reglas del proyecto

Guía para personas y asistentes de IA que trabajen en un agente creado desde
esta plantilla. Léela antes de agregar código.

## Modelo de ejecución

Todo ticket sigue el mismo camino:

```
Pub/Sub ──▶ PipelineGuard (lock de idempotencia)
              └─ pipeline (SequentialAgent)
                   1. ingesta   Python  normaliza el ticket, reclama el lock
                   2. router    LLM     ejecuta el flujo que aplica (AgentTool) + interpretación de la solicitud
                   3. cierre    Python  SIEMPRE plantilla HTML + comentario con la interpretación;
                                        marcar_para_revision solo si el envío falla
```

Cada flujo (`flows/<flujo>/flow.py`) es un `SequentialAgent` de pasos. Un paso
es un **gate determinista** (`core.gates.PasoGate`) o un **LlmAgent**.

## Estructura de `agents/<agente>/`

| Carpeta / archivo | Qué va aquí | Qué NO va aquí |
|---|---|---|
| `agent.py` | `root_agent = build_root_agent()` | lógica |
| `orchestrator.py` | arma `PipelineGuard → [ingesta, router, cierre]` | pasos de un flujo |
| `pipeline/` | etapas comunes a todo ticket + `prompts/router.md` | lógica de un tipo de solicitud |
| `flows/<flujo>/flow.py` | orden de los pasos del flujo | implementación de pasos |
| `flows/<flujo>/steps/` | un archivo por paso | clientes HTTP |
| `flows/<flujo>/prompts/` | instrucciones `.md` de los LlmAgent del flujo | código |
| `flows/<flujo>/keys.py` | claves de state propias del flujo | claves globales (`core/state.py`) |
| `flows/<flujo>/tools.py` | tools usadas solo por este flujo (opcional) | tools compartidas |
| `tools/` | tools compartidas. Siempre: `zoho_actions.py` (comentar, responder, reasignar, cerrar, `build_watermark_html`, `_build_survey_template`), `zoho_attachments.py`, `zoho_tools.py` | lógica de un solo flujo |
| `services/` | un cliente HTTP por sistema externo | decisiones de negocio, `session.state` |
| `schemas/` | modelos Pydantic de APIs y contratos del state | lógica |
| `core/` | infraestructura transversal (deps, guards, gates, idempotencia, pii, http, MCP) | negocio |
| `templates/` | HTML de respuesta; marcadores `{{ mensaje }}`, `{{ numero_ticket }}`, `{{ survey_html }}`, `{{ watermark_html }}` | — |

## Regla de dependencias (la valida `tests/unit/test_arquitectura.py`)

```
pipeline / flows  ─▶  tools  ─▶  services  ─▶  schemas
        └──────────────┴──────────┴──────────▶  core
```

- `core` no importa `services`, `tools`, `flows`, `pipeline` ni `schemas`.
- `services` no importa `tools`, `flows` ni `pipeline`.
- `tools` no importa `flows` ni `pipeline`.
- Un flujo **no** importa otro flujo: lo compartido sube a `tools/` o `core/`.
- Imports **relativos** dentro del agente (`from ..core import ...`), así
  renombrar la carpeta del agente no rompe nada.

## Cómo agregar un flujo

1. Copia `flows/consulta_estudiante/` a `flows/<nuevo_flujo>/`.
2. En `flow.py`: cambia `name`, escribe una `description` clara (el router
   elige el flujo leyéndola) y ordena los pasos.
3. Implementa los pasos en `steps/`. El último paso debe dejar
   `state[resultado_flujo]` (`schemas.flujo.ResultadoFlujo`) o detener el
   flujo con `Veredicto.detiene(...)`.
4. Regístralo en `flows/__init__.py → FLOW_BUILDERS`.
5. Tests en `tests/unit/flows/<nuevo_flujo>/`.

## Cómo agregar un servicio externo

1. Schema de la respuesta en `schemas/<servicio>.py` (`extra="ignore"`).
2. Cliente en `services/<servicio>.py` usando `core.http.request_json`;
   credenciales por variables de entorno con `requerir_env`.
3. Si un LLM lo usa, envuélvelo en una tool (`tools/` o `flows/<flujo>/tools.py`)
   que devuelva `{"status": ...}` y nunca lance excepción.
4. Variables nuevas en `.env.example` **y** en `deploy.yml` (`EV_X` + `X=${EV_X}`).
   La plantilla trae solo las mínimas; cada proyecto agrega las suyas.

## Reglas de diseño

- **Decide en Python, redacta con el LLM.** Validaciones, montos, estados y
  ramas van en gates deterministas. El LLM clasifica, extrae de texto libre y
  redacta.
- **Todo dato entre pasos va por `session.state`.** `AgentTool` no pasa el
  historial a los flujos; usa `{clave?}` en los prompts.
- **Efectos externos protegidos.** Escrituras en Zoho solo con
  `ZOHO_WRITE_ENABLED=true` y con marca de progreso en idempotencia.
- **Responder/cerrar/escalar solo desde `pipeline/cierre.py`** usando
  `tools/zoho_actions.py`. Un flujo devuelve `ResultadoFlujo`; no escribe en Zoho.
- **El cierre siempre responde.** Envía la plantilla (la del flujo o
  `RESPUESTA_POR_DEFECTO`) y comenta la interpretación del router. Solo si el
  envío falla llama `marcar_para_revision` (nota interna). La base nunca
  reasigna: si el proceso del agente lo exige, cambia `marcar_para_revision`
  para usar `zoho_actions.comentar_y_reasignar`.
- **Cortar el flujo** con `core.guards.evento_detener` / `Veredicto.detiene`;
  todo paso posterior lleva `guard_flujo_detenido`.
- **Nada de PII en logs**: usa `core.pii` (los callbacks ya enmascaran).
- **Sin SQL ni drivers de BD**: solo HTTP (y Firestore para idempotencia). El CI lo bloquea.
- **Sin `print`, `breakpoint` ni credenciales en código.** El CI lo bloquea.

## Comandos

```bash
pip install -r requirements.txt -r requirements-dev.txt
pytest                      # tests + regla de arquitectura
ruff check . && ruff format --check .
cd agents && adk web .      # Dev UI: pega el JSON de examples/ticket_ejemplo.json
```
