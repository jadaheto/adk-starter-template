"""Tests para tools/idempotency.py.

Portado (y extendido con progreso()/marcar_hecho()) de
agent-descuento-convenios/tests/test_idempotency.py, que ejercita la misma
implementacion.
"""

from __future__ import annotations

import sys
import time
from types import SimpleNamespace

import pytest

from agente_ejemplo.core import idempotency


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")


@pytest.mark.asyncio
async def test_claim_disabled_by_env_returns_disabled(monkeypatch):
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "false")
    assert await idempotency.claim("t1") == idempotency.DISABLED


@pytest.mark.asyncio
async def test_sin_variable_queda_apagada_y_no_toca_firestore(monkeypatch):
    """Opt-in: en local (sin IDEMPOTENCY_ENABLED) no se intenta conectar a Firestore."""
    monkeypatch.delenv("IDEMPOTENCY_ENABLED", raising=False)

    def _no_debe_llamarse():
        raise AssertionError("no debe crear el cliente de Firestore")

    monkeypatch.setattr(idempotency, "_get_client", _no_debe_llamarse)
    assert await idempotency.claim("t1") == idempotency.DISABLED
    assert await idempotency.progreso("t1") == {}
    await idempotency.mark_done("t1")


@pytest.mark.parametrize("valor", ["true", "1", "on", '"true"'])
def test_se_enciende_solo_con_valores_activos(monkeypatch, valor):
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", valor)
    assert idempotency._enabled() is True


@pytest.mark.asyncio
async def test_claim_without_ticket_id_returns_disabled(enabled):
    assert await idempotency.claim("") == idempotency.DISABLED


@pytest.mark.asyncio
async def test_claim_delegates_and_returns_result(enabled, monkeypatch):
    seen = {}

    def fake_sync(ticket_id):
        seen["ticket_id"] = ticket_id
        return idempotency.ACQUIRED, idempotency.MOTIVO_NUEVO, {}

    monkeypatch.setattr(idempotency, "_claim_sync", fake_sync)
    result = await idempotency.claim("t42")

    assert result == idempotency.ACQUIRED
    assert seen["ticket_id"] == "t42"


@pytest.mark.asyncio
async def test_claim_is_fail_open_on_firestore_error(enabled, monkeypatch):
    def boom(ticket_id):
        raise RuntimeError("firestore down")

    monkeypatch.setattr(idempotency, "_claim_sync", boom)
    # No debe propagar: fail-open → DISABLED (el pipeline continúa).
    assert await idempotency.claim("t1") == idempotency.DISABLED


# ── claim_detallado ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_claim_detallado_devuelve_motivo_y_progress(enabled, monkeypatch):
    progress = {"respuesta_enviada": True, "ticket_cerrado": True}
    monkeypatch.setattr(
        idempotency,
        "_claim_sync",
        lambda tid: (idempotency.ACQUIRED, idempotency.MOTIVO_LOCK_STALE, progress),
    )

    status, motivo, visto = await idempotency.claim_detallado("t1")

    assert (status, motivo) == (idempotency.ACQUIRED, idempotency.MOTIVO_LOCK_STALE)
    assert visto == progress
    assert visto is not progress, "copia defensiva: el state no debe compartir el dict de Firestore"


@pytest.mark.asyncio
async def test_claim_detallado_disabled_y_fail_open(monkeypatch):
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "false")
    assert await idempotency.claim_detallado("t1") == (idempotency.DISABLED, "", {})

    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")

    def boom(tid):
        raise RuntimeError("firestore down")

    monkeypatch.setattr(idempotency, "_claim_sync", boom)
    assert await idempotency.claim_detallado("t1") == (idempotency.DISABLED, "", {})


# ── mark_* ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_mark_done_delegates_with_status(enabled, monkeypatch):
    calls = []
    monkeypatch.setattr(idempotency, "_mark_sync", lambda tid, status: calls.append((tid, status)))

    await idempotency.mark_done("t7")

    assert calls == [("t7", idempotency.STATUS_DONE)]


@pytest.mark.asyncio
async def test_mark_failed_delegates_with_status(enabled, monkeypatch):
    calls = []
    monkeypatch.setattr(idempotency, "_mark_sync", lambda tid, status: calls.append((tid, status)))

    await idempotency.mark_failed("t7")

    assert calls == [("t7", idempotency.STATUS_ERROR)]


@pytest.mark.asyncio
async def test_mark_done_noop_when_disabled(monkeypatch):
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "false")
    calls = []
    monkeypatch.setattr(idempotency, "_mark_sync", lambda tid, status: calls.append((tid, status)))

    await idempotency.mark_done("t7")

    assert calls == []


@pytest.mark.asyncio
async def test_mark_done_swallows_firestore_error(enabled, monkeypatch):
    def boom(tid, status):
        raise RuntimeError("firestore down")

    monkeypatch.setattr(idempotency, "_mark_sync", boom)
    # No debe propagar.
    await idempotency.mark_done("t7")


