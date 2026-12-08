# Manuale LIVE_MLL1

Questa cartella raccoglie la documentazione operativa del workspace
`MLL1_E21PB_LIVE`.

Obiettivo:

- mantenere separata la documentazione live da quella di `backtest2`
- descrivere solo flussi, regole e strumenti utili all'operativita' reale
- evitare materiali da laboratorio, frozen o analisi esplorativa non essenziale

Sezioni iniziali consigliate:

- `ARCHITETTURA.md`
- `OUTPUT_STRUCTURE.md`
- `RUNBOOK.md`
- `PORTFOLIO_LIVE_PLAN.md`
- `CODEX_START_PROMPT.md`

Comandi operativi principali:

- run live da `SD`: `venv/bin/python scripts/run_live_sd.py`
- run solo `BD`: `venv/bin/python scripts/run_live_bd.py`
- ricalcolo costi su tutto lo storico (dopo una modifica di `config/broker_costs.py`): `venv/bin/python scripts/recompute_costs.py` (dry-run) e poi `--write`
- app: sul Mac mini gira come LaunchAgent sempre attivo (`com.mll1live.streamlit`) su `http://100.108.41.3:8503`, riavvio dopo modifiche con `launchctl kickstart -k gui/$(id -u)/com.mll1live.streamlit` (dettagli in `RUNBOOK.md`); avvio manuale su un'altra macchina: `cd "/Users/andreacecchini/SISTEMI DI TRADING/MLL1_E21PB_LIVE" && venv/bin/streamlit run app.py --server.port 8503`

Stato documentato al 2026-06-06:

- l'app include anche i tab `Mese`, `Anno`, `Consuntivo`, `Balance`, `Entry Context`
- la semantica di reporting dell'app e' stata uniformata verso `BD`
- nel sistema generale la `BD` canonica di una `SD` e' la prima seduta di mercato successiva e, viceversa, la `SD` canonica di una `BD` e' la seduta di mercato precedente che la genera; questa relazione va sempre risolta via market calendar NYSE
- `scripts/run_live_sd.py` usa ora `BD = SD`: fa screening sulla `SD` del prompt e aggiorna trade state e portfolio sulla stessa data

Stato documentato al 2026-10-28:

- costi di transazione nel portfolio live: parametri broker in `config/broker_costs.py` (profili con `valid_from`, attuale `saxo_2026` da statement BG Saxo), calcolo in `core/portfolio/costs.py`, colonne nette affiancate a quelle lorde
- le colonne lorde restano nei CSV perche' pilotano Flat-Out Signal, Forced-Flat Overlay e momentum signal; app e Telegram espongono solo il netto, con i costi aggregati e per trade
- `drawdown_mtm_r` e `drawdown_mtm_r_net` sono il drawdown corrente dal picco storico di equity; il max drawdown e' il minimo della colonna
- cicli del Forced-Flat Overlay nel 2026: (1) forced flat 2026-06-08 (50 posizioni su 30 ticker), re-entry 2026-07-09 su 6 ticker, inactive dal 2026-08-06; (2) forced flat 2026-09-02 (57 posizioni su 23 ticker), re-entry 2026-10-05 su 11 ticker, inactive dal 2026-10-30

Regola pratica:

- ogni nuova decisione strutturale del workspace live va documentata qui
- gli insight restano in `INSIGHTS/`
- il manuale contiene verita' operative relativamente stabili
- a fine giornata va salvata in `INSIGHTS/work_diary.csv` una narrazione dei punti salienti del lavoro svolto
