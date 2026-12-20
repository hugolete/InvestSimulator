from datetime import date

import pytest
import requests

from api.services import fx


class FakeResponse:
    def __init__(self, rate=1.1, status_ok=True):
        self.rate = rate
        self.status_ok = status_ok
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True

    def raise_for_status(self):
        if not self.status_ok:
            raise requests.HTTPError("500")

    def json(self):
        return {"rates": {"USD": self.rate}}


@pytest.fixture(autouse=True)
def clean_cache():
    fx._reset_cache()
    yield
    fx._reset_cache()


@pytest.fixture
def calls(monkeypatch):
    """Remplace requests.get ; renvoie la liste des appels et les réponses créées."""
    state = {"urls": [], "kwargs": [], "responses": [], "queue": []}

    def fake_get(url, **kwargs):
        state["urls"].append(url)
        state["kwargs"].append(kwargs)
        item = state["queue"].pop(0) if state["queue"] else FakeResponse()

        if isinstance(item, Exception):
            raise item

        state["responses"].append(item)

        return item

    monkeypatch.setattr(fx.requests, "get", fake_get)

    return state


def test_latest_success(calls):
    calls["queue"] = [FakeResponse(1.17)]

    assert fx.get_usd_per_eur() == 1.17
    assert calls["urls"] == ["https://api.frankfurter.app/latest?from=EUR&to=USD"]
    assert calls["kwargs"][0]["timeout"] == 5


def test_response_closed(calls):
    fx.get_usd_per_eur()

    assert calls["responses"][0].closed


def test_response_closed_on_http_error(calls):
    calls["queue"] = [FakeResponse(status_ok=False)]

    with pytest.raises(fx.FxRateUnavailable):
        fx.get_usd_per_eur()

    assert calls["responses"][0].closed


