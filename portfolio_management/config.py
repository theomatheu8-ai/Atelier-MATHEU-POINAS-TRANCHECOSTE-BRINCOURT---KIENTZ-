"""
config.py — Conventions communes du module Personne 2 (Portfolio Management)
============================================================================

Une seule source de vérité pour les fréquences, l'annualisation et les seuils,
afin que la sélection, l'optimiseur et le backtest mesurent la même chose.

Convention de fréquence (correctif « fréquences incohérentes », issue #7)
------------------------------------------------------------------------
- β bulle, λ_L (dépendance de queue), μ et Σ : rendements HEBDOMADAIRES (vendredi,
  "W-FRI"). Raison : limiter les décalages de fuseaux horaires entre places de cotation
  (un titre japonais et un ETF américain ne clôturent pas au même instant).
- CVaR (scénarios Rockafellar-Uryasev) : rendements QUOTIDIENS autorisés, car il faut
  assez de scénarios dans la queue (3 ans ≈ 756 jours → ≈ 38 scénarios au-delà de 95 %,
  contre ≈ 8 en hebdo).
- μ et Σ sont toujours ANNUALISÉS avant d'entrer dans l'optimiseur, avec le facteur
  PERIODES_PAR_AN de la fréquence utilisée.
- Passage quotidien → hebdo : composition des rendements simples, Π(1 + r_j) − 1.
"""
from __future__ import annotations

FREQ_QUOTIDIENNE = "D"
FREQ_HEBDO = "W-FRI"

FREQ_ESTIMATION = FREQ_HEBDO       # β bulle, λ_L, μ, Σ
FREQ_SCENARIOS_CVAR = FREQ_QUOTIDIENNE

PERIODES_PAR_AN = {FREQ_QUOTIDIENNE: 252, FREQ_HEBDO: 52}

RF_ANNUEL = 0.02                   # taux sans risque constant (hypothèse du projet)
ALPHA_CVAR = 0.95                  # niveau de VaR / CVaR
Q_QUEUE = 0.10                     # seuil de queue pour λ_L et le rendement en stress


def periodes_par_an(frequence: str) -> int:
    """Facteur d'annualisation d'une fréquence ("D" ou "W-FRI")."""
    try:
        return PERIODES_PAR_AN[frequence]
    except KeyError:
        raise ValueError(f"Fréquence non gérée : {frequence!r}. "
                         f"Valeurs possibles : {sorted(PERIODES_PAR_AN)}") from None
