import math
import threading
import time
from api.db.db import SessionLocal
from api.db.models import Asset
from api.services.binance_ws import get_crypto_price, get_crypto_change, get_binance_history
from api.services.finnhub_ws import get_stock_price, get_stock_history
from api.services.yahoo import get_histories

# Clôture de la veille des actions/ETF : {symbole: (prix, jour de bourse)} — voir get_previous_closes
prev_close_cache = {}


def get_price_for(asset, strict: bool = False):
    """Prix d'un asset déjà chargé (pas de session) : à préférer à get_prix dans les boucles, qui ont déjà l'asset.
    strict : prix pour exécuter un trade ou un ordre (voir finnhub_ws.get_stock_price)."""
    price = 0.0

    if asset.type == "crypto":
        new_symbol = asset.symbol + "USDT"  # rajout du USDT pour la rech binance
        price = get_crypto_price(new_symbol.upper())  # prix live via Binance
    elif asset.type == "stock" or asset.type == "etf" or asset.type == "commodity":
        # strict passé seulement s'il est demandé : les appels d'affichage restent get_stock_price(symbole)
        price = get_stock_price(asset.symbol.upper(), strict=True) if strict else get_stock_price(asset.symbol.upper())
    elif asset.type == "currency":
        price = 1.0  # USD/EUR treated as 1:1 for portfolio valuation
    else:
        raise Exception("Type d'asset invalide")

    return price


def get_prix(asset_id:int, strict: bool = False):
    """Prix d'un asset à partir de son id (charge l'asset dans une session courte, fermée avant le calcul du prix :
    il peut télécharger sur Yahoo). strict : prix pour exécuter un trade ou un ordre."""
    with SessionLocal() as db:
        asset = db.query(Asset).filter(Asset.id == asset_id).first()

    return get_price_for(asset, strict=True) if strict else get_price_for(asset)


# Historique déjà téléchargé : {(symbole, période, full_history): (données, heure time.monotonic)}.
# Les périodes courtes bougent vite, les longues presque pas.
_history_cache = {}
_history_lock = threading.Lock()
HISTORY_TTL = {"1h": 60, "12h": 60, "1d": 60, "1w": 600, "1m": 600, "6m": 3600, "1y": 3600, "5y": 3600}
HISTORY_CACHE_MAX_ENTRIES = 1000  # au-delà, on purge les entrées périmées (chaque entrée garde un DataFrame ou des bougies)


def _download_history(asset, period: str, full_history: bool):
    """Téléchargement des données de l'historique, sans le dernier prix (qui, lui, ne doit jamais être caché)."""
    if asset.type == "crypto":
        if full_history:
            return get_binance_history(asset.symbol, period, full_history=True)

        candles = get_binance_history(asset.symbol, period)
        return candles[0]["open"]

    if full_history:
        data, _ = get_stock_history(asset.symbol, period, full_history=True)  # dataframe, dernier prix (ignoré)
        return data

    return get_stock_history(asset.symbol, period)  # juste le prix X temps dans le passé


def get_price_history(asset, period:str, full_history:bool=False):
    # renvoie un tuple quand full history = true, un élément unique si full history = false
    if asset.type not in ("crypto", "stock", "etf"):
        return 0

    # Prix d'hier d'une action / ETF : la même clôture que les variations du dashboard (pas deux valeurs différentes
    # pour le même actif), téléchargée une fois par jour de bourse au lieu de toutes les minutes
    if period == "1d" and not full_history and asset.type in ("stock", "etf"):
        return get_previous_close(asset.symbol) or 0.0

    key = (asset.symbol, period, full_history)
    ttl = HISTORY_TTL.get(period, 60)

    with _history_lock:
        entry = _history_cache.get(key)

    if entry is not None and time.monotonic() - entry[1] <= ttl:
        data = entry[0]
    else:
        data = _download_history(asset, period, full_history)  # une erreur n'est pas mise en cache

        with _history_lock:
            if len(_history_cache) >= HISTORY_CACHE_MAX_ENTRIES:
                now = time.monotonic()
                for k in [k for k, (_, t) in _history_cache.items() if now - t > HISTORY_TTL.get(k[1], 60)]:
                    del _history_cache[k]

            _history_cache[key] = (data, time.monotonic())

    if full_history:
        # le dernier prix est recalculé à chaque appel : le graphique reste à jour même avec des bougies en cache
        return data, get_price_for(asset)

    return data


def calculate_percentage(symbol: str, period: str, db):
    asset = db.query(Asset).filter(Asset.symbol == symbol).first()
    if not asset:
        return 0.0
    try:
        before = get_price_history(asset, period)
        now = get_prix(asset.id)

        if now is None or before is None:
            return 0.0

        b_val = float(before)
        if b_val == 0:
            return 0.0

        percentage = ((now - b_val) / b_val) * 100

        import math
        if math.isnan(percentage) or math.isinf(percentage):
            return 0.0

        return round(percentage, 2)
    except Exception:
        return 0.0


def trading_day(last_bar):
    """Jour de bourse d'une bougie (date locale de la place), None si la bougie est inconnue."""
    return last_bar.date() if last_bar is not None else None


