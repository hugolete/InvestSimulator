"""Routes des taxes belges (contrat : TAX_API_CONTRACT). À inclure dans l'app avec app.include_router."""
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from api.db.db import get_db
from api.services import taxes

router = APIRouter()


class SettleBody(BaseModel):
    expected_outstanding_eur: float = Field(allow_inf_nan=False)
    amount_eur: Optional[float] = Field(default=None, allow_inf_nan=False)
    source: Literal["frontend", "discord", "api"] = "api"
    request_id: str = Field(min_length=1, max_length=200)


class TaxRegimeBody(BaseModel):
    tax_regime: Optional[str] = None


@router.get("/api/profiles/{user_id}/taxes")
def get_taxes(user_id: int, year: Optional[int] = None, db: Session = Depends(get_db)):
    return taxes.get_tax_summary(db, user_id, year)


@router.get("/api/profiles/{user_id}/taxes/events")
def get_tax_events(
    user_id: int,
    year: Optional[int] = None,
    tax_type: Optional[str] = Query(None, alias="type"),  # ?type=... dans l'URL, sans masquer le builtin type
    asset: Optional[str] = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    taxes.get_user_or_404(db, user_id)

    return taxes.list_events(db, user_id, year, tax_type, asset, limit, offset)


@router.get("/api/profiles/{user_id}/taxes/disposals")
def get_tax_disposals(user_id: int, year: Optional[int] = None, db: Session = Depends(get_db)):
    taxes.get_user_or_404(db, user_id)

    return taxes.list_disposals(db, user_id, year)


@router.post("/api/profiles/{user_id}/taxes/settle")
def settle(user_id: int, body: SettleBody, db: Session = Depends(get_db)):
    user = taxes.get_user_or_404(db, user_id)

    return taxes.settle_taxes(db, user, body.expected_outstanding_eur, body.amount_eur, body.source, body.request_id)


@router.put("/api/profiles/{user_id}/tax")
def put_tax_regime(user_id: int, body: TaxRegimeBody, db: Session = Depends(get_db)):
    user = taxes.get_user_or_404(db, user_id)

    return taxes.set_tax_regime(db, user, body.tax_regime)
