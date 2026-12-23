import math
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from types import SimpleNamespace
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, Depends, HTTPException, Form, Header, Query
from sqlalchemy.orm import Session, joinedload
from api.services.orders import check_triggers, set_protection, delete_order, format_trigger_price
from .db.models import Asset, User, Trade, UserPosition, Order
from .db.db import get_db, engine, SessionLocal
from .db.schema_check import check_schema_is_current
from .services import profiles, taxes, tax_views
from .routes.taxes import router as taxes_router
from .services.tax_lots import MissingTaxLotError
from .services.tax_rules_be import tob_rule
from .services.binance_ws import run_ws
from .services.finnhub_ws import run_finnhub_ws, get_stock_quotes, is_market_closed, CLOSED_REFRESH_INTERVAL
from .services.trade import buy_asset, sell_asset
from .services.prices import get_prix, get_price_for, get_price_history, calculate_percentage, calculate_percentage_bulk
from fastapi.middleware.cors import CORSMiddleware
import os
import json
import time


async def verify_key(x_api_key: str = Header(...)):
    if x_api_key != os.getenv("API_SECRET_KEY"):
        raise HTTPException(status_code=403)
    return x_api_key

load_dotenv()

check_schema_is_current(engine)
app = FastAPI(dependencies=[Depends(verify_key)])

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000","http://127.0.0.1:3000",os.getenv("VPS_IP")], #autorise le site react a interroger
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

stock_price_cache = {}
stock_price_times = {}  # {symbole: heure (time.monotonic) de son dernier rafraîchissement}, absent tant qu'il n'a pas eu lieu
stock_last_bars = {}  # {symbole: heure de sa dernière bougie 1 minute}, sert à détecter le jour de bourse et la fermeture
stock_market_closed = set()  # tickers dont le marché est fermé : rafraîchis moins souvent (voir symbols_due)
percentage_cache = {}


def symbols_due(symbols, now=None):
    """Tickers à rafraîchir ce tour : tous ceux dont le marché est ouvert (ou jamais lus), et les marchés fermés
    seulement toutes les CLOSED_REFRESH_INTERVAL (leurs données ne bougent pas)."""
    now = time.monotonic() if now is None else now

    return [
        s for s in symbols
        if s not in stock_price_times
        or s not in stock_market_closed
        or now - stock_price_times[s] >= CLOSED_REFRESH_INTERVAL
    ]


def refresh_stock_prices(symbols):
    global percentage_cache
    due = symbols_due(symbols)
    now = time.monotonic()

    if due:
        for symbol, (price, last_bar) in get_stock_quotes(due).items():
            stock_price_cache[symbol] = price
            stock_price_times[symbol] = now
            stock_last_bars[symbol] = last_bar

            if is_market_closed(last_bar):
                stock_market_closed.add(symbol)
            else:
                stock_market_closed.discard(symbol)

    with SessionLocal() as db:
        try:
            res = calculate_percentage_bulk(db, stock_last_bars)
            percentage_cache = {item["symbol"]: item["percentage"] for item in res}
        except Exception as e:
            print(f"Erreur cache percentages: {e}")


def count_open_fds():
    """Descripteurs de fichiers ouverts par le process (Linux uniquement, None ailleurs) : surveille les fuites."""
    try:
        return len(os.listdir("/proc/self/fd"))
    except OSError:
        return None


def stock_price_loop():
    while True:
        with SessionLocal() as db:
            symbols = [a.symbol for a in db.query(Asset).filter(
                Asset.type.in_(["stock", "etf"])
            ).all()]
        refresh_stock_prices(symbols)

        none_count = sum(1 for p in stock_price_cache.values() if p is None)
        ok_count = sum(1 for p in stock_price_cache.values() if p is not None)
        fd_count = count_open_fds()
        fd_info = f" | fd={fd_count}" if fd_count is not None else ""
        print(f"[Stock Cache] ✅ {ok_count} prix OK | ❌ {none_count} None{fd_info}")

        time.sleep(90)  # refresh toutes les 1 min 30


@app.on_event("startup")
def startup_event():
    threading.Thread(target=trade_watcher,daemon=True).start()
    threading.Thread(target=run_ws, daemon=True).start()
    threading.Thread(target=run_finnhub_ws, daemon=True).start()
    threading.Thread(target=stock_price_loop, daemon=True).start()

    print("Startup terminé")


@app.get("/api")
def home():
    return {
        "message": "Bienvenue sur le Invest Simulator API !",
        "timestamp": datetime.now(timezone.utc)
    }


