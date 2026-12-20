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
from api.services.yahoo import get_history, get_histories, last_bar_time, last_close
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

# Marché fermé (dernière bougie 1 minute plus vieille que ça) : ticker rafraîchi tous les CLOSED_REFRESH_INTERVAL au lieu de 90s.
# Seuil large : Yahoo sert certaines places (ex. Euronext, Xetra) avec ~15 min de retard, un marché ouvert ne doit pas passer pour fermé.
MARKET_CLOSED_AFTER = 30 * 60
CLOSED_REFRESH_INTERVAL = 30 * 60

# Durée de vie d'un prix yfinance direct : évite de redemander le même ticker à chaque appel
DIRECT_PRICE_TTL = 60

# Durée de vie d'un échec de requête directe (pas de données, erreur Yahoo) : court, pour qu'un achat refusé pour un
# incident passager ne reste pas bloqué longtemps
DIRECT_FAILURE_TTL = 120

# Reconnexion du WS : 5s, 10s, 20s... jusqu'à 5 min ; repart à 5s si la connexion a tenu au moins 1 min
FIRST_RETRY_DELAY = 5
MAX_RETRY_DELAY = 300
STABLE_CONNECTION = 60


def is_fresh(timestamp, max_age):
    """Vrai si l'heure (time.monotonic) date de moins de max_age secondes."""
    return timestamp is not None and time.monotonic() - timestamp <= max_age


def is_market_closed(last_bar, now=None):
    """Vrai si la dernière bougie 1 minute (pd.Timestamp) est trop ancienne : le marché de ce ticker est fermé.
    Inconnue (pas de données) = considéré ouvert, pour ne pas ralentir un ticker qu'on n'a jamais pu lire."""
    if last_bar is None:
        return False

    last_bar = pd.Timestamp(last_bar)
    last_bar = last_bar.tz_localize("UTC") if last_bar.tzinfo is None else last_bar
    now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")

    return (now - last_bar).total_seconds() > MARKET_CLOSED_AFTER


def stock_cache_max_age(closed):
    """Âge max du cache yfinance d'un ticker : un ticker au marché fermé n'est rafraîchi que tous les CLOSED_REFRESH_INTERVAL."""
    return CLOSED_REFRESH_INTERVAL + STOCK_CACHE_MAX_AGE if closed else STOCK_CACHE_MAX_AGE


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


def get_stock_price(symbol: str, strict: bool = False):
    """Prix d'une action / ETF : prix Finnhub récent -> cache yfinance (~90s) -> requête yfinance directe.

    strict : prix pour exécuter un trade ou un ordre. Le cache d'un ticker au marché fermé (gardé ~30 min) n'est alors
    accepté que s'il a moins de STOCK_CACHE_MAX_AGE : à l'ouverture, on ne trade pas au cours de la veille."""
    # 1. Prix du WS Finnhub, seulement s'il est récent (sinon un WS coupé figerait le prix)
    if symbol in prices and is_fresh(price_times.get(symbol), FINNHUB_MAX_AGE):
        return prices[symbol]

    # 2. Cache yfinance rafraîchi par stock_price_loop (api.main), s'il n'est pas périmé
    import api.main as main

    cached = main.stock_price_cache.get(symbol)
    closed = symbol in main.stock_market_closed
    max_age = STOCK_CACHE_MAX_AGE if strict else stock_cache_max_age(closed)

    if cached and is_fresh(main.stock_price_times.get(symbol), max_age):
        return cached

    # 3. Requête yfinance directe (cache pas encore chargé au démarrage, ou ticker absent)
    direct = direct_prices.get(symbol)

    # Un échec (None) est retenu aussi, moins longtemps : sans ça un ticker sans données (ex. BZ=F) relançait
    # un téléchargement Yahoo à chaque appel
    if direct and is_fresh(direct[1], DIRECT_PRICE_TTL if direct[0] is not None else DIRECT_FAILURE_TTL):
        return direct[0]

    df = get_history(symbol, period="1d", interval="1m")
    last_quote = last_close(df)

    # Gardé à part : jamais dans prices, sinon il passerait pour un prix Finnhub
    direct_prices[symbol] = (last_quote, time.monotonic())

    # Le ticker passait pour fermé mais a une bougie récente : le marché a rouvert. Le cache est mis à jour et le ticker
    # sort des marchés fermés, pour que la boucle reprenne ses rafraîchissements toutes les 90s
    last_bar = last_bar_time(df)

    if closed and last_quote is not None and last_bar is not None and not is_market_closed(last_bar):
        main.stock_price_cache[symbol] = last_quote
        main.stock_price_times[symbol] = time.monotonic()
        main.stock_last_bars[symbol] = last_bar
        main.stock_market_closed.discard(symbol)

    return last_quote


def get_stock_quotes(tickers):
    """Dernier prix et heure de la dernière bougie de chaque ticker ({symbole: (prix, heure)}, None si indisponible),
    téléchargés en parallèle dans le pool yfinance."""
    histories = get_histories(tickers, period="1d", interval="1m")

    return {ticker: (last_close(df), last_bar_time(df)) for ticker, df in histories.items()}


def get_stock_prices(tickers):
    """Dernier prix de chaque ticker ({symbole: prix ou None})."""
    return {ticker: price for ticker, (price, _) in get_stock_quotes(tickers).items()}


def get_stock_history(symbol:str,period:str,full_history:bool=False):
    # Paramètres compatibles avec Yahoo
    # (intervalle, durée téléchargée) : la durée couvre juste la période demandée, avec de la marge pour les week-ends/fériés
    settings = {
        "1h": ("1m", "5d"),
        "12h": ("5m", "5d"),
        "1d": ("15m", "5d"),
        "1w": ("1h", "1mo"),
        "1m": ("1d", "3mo"),
        "6m": ("1d", "1y"),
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

    # Prix d'hier : la clôture de la veille suffit, inutile de télécharger les bougies de 15 minutes avant
    if period == "1d" and not full_history:
        df_daily = get_history(symbol, period="5d", interval="1d")

        if not df_daily.empty and len(df_daily) >= 2:
            return float(df_daily['Close'].iloc[-2])

        return 0.0

    df = get_history(symbol, period=yf_period, interval=interval)

    if df.empty:
        raise HTTPException(status_code=404, detail="Aucune donnée trouvée")
    else:
        df.index = pd.to_datetime(df.index, utc=True)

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
