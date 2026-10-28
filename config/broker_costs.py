"""Costi di transazione del broker usati dal portfolio live (step 3).

Questo e' l'unico file da modificare quando cambiano le condizioni del broker.

Regole:
- ogni profilo vale per le azioni (BUY/SELL) con action_date >= valid_from,
  fino al valid_from del profilo successivo
- cambio broker o tariffe: NON modificare il profilo esistente, aggiungine uno
  nuovo con il suo valid_from, cosi' i trade passati restano con i costi reali
- tutti gli importi sono in USD (valuta dei titoli e del risk_amount)
- le percentuali sono frazioni: 0.25 / 100 = 0.25%

Costo di un ordine:
    commissione = commission_per_order
                + commission_per_share * azioni
                + commission_pct * controvalore
    limitata tra commission_min e commission_max (None = nessun massimo)
    cambio      = controvalore * fx_pct_buy  (BUY)  oppure  fx_pct_sell (SELL)
    fee vendita = controvalore * sell_fee_pct (solo SELL)

Dopo una modifica: lanciare scripts/recompute_costs.py --write per riallineare
lo storico; le BD successive lo applicano in automatico.
"""

COST_PROFILES = [
    {
        # Ricavato dagli statement BG Saxo 2026 (AggregatedAmounts, conto in EUR):
        # Commission = 1 USD fisso per ordine (~0.86 EUR), CurrencyConversion =
        # 0.25% del controvalore sia in acquisto sia in vendita. Exchange Fee
        # (SEC/FINRA, ~0.01 EUR sulle vendite) trascurabile, lasciata a zero.
        "name": "saxo_2026",
        "valid_from": "2026-01-01",
        "commission_per_order": 1.0,
        "commission_per_share": 0.0,
        "commission_pct": 0.0,
        "commission_min": 0.0,
        "commission_max": None,
        "fx_pct_buy": 0.25 / 100,
        "fx_pct_sell": 0.25 / 100,
        "sell_fee_pct": 0.0,
    },
]
