# ADR 0001 — Arquitectura de carpetas por flujo

- **Estado:** aceptada
- **Fecha:** 2026-11-10

## Contexto

Se revisaron cuatro agentes ADK existentes (`plantilla_adk`,
`agent-apoyo-economico`, `agent-emision-recibos-derechos-grados`,
`agent-informacion-tipos-practicas`). Todos siguen el mismo ciclo (ticket por
Pub/Sub → guard de idempotencia → pipeline secuencial → respuesta/cierre),
pero su estructura de carpetas no escalaba:

1. `subagents/` acumulaba todo (15 archivos planos en emisión): orquestador,
   dependencias, callbacks, guards, routers, flujos, pasos deterministas y
   agentes LLM. No se veía qué paso pertenecía a qué flujo.
2. `tools/` mezclaba clientes HTTP, infraestructura (idempotencia, pii, auth) y
   las funciones que ve el LLM; había archivos de más de 2.000 líneas.
3. Solo un proyecto separaba `services/` + `interfaces/`, con una dependencia
   invertida (`services` importaba de `tools`).
4. PipelineGuard, idempotencia, logging, MCP y pii estaban copiados en cada
   agente y habían divergido.
5. Prompts largos embebidos en el código; templates en ubicaciones distintas;
   cachés y `.env` versionados.

## Decisión

Organizar cada agente **por flujo (vertical slices)** con capas compartidas:

- `pipeline/` — etapas comunes a todo ticket (ingesta, router, cierre).
- `flows/<flujo>/` — un paquete por tipo de solicitud con `flow.py` (orden de
  pasos), `steps/`, `prompts/` y `keys.py`.
- `tools/` → `services/` → `schemas/` — capas compartidas con dependencia en
  un solo sentido.
- `core/` — infraestructura sin negocio, aislada para poder extraerla.
- El cierre se centraliza en `pipeline/cierre.py`: siempre envía la
  plantilla y comenta la interpretación del router; solo si el envío falla
  deja una nota de revisión. Los flujos solo producen `ResultadoFlujo` o
  detienen el flujo. La plantilla base no reasigna tickets: escalar es una
  decisión de negocio de cada agente.

La regla de dependencias se valida en `tests/unit/test_arquitectura.py`.

## Alternativas descartadas

- **Por capas técnicas** (`agents/llm/`, `agents/steps/`, `routers/`, `flows/`):
  menor cambio, pero un flujo nuevo queda repartido en 4–5 carpetas.
- **Librería compartida `cun-adk-core` desde el inicio:** elimina la
  duplicación entre agentes, pero exige otro repositorio, versionado y CI.
  Se pospone: `core/` ya está aislado para extraerlo cuando haya 2–3 agentes
  sobre la plantilla.

## Consecuencias

- Agregar un tipo de solicitud = agregar una carpeta en `flows/` y registrarla.
- Cada flujo se prueba y se elimina de forma aislada.
- Agentes con un solo flujo tienen algunas carpetas más de las estrictamente
  necesarias.
- ADK 2.9 marca `SequentialAgent` como obsoleto en favor de `Workflow`, que
  aún no puede usarse como sub-agente de un `LlmAgent` (lo que exige el router
  con `AgentTool`). Revisar cuando ADK lo soporte: el cambio queda contenido en
  `orchestrator.py` y en cada `flow.py`.
