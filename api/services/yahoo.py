"""Accès à yfinance via un pool de threads permanent."""
from concurrent.futures import ThreadPoolExecutor
import pandas as pd
import yfinance as yf


MAX_WORKERS = 8

_pool = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="yfinance")


def fetch_history(symbol: str, period: str, interval: str) -> pd.DataFrame:
    """Un appel yfinance pour un ticker : colonnes simples Open/High/Low/Close/Volume (point de mock des tests)."""
    df = yf.Ticker(symbol).history(period=period, interval=interval, actions=False, auto_adjust=True)

    # Bougies journalières ou plus : dates sans fuseau, comme yf.download (sinon RHM.DE à minuit Berlin = veille en UTC)
    if not df.empty and not interval.endswith(("m", "h")):
        df.index = df.index.tz_localize(None)

    return df


def _safe_fetch(symbol: str, period: str, interval: str) -> pd.DataFrame:
    try:
        return fetch_history(symbol, period, interval)
    except Exception as e:
        print(f"❌ {symbol}: Erreur yfinance - {e}")
        return pd.DataFrame()


def get_history(symbol: str, period: str, interval: str) -> pd.DataFrame:
    """Historique d'un ticker. DataFrame vide si pas de données ou erreur."""
    return _pool.submit(_safe_fetch, symbol, period, interval).result()


def get_histories(symbols, period: str, interval: str) -> dict:
    """Historique de plusieurs tickers en parallèle (dans le pool) : {symbole: DataFrame, vide si pas de données}."""
    futures = {symbol: _pool.submit(_safe_fetch, symbol, period, interval) for symbol in symbols}

    return {symbol: future.result() for symbol, future in futures.items()}


def last_bar_time(df: pd.DataFrame):
    """Heure de la dernière bougie avec un cours (pd.Timestamp), None si indisponible."""
    if df.empty or "Close" not in df:
        return None

    closes = df["Close"].dropna()

    if closes.empty or not isinstance(closes.index[-1], pd.Timestamp):
        return None

    return closes.index[-1]


def last_close(df: pd.DataFrame):
    """Dernier cours de clôture arrondi à 2 décimales, None si indisponible."""
    if df.empty or "Close" not in df:
        return None

    closes = df["Close"].dropna()

    if closes.empty:
        return None

    return round(float(closes.iloc[-1]), 2)
