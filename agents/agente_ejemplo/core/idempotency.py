"""Idempotencia por ticket_id con Firestore.

El pipeline se dispara vía Pub/Sub (`/trigger/pubsub`), cuya entrega es
*at-least-once*: un mismo ticket puede llegar más de una vez (reintentos por
timeout de ack, reentregas de la suscripción, etc.). Como el pipeline tiene
efectos externos NO idempotentes (crea registros en sistemas externos y
envía correos/comentarios al estudiante), necesitamos garantizar un único
procesamiento por ticket.

Estrategia: un documento por `ticket_id` en Firestore que actúa como lock.
La reclamación es atómica (transacción):

    - no existe                       → se reclama  ("acquired")
    - existe y status == "done"       → duplicado   ("duplicate")
    - existe, "processing" y fresco   → duplicado   ("duplicate")
    - existe, "processing" y stale    → se re-reclama ("acquired")  [recuperación de crash]
    - existe y status == "error"      → se re-reclama ("acquired")

Activación: opt-in con ``IDEMPOTENCY_ENABLED=true`` (el deploy a Cloud Run la
fija en true; en local queda apagada porque no hay credenciales de Firestore).

Diseño defensivo (fail-open): si la idempotencia está desactivada o Firestore no
está disponible, se devuelve "disabled" y el pipeline continúa. Preferimos un
posible duplicado (raro) antes que bloquear el procesamiento de tickets legítimos
por una caída de Firestore.

Portado de los agentes de la flota (emision-recibos, descuento-convenios)
para mantener el mismo comportamiento en todos los agentes.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path

from . import settings

logger = logging.getLogger("adk.pipeline")

# Estados posibles del lock.
STATUS_PROCESSING = "processing"
STATUS_DONE = "done"
STATUS_ERROR = "error"

# Resultados de claim().
ACQUIRED = "acquired"
DUPLICATE = "duplicate"
DISABLED = "disabled"

_client = None  # cache del cliente Firestore
_AGENTE = Path(__file__).resolve().parents[1].name


def _enabled() -> bool:
    """Opt-in: solo con ``IDEMPOTENCY_ENABLED=true``.

    En Cloud Run el deploy la fija en ``true`` (``.github/workflows/deploy.yml``).
    En local queda apagada: sin credenciales de Google (ADC) cada consulta a
    Firestore fallaría tras varios segundos y solo ensuciaría el log.
    """
    return settings.flag_opt_in("IDEMPOTENCY_ENABLED")


def _collection() -> str:
    # Una coleccion por agente (nombre de la carpeta en agents/) para que dos
    # agentes en la misma base Firestore no compartan locks.
    return os.getenv("IDEMPOTENCY_COLLECTION", f"{_AGENTE}_idempotency").strip()


def _project() -> str:
    return (os.getenv("GOOGLE_CLOUD_PROJECT") or os.getenv("GCP_PROJECT") or "").strip()


def _database() -> str:
    """Base Firestore con nombre. Vacío = base '(default)'.

    En este proyecto no existe '(default)'; se usa una base por entorno
    (p. ej. categorizador-dev / categorizador-prod), así que hay que fijarla.
    """
    return os.getenv("FIRESTORE_DATABASE", "").strip()


def _lock_ttl_seconds() -> int:
    """Un lock 'processing' más viejo que esto se considera stale (crash previo)."""
    try:
        return int(os.getenv("IDEMPOTENCY_LOCK_TTL_SECONDS", "900"))
    except ValueError:
        return 900


def _get_client():
    global _client
    if _client is None:
        from google.cloud import firestore  # import perezoso: dep opcional en dev/tests

        kwargs: dict = {}
        if _project():
            kwargs["project"] = _project()
        if _database():
            kwargs["database"] = _database()
        _client = firestore.Client(**kwargs)
    return _client


def _doc_ref(ticket_id: str):
    return _get_client().collection(_collection()).document(str(ticket_id))


# Motivos con los que claim_detallado() explica su veredicto.
MOTIVO_NUEVO = "nuevo"
MOTIVO_HECHO = "ya_hecho"
MOTIVO_EN_PROCESO = "en_proceso"
MOTIVO_LOCK_STALE = "lock_stale"
MOTIVO_ERROR_PREVIO = "error_previo"


def _claim_sync(ticket_id: str) -> tuple[str, str, dict]:
    """Transaccion de reclamo. Devuelve (status, motivo, progress previo)."""
    from google.cloud import firestore

    client = _get_client()
    ref = client.collection(_collection()).document(str(ticket_id))
    ttl = _lock_ttl_seconds()

    @firestore.transactional
    def _txn(transaction) -> tuple[str, str, dict]:
        snap = ref.get(transaction=transaction)
        now = time.time()
        motivo = MOTIVO_NUEVO
        progress: dict = {}
        if snap.exists:
            data = snap.to_dict() or {}
            status = data.get("status")
            started = float(data.get("startedAt", 0) or 0)
            # Un progress corrupto (no dict) no puede tumbar la transaccion: eso
            # haria fail-open a DISABLED y el ticket correria SIN lock.
            prog = data.get("progress")
            progress = dict(prog) if isinstance(prog, dict) else {}
            if status == STATUS_DONE:
                return DUPLICATE, MOTIVO_HECHO, progress
            if status == STATUS_PROCESSING and (now - started) < ttl:
                return DUPLICATE, MOTIVO_EN_PROCESO, progress
            # stale 'processing' o 'error' → recuperable, se re-reclama
            motivo = MOTIVO_LOCK_STALE if status == STATUS_PROCESSING else MOTIVO_ERROR_PREVIO
        transaction.set(
            ref,
            {
                "status": STATUS_PROCESSING,
                "startedAt": now,
                "attempts": firestore.Increment(1),
                "updatedAt": firestore.SERVER_TIMESTAMP,
            },
            merge=True,
        )
        return ACQUIRED, motivo, progress

    return _txn(client.transaction())


def _mark_sync(ticket_id: str, status: str) -> None:
    from google.cloud import firestore

    _doc_ref(ticket_id).set(
        {"status": status, "finishedAt": time.time(), "updatedAt": firestore.SERVER_TIMESTAMP},
        merge=True,
    )


def _progress_sync(ticket_id: str, progress: dict) -> None:
    from google.cloud import firestore

    _doc_ref(ticket_id).set(
        {
            "progress": dict(progress),
            "progressAt": time.time(),
            "updatedAt": firestore.SERVER_TIMESTAMP,
        },
        merge=True,
    )


def _leer_progress_sync(ticket_id: str) -> dict:
    snap = _doc_ref(ticket_id).get()
    if not snap.exists:
        return {}
    data = snap.to_dict() or {}
    prog = data.get("progress")
    return dict(prog) if isinstance(prog, dict) else {}


async def claim_detallado(ticket_id: str) -> tuple[str, str, dict]:
    """Reclama el ticket y cuenta que paso: (status, motivo, progress previo).

    Nunca lanza excepcion: ante cualquier fallo de Firestore hace fail-open
    (DISABLED, "", {}).
    """
    if not _enabled() or not ticket_id:
        return DISABLED, "", {}
    try:
        status, motivo, progress = await asyncio.to_thread(_claim_sync, ticket_id)
        logger.info(
            "IDEMPOTENCY_CLAIM ticket=%s → %s motivo=%s progress=%s",
            ticket_id,
            status,
            motivo,
            sorted(progress or {}),
        )
        return status, motivo, dict(progress or {})
    except Exception as exc:  # noqa: BLE001 — fail-open ante caída de Firestore
        logger.error("IDEMPOTENCY_UNAVAILABLE fail-open ticket=%s: %s", ticket_id, exc)
        return DISABLED, "", {}


async def claim(ticket_id: str) -> str:
    """Reclama el procesamiento del ticket. Devuelve ACQUIRED, DUPLICATE o DISABLED."""
    status, _motivo, _progress = await claim_detallado(ticket_id)
    return status


async def mark_progress(ticket_id: str, progress: dict) -> None:
    """Registra en el lock lo que ya se hizo (p. ej. {"orden_creada": id})."""
    if not _enabled() or not ticket_id:
        return
    try:
        await asyncio.to_thread(_progress_sync, ticket_id, progress)
        logger.info("IDEMPOTENCY_PROGRESS ticket=%s claves=%s", ticket_id, sorted(progress or {}))
    except Exception as exc:  # noqa: BLE001 — fail-open, mismo criterio que mark_done
        logger.error("IDEMPOTENCY_MARK_PROGRESS_ERR ticket=%s: %s", ticket_id, exc)


async def progreso(ticket_id: str) -> dict:
    """Progress guardado para este ticket ({} si no hay o esta deshabilitado).

    Lo usa pipeline/cierre.py para no repetir un correo o un cierre ya
    hechos por un intento anterior de esta misma invocacion (crash entre el
    envio y mark_done): un lock "processing" que se vuelve stale y se
    re-reclama re-corre el pipeline completo, pero el efecto externo ya
    ocurrido no debe repetirse.
    """
    if not _enabled() or not ticket_id:
        return {}
    try:
        return await asyncio.to_thread(_leer_progress_sync, ticket_id)
    except Exception as exc:  # noqa: BLE001 — fail-open: en duda, se reintenta
        logger.error("IDEMPOTENCY_PROGRESS_READ_ERR ticket=%s: %s", ticket_id, exc)
        return {}


async def marcar_hecho(ticket_id: str, clave: str, valor: object = True) -> None:
    """Agrega `clave` al progress SIN pisar lo que ya habia (lee, mezcla, escribe).

    mark_progress() reemplaza el dict `progress` completo; usarlo dos veces en
    la misma corrida (p. ej. "respuesta_enviada" y luego "ticket_cerrado")
    perderia la primera clave. Esta funcion lee el progress actual antes de
    escribir para que cada marca se acumule.
    """
    if not _enabled() or not ticket_id:
        return
    try:
        actual = await asyncio.to_thread(_leer_progress_sync, ticket_id)
        actual[clave] = valor
        await asyncio.to_thread(_progress_sync, ticket_id, actual)
        logger.info("IDEMPOTENCY_PROGRESS ticket=%s clave=%s", ticket_id, clave)
    except Exception as exc:  # noqa: BLE001 — fail-open, mismo criterio que mark_done
        logger.error("IDEMPOTENCY_MARK_PROGRESS_ERR ticket=%s: %s", ticket_id, exc)


async def mark_done(ticket_id: str) -> None:
    """Marca el ticket como procesado (no vuelve a procesarse en reentregas)."""
    if not _enabled() or not ticket_id:
        return
    try:
        await asyncio.to_thread(_mark_sync, ticket_id, STATUS_DONE)
        logger.info("IDEMPOTENCY_DONE ticket=%s", ticket_id)
    except Exception as exc:  # noqa: BLE001
        logger.error("IDEMPOTENCY_MARK_DONE_ERR ticket=%s: %s", ticket_id, exc)


async def mark_failed(ticket_id: str) -> None:
    """Marca el ticket como fallido para que una reentrega pueda reprocesarlo ya
    (sin esperar al TTL del lock stale)."""
    if not _enabled() or not ticket_id:
        return
    try:
        await asyncio.to_thread(_mark_sync, ticket_id, STATUS_ERROR)
        logger.info("IDEMPOTENCY_FAILED ticket=%s", ticket_id)
    except Exception as exc:  # noqa: BLE001
        logger.error("IDEMPOTENCY_MARK_FAILED_ERR ticket=%s: %s", ticket_id, exc)