def trade_watcher():
    """Boucle infinie qui check les ordres toutes les minutes"""
    print("Watcher démarré...")

    while True:
        # On crée une session manuelle car on est hors du contexte FastAPI
        db = SessionLocal()
        try:
            # Appel de ta fonction globale (sans user_id, pour tout le monde)
            check_triggers(db)
        except Exception as e:
            print(f"Erreur Watcher: {e}")
        finally:
            db.close()  # TRÈS IMPORTANT : Toujours fermer la session

        time.sleep(60)  # Attend 1 minute avant le prochain check


# récup prix d'une crypto
@app.get("/api/assets/{symbol}")
def get_asset_price(symbol: str, db: Session = Depends(get_db)):
    # Pas de check_triggers ici : le watcher s'en charge toutes les minutes
    asset = db.query(Asset).filter(Asset.symbol == symbol.upper()).first()

    if not asset:
        return {"error": "Asset not found"}

    price = 0.0
    try:
        price = get_prix(asset.id)
    except Exception as e:
        print("Echec de la récupération du prix : ",e)

    if asset.type == "crypto":
        sector = "Crypto"
    elif asset.type == "etf":
        sector = "ETF"
    else:
        sector = asset.sector

    return {
        "symbol": asset.symbol,
        "name": asset.name,
        "type": asset.type,
        "sector": sector,
        "price": price,
        **tob_fields(asset)
    }


def tob_fields(asset) -> dict:
    """Catégorie et taux de TOB de l'asset, ceux que le simulateur applique à ses trades.
    Taux None si la catégorie en DB est inconnue : la consultation du prix ne doit pas échouer pour ça."""
    category = taxes.tob_category_for(asset)

    try:
        rate = tob_rule(category)["rate"]
    except ValueError:
        rate = None

    return {"tob_category": category, "tob_rate": rate}


# récup tous les prix en même temps
@app.get("/api/assets")
def get_assets(db: Session = Depends(get_db)):
    assets = db.query(Asset).all()
    result = []

    for a in assets:
        if a.type == "crypto":
            sector = "Crypto"
            price = get_price_for(a)
        elif a.type in ["stock", "etf"]:
            sector = "ETF" if a.type == "etf" else a.sector
            price = stock_price_cache.get(a.symbol, 0.0)  # ✅ cache
        else:
            sector = a.sector
            price = 0.0

        result.append({
            "symbol": a.symbol,
            "name": a.name,
            "type": a.type,
            "sector": sector,
            "price": price
        })

    return result


# récup de tous les prix
@app.get("/api/allprices")
def get_all_asset_prices(db: Session = Depends(get_db)):
    assets = db.query(Asset).all()
    result = {}

    for a in assets:
        if a.type == "crypto":
            result[a.symbol] = get_price_for(a)
        elif a.type in ["stock", "etf"]:
            # Utilise le cache, 0.0 si pas encore chargé
            result[a.symbol] = stock_price_cache.get(a.symbol, 0.0)
        else:
            result[a.symbol] = 0.0

    return result


# récup profil (nom + valeur totale + détails du portfolio)
@app.get("/api/profiles/{user_id}")
def portfolio(user_id: int, db: Session = Depends(get_db)):
    return profiles.get_portfolio(user_id, db)


# récup historique des trades d'un profil
@app.get("/api/profiles/{user_id}/history")
def history(user_id: int,
            limit: int | None = Query(None, ge=1, le=500, description="Ne renvoyer que les N derniers trades, du plus récent au plus ancien"),
            db: Session = Depends(get_db)):
    user = db.query(User).filter(User.id == user_id).first()

    if not user:
        raise HTTPException(status_code=404, detail="Profil introuvable")

    # Trade + Asset en une requête (avant : une requête d'asset par trade)
    query = db.query(Trade, Asset).join(Asset, Asset.id == Trade.asset_id).filter(Trade.user_id == user.id)

    if limit is None:
        query = query.order_by(Trade.id)  # tous les trades, du plus ancien au plus récent (ordre historique)
    else:
        query = query.order_by(Trade.timestamp.desc(), Trade.id.desc()).limit(limit)

    result = []
    tax_by_trade = tax_views.trade_tax_map(db, user.id)

    for trade, asset in query.all():
        trade_taxes = tax_by_trade.get(trade.id, {})

        result.append({
            "symbol": asset.symbol,
            "asset_name": asset.name,
            "side": trade.side,
            "quantity": trade.quantity,
            "price": trade.price,
            "timestamp": trade.timestamp,
            "comment": trade.comment,
            "tob_eur": trade_taxes.get("tob_eur", 0.0),
            "cgt_eur": trade_taxes.get("cgt_eur", 0.0)
        })

    return result


