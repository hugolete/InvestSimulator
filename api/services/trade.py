import math
from datetime import datetime
from fastapi import HTTPException
import requests
from sqlalchemy.orm import Session
from api.db.db import begin_immediate
from api.db.models import Trade, UserAsset, Asset, UserPosition
from api.services.prices import get_prix
from api.services.tax_lots import QUANTITY_EPSILON, add_tob_to_year, book_cgt_ytd, record_buy, record_sell
from api.services.tax_math import round_half_up
from api.services.taxes import is_taxed, book_tob, get_rate_or_503, tax_year_of

# QUANTITY_EPSILON (tolérance sur les quantités détenues : /positions arrondit à 8 décimales,
# écart jusqu'à 5e-9, et le bouton "Max" du front ou un bot renvoie cette valeur arrondie)
# est définie dans tax_lots et réexportée ici.


def ensure_positive_amount(value, label: str):
    """Refuse les montants <= 0, NaN ou infinis (sinon un montant négatif crée de l'argent)."""
    try:
        valid = math.isfinite(value) and value > 0
    except TypeError:
        valid = False

    if not valid:
        raise HTTPException(status_code=400, detail=f"{label} invalide : doit être un nombre strictement positif")


def round_price(price: float) -> float:
    """Prix unitaire renvoyé aux clients : 2 décimales, 6 sous 1 $ (sinon 0,1312 $ devient 0,13 $)."""
    return round(price, 2 if abs(price) >= 1 else 6)


def book_tob_counter(db: Session, user, trade, tob) -> None:
    """Reporte la TOB qui vient d'être inscrite ((eur, usd) ou None) dans le compteur annuel."""
    if tob:
        add_tob_to_year(db, user.id, tax_year_of(trade.timestamp), round_half_up(tob[0]))


def usd_per_currency_unit(symbol: str, usd_per_eur: float) -> float:
    """Valeur en USD d'une unité de la monnaie du trade. Les prix des actifs sont en USD : un montant
    en EUR doit être converti, sinon la quantité, la TOB et le coût du lot seraient faux."""
    if symbol == "USD":
        return 1.0

    if symbol == "EUR":
        return usd_per_eur

    raise HTTPException(status_code=400, detail=f"Monnaie non supportée pour un trade : {symbol} (USD ou EUR)")


