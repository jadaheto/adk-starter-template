# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Este repositorio es la **plantilla base** (GitHub template) para los agentes Google ADK de la
Fábrica de Software CUN. Las reglas de arquitectura, la regla de dependencias entre capas y las
guías "cómo agregar un flujo / un servicio" están en AGENTS.md y aplican siempre:

@AGENTS.md

## Comandos

```bash
pip install -r requirements.txt -r requirements-dev.txt   # Python 3.11, google-adk==2.9.1 (pineado)
pytest                                                     # pythonpath=agents y asyncio_mode=auto vienen de pyproject.toml
pytest tests/unit/pipeline/test_cierre.py                  # un archivo
pytest tests/unit/pipeline/test_cierre.py::test_envio_fallido_marca_para_revision   # un test
pytest --cov=agents --cov-fail-under=80                    # mismo umbral que el CI
ruff check . && ruff format --check .
python scripts/check_env_vars.py .github/workflows/deploy.yml   # env: EV_X <-> --set-env-vars sincronizados
cd agents && adk web .                                     # Dev UI local; pegar examples/ticket_ejemplo.json
docker compose up --build adk-dev                          # Dev UI en :8000 (lee .env)
```

`tests/unit/test_arquitectura.py` falla si un import viola la regla de capas (p. ej. `services`
importando `tools`, o un flujo importando otro flujo). Corrige moviendo el código, no relajando el test.

## Ejecución en runtime

- Cloud Run arranca `adk api_server . --trigger_sources pubsub --auto_create_session` desde
  `/app/agents`: el ticket llega por `POST /apps/agente_ejemplo/trigger/pubsub` envuelto en
  `{"data": ..., "attributes": ...}`; `core/ticket_payload.py` lo desenvuelve. En `adk web` se pega
  el JSON plano.
- `agents/<agente>/agent.py` debe exportar `root_agent` (así lo descubre ADK). El nombre de la
  carpeta, `ROOT_AGENT_NAME` en `orchestrator.py`, `known-first-party` en `pyproject.toml`, los
  imports de `tests/` e `IMAGE_NAME` en `deploy.yml` deben coincidir al renombrar el agente.
- `core/settings.py` resuelve `REPO_ROOT` como `parents[3]` del archivo: `config/mcp/servers.yaml`
  y `.env` se leen desde la raíz del repo (en Docker, `/app`).
- ADK 2.9 marca `SequentialAgent` como deprecado en favor de `Workflow`, pero `Workflow` aún no
  funciona dentro de `AgentTool` (que usa el router). No migrar todavía.

## Interruptores y comportamiento local

- `ZOHO_WRITE_ENABLED` (opt-in): sin `true`, todas las acciones de `tools/zoho_actions.py`
  devuelven `status="skipped"` y loguean `PIPELINE_*_SKIPPED`. Es el motivo habitual de "no se
  envió nada" en pruebas locales.
- `IDEMPOTENCY_ENABLED` (opt-in): apagada en local (sin credenciales de Firestore); el deploy la
  fija en `true`. La colección es `<carpeta_del_agente>_idempotency`, no se configura.
- Remitente de `responder_ticket_y_correo`: buzón activo/verificado del departamento del ticket
  (`ZohoDesk_getReplyMailAddresses`) y, si no hay, `ZOHO_REPLY_FROM_EMAIL`.

Marcadores de log útiles para depurar un ticket: `PIPELINE_STEP_START/END agent=...`,
`PIPELINE_RESPUESTA_BUZON` (qué devolvió Zoho para el departamento), `PIPELINE_RESPUESTA_REMITENTE`,
`PIPELINE_RESPUESTA_END status=ok` (la plantilla sí salió), `CIERRE_MARCADO_PARA_REVISION`,
`PIPELINE_CIERRE {...}` (resumen final; también queda en `state["cierre"]`).

## Variables de entorno y CI

- `.env.example` es la fuente de verdad: la plantilla trae solo las variables mínimas. No agregar
  variables nuevas a la plantilla sin que el usuario lo pida.
- Toda variable de `.env.example` debe estar en el paso "Deploy to Cloud Run" de
  `.github/workflows/deploy.yml` dos veces: `EV_X: ${{ vars.X }}` en `env:` y `X=${EV_X}` en la
  cadena `--set-env-vars` (separador `^:@:^`). `GOOGLE_CLOUD_PROJECT`, `IDEMPOTENCY_ENABLED` y
  `FIRESTORE_DATABASE` van fijas en esa cadena, no como Variables de GitHub.
- El workflow corre security (gitleaks, detect-secrets, bandit, semgrep, pip-audit, política
  NO-SQL, dependencias pineadas con `==`, prohibido `print`/`breakpoint`/credenciales inline) →
  tests con cobertura ≥ 80 % → deploy (solo en push: `develop` → dev, `main` → prod, con
  validación de que las Variables de prod no apunten al sandbox de Zoho).
- Excepciones de pip-audit van en `security-audit-exceptions.txt` con su justificación.