@app.get("/api/profiles/{user_id}/performance")
def performance(user_id:int, db: Session = Depends(get_db)):
    # compte l'argent total investi et mesure la perf en %
    return profiles.get_performance(user_id, 2000, db)


@app.get("/api/performances")
def get_assets_daily_percentages(db: Session = Depends(get_db)):
    if percentage_cache:
        return [{"symbol": s, "percentage": p} for s, p in percentage_cache.items()]

    return calculate_percentage_bulk(db, stock_last_bars)


@app.get("/api/profiles/{user_id}/allocation")
def allocation(user_id: int, db: Session = Depends(get_db)):
    # mesure le % alloué a chaque type d'asset
    return profiles.get_allocation(user_id, db)


@app.get("/api/profiles/{user_id}/assettypes")
def portfolio_assettype(user_id: int, db: Session = Depends(get_db)):
    # renvoie la valeur totale pour chaque type d'asset détenu
    return profiles.get_portfolio_by_asset_type(user_id, db)


@app.get("/api/profiles")
def get_profiles(db: Session = Depends(get_db)):
    return profiles.get_profiles(db)


@app.post("/api/profiles")
def create_profile(name: str = Query(..., min_length=1, max_length=50), db: Session = Depends(get_db)):
    user = profiles.create_profile(name, db)

    return {
        "id": user.id,
        "name": user.name,
        "message": "Profil créé avec succès"
    }


@app.put("/api/profiles/{user_id}/edit")
def edit_profile(user_id: int, new_name: str = Query(..., min_length=1, max_length=50), db: Session = Depends(get_db)):
    user = profiles.edit_profile(user_id, new_name, db)

    return {
        "id": user.id,
        "name": user.name,
        "message": "Nom du profil modifié avec succès"
    }


@app.delete("/api/profiles/{user_id}/delete")
def delete_profile(user_id: int, db: Session = Depends(get_db)):
    profiles.delete_profile(user_id, db)

    return {"message": f"Profil {user_id} supprimé avec succès"}


# acheter un asset
@app.post("/api/buy")
def buy_endpoint(user_id:int = Form(...), symbol:str = Form(...), amount_fiat:float = Form(..., gt=0, allow_inf_nan=False), comment:str = Form(...), currency:str="USD", db: Session = Depends(get_db)):
    symbol_currency = "$"
    symbol = symbol.upper()

    user = db.query(User).filter(User.id == user_id).first()
    asset = db.query(Asset).filter(Asset.symbol == symbol).first()

    asset_amount, price = buy_asset(user,asset,amount_fiat,currency,comment,db)

    # le montant débité, pas un produit recalculé sur des valeurs arrondies
    total_price = amount_fiat

    return {
        "message": "Asset acheté avec succès",
        "symbol": asset.symbol,
        "amount": asset_amount,
        "price": f"{amount_fiat}{symbol_currency}",
        "assetUnitPrice": f"{price}{symbol_currency}",
        "total_price": f"{total_price}{symbol_currency}",
        "comment": comment,
        **taxes.tob_response_fields(db, user_id)
    }


# vendre un asset possédé par le profil
@app.post("/api/sell")
def sell_endpoint(user_id:int = Form(...), symbol:str = Form(...), asset_amount:float = Form(..., gt=0, allow_inf_nan=False), comment:str = Form(...), currency:str="USD",db: Session = Depends(get_db)):
    user = db.query(User).filter(User.id == user_id).first()
    asset = db.query(Asset).filter(Asset.symbol == symbol).first()

    try:
        currency_amount, price = sell_asset(user,asset,asset_amount,currency,comment,db)
    except MissingTaxLotError as e:
        # Historique d'achats non rejoué : python -m api.scripts.build_tax_lots (voir le plan, étape 3)
        raise HTTPException(status_code=409, detail=f"Lots fiscaux manquants, vente refusée : {e}")

    symbol_currency = ""

    if currency == "EUR":
        symbol_currency = "€"
    elif currency == "USD":
        symbol_currency = "$"

    # le montant crédité, pas un produit recalculé sur un prix arrondi
    total_price = currency_amount

    return {
        "message": "Asset vendu avec succès",
        "symbol": asset.symbol,
        "amount": asset_amount,
        "price": f"{price}{symbol_currency}",
        "total_price": f"{total_price}{symbol_currency}",
        "comment": comment,
        "cgt_eur": db.info.get("cgt", 0.0),
        **taxes.tob_response_fields(db, user_id)
    }


# routes des taxes : consultation, règlement, bascule du régime (api/routes/taxes.py)
app.include_router(taxes_router)


