# Prompt Standard Per Nuova Chat Codex

Ultimo aggiornamento: 2026-10-28

Usa questo prompt quando inizi una nuova chat Codex nel workspace:

```text
Siamo nel workspace:
/Users/andreacecchini/SISTEMI DI TRADING/MLL1_E21PB_LIVE

Obiettivo del workspace:
costruire e mantenere la pipeline operativa live 2026 per MLL1_E21PB_BLUE.

Prima di lavorare, orientati leggendo questi file:
- manuale/README.md
- manuale/ARCHITETTURA.md
- manuale/RUNBOOK.md
- manuale/OUTPUT_STRUCTURE.md
- manuale/PORTFOLIO_LIVE_PLAN.md
- INSIGHTS/work_diary.csv

Stato architetturale importante:
la vecchia pipeline basata su run_trading_day.py, run_trading_day_live.py e output/trading_day e' stata archiviata in:
archivio/

Non usare il vecchio layer trading_day come fonte operativa live, salvo per consultazione storica.

Pipeline canonica nuova:
0. scripts/run_live_sd.py
   - wrapper operativo consigliato
   - chiede la SD
   - suggerisce la prima SD senza screening completi
   - lancia step 1 sulla SD
   - genera ETF context per la SD sui ticker del second_screen_passed
   - usa la stessa data anche come BD
   - lancia step 2 e step 3 sulla BD
   - al termine invia notifica Telegram push via push_sd_completed(screen_date)
   - comando:
     venv/bin/python scripts/run_live_sd.py

1. 1_run_day.py
   - step di screening
   - si lancia sulla SD
   - produce output in output/screening_day/

2. 2_run_trade_state_day.py
   - step di lifecycle trade live
   - si lancia alla chiusura della BD
   - comando base:
     venv/bin/python 2_run_trade_state_day.py --buy-date YYYY-MM-DD
   - produce full snapshot:
     output/trade_state/YYYY/MM/YYYYMMDD/trade_state_YYYYMMDD.csv

3. 3_build_portfolio_day.py
   - deve leggere trade_state_BD-1 e trade_state_BD
   - calcola moltiplicatori, risk_amount, quantity e target partial
   - deve aggiornare:
     portfolio_positions_daily.csv
     portfolio_actions_daily.csv
     portfolio_state_daily.csv
   - scrive:
     output/trade_state/YYYY/MM/YYYYMMDD/trade_sizing_YYYYMMDD.csv
   - comando base:
     venv/bin/python 3_build_portfolio_day.py --buy-date YYYY-MM-DD

App:
- sul Mac mini gira come LaunchAgent sempre attivo (com.mll1live.streamlit) su http://100.108.41.3:8503;
  dopo modifiche al codice dell'app: launchctl kickstart -k gui/$(id -u)/com.mll1live.streamlit
  (non rilanciarla a mano con nohup: porta gia' occupata; dettagli in RUNBOOK.md, sezione App Operativa)
- avvio manuale su un'altra macchina:
  cd "/Users/andreacecchini/SISTEMI DI TRADING/MLL1_E21PB_LIVE" && venv/bin/streamlit run app.py --server.port 8503
- tabs principali:
  - Azioni Oggi
  - Overview
  - Market
  - First Screen
  - Second Screen
  - Portfolio
  - Operazioni
  - Trade Console
  - Mese
  - Anno
  - Consuntivo
  - Balance
  - Entry Context
- Azioni Oggi:
  - riepilogo operativo del giorno, guidato dallo stato del Forced-Flat Overlay
  - inactive: candidati da comprare oggi all'apertura dall'ultimo second_screen_passed
  - active_flat: standby, nessun ingresso, mostra ticker chiusi al trigger e date della finestra
  - reentry_window: checklist condizioni (VIX < 20 e sotto propria SMA21, Close > SMA50) per ogni ticker snapshot
- Trade Console:
  - usa semantica live SD -> BD
  - mostra sezioni Dati, Mercato, Moltiplicatori, ETF Filter ed Entry
  - i moltiplicatori devono leggere le stesse fonti canoniche dello step 3 portfolio
- Reporting app:
  - `Mese`, `Anno`, `Consuntivo` lavorano su soli trade chiusi attribuiti per `BD`
  - `Balance` mostra portfolio balance in `R`
  - app e Telegram espongono solo valori netti costi; il lordo resta nei CSV ma non va mostrato; i costi compaiono aggregati (Portfolio, Mese, Anno, Consuntivo, Balance) e come colonne Costi R / Costi $ sui trade
  - `Entry Context` lavora su soli trade chiusi e classifica il contesto su `screen_date`
  - nel tab `Portfolio`, `Ultimi 5 trade conclusi` evidenzia in rosso solo i trade con realized_r_total negativo, non tutti gli stop loss
  - nel tab `Portfolio`, la sezione `Andamento ultima BD` mostra delta MTM R giorno (assoluto e %), realized/unrealized giorno, vol giorno con z-score vs EWMA21 del Flat-Out Signal, chiusure vs BD-1 divise profit/BE/loss (total R posizione, banda BE ±0.2 R), ingressi/partial/full exit e best/worst mover

Terminologia obbligatoria:
- SD = screen date
- BD = buy date

Regola temporale da ricordare:
- nel sistema generale la `BD` canonica di una `SD` e' la prima seduta di mercato successiva e, viceversa, la `SD` canonica di una `BD` e' la seduta di mercato precedente che la genera
- dentro `scripts/run_live_sd.py` si usa `BD = SD`
- step 2 e step 3 risalgono poi autonomamente alla `SD` concatenata che genera quella `BD`

Non usare target_date quando stai parlando della pipeline live trade/portfolio, a meno che tu stia citando codice legacy che usa ancora quel nome.

Stati trade supportati da trade_state:
- SKIPPED
- OPEN
- PARTIAL_1
- PARTIAL_2
- CLOSED

Regole chiave:
- il trade_state e' lifecycle puro del trade
- il trade_state non contiene sizing, moltiplicatore o logica portfolio
- il moltiplicatore resta nel layer portfolio
- la quantity viene calcolata nello step 3, non nello step 2
- se la quantity calcolata e' inferiore a 3, si applica la regola minima di 3 azioni
- portfolio_actions_daily deve derivare dal delta tra trade_state_BD-1 e trade_state_BD
- nella colonna note di portfolio_actions_daily uno stop scattato a break-even (dopo PARTIAL_1) e' marcato STOP_LOSS_BE; il close_reason nel trade_state resta STOP_LOSS
- SKIPPED significa solo setup selezionato dal second screen ma non attivato dalla policy di ingresso E21 buffer
- dal 2026-11-07 e' SKIPPED anche il trade il cui prezzo di ingresso e' gia' pari o sotto lo stop di sistema calcolato sulla SD (gap down in apertura sotto lo stop), con skip_reason esplicito; vale anche per la re-entry (core/trade_state.py, entry_below_stop_reason)
- lo stop loss porta a CLOSED con close_reason = STOP_LOSS
- dopo PARTIAL_1 lo stop viene portato a break-even
- PARTIAL_1 viene venduto se High >= target_partial_price; prezzo di vendita = target_partial_price
- PARTIAL_2 puo' avvenire dopo PARTIAL_1 quando Close < EMA21; prezzo di vendita = close
- dopo l'acquisto il P&L in R e' cash P&L / risk_amount, non una misura ex ante basata direttamente su r_multiplier_final

Costi di transazione:
- le colonne R lorde restano invariate (alimentano Flat-Out, overlay e momentum); i costi stanno in colonne affiancate *_net, costs_r, cost_r
- parametri broker in config/broker_costs.py (profili con valid_from, attuale saxo_2026: 1 USD/ordine + 0.25% cambio in acquisto e vendita), calcolo in core/portfolio/costs.py
- drawdown_mtm_r e drawdown_mtm_r_net = drawdown corrente dal picco storico (core/portfolio/drawdown.py); max drawdown = minimo della colonna
- step 3 ricalcola i costi a ogni BD; scripts/recompute_costs.py --write riallinea lo storico dopo una modifica della config
- dettaglio in manuale/PORTFOLIO_LIVE_PLAN.md, sezione "Costi Di Transazione E Cambio Valuta"

File nuovi gia creati:
- 1_run_day.py
- 2_run_trade_state_day.py
- 3_build_portfolio_day.py
- scripts/run_live_sd.py
- scripts/run_live_bd.py
- app.py
- core/trade_state.py
- core/risk/flat_out_signal.py
- core/risk/forced_flat_overlay.py
- core/trade_console/telegram_notifier.py
- core/trade_console/live_portfolio_service.py
- telegram_bot_live.py
- config/broker_costs.py
- core/portfolio/costs.py
- core/portfolio/drawdown.py
- scripts/recompute_costs.py

Output di test gia prodotti:
- output/trade_state/2026/01/20260105/trade_state_20260105.csv
- output/trade_state/2026/01/20260106/trade_state_20260106.csv

Caso guida verificato:
- SD = 2026-01-02
- BD = 2026-01-05
- second_screen_passed = STX, TTMI, CELC, APGE
- BD lunedi valido perche BLUE ON = True
- snapshot 2026-01-05: 4 righe
- snapshot 2026-01-06: TTMI aggiornato a CLOSED / STOP_LOSS

Quando lavori:
- prima leggi il codice e i manuali, non assumere
- a fine giornata aggiorna `INSIGHTS/work_diary.csv` con una breve narrazione dei punti salienti del lavoro
- usa rg per cercare
- non ripristinare o cancellare file senza richiesta esplicita
- usa apply_patch per modifiche manuali
- tieni separati lifecycle trade e portfolio
- se implementi step 3, non ricalcolare entry/exit: consumali da trade_state

Flat-Out Signal:
- modulo: core/risk/flat_out_signal.py
- funzione: compute_flat_out_signal(df) su portfolio_state_daily.csv
- parametri: EWMA span=21, lookback=10, soglia=80%, min posizioni=20 (correnti e 10 sessioni fa)
- visibile in app: Overview (metrica + badge) e Portfolio (grafico storico)
- solo osservativo: non blocca pipeline, no notifiche automatiche

Forced-Flat Overlay:
- modulo: core/risk/forced_flat_overlay.py, integrato in 2_run_trade_state_day.py
- stato persistito: output/portfolio_live/full/MLL_PB/base/risk_overlay/flat_overlay_state.json
- stati: inactive -> active_flat (20 sedute, chiusura forzata di tutte le posizioni al Close + close_reason FORCED_FLAT + nessun nuovo ingresso) -> reentry_window (fino a 40 sedute totali dal trigger, re-entry selettiva una tantum sui ticker snapshot quando VIX < 20 e sotto la propria SMA21 e Close > SMA50 sulla SD canonica della BD (BD-1); ingresso con la stessa policy E21 buffer/reclaim dei trade normali, stop di sistema sulla SD, bypassa solo il second screen) -> torna inactive
- causale: il trigger di ogni BD si valuta sempre sull'ultima BD gia' chiusa, mai sulla BD corrente
- durante active_flat/reentry_window lo screening (step 1) e l'ETF context restano sempre attivi; solo la creazione di nuovi trade in step 2 e' bloccata (i candidati soppressi vengono comunque salvati come SKIPPED per audit)
- vol_delta_10d e overlay_status sono persistiti anche come colonne di portfolio_state_daily.csv
- visibile in app: badge di stato nel tab Overview

Telegram:
- notifier push: core/trade_console/telegram_notifier.py
  - funzione push_sd_completed(screen_date): inviata automaticamente da run_live_sd.py al termine
  - invia header (SD, BD prevista, semaforo, Blue ON) + corpo second_screen_passed
  - dipendenze env: TELEGRAM_BOT_TOKEN, TELEGRAM_ALLOWED_CHAT_IDS (in .env o shell)
  - invia in modo silenzioso: errori non bloccano la pipeline
- bot interattivo: telegram_bot_live.py
  - dipendenza: python-telegram-bot==13.15
  - avvio: venv/bin/python telegram_bot_live.py
  - comandi disponibili:
    /second — secondo screen piu' recente
    /check TICKER [YYYY-MM-DD] — analisi ticker su una screen date
    /buy TICKER YYYY-MM-DD — dettagli buy per una BD specifica
    /bd [YYYY-MM-DD] — tutti i buy per una BD (default: ultima BD portfolio)
    /portfolio [N] — storico portfolio live (default: ultimi 15 giorni)
    /status — snapshot rapido: ultima BD, equity, posizioni aperte
    /help — lista comandi
  - servizio portfolio: core/trade_console/live_portfolio_service.py
    - build_status_message(): snapshot ultima BD
    - build_portfolio_message(n): tabella storico N righe di portfolio_state_daily.csv

Prossimo lavoro naturale:
continuare i run live da SD e verificare dalla app la coerenza di trade_state,
trade_sizing, actions e portfolio_state.
```

Refactor desiderato:
- spostare i builder dei dataset fuori da `app.py`, ad esempio in `core/app_views/reporting.py`
- lasciare `app.py` come consumer della logica
