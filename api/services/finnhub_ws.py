import asyncio
import json
import os
import time
import pandas as pd
from datetime import datetime, timedelta, timezone
import requests
import websockets
from fastapi import HTTPException
from api.db.db import SessionLocal
from api.db.models import Asset
from api.services.yahoo import get_history, get_histories, last_close
from dotenv import load_dotenv


load_dotenv()

# Cache global des prix reçus par le WS Finnhub (comme pour Binance), avec l'heure de réception (time.monotonic)
prices = {}
price_times = {}

# Prix récupérés en direct sur yfinance (ticker absent du cache) : {symbole: (prix, heure)}, gardés séparés du WS
direct_prices = {}

# Âge max d'un prix Finnhub : au-delà (WS coupé, marché fermé) on passe au cache yfinance
FINNHUB_MAX_AGE = 180

# Âge max du cache yfinance de api.main : rafraîchi toutes les 90s, + la durée du téléchargement (marge)
STOCK_CACHE_MAX_AGE = 180

# Durée de vie d'un prix yfinance direct : évite de redemander le même ticker à chaque appel
DIRECT_PRICE_TTL = 60

# Reconnexion du WS : 5s, 10s, 20s... jusqu'à 5 min ; repart à 5s si la connexion a tenu au moins 1 min
FIRST_RETRY_DELAY = 5
MAX_RETRY_DELAY = 300
STABLE_CONNECTION = 60


def is_fresh(timestamp, max_age):
    """Vrai si l'heure (time.monotonic) date de moins de max_age secondes."""
    return timestamp is not None and time.monotonic() - timestamp <= max_age


async def start_finnhub_ws():
    # Récupère tous les symboles "stock" et "etf" depuis la DB (session fermée tout de suite)
    with SessionLocal() as db:
        symbols = [a.symbol for a in db.query(Asset).filter(Asset.type.in_(["stock", "etf"])).all()]

    url = f"wss://ws.finnhub.io?token={os.getenv('FINNHUB_TOKEN')}"

    async with websockets.connect(url) as ws:
        for s in symbols:
            await ws.send(json.dumps({"type": "subscribe", "symbol": s}))
            await asyncio.sleep(0.05)  # petite pause pour éviter un flood au démarrage

        print(f"[Finnhub WS] Following {len(symbols)} tickers.")

        # Écoute des messages en continu
        async for message in ws:
            data = json.loads(message)
            if "data" in data:
                for d in data["data"]:
                    symbol = d["s"]
                    price = float(d["p"])
                    prices[symbol] = price
                    price_times[symbol] = time.monotonic()


def retry_delay(previous_delay, connected_for):
    """Attente avant de se reconnecter : doublée à chaque échec (plafonnée), remise à zéro si la connexion a tenu."""
    if previous_delay is None or connected_for >= STABLE_CONNECTION:
        return FIRST_RETRY_DELAY

    return min(previous_delay * 2, MAX_RETRY_DELAY)


async def restart_finnhub_ws():
    """Relance le WS en cas de déconnexion, en espaçant les tentatives si elles échouent à la suite (évite le HTTP 429)"""
    delay = None

    while True:
        started = time.monotonic()

        try:
            await start_finnhub_ws()
            error = "connexion fermée par le serveur"
        except Exception as e:
            error = e

        delay = retry_delay(delay, time.monotonic() - started)
        print(f"[Finnhub WS] Erreur : {error}, reconnexion dans {delay}s...")
        await asyncio.sleep(delay)


def run_finnhub_ws():
    """loop = asyncio.get_event_loop()
    loop.create_task(restart_finnhub_ws())"""

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    loop.create_task(restart_finnhub_ws())

    loop.run_forever()