# convertir entre USD et EUR
"""@app.post("/api/convert")
def convert(user_id:int, amount:float, from_symbol:str,to_symbol:str,db: Session = Depends(get_db)):
    user = db.query(User).filter(User.id == user_id).first()

    from_symbol_short = ""
    to_symbol_short = ""

    if from_symbol == "USD":
        from_symbol_short = "$"
    elif from_symbol == "EUR":
        from_symbol_short = "€"

    if to_symbol == "USD":
        to_symbol_short = "$"
    elif to_symbol == "EUR":
        to_symbol_short = "€"

    amount_in_new_currency = convert_currencies(amount,from_symbol, to_symbol,user,db)

    return {
        "message": "Conversion réussie",
        "from_symbol": from_symbol,
        "to_symbol": to_symbol,
        "original_amount": f"{amount}{from_symbol_short}",
        "new_amount": f"{amount_in_new_currency}{to_symbol_short}"
    }"""


@app.get("/api/prices/history/{symbol}/{period}")
def get_history(symbol: str, period: str, db: Session = Depends(get_db)):
    asset = db.query(Asset).filter(Asset.symbol == symbol).first()

    if not asset:
        raise HTTPException(status_code=404, detail="Asset introuvable")

    return get_price_history(asset, period)


HISTORY_PERIODS = ["1h", "12h", "1d", "1w", "1m", "6m", "1y", "5y"]

# Pool à part pour les périodes en parallèle : get_price_history attend déjà le pool yfinance, et attendre ce pool
# depuis l'intérieur de lui-même pourrait le bloquer quand il est plein
_history_pool = ThreadPoolExecutor(max_workers=len(HISTORY_PERIODS), thread_name_prefix="history")


def build_history(asset, periods):
    """Prix de l'asset il y a chaque période, calculés en parallèle, + son prix actuel ("now")."""
    # Copie légère : les threads du pool n'ont pas à toucher à l'objet lié à la session de la requête
    snapshot = SimpleNamespace(id=asset.id, symbol=asset.symbol, type=asset.type)
    futures = {period: _history_pool.submit(get_price_history, snapshot, period) for period in periods}
    results = {}

    for period, future in futures.items():
        try:
            results[period] = future.result()
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Echec de la récup de l'historique : {e}")

    results["now"] = get_price_for(snapshot)

    return {
        "symbol": asset.symbol,
        "type": asset.type,
        "history": results
    }


def parse_periods(periods):
    """Périodes demandées ("1h,1d" -> ["1h", "1d"]) ; toutes si le paramètre est absent, 400 si l'une est inconnue."""
    if not periods:
        return HISTORY_PERIODS

    wanted = [p.strip() for p in periods.split(",") if p.strip()]
    unknown = [p for p in wanted if p not in HISTORY_PERIODS]

    if unknown or not wanted:
        raise HTTPException(status_code=400, detail=f"Période inconnue : {', '.join(unknown) or periods}")

    return wanted


PERIODS_QUERY = Query(None, description="Périodes voulues, séparées par des virgules, ex. 1h,1d (défaut : toutes)")


@app.get("/api/prices/history/{symbol}")
def get_global_history(symbol: str, periods: str | None = PERIODS_QUERY, db: Session = Depends(get_db)):
    asset = db.query(Asset).filter(Asset.symbol == symbol).first()

    if not asset:
        raise HTTPException(status_code=404, detail="Asset introuvable")

    return build_history(asset, parse_periods(periods))


@app.get("/api/prices/percentage/{symbol}/{period}")
def get_percentage(symbol: str, period: str, db: Session = Depends(get_db)):
    return calculate_percentage(symbol, period, db)


@app.get("/api/prices/percentage/{symbol}")
def get_all_percentage(symbol: str, periods: str | None = PERIODS_QUERY, db: Session = Depends(get_db)):
    asset = db.query(Asset).filter(Asset.symbol == symbol).first()

    if not asset:
        raise HTTPException(status_code=404, detail="Asset introuvable")

    global_history = build_history(asset, parse_periods(periods))
    now = global_history["history"]["now"]  # déjà calculé avec l'historique : pas un second get_prix

    results = {}

    for period, price in global_history["history"].items():
        if period == "now":
            continue

        try:
            if not price or float(price) == 0:
                results[period] = 0.0
                continue

            percentage = ((now - price) / price) * 100

            if math.isnan(percentage) or math.isinf(percentage):
                results[period] = 0.0
            else:
                results[period] = round(percentage, 2)
        except:
            results[period] = 0.0

    return results