@pytest.mark.asyncio
async def test_mark_failed_noop_apagado_y_fail_open(monkeypatch):
    calls = []

    def boom(tid, status):
        calls.append(tid)
        raise RuntimeError("firestore down")

    monkeypatch.setattr(idempotency, "_mark_sync", boom)

    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "false")
    await idempotency.mark_failed("t7")
    assert calls == []

    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    await idempotency.mark_failed("t7")  # no propaga
    assert calls == ["t7"]


@pytest.mark.asyncio
async def test_mark_progress_delega_con_el_progress(enabled, monkeypatch):
    calls = []
    monkeypatch.setattr(idempotency, "_progress_sync", lambda tid, p: calls.append((tid, p)))

    await idempotency.mark_progress("t7", {"solicitud_creada": "F-1"})

    assert calls == [("t7", {"solicitud_creada": "F-1"})]


@pytest.mark.asyncio
async def test_mark_progress_es_fail_open_y_noop_apagado(monkeypatch):
    calls = []

    def boom(tid, p):
        calls.append(tid)
        raise RuntimeError("firestore down")

    monkeypatch.setattr(idempotency, "_progress_sync", boom)

    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "false")
    await idempotency.mark_progress("t7", {"x": 1})
    assert calls == []

    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    await idempotency.mark_progress("t7", {"x": 1})  # no propaga
    assert calls == ["t7"]
    await idempotency.mark_progress("", {"x": 1})  # sin id: no-op
    assert calls == ["t7"]


# ── progreso() / marcar_hecho() ──────────────────────────────────────
# Especificas de este repo: evitan reenviar el correo/cerrar el ticket dos
# veces cuando un lock stale se vuelve a reclamar tras un crash previo.


@pytest.mark.asyncio
async def test_progreso_disabled_o_sin_id_devuelve_vacio(monkeypatch):
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "false")
    assert await idempotency.progreso("t1") == {}

    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    assert await idempotency.progreso("") == {}


@pytest.mark.asyncio
async def test_progreso_delega_en_leer_progress_sync(enabled, monkeypatch):
    monkeypatch.setattr(idempotency, "_leer_progress_sync", lambda tid: {"respuesta_enviada": True})

    assert await idempotency.progreso("t1") == {"respuesta_enviada": True}


@pytest.mark.asyncio
async def test_progreso_es_fail_open(enabled, monkeypatch):
    def boom(tid):
        raise RuntimeError("firestore down")

    monkeypatch.setattr(idempotency, "_leer_progress_sync", boom)

    assert await idempotency.progreso("t1") == {}


@pytest.mark.asyncio
async def test_marcar_hecho_lee_mezcla_y_escribe_sin_perder_lo_anterior(enabled, monkeypatch):
    """marcar_hecho() no debe pisar una clave de progress distinta ya guardada
    por una llamada anterior (a diferencia de usar mark_progress() a pelo)."""
    monkeypatch.setattr(idempotency, "_leer_progress_sync", lambda tid: {"respuesta_enviada": True})
    escritos = []
    monkeypatch.setattr(
        idempotency, "_progress_sync", lambda tid, p: escritos.append((tid, dict(p)))
    )

    await idempotency.marcar_hecho("t1", "ticket_cerrado")

    assert escritos == [("t1", {"respuesta_enviada": True, "ticket_cerrado": True})]


@pytest.mark.asyncio
async def test_marcar_hecho_noop_apagado_y_fail_open(monkeypatch):
    escritos = []
    monkeypatch.setattr(idempotency, "_leer_progress_sync", lambda tid: {})

    def boom(tid, p):
        escritos.append(tid)
        raise RuntimeError("firestore down")

    monkeypatch.setattr(idempotency, "_progress_sync", boom)

    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "false")
    await idempotency.marcar_hecho("t7", "respuesta_enviada")
    assert escritos == []

    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    await idempotency.marcar_hecho("t7", "respuesta_enviada")  # no propaga
    assert escritos == ["t7"]


# ── Transaccion contra un Firestore falso ────────────────────────────
# Firestore no se instala en dev; un modulo falso en sys.modules ejercita la
# logica real de la transaccion (nuevo / done / fresco / stale / error).


class _Snap:
    def __init__(self, data):
        self.exists = data is not None
        self._data = data

    def to_dict(self):
        return dict(self._data or {})


class _Ref:
    def __init__(self, store: dict, key: str):
        self._store = store
        self._key = key

    def get(self, transaction=None):
        return _Snap(self._store.get(self._key))

    def set(self, data, merge=False):
        actual = self._store.get(self._key, {}) if merge else {}
        actual = dict(actual)
        for k, v in data.items():
            if isinstance(v, _Increment):
                actual[k] = int(actual.get(k, 0) or 0) + v.n
            else:
                actual[k] = v
        self._store[self._key] = actual


class _Txn:
    def set(self, ref, data, merge=False):
        ref.set(data, merge=merge)


class _Collection:
    def __init__(self, store: dict):
        self._store = store

    def document(self, key: str):
        return _Ref(self._store, key)


