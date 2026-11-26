# Ejemplos

- `ticket_ejemplo.json`: payload de Zoho Desk para pegar en `adk web` o enviar a `POST /run`.

## Primera prueba

1. `cp .env.example .env` y completa `GOOGLE_API_KEY`, `ZOHO_MCP_URL`, `ZOHO_ORG_ID`
   y `ZOHO_REPLY_FROM_EMAIL` (buzón de salida de respaldo configurado en Zoho Desk).
2. `cd agents && adk web .`, selecciona `agente_ejemplo` y pega el JSON.
3. Revisa la pestaña **State**:
   - `ticket_context`: el ticket recibido y normalizado.
   - `interpretacion_solicitud`: lo que el router entendió (va como comentario interno).
   - `resultado_flujo`: mensaje y plantilla que redactó el flujo.
   - `cierre`: qué se hizo en Zoho (`respuesta`, `comentario`, `origen_mensaje`).
   Si `cierre.respuesta` es `failed`/`error`, `cierre.detail` trae el error de
   Zoho (p. ej. el departamento no tiene buzón de salida verificado) y
   `cierre.revision` indica que se dejó la nota de revisión.
4. Con `ZOHO_WRITE_ENABLED=false` (default) el cierre reporta `skipped`.
   Para probar contra Zoho usa el `id` y `departmentId` de un ticket real del
   sandbox y pon `ZOHO_WRITE_ENABLED=true`: verás el comentario interno y la
   respuesta con la plantilla en el ticket.