@app.get("/api/prices/chart/{symbol}/{period}")
def chart(symbol: str, period: str, db: Session = Depends(get_db)):
    # récupère les données nécessaires pour que le front trace les graphes
    asset = db.query(Asset).filter(Asset.symbol == symbol).first()
    data, latest_price = get_price_history(asset, period,full_history=True)

    if hasattr(data, "to_dict"):
        data = data.to_dict(orient="records")

    return {
        "symbol": symbol.upper(),
        "period": period,
        "data": data,
        "latest_price": latest_price
    }


@app.post("/api/favorites/{user_id}")
def add_favorite(user_id: int, symbol: str):
    os.makedirs(profiles.FAVORITES_DIR, exist_ok=True)
    path = profiles.favorites_path(user_id)

    if os.path.exists(path):
        with open(path, "r") as f:
            data = json.load(f)
    else:
        data = {"user_id": user_id, "favorites": []}

    if symbol not in data["favorites"]:
        data["favorites"].append(symbol)

    with open(path, "w") as f:
        json.dump(data, f, indent=4)

    return {
        "message": "Favori ajoute",
        "user_id": user_id,
        "favorites": data["favorites"]
    }


@app.delete("/api/favorites/{user_id}/{symbol}")
def remove_favori(user_id: int, symbol: str):
    path = profiles.favorites_path(user_id)

    if not os.path.exists(path):
        return {"favorites": []}

    with open(path, "r") as f:
        data = json.load(f)

    data["favorites"] = [s for s in data["favorites"] if s != symbol]

    with open(path, "w") as f:
        json.dump(data, f, indent=4)

    return {
        "message": "Favori supprime",
        "user_id": user_id,
        "favorites": data["favorites"]
    }


@app.get("/api/favorites/{user_id}")
def get_favorites(user_id: int):
    path = profiles.favorites_path(user_id)

    if not os.path.exists(path):
        return {
            "user_id": user_id,
            "favorites": []
        }

    with open(path, "r") as f:
        return json.load(f)
        
# performance de l'user avec prix moyen
@app.get("/api/profiles/{user_id}/positions")
def performance(user_id:int, db: Session = Depends(get_db)):
    positions = db.query(UserPosition).options(joinedload(UserPosition.asset)).filter(UserPosition.user_id == user_id).all()

    results = []

    for pos in positions:
        current_price = get_price_for(pos.asset)

        if current_price:
            current_value = pos.quantity * current_price
            pnl_amount = current_value - pos.total_cost
            pnl_percent = (pnl_amount / pos.total_cost * 100) if pos.total_cost > 0 else 0

            results.append({
                "symbol": pos.asset.symbol,  # Grâce à ta relationship
                "quantity": round(pos.quantity, 8),
                "pmp": round(pos.pmp, 2),
                "current_price": round(current_price, 2),
                "total_cost": round(pos.total_cost, 2),
                "current_value": round(current_value, 2),
                "pnl_amount": round(pnl_amount, 2),
                "pnl_percent": round(pnl_percent, 2),
                "last_updated": pos.last_updated
            })

    return results


@app.get("/api/profiles/{user_id}/cash")
def cash(user_id:int, db: Session = Depends(get_db)):
    return profiles.get_cash(user_id,db)


@app.post("/api/profiles/{user_id}/orders")
def add_order(user_id: int, symbol:str, order_type:str,
              percentage: float = Query(..., allow_inf_nan=False),
              quantity: float = Query(..., gt=0, allow_inf_nan=False),
              db: Session = Depends(get_db)):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Utilisateur non trouvé")

    asset = db.query(Asset).filter(Asset.symbol == symbol.upper()).first()
    if not asset:
        raise HTTPException(status_code=404, detail="Asset non trouvé")

    try:
        message = set_protection(
            user=user,
            asset=asset,
            order_type=order_type,
            percentage=percentage,
            quantity=quantity,
            db=db
        )
        return {"status": "success", "message": message}
    except HTTPException:
        raise  # garde le code et le message d'origine (400, 404...)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/profiles/{user_id}/orders/{order_id}")
def cancel_order(user_id: int, order_id: int, db: Session = Depends(get_db)):
    delete_order(user_id, order_id, db)
    return {"status": "success", "message": f"Ordre {order_id} annulé"}


@app.get("/api/profiles/{user_id}/orders")
def get_user_orders(user_id: int, db: Session = Depends(get_db)):
    orders = db.query(Order).options(joinedload(Order.asset)).filter(Order.user_id == user_id).all()

    results = []
    for order in orders:
        results.append({
            "id": order.id,
            "symbol": order.asset.symbol,
            "type": order.order_type,
            "target_perc": order.target_percentage,
            "trigger_price": float(format_trigger_price(order.trigger_price)),
            "quantity": order.quantity
        })


    return results


if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