def get_stock_price(symbol: str):
    """Prix d'une action / ETF : prix Finnhub récent -> cache yfinance (~90s) -> requête yfinance directe."""
    # 1. Prix du WS Finnhub, seulement s'il est récent (sinon un WS coupé figerait le prix)
    if symbol in prices and is_fresh(price_times.get(symbol), FINNHUB_MAX_AGE):
        return prices[symbol]

    # 2. Cache yfinance rafraîchi par stock_price_loop (api.main), s'il n'est pas périmé
    import api.main as main

    cached = main.stock_price_cache.get(symbol)

    if cached and is_fresh(main.stock_price_cache_time, STOCK_CACHE_MAX_AGE):
        return cached

    # 3. Requête yfinance directe (cache pas encore chargé au démarrage, ou ticker absent)
    direct = direct_prices.get(symbol)

    if direct and is_fresh(direct[1], DIRECT_PRICE_TTL):
        return direct[0]

    last_quote = last_close(get_history(symbol, period="1d", interval="1m"))

    # Gardé à part : jamais dans prices, sinon il passerait pour un prix Finnhub
    if last_quote is not None:
        direct_prices[symbol] = (last_quote, time.monotonic())

    return last_quote


def get_stock_prices(tickers):
    """Dernier prix de chaque ticker ({symbole: prix ou None}), téléchargés en parallèle dans le pool yfinance."""
    histories = get_histories(tickers, period="1d", interval="1m")

    return {ticker: last_close(df) for ticker, df in histories.items()}


def get_stock_history(symbol:str,period:str,full_history:bool=False):
    # Paramètres compatibles avec Yahoo
    settings = {
        "1h": ("1m", "7d"),
        "12h": ("5m", "60d"),
        "1d": ("15m", "60d"),
        "1w": ("1h", "1y"),
        "1m": ("1d", "1y"),
        "6m": ("1d", "2y"),
        "1y": ("1wk", "5y"),
        "5y": ("1mo", "10y"),
    }

    # calcul diff entre maintenant et il y a X temps
    deltas = {
        "1h": timedelta(hours=1),
        "12h": timedelta(hours=12),
        "1d": timedelta(days=1),
        "1w": timedelta(weeks=1),
        "1m": timedelta(days=30),
        "6m": timedelta(days=182),
        "1y": timedelta(days=365),
        "5y": timedelta(days=365 * 5)
    }

    interval, yf_period = settings[period]
    now = datetime.now(timezone.utc)
    target_time = now - deltas[period]

    df = get_history(symbol, period=yf_period, interval=interval)

    if df.empty:
        raise HTTPException(status_code=404, detail="Aucune donnée trouvée")
    else:
        df.index = pd.to_datetime(df.index, utc=True)

        if period == "1d" and not full_history:
            df_daily = get_history(symbol, period="5d", interval="1d")

            if not df_daily.empty and len(df_daily) >= 2:
                return float(df_daily['Close'].iloc[-2])

            return 0.0

        if full_history:
            # retient que la période mentionnée pour le full (voir dict settings)

            df_filtered = df[df.index >= target_time].copy()

            if df_filtered.empty:
                # Marché fermé : prendre les dernières données disponibles
                n_candles = {"1h": 60, "12h": 144, "1d": 96, "1w": 168, "1m": 30, "6m": 180, "1y": 52, "5y": 60}
                n = n_candles.get(period, 60)
                df_filtered = df.tail(n).copy()

            df_filtered = df_filtered.reset_index()
            df_filtered = df_filtered.rename(columns={df_filtered.columns[0]: 'timestamp'})
            df_filtered.columns = [c.lower() for c in df_filtered.columns]

            # conversion en timestamp unix
            df_filtered['timestamp'] = df_filtered['timestamp'].astype(int) // 10 ** 6

            #data_list = df_filtered.to_dict(orient='records')
            latest_price = get_stock_price(symbol)

            return df_filtered, latest_price

        closest_idx = df.index.get_indexer([target_time], method="nearest")[0]

        past_price = float(df.iloc[closest_idx]["Close"])
        #print(f"Il y a {period} : {round(past_price, 2)} USD")

    return past_price