def previous_close_from(closes, day):
    """Clôture de la veille du jour de bourse `day`, à partir des clôtures journalières (None si pas assez de données).

    D'habitude la dernière ligne est le jour en cours : la veille est l'avant-dernière. Mais juste après l'ouverture,
    Yahoo peut déjà servir les bougies 1 minute du jour sans la ligne journalière du jour : la dernière ligne est alors
    déjà la veille. Sans ce test, la clôture d'avant-hier serait gardée en cache pour toute la journée."""
    if closes is None or closes.empty:
        return None

    last_row = closes.index[-1]
    last_row_day = last_row.date() if hasattr(last_row, "date") else None

    if day is not None and last_row_day is not None and last_row_day < day:
        return float(closes.iloc[-1])

    if len(closes) < 2:
        return None

    return float(closes.iloc[-2])


def get_previous_close(symbol):
    """Clôture de la veille d'une action / ETF, du même cache que les variations du dashboard (voir get_previous_closes)."""
    import api.main as main  # import tardif : api.main importe ce module

    return get_previous_closes([symbol], main.stock_last_bars).get(symbol)


def get_previous_closes(symbols, last_bars):
    """Clôture de la veille de chaque ticker ({symbole: prix ou None}).

    Elle ne change qu'une fois par jour de bourse : on ne la retélécharge que si le jour de la dernière bougie 1 minute
    (last_bars) n'est plus celui de la valeur gardée. Bourse fermée ou férié, le jour ne change pas : aucun appel."""
    to_download = []

    for symbol in symbols:
        cached = prev_close_cache.get(symbol)
        day = trading_day(last_bars.get(symbol))

        # Jour inconnu (pas de bougie) : on garde la valeur déjà connue, sinon on tente un téléchargement
        if cached is None or (day is not None and cached[1] != day):
            to_download.append(symbol)

    if to_download:
        histories = get_histories(to_download, period="5d", interval="1d")

        for symbol, df in histories.items():
            closes = df["Close"].dropna() if not df.empty and "Close" in df else None
            day = trading_day(last_bars.get(symbol))
            prev_close = previous_close_from(closes, day)

            if prev_close is None:
                continue  # pas de valeur : on réessaie au prochain passage

            prev_close_cache[symbol] = (prev_close, day)

    return {symbol: prev_close_cache[symbol][0] if symbol in prev_close_cache else None for symbol in symbols}


def calculate_percentage_bulk(db, last_bars=None):
    """Variation sur 24h de chaque asset. last_bars : {symbole: heure de la dernière bougie 1 minute} (voir api.main)."""
    last_bars = last_bars or {}
    assets = db.query(Asset).all()
    results = []

    crypto_assets = [a for a in assets if a.type == "crypto"]
    stock_assets = [a for a in assets if a.type in ["stock", "etf"]]
    other_assets = [a for a in assets if a.type not in ["crypto", "stock", "etf"]]

    # --- CRYPTO : variation 24h glissante envoyée par le WS Binance ---
    for asset in crypto_assets:
        change = get_crypto_change(asset.symbol.upper() + "USDT")

        if change is not None and not math.isnan(change):
            results.append({"symbol": asset.symbol, "percentage": round(change, 2)})
            continue

        # Pas encore de message du WS (démarrage) : calcul via les bougies Binance
        try:
            before = get_price_history(asset, "1d")
            now = get_price_for(asset)
            if not before or not now or float(before) == 0:
                results.append({"symbol": asset.symbol, "percentage": 0.0})
                continue
            pct = ((now - float(before)) / float(before)) * 100
            results.append({"symbol": asset.symbol, "percentage": round(pct, 2) if not math.isnan(pct) else 0.0})
        except:
            results.append({"symbol": asset.symbol, "percentage": 0.0})

    # --- STOCKS/ETF : clôture de la veille gardée en cache (téléchargée une fois par jour de bourse) ---
    if stock_assets:
        symbols = [a.symbol for a in stock_assets]
        try:
            previous_closes = get_previous_closes(symbols, last_bars)

            for asset in stock_assets:
                try:
                    before = previous_closes.get(asset.symbol)

                    if before is None:
                        results.append({"symbol": asset.symbol, "percentage": 0.0})
                        continue

                    now = get_price_for(asset)  # depuis le cache

                    if not before or not now or before == 0:
                        results.append({"symbol": asset.symbol, "percentage": 0.0})
                        continue

                    pct = ((now - before) / before) * 100

                    if math.isnan(pct) or math.isinf(pct):
                        results.append({"symbol": asset.symbol, "percentage": 0.0})
                    else:
                        results.append({"symbol": asset.symbol, "percentage": round(pct, 2)})
                except:
                    results.append({"symbol": asset.symbol, "percentage": 0.0})

        except Exception as e:
            print(f"Erreur bulk download: {e}")
            for asset in stock_assets:
                results.append({"symbol": asset.symbol, "percentage": 0.0})

    for asset in other_assets:
        results.append({"symbol": asset.symbol, "percentage": 0.0})

    return results