def buy_asset(user,asset,amount_fiat:float,currency:str,comment:str,db:Session):
    ensure_positive_amount(amount_fiat, "Montant d'achat")

    # Taux EUR/USD récupéré AVANT toute requête (appel réseau : aucun verrou tenu pendant l'attente) ;
    # pour tous les profils, car les lots FIFO sont tenus même pour un profil non taxé
    usd_per_eur = get_rate_or_503(db)

    if user is None or asset is None:
        raise HTTPException(status_code=400, detail="Utilisateur ou asset inexistant")

    # Prix récupéré AVANT le verrou, comme le taux : si le cache est vide, get_prix peut télécharger
    # depuis Yahoo (plusieurs secondes) et bloquerait tous les autres écrivains (watcher, bot, règlement).
    # strict : jamais le cache ~30 min d'un marché fermé, qui vaudrait encore le cours de la veille à l'ouverture
    price = get_prix(asset.id, strict=True)

    if price is None:
        raise HTTPException(status_code=404, detail=f"Impossible de récupérer le prix pour {asset.symbol}")

    # Verrou d'écriture pris avant la première lecture : un trade concurrent attend au lieu d'échouer
    begin_immediate(db)

    # vérifier que l’utilisateur possède assez de fonds
    currency_symbol = currency.upper()
    currency = db.query(Asset).filter(Asset.symbol == currency_symbol).first()

    if currency is None:
        raise HTTPException(status_code=400, detail="Monnaie inexistante")

    usd_per_unit = usd_per_currency_unit(currency_symbol, usd_per_eur)

    currency_user = db.query(UserAsset).filter(UserAsset.user_id == user.id,UserAsset.asset_id == currency.id).first()

    if currency_user is None:
        raise HTTPException(status_code=400, detail="Monnaie inexistante")

    if not currency_user or amount_fiat > currency_user.quantity + QUANTITY_EPSILON:
        raise HTTPException(status_code=400,detail="Fonds insuffisants pour acheter")

    # Montant arrondi un poil au-dessus du solde (bouton "Max" : floor à 8 décimales puis /1e8 peut
    # remonter de ~1e-11) : on dépense exactement la totalité, comme pour la vente
    if amount_fiat > currency_user.quantity:
        amount_fiat = currency_user.quantity

    db.info["tob"] = None
    db.info["cgt"] = 0.0

    try:
        # montant converti en USD (prix des actifs en USD) ; la monnaie du profil est débitée de amount_fiat
        amount_usd = amount_fiat * usd_per_unit
        asset_amount = amount_usd / price

        trade = Trade(
            user_id=user.id,
            asset_id=asset.id,
            side="BUY",
            quantity=asset_amount,
            price=price,
            comment=comment,
            usd_per_eur=usd_per_eur
        )

        db.add(trade)

        # actualisation table user_assets
        assetToUpdate = db.query(UserAsset).filter(UserAsset.user_id == user.id, UserAsset.asset_id == asset.id).first()

        if assetToUpdate:
            assetToUpdate.quantity += asset_amount
        else:
            assetToUpdate = UserAsset(
                user_id=user.id,
                asset_id=asset.id,
                quantity=asset_amount
            )
            db.add(assetToUpdate)

        # actualisation user_positions
        pos = db.query(UserPosition).filter(UserPosition.user_id == user.id, UserPosition.asset_id == asset.id).first()

        if pos:
            # On calcule le nouveau coût total : (Ancien Qté * Ancien PMP) + Nouveau Cash investi
            current_total_cost = pos.quantity * pos.pmp
            new_total_cost = current_total_cost + amount_usd
            pos.quantity += asset_amount
            pos.pmp = new_total_cost / pos.quantity  # Nouveau PMP
            pos.total_cost = new_total_cost
            pos.last_updated = datetime.now()
        else:
            # Première fois qu'on achète cet asset
            new_pos = UserPosition(
                user_id=user.id,
                asset_id=asset.id,
                quantity=asset_amount,
                pmp=price,  # Le PMP initial est le prix d'achat
                total_cost=amount_usd,
                last_updated=datetime.now()
            )
            db.add(new_pos)

        # enlever la currency utilisée pour l'achat
        currency_user.quantity -= amount_fiat

        # TOB inscrite au registre dans la même transaction que le trade (la trésorerie n'est pas touchée)
        db.flush()  # attribue trade.id
        tob = book_tob(db, user, asset, trade, amount_usd, usd_per_eur)
        db.info["tob"] = tob
        book_tob_counter(db, user, trade, tob)

        # lot FIFO de cet achat (tous profils)
        record_buy(db, user, asset, trade, usd_per_eur)

        db.commit()

        return round(asset_amount, 5), round_price(price)
    except Exception as e:
        db.rollback()
        raise e


