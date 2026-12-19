"""Calculs fiscaux purs (sans base de données) : arrondis en centimes entiers et TOB."""

import math
from decimal import ROUND_HALF_UP, Decimal

from api.services.tax_rules_be import tob_rule


def round_half_up(x: float) -> int:
    """Montant en unités majeures -> centimes entiers, arrondi au demi supérieur (symétrique pour les négatifs)."""
    if not math.isfinite(x):
        raise ValueError(f"Montant non fini : {x}")

    return int(Decimal(str(x)).scaleb(2).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def cents_to_eur(cents: int) -> float:
    """Centimes entiers -> montant décimal (pour les réponses d'API)."""
    return cents / 100


def _validate(gross_usd: float, usd_per_eur: float) -> None:
    if not math.isfinite(gross_usd) or gross_usd < 0:
        raise ValueError(f"Montant brut invalide : {gross_usd}")

    if not math.isfinite(usd_per_eur) or usd_per_eur <= 0:
        raise ValueError(f"Taux USD/EUR invalide : {usd_per_eur}")


def compute_tob(gross_usd: float, category: str, usd_per_eur: float) -> float:
    """TOB en USD (unités majeures, arrondi au centime) : taux, plafond converti en USD."""
    _validate(gross_usd, usd_per_eur)
    rule = tob_rule(category)
    cap_usd = rule["cap_eur"] * usd_per_eur

    return cents_to_eur(round_half_up(min(gross_usd * rule["rate"], cap_usd)))


def tob_eur_cents(gross_usd: float, category: str, usd_per_eur: float) -> tuple[int, int]:
    """TOB en (centimes EUR, centimes USD) ; le montant en EUR fait foi, l'USD en est dérivé."""
    _validate(gross_usd, usd_per_eur)
    rule = tob_rule(category)
    eur = min(gross_usd / usd_per_eur * rule["rate"], rule["cap_eur"])
    eur_cents = round_half_up(eur)
    usd_cents = round_half_up(eur_cents / 100 * usd_per_eur)

    return eur_cents, usd_cents