class _Client:
    def __init__(self, store: dict, **kwargs):
        self._store = store
        self.kwargs = kwargs

    def collection(self, name: str):
        return _Collection(self._store)

    def transaction(self):
        return _Txn()


class _Increment:
    def __init__(self, n):
        self.n = n


@pytest.fixture
def fake_firestore(monkeypatch):
    """Instala `google.cloud.firestore` falso y deja el cache de cliente limpio."""
    store: dict = {}
    fake = SimpleNamespace(
        Client=lambda **kw: _Client(store, **kw),
        transactional=lambda fn: fn,
        Increment=_Increment,
        SERVER_TIMESTAMP="SERVER_TIMESTAMP",
    )
    monkeypatch.setitem(sys.modules, "google.cloud.firestore", fake)
    monkeypatch.setattr(idempotency, "_client", None)
    monkeypatch.setenv("IDEMPOTENCY_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "proyecto-test")
    monkeypatch.setenv("FIRESTORE_DATABASE", "base-test")
    yield store
    idempotency._client = None


def test_claim_sync_ticket_nuevo_se_reclama(fake_firestore):
    status, motivo, progress = idempotency._claim_sync("t1")

    assert (status, motivo, progress) == (idempotency.ACQUIRED, idempotency.MOTIVO_NUEVO, {})
    doc = fake_firestore["t1"]
    assert doc["status"] == idempotency.STATUS_PROCESSING
    assert doc["attempts"] == 1


def test_claim_sync_done_y_processing_fresco_son_duplicados(fake_firestore):
    fake_firestore["hecho"] = {
        "status": idempotency.STATUS_DONE,
        "progress": {"respuesta_enviada": True},
    }
    fake_firestore["fresco"] = {"status": idempotency.STATUS_PROCESSING, "startedAt": time.time()}

    assert idempotency._claim_sync("hecho") == (
        idempotency.DUPLICATE,
        idempotency.MOTIVO_HECHO,
        {"respuesta_enviada": True},
    )
    assert idempotency._claim_sync("fresco") == (
        idempotency.DUPLICATE,
        idempotency.MOTIVO_EN_PROCESO,
        {},
    )


def test_claim_sync_stale_y_error_se_reclaman_con_su_progress(fake_firestore, monkeypatch):
    monkeypatch.setenv("IDEMPOTENCY_LOCK_TTL_SECONDS", "10")
    fake_firestore["stale"] = {
        "status": idempotency.STATUS_PROCESSING,
        "startedAt": time.time() - 999,
        "attempts": 1,
        "progress": {"respuesta_enviada": True},
    }
    fake_firestore["err"] = {"status": idempotency.STATUS_ERROR, "startedAt": time.time()}

    assert idempotency._claim_sync("stale") == (
        idempotency.ACQUIRED,
        idempotency.MOTIVO_LOCK_STALE,
        {"respuesta_enviada": True},
    )
    assert fake_firestore["stale"]["attempts"] == 2
    assert idempotency._claim_sync("err") == (
        idempotency.ACQUIRED,
        idempotency.MOTIVO_ERROR_PREVIO,
        {},
    )


def test_mark_y_progress_sync_hacen_merge(fake_firestore):
    idempotency._claim_sync("t1")
    idempotency._progress_sync("t1", {"respuesta_enviada": True})
    idempotency._mark_sync("t1", idempotency.STATUS_DONE)

    doc = fake_firestore["t1"]
    assert doc["progress"] == {"respuesta_enviada": True}
    assert doc["status"] == idempotency.STATUS_DONE
    assert "progressAt" in doc and "finishedAt" in doc


def test_leer_progress_sync_acumula_con_marcar_hecho_end_to_end(fake_firestore):
    """Extremo a extremo (sin mockear _leer_progress_sync): dos marcar_hecho()
    sucesivos deben dejar AMBAS claves, no solo la ultima."""
    idempotency._claim_sync("t1")
    idempotency._progress_sync("t1", {"respuesta_enviada": True})

    leido = idempotency._leer_progress_sync("t1")
    leido["ticket_cerrado"] = True
    idempotency._progress_sync("t1", leido)

    assert idempotency._leer_progress_sync("t1") == {
        "respuesta_enviada": True,
        "ticket_cerrado": True,
    }


def test_leer_progress_sync_sin_documento_devuelve_vacio(fake_firestore):
    assert idempotency._leer_progress_sync("no-existe") == {}


def test_get_client_pasa_proyecto_y_base_una_sola_vez(fake_firestore):
    c1 = idempotency._get_client()
    c2 = idempotency._get_client()

    assert c1 is c2
    assert c1.kwargs == {"project": "proyecto-test", "database": "base-test"}


def test_lock_ttl_tolera_basura(monkeypatch):
    monkeypatch.setenv("IDEMPOTENCY_LOCK_TTL_SECONDS", "no-numero")
    assert idempotency._lock_ttl_seconds() == 900
    monkeypatch.setenv("IDEMPOTENCY_LOCK_TTL_SECONDS", "30")
    assert idempotency._lock_ttl_seconds() == 30