def sell_asset(user,asset,amount_asset:float,currency:str,comment:str,db:Session):
    ensure_positive_amount(amount_asset, "Quantité à vendre")

    # Taux EUR/USD récupéré AVANT toute requête (appel réseau : aucun verrou tenu pendant l'attente) ;
    # pour tous les profils, car les lots FIFO sont tenus même pour un profil non taxé
    usd_per_eur = get_rate_or_503(db)

    if user is None or asset is None:
        raise HTTPException(status_code=400, detail="Utilisateur ou asset inexistant")

    # Prix récupéré AVANT le verrou, comme le taux, et strict (voir buy_asset)
    price = get_prix(asset.id, strict=True)

    if price is None:
        raise HTTPException(status_code=404, detail=f"Impossible de récupérer le prix pour {asset.symbol}")

    # Verrou d'écriture pris avant la première lecture : un trade concurrent (watcher des stop-loss,
    # bot, front) attend au lieu d'échouer
    begin_immediate(db)

    # vérifier que l’utilisateur possède assez de l'asset qu'il veut vendre
    assetToUpdate = db.query(UserAsset).filter(UserAsset.user_id == user.id, UserAsset.asset_id == asset.id).first()

    if not assetToUpdate or assetToUpdate.quantity <= 0 or amount_asset > assetToUpdate.quantity + QUANTITY_EPSILON:
        raise HTTPException(status_code=400,detail="Fonds insuffisants pour vendre")

    # Quantité arrondie un poil au-dessus de ce qui est détenu : on vend exactement la totalité
    if amount_asset > assetToUpdate.quantity:
        amount_asset = assetToUpdate.quantity

    if assetToUpdate is None:
        raise HTTPException(status_code=400, detail="Cet utilisateur ne possède pas l'asset a vendre")

    # récup monnaie voulue par l'user
    currency_symbol = currency.upper()
    currency = db.query(Asset).filter(Asset.symbol == currency_symbol).first()

    if currency is None:
        raise HTTPException(status_code=400, detail="Monnaie inexistante")

    currency_user = db.query(UserAsset).filter(UserAsset.user_id == user.id,UserAsset.asset_id == currency.id).first()  # monnaie de l'user

    if currency_user is None:
        raise HTTPException(status_code=400, detail="Monnaie inexistante")

    usd_per_unit = usd_per_currency_unit(currency_symbol, usd_per_eur)
    db.info["tob"] = None
    db.info["cgt"] = 0.0

    try:
        # produit en USD (base de la TOB), puis converti dans la monnaie créditée au profil
        proceeds_usd = amount_asset * price
        currency_amount = proceeds_usd / usd_per_unit

        trade = Trade(
            user_id=user.id,
            asset_id=asset.id,
            side="SELL",
            quantity=amount_asset,
            price=price,
            comment=comment,
            usd_per_eur=usd_per_eur
        )

        db.add(trade)

        # actualisation table user_assets
        assetToUpdate.quantity -= amount_asset

        # actualisation table user_positions
        pos = db.query(UserPosition).filter(UserPosition.user_id == user.id, UserPosition.asset_id == asset.id).first()

        if pos:
            pos.quantity -= amount_asset
            pos.total_cost = pos.quantity * pos.pmp
            pos.last_updated = datetime.now()

            # Si on a tout vendu (ou presque, à cause des arrondis float)
            if pos.quantity <= 0.00000001:
                db.delete(pos)  # On nettoie la table pour Grok

        # ajouter la currency obtenue avec la vente
        currency_user.quantity += currency_amount

        # TOB inscrite au registre dans la même transaction que le trade (la trésorerie n'est pas touchée)
        db.flush()  # attribue trade.id
        tob = book_tob(db, user, asset, trade, proceeds_usd, usd_per_eur)
        db.info["tob"] = tob
        book_tob_counter(db, user, trade, tob)

        # consommation FIFO des lots, puis impôt sur les plus-values cumulé de l'année (profil taxé)
        record_sell(db, user, asset, trade, usd_per_eur)

        if is_taxed(user):
            db.info["cgt"] = book_cgt_ytd(db, user, trade, usd_per_eur)

        db.commit()

        return round(currency_amount, 2), round_price(price)
    except Exception as e:
        db.rollback()
        raise e


def convert_currencies(amount: float,from_symbol:str,to_symbol:str,user,db:Session) -> float:
    # convertir eur/usd et usd/eur
    try:
        if from_symbol == to_symbol:
            raise HTTPException(status_code=400,detail="Même monnaie")

        rate = get_fiat_rate(from_symbol,to_symbol)

        if rate is None:
            raise HTTPException(status_code=400,detail=f"Erreur de conversion {from_symbol}->{to_symbol} : taux non trouvé")

        amount_in_new_currency = amount * rate

        dollarUpdate = db.query(UserAsset).filter(UserAsset.user_id == user.id, UserAsset.asset_id == 4).first()
        euroUpdate = db.query(UserAsset).filter(UserAsset.user_id == user.id, UserAsset.asset_id == 11).first()

        if euroUpdate is None:
            # créer ligne euro dans la db
            new_euro = UserAsset(user_id=user.id, asset_id=11, quantity=0)
            db.add(new_euro)
            db.commit()
            db.refresh(new_euro)
            euroUpdate = new_euro

        if from_symbol == "EUR":
            if amount > euroUpdate.quantity:
                raise HTTPException(status_code=400,detail="Fonds insuffisants pour convertir")

            dollarUpdate.quantity += amount_in_new_currency
            euroUpdate.quantity -= amount
        elif from_symbol == "USD":
            if amount > dollarUpdate.quantity:
                raise HTTPException(status_code=400,detail="Fonds insuffisants pour convertir")

            dollarUpdate.quantity -= amount
            euroUpdate.quantity += amount_in_new_currency
        else:
            raise HTTPException(status_code=400,detail="Symbole inconnu")

        db.commit()
        db.refresh(dollarUpdate)
        db.refresh(euroUpdate)

        return round(amount_in_new_currency, 2)

    except HTTPException:
        # relance les erreurs HTTP pour que FastAPI les gère
        raise
    except Exception as e:
        print(f"Erreur de conversion {from_symbol}->{to_symbol} : {e}")

    return amount


def get_fiat_rate(from_symbol: str, to_symbol: str) -> float:
    url = f"https://api.frankfurter.app/latest?from={from_symbol}&to={to_symbol}"
    with requests.get(url, timeout=5) as response:
        data = response.json()

    return data["rates"][to_symbol]
