import os
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from fastapi import HTTPException
from api.db.db import begin_immediate
from api.db.models import User, Asset, UserAsset, Trade, UserPosition, Order
from api.services.prices import get_price_for
from api.services.taxes import delete_user_tax_data
from api.services.tax_views import portfolio_tax_fields


FAVORITES_DIR = "api/data/favorites"


def favorites_path(user_id: int) -> str:
    """Fichier JSON des favoris d'un profil (partagé par les routes favoris et delete_profile)."""
    return f"{FAVORITES_DIR}/favorites_{user_id}.json"


ALLOCATION_TYPES = ("crypto", "currency", "stock", "etf")


def holdings_with_prices(db: Session, user_id: int):
    """Positions détenues (quantité > 0) du profil : [(asset, quantité, valeur)], en UNE requête (jointure UserAsset/Asset).

    Une ligne à quantité 0 vaut 0 : l'ignorer ne change aucun total et évite de chercher son prix."""
    rows = (
        db.query(UserAsset, Asset)
        .join(Asset, Asset.id == UserAsset.asset_id)
        .filter(UserAsset.user_id == user_id, UserAsset.quantity > 0.0)
        .all()
    )

    return [(asset, ua.quantity, ua.quantity * (get_price_for(asset) or 0.0)) for ua, asset in rows]


def allocation_from(holdings, total_worth: float):
    """Répartition en % par type d'asset (crypto, currency, stock, etf). 400 si le portfolio est vide."""
    if total_worth == 0:
        raise HTTPException(status_code=400, detail="Erreur : le portfolio est vide")

    by_type = {t: 0 for t in ALLOCATION_TYPES}

    for asset, _, worth in holdings:
        if asset.type in by_type:  # un autre type (ex. commodity) compte dans le total, sans catégorie à lui
            by_type[asset.type] += worth

    return {t: by_type[t] / total_worth * 100 for t in ALLOCATION_TYPES}


def performance_from(total_worth: float, original_amount: int):
    return ((total_worth / original_amount) * 100) - 100


def get_portfolio(user_id: int, db: Session):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Profil introuvable")

    # Une seule lecture des positions et des prix, partagée par la valeur, la performance et la répartition
    holdings = holdings_with_prices(db, user_id)
    total_worth = 0.0
    assets = []

    for asset, quantity, worth in holdings:
        total_worth += worth

        if asset.type == "crypto":
            sector = "Crypto"
        elif asset.type == "etf":
            sector = "ETF"
        else:
            sector = asset.sector

        assets.append({
            "symbol": asset.symbol,
            "name": asset.name,
            "type": asset.type,
            "sector": sector,
            "quantity": quantity,
            "worth": worth
        })

    return {
        "profileName": user.name,
        "assets": assets,
        "total_worth": total_worth,
        "performance": performance_from(total_worth, 2000),
        "allocation": allocation_from(holdings, total_worth),
        **portfolio_tax_fields(db, user, total_worth)
    }


DUPLICATE_NAME_DETAIL = "Un profil avec ce nom existe déjà"


def normalize_profile_name(name: str) -> str:
    """Retire les espaces autour du nom et refuse un nom vide."""
    cleaned = (name or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Le nom du profil ne peut pas être vide")
    return cleaned


def create_profile(name: str, db: Session):
    name = normalize_profile_name(name)
    begin_immediate(db)  # lecture puis écriture : verrou d'écriture d'abord (voir db.begin_immediate)

    existing_user = db.query(User).filter(User.name == name).first()
    if existing_user:
        raise HTTPException(status_code=400, detail=DUPLICATE_NAME_DETAIL)

    # On vérifie le dollar AVANT de créer quoi que ce soit : pas de profil sans solde
    dollar = db.query(Asset).filter(Asset.symbol == "USD").first()
    if dollar is None:
        raise HTTPException(status_code=500, detail="Monnaie USD absente de la base")

    try:
        new_user = User(name=name, tax_regime="BE")  # taxé par défaut (décision 1 du plan)
        db.add(new_user)
        db.flush()  # attribue new_user.id sans commit

        # Solde de départ (2000 USD)
        db.add(UserAsset(user_id=new_user.id, asset_id=dollar.id, quantity=2000))
        db.commit()  # profil + solde en une seule transaction
    except IntegrityError:
        # Deux créations simultanées avec le même nom
        db.rollback()
        raise HTTPException(status_code=400, detail=DUPLICATE_NAME_DETAIL)

    db.refresh(new_user)
    return new_user


def edit_profile(user_id: int, new_name: str, db: Session):
    begin_immediate(db)  # lecture puis écriture : verrou d'écriture d'abord (voir db.begin_immediate)
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Profil introuvable")

    new_name = normalize_profile_name(new_name)

    other_user = db.query(User).filter(User.name == new_name, User.id != user_id).first()
    if other_user:
        raise HTTPException(status_code=400, detail=DUPLICATE_NAME_DETAIL)

    try:
        user.name = new_name
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail=DUPLICATE_NAME_DETAIL)

    db.refresh(user)
    return user


def delete_profile(user_id: int, db: Session):
    begin_immediate(db)  # lecture puis écriture : verrou d'écriture d'abord (voir db.begin_immediate)
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Profil introuvable")

    # suppression des données liées (taxes incluses, dans le même commit : sinon un nouveau profil
    # qui réutilise l'id hériterait des taxes dues et des lots FIFO du profil supprimé)
    delete_user_tax_data(db, user_id)
    db.query(UserAsset).filter(UserAsset.user_id == user.id).delete()
    db.query(Trade).filter(Trade.user_id == user_id).delete()
    db.query(UserPosition).filter(UserPosition.user_id == user_id).delete()
    db.query(Order).filter(Order.user_id == user_id).delete()
    db.delete(user)
    db.commit()

    # Après le commit seulement : si la base échoue, les favoris restent intacts
    try:
        os.remove(favorites_path(user_id))
    except FileNotFoundError:
        pass  # aucun favori enregistré pour ce profil
    except OSError as e:
        print(f"[Profiles] Impossible de supprimer les favoris du profil {user_id} : {e}")


def get_performance(user_id:int,original_amount:int,db:Session):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Profil introuvable")

    total_worth = sum(worth for _, _, worth in holdings_with_prices(db, user_id))

    return performance_from(total_worth, original_amount)


def get_allocation(user_id:int,db:Session):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Profil introuvable")

    holdings = holdings_with_prices(db, user_id)

    return allocation_from(holdings, sum(worth for _, _, worth in holdings))


def get_portfolio_by_asset_type(user_id:int,db:Session):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Profil introuvable")

    portfolio_allocation = {t: 0 for t in ALLOCATION_TYPES}

    for asset, _, worth in holdings_with_prices(db, user_id):
        if asset.type in portfolio_allocation:
            portfolio_allocation[asset.type] += worth

    return portfolio_allocation


def get_profiles(db:Session):
    users = db.query(User).all()
    profiles = []

    for user in users:
        profiles.append({
            "id": user.id,
            "name": user.name
        })

    return users


def get_cash(user_id:int,db:Session):
    result = db.query(UserAsset).filter(UserAsset.user_id == user_id, UserAsset.asset_id == 4).first()

    if result is None:
        raise HTTPException(status_code=404, detail="Cash du profil introuvable")

    return result.quantity or 0.0
