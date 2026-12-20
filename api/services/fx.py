"""Taux de change USD par EUR (Frankfurter / BCE) avec cache et repli sur le dernier taux connu."""

import logging
import threading
import time
from datetime import date

import requests

logger = logging.getLogger(__name__)

BASE_URL = "https://api.frankfurter.app"
TIMEOUT_SECONDS = 5
LATEST_TTL_SECONDS = 3600
FAILURE_BACKOFF_SECONDS = 60  # après un échec du taux du jour : pas de nouvel appel réseau pendant ce délai

_lock = threading.Lock()
_latest: dict = {"rate": None, "fetched_at": 0.0, "failed_at": None}
_historical: dict[date, float] = {}


class FxRateUnavailable(RuntimeError):
    """Aucun taux disponible : appel échoué et aucun taux connu en mémoire."""


def _reset_cache() -> None:
    """Vide les caches (pour les tests)."""
    with _lock:
        _latest["rate"] = None
        _latest["fetched_at"] = 0.0
        _latest["failed_at"] = None
        _historical.clear()


def _fetch(path: str) -> float:
    """Appelle Frankfurter et renvoie le nombre d'USD pour 1 EUR."""
    with requests.get(f"{BASE_URL}/{path}?from=EUR&to=USD", timeout=TIMEOUT_SECONDS) as response:
        response.raise_for_status()
        rate = float(response.json()["rates"]["USD"])

    if not rate > 0:
        raise ValueError(f"Taux invalide reçu : {rate}")

    return rate


def get_usd_per_eur(at: date | None = None, strict: bool = False) -> float:
    """Nombre d'USD pour 1 EUR : taux du jour (cache 1 h) ou taux historique (cache permanent).

    `strict` (taux historique seulement) : lève FxRateUnavailable au lieu de se rabattre sur le
    taux du jour, qui serait faux pour une date passée (le rattrapage l'écrirait pour toujours).
    Le verrou ne protège que les caches : l'appel réseau se fait hors verrou, pour qu'un
    Frankfurter lent ne bloque pas tous les appelants.
    """
    if at is not None:
        with _lock:
            if at in _historical:
                return _historical[at]

            fallback = _latest["rate"]

        try:
            rate = _fetch(at.isoformat())
        except Exception as exc:
            logger.warning("Taux EUR/USD du %s indisponible : %s", at, exc)

            if fallback is not None and not strict:
                return fallback

            raise FxRateUnavailable(f"Taux EUR/USD du {at} indisponible" + ("" if strict else " et aucun taux connu")) from exc

        with _lock:
            _historical[at] = rate

        return rate

    now = time.monotonic()

    with _lock:
        if _latest["rate"] is not None and now - _latest["fetched_at"] < LATEST_TTL_SECONDS:
            return _latest["rate"]

        # Frankfurter vient d'échouer : on ne le rappelle pas à chaque requête (chaque appel attendrait le timeout)
        if _latest["failed_at"] is not None and now - _latest["failed_at"] < FAILURE_BACKOFF_SECONDS:
            if _latest["rate"] is not None:
                return _latest["rate"]

            raise FxRateUnavailable("Taux EUR/USD indisponible et aucun taux connu")

    try:
        rate = _fetch("latest")
    except Exception as exc:
        logger.warning("Taux EUR/USD indisponible : %s", exc)

        with _lock:
            _latest["failed_at"] = time.monotonic()  # après l'attente : le répit compte depuis la fin de l'échec

            if _latest["rate"] is not None:
                return _latest["rate"]

        raise FxRateUnavailable("Taux EUR/USD indisponible et aucun taux connu") from exc

    with _lock:
        _latest["rate"] = rate
        _latest["fetched_at"] = now
        _latest["failed_at"] = None

    return rate