def test_latest_cached_one_hour_then_refreshed(calls, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(fx.time, "monotonic", lambda: now[0])
    calls["queue"] = [FakeResponse(1.10), FakeResponse(1.20)]

    assert fx.get_usd_per_eur() == 1.10
    now[0] += 3599
    assert fx.get_usd_per_eur() == 1.10
    assert len(calls["urls"]) == 1

    now[0] += 2
    assert fx.get_usd_per_eur() == 1.20
    assert len(calls["urls"]) == 2


def test_timeout_falls_back_to_last_known(calls, monkeypatch, caplog):
    now = [1000.0]
    monkeypatch.setattr(fx.time, "monotonic", lambda: now[0])
    calls["queue"] = [FakeResponse(1.15), requests.Timeout("lent")]

    assert fx.get_usd_per_eur() == 1.15
    now[0] += 7200

    with caplog.at_level("WARNING"):
        assert fx.get_usd_per_eur() == 1.15

    assert any("indisponible" in r.getMessage() for r in caplog.records)


def test_no_last_known_raises(calls):
    calls["queue"] = [requests.Timeout("lent")]

    with pytest.raises(fx.FxRateUnavailable):
        fx.get_usd_per_eur()


def test_historical_cached_forever(calls, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(fx.time, "monotonic", lambda: now[0])
    calls["queue"] = [FakeResponse(1.05)]

    assert fx.get_usd_per_eur(date(2025, 12, 31)) == 1.05
    now[0] += 10 ** 9
    assert fx.get_usd_per_eur(date(2025, 12, 31)) == 1.05
    assert calls["urls"] == ["https://api.frankfurter.app/2025-12-31?from=EUR&to=USD"]


def test_historical_failure_falls_back_to_latest_known(calls):
    calls["queue"] = [FakeResponse(1.12), requests.ConnectionError("down")]
    fx.get_usd_per_eur()

    assert fx.get_usd_per_eur(date(2024, 1, 2)) == 1.12


def test_historical_failure_without_known_raises(calls):
    calls["queue"] = [requests.ConnectionError("down")]

    with pytest.raises(fx.FxRateUnavailable):
        fx.get_usd_per_eur(date(2024, 1, 2))


def test_invalid_rate_rejected(calls):
    calls["queue"] = [FakeResponse(0)]

    with pytest.raises(fx.FxRateUnavailable):
        fx.get_usd_per_eur()


def test_strict_historical_failure_never_returns_todays_rate(calls):
    # Le rattrapage écrirait ce taux pour toujours : un taux du jour à la place d'un taux passé est interdit
    calls["queue"] = [FakeResponse(1.12), requests.ConnectionError("down")]
    fx.get_usd_per_eur()

    with pytest.raises(fx.FxRateUnavailable):
        fx.get_usd_per_eur(date(2024, 1, 2), strict=True)

    assert date(2024, 1, 2) not in fx._historical


def test_slow_fetch_does_not_block_cached_readers(monkeypatch):
    """Le verrou ne couvre pas l'appel réseau : un Frankfurter lent ne bloque pas les autres appelants."""
    import threading
    import time

    fx._latest["rate"] = 1.15
    fx._latest["fetched_at"] = time.monotonic()
    started = threading.Event()
    release = threading.Event()

    def slow_fetch(path):
        started.set()
        release.wait(5)

        return 1.2

    monkeypatch.setattr(fx, "_fetch", slow_fetch)
    worker = threading.Thread(target=fx.get_usd_per_eur, args=(date(2024, 1, 2),))
    worker.start()
    started.wait(5)

    begin = time.monotonic()
    rate = fx.get_usd_per_eur()
    elapsed = time.monotonic() - begin

    release.set()
    worker.join(5)

    assert rate == 1.15
    assert elapsed < 1.0
    assert fx._historical[date(2024, 1, 2)] == 1.2


# ─────────────────────────────────────────────
# Répit après un échec : pas un appel réseau (donc pas un timeout) par requête
# ─────────────────────────────────────────────
@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(fx.time, "monotonic", lambda: now[0])

    return now


def test_failure_with_known_rate_backs_off(calls, clock):
    """Panne de Frankfurter : le taux gardé est servi sans retenter pendant 60 s (avant : un timeout à chaque appel)"""
    calls["queue"] = [FakeResponse(1.15), requests.Timeout("lent")]
    assert fx.get_usd_per_eur() == 1.15

    clock[0] += 7200  # taux périmé
    assert fx.get_usd_per_eur() == 1.15  # tentative qui échoue
    assert len(calls["urls"]) == 2

    for _ in range(5):
        clock[0] += 10
        assert fx.get_usd_per_eur() == 1.15

    assert len(calls["urls"]) == 2  # aucun nouvel appel pendant le répit


def test_retries_after_the_backoff(calls, clock):
    calls["queue"] = [FakeResponse(1.15), requests.Timeout("lent"), FakeResponse(1.30)]
    fx.get_usd_per_eur()

    clock[0] += 7200
    fx.get_usd_per_eur()  # échec

    clock[0] += fx.FAILURE_BACKOFF_SECONDS + 1

    assert fx.get_usd_per_eur() == 1.30
    assert len(calls["urls"]) == 3


def test_failure_without_known_rate_backs_off_too(calls, clock):
    """Redémarrage pendant la panne : plus d'attente de timeout à chaque appel, l'erreur est immédiate"""
    calls["queue"] = [requests.Timeout("lent")]

    with pytest.raises(fx.FxRateUnavailable):
        fx.get_usd_per_eur()

    for _ in range(3):
        clock[0] += 5

        with pytest.raises(fx.FxRateUnavailable):
            fx.get_usd_per_eur()

    assert len(calls["urls"]) == 1


def test_recovers_after_the_backoff_without_known_rate(calls, clock):
    calls["queue"] = [requests.Timeout("lent"), FakeResponse(1.22)]

    with pytest.raises(fx.FxRateUnavailable):
        fx.get_usd_per_eur()

    clock[0] += fx.FAILURE_BACKOFF_SECONDS + 1

    assert fx.get_usd_per_eur() == 1.22


def test_success_clears_the_failure(calls, clock):
    calls["queue"] = [FakeResponse(1.15), requests.Timeout("lent"), FakeResponse(1.30), requests.Timeout("lent")]
    fx.get_usd_per_eur()

    clock[0] += 7200
    fx.get_usd_per_eur()                              # échec
    clock[0] += fx.FAILURE_BACKOFF_SECONDS + 1
    assert fx.get_usd_per_eur() == 1.30               # succès : l'échec est oublié
    assert fx._latest["failed_at"] is None

    clock[0] += 7200
    assert fx.get_usd_per_eur() == 1.30               # nouvelle tentative immédiate (échoue, sert l'ancien taux)
    assert len(calls["urls"]) == 4


def test_failure_does_not_block_historical_rates(calls, clock):
    """Le répit ne concerne que le taux du jour : un taux historique se demande à part"""
    calls["queue"] = [requests.Timeout("lent"), FakeResponse(1.05)]

    with pytest.raises(fx.FxRateUnavailable):
        fx.get_usd_per_eur()

    assert fx.get_usd_per_eur(date(2024, 1, 2)) == 1.05
