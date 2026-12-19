"""Règles fiscales belges : le seul endroit qui contient des chiffres, indexés par année."""

import logging
from datetime import date

logger = logging.getLogger(__name__)

TOB_CATEGORIES = {
    "stock":       {"rate": 0.0035, "cap_eur": 1600},   # actions, ETF hors EEE (SPY, RSP…), ETC
    "etf_eea":     {"rate": 0.0012, "cap_eur": 1300},   # ETF domiciliés EEE, obligations, fonds de distribution
    "fund_be_acc": {"rate": 0.0132, "cap_eur": 4000},   # parts de capitalisation de fonds enregistrés en Belgique
    "none":        {"rate": 0.0,    "cap_eur": 0},      # crypto, fiat
}

# Clé = année de revenus (année civile de la cession). Exercice d'imposition = année + 1.
# Montants officiels (circulaire 2026/C/74 pts 92-97) : base 4 855 € indexée, tranche
# complémentaire 480 € indexée (fixée à 1 000 € par AR pour 2027), plafond d'utilisation
# 2 426 € indexé (≈ 5 000 € indexé). Montants des années suivantes : à recopier du SPF.
CGT_RULES = {
    2026: {"rate": 0.10, "exemption_eur": 10000, "complementary_eur": 0,    "complementary_cap_eur": 0},
    2027: {"rate": 0.10, "exemption_eur": 10000, "complementary_eur": 1000, "complementary_cap_eur": 5000},
}

DIVIDEND_RULES = {
    2026: {"be_rate": 0.30, "exemption_eur": 833},
}

CGT_START = date(2026, 1, 1)
STEP_UP_DATE = date(2025, 12, 31)
HISTORICAL_PRICE_OPTION_UNTIL = date(2030, 12, 31)


def _rules_for(table: dict, year: int, name: str) -> dict:
    """Règles de l'année demandée, sinon de l'année connue la plus proche (avec un warning)."""
    if year in table:
        return table[year]

    known = sorted(table)
    fallback = known[0] if year < known[0] else known[-1]
    logger.warning("Règles %s absentes pour %s : utilisation de %s", name, year, fallback)

    return table[fallback]


def cgt_rules_for(year: int) -> dict:
    """Règles de l'impôt sur les plus-values pour une année de revenus."""
    return _rules_for(CGT_RULES, year, "CGT")


def dividend_rules_for(year: int) -> dict:
    """Règles sur les dividendes pour une année de revenus."""
    return _rules_for(DIVIDEND_RULES, year, "dividendes")


def tob_rule(category: str) -> dict:
    """Règle TOB d'une catégorie ; ValueError si la catégorie est inconnue."""
    if category not in TOB_CATEGORIES:
        raise ValueError(f"Catégorie TOB inconnue : {category!r} (connues : {sorted(TOB_CATEGORIES)})")

    return TOB_CATEGORIES[category]
