# Portfolio Live Plan

## Obiettivo

Costruire e aggiornare il portfolio live 2026 di `MLL1_E21PB_BLUE` senza usare dati futuri.

Il live e' un layer operativo incrementale:

- parte dal 2026 senza carry-in da anni precedenti
- usa `SD` come screen date
- usa `BD` come buy date
- separa screening, lifecycle trade e portfolio
- non legge output del layer frozen o legacy

## Pipeline Canonica

### Step 1 - Screening SD

Script:

`1_run_day.py`

Output principali:

- `output/screening_day/YYYY/MM/YYYYMMDD/first_screen_*.csv`
- `output/screening_day/YYYY/MM/YYYYMMDD/second_screen_*.csv`
- `output/screening_day/YYYY/MM/YYYYMMDD/second_screen_passed_YYYYMMDD.csv`
- `output/breadth/history/universe_breadth_daily.csv`

Responsabilita':

- selezionare i candidati alla chiusura della `SD`
- aggiornare la breadth storica usata dal moltiplicatore portfolio

### Step 2 - Trade State BD

Script:

`2_run_trade_state_day.py --buy-date YYYY-MM-DD`

Output:

`output/trade_state/YYYY/MM/YYYYMMDD/trade_state_YYYYMMDD.csv`

Responsabilita':

- creare i nuovi trade derivati dalle `SD` che mappano alla `BD`
- aggiornare i trade gia' aperti
- salvare uno snapshot completo dello stato trade a fine `BD`

Il `trade_state` non contiene sizing, moltiplicatori o aggregazioni portfolio.
Non deve calcolare target di partial che dipendono dalla `quantity`, perche' la
`quantity` nasce nello step 3 dopo moltiplicatori e regole di sizing.

Stati supportati:

- `SKIPPED`
- `OPEN`
- `PARTIAL_1`
- `PARTIAL_2`
- `CLOSED`

### Step 3 - Portfolio BD

Script:

`3_build_portfolio_day.py --buy-date YYYY-MM-DD`

Output portfolio:

- `output/portfolio_live/full/MLL_PB/base/portfolio_positions_daily.csv`
- `output/portfolio_live/full/MLL_PB/base/portfolio_actions_daily.csv`
- `output/portfolio_live/full/MLL_PB/base/portfolio_state_daily.csv`
- yearly slice sotto `output/portfolio_live/yearly/YYYY/MLL_PB/base/`

Output diagnostico per BD:

`output/trade_state/YYYY/MM/YYYYMMDD/trade_sizing_YYYYMMDD.csv`

Responsabilita':

- leggere il `trade_state` di `BD` e lo snapshot precedente
- calcolare il moltiplicatore del portfolio
- calcolare `risk_amount` e `quantity` effettiva
- applicare la regola minima di 3 azioni
- calcolare i target di partial dipendenti dalla size reale
- aggiornare posizioni, azioni e stato portfolio
- salvare il breakdown sizing in `trade_sizing`
- aggiornare il `trade_state` del giorno con i dettagli finali necessari alla diagnostica
- aggiornare il momentum portfolio per i giorni successivi

## Variante Operativa

Valori canonici correnti:

- `strategy_id = MLL_PB`
- `variant_id = base`
- `portfolio_id = base_port`

Chiave posizione:

`<ticker>__<bd_yyyymmdd>__<entry_seq>`

Regola:

- per design ci puo' essere un solo setup per `ticker + SD`
- possono esistere piu' trade sullo stesso ticker in una `BD`, se hanno `trade_id` diversi

## Moltiplicatore

Il moltiplicatore appartiene allo step 3, non allo step 2.

Formula:

`r_multiplier_final = (1.0 + slope_add + momentum_add + breadth_add) * etf_multiplier`

Componenti:

- slope: `ema21_slope_pct_5 > 0.45` sulla `SD` -> `+0.25`
- momentum: portfolio momentum inv5d top half, letto sulla SD canonica della BD (BD-1) -> `+0.25`
- breadth p20: `above_sma20_pct < above_sma20_pct_p20` sulla `SD` -> `+0.25`
- breadth p10: `above_sma20_pct < above_sma20_pct_p10` sulla `SD` -> `+0.50` totale
- ETF recommended -> `* 1.25`
- ETF not recommended -> `* 0.50`
- ETF non disponibile -> `* 1.00`

I trade gia' aperti mantengono il `r_multiplier` originale con cui sono entrati.
Il valore corrente dei moltiplicatori puo' comparire nei diagnostici, ma non
deve modificare retroattivamente la size o il rischio di trade gia' aperti.

## Regole Di Sizing E P&L

Sizing:

- lo step 3 parte dal rischio teorico per trade
- applica `r_multiplier_final`
- determina la `quantity`
- se la `quantity` risultante e' inferiore a 3, applica la regola minima di 3 azioni

P&L:

- dopo l'acquisto il risultato non viene piu' misurato con grandezze ex ante
- realized R = `(sell_price - entry_price) * shares_sold / risk_amount`
- unrealized R = `(close_price - entry_price) * shares_open / risk_amount`
- `r_multiplier_final` resta un input di sizing e diagnostica, non un moltiplicatore diretto del P&L realizzato

## Costi Di Transazione E Cambio Valuta

Le colonne lorde (`realized_r_delta`, `realized_r_cum`, `unrealized_r`, `equity_mtm_r`, `total_mtm_r`, `mtm_r_day`, `drawdown_mtm_r`) restano invariate: alimentano Flat-Out Signal, forced-flat overlay e momentum signal, che non devono cambiare comportamento.

I costi stanno in colonne affiancate:

- `portfolio_actions_daily`: `price`, `trade_value`, `cost_cash` (USD), `cost_r`, `cost_r_cum_position`, `cost_profile`
- `portfolio_positions_daily`: `costs_r` (cumulati della posizione fino alla data), `total_mtm_r_net`
- `portfolio_state_daily`: `costs_r_cum`, `realized_r_cum_net`, `equity_mtm_r_net`, `drawdown_mtm_r_net` (da picco, partendo da 0)

Regole:

- parametri in `config/broker_costs.py`, unico file da modificare se cambia il broker; ogni profilo ha un `valid_from` e vale per le azioni da quella data in poi
- calcolo in `core/portfolio/costs.py`; ogni BUY/SELL paga il proprio costo nel giorno dell'azione: commissione + cambio sul controvalore
- `cost_r = cost_cash / risk_amount`
- profilo attuale `saxo_2026`, ricavato dagli statement BG Saxo 2026: 1 USD per ordine + 0.25% di cambio sia in acquisto sia in vendita; Exchange Fee trascurabile
- a ogni BD lo step 3 ricalcola i costi su tutte le azioni e le colonne nette su tutto lo storico
- `scripts/recompute_costs.py` (dry-run di default, `--write` per salvare) ricava il `price` delle azioni scritte prima dei costi e riallinea lo storico; va rilanciato dopo una correzione a posteriori della config
- l'app (e Telegram) espone solo valori netti; il lordo resta nei CSV ma non viene mostrato. I costi sono visibili aggregati (tab Portfolio: cumulati, anno, ultima BD, medio per ordine; Mese/Anno/Consuntivo: costi del periodo) e per trade (colonne Costi R e Costi $)

## Regola Ingresso Sotto Lo Stop

Se il prezzo di ingresso della BD (open o reclaim) e' gia' pari o sotto lo stop di sistema calcolato sulla SD, il trade non viene aperto: lo step 2 lo registra `SKIPPED` con `skip_reason` esplicito. Prima di questa regola (fino al 2026-11-06) un caso del genere nasceva con rischio per azione non positivo, il sizing dava 0 azioni e il trade si chiudeva subito a `STOP_LOSS` (unico caso 2026: NTAP, BD 2026-10-30).

## Regole Partial

`PARTIAL_1`:

- il target viene calcolato nello step 3 dopo avere la `quantity`
- formula: `entry_price + (risk_amount * FIRST_TARGET_R_MULTIPLE / quantity)`
- trigger intraday: `High >= target_partial_price`
- prezzo di vendita: `target_partial_price`, non il close
- dopo `PARTIAL_1` lo stop viene portato a break-even

`PARTIAL_2`:

- puo' avvenire dopo `PARTIAL_1`
- trigger: `Close < EMA21`
- prezzo di vendita: close della `BD`

## Sorgenti Del Moltiplicatore

Slope:

- legge `second_screen_passed_YYYYMMDD.csv` della `SD`
- usa `ema21_slope_pct_5`

Breadth:

- legge `output/breadth/history/universe_breadth_daily.csv`
- usa `above_sma20_pct`, `above_sma20_pct_p20`, `above_sma20_pct_p10` della `SD`

Momentum:

- legge `portfolio_state_daily.csv`
- scrive `output/portfolio_live/full/MLL_PB/base/market/momentum_inv5d_signal.csv`
- ogni riga del segnale, etichettata con una data `bd`, rappresenta la somma di `mtm_r_day` sui 5 giorni che finiscono alla seduta precedente (`bd-1`)
- per una `BD` si usa la riga del segnale alla sua SD canonica (`BD-1`): risultato, la finestra sorgente effettiva per una `BD` e' `[BD-6 .. BD-2]`
- il file include anche `prev_momentum_5d_median_threshold`: la mediana della serie storica espandente usata per classificare quel giorno (coerente al 100% con `prev_momentum_5d_top_half`, non ricalcolata separatamente dai consumer)
- dopo il build portfolio della `BD`, aggiorna il segnale per i giorni successivi

ETF context:

- dati e reference restano in `MARKET_DATA_ROOT`
- il workspace salva il segnale operativo in `output/etf_context/YYYY/MM/YYYYMMDD/etf_context_YYYYMMDD.csv`
- la data e' sempre la `SD`

## File E Semantica

`trade_state_YYYYMMDD.csv`:

- lifecycle puro
- full snapshot a fine `BD`
- nessun sizing

`trade_sizing_YYYYMMDD.csv`:

- breakdown del moltiplicatore per `trade_id`
- scritto dallo step 3
- vive accanto al `trade_state` della stessa `BD`

`portfolio_positions_daily.csv`:

- contiene il valore finale `r_multiplier`
- serve per open heat, esposizione e mark-to-market

`portfolio_actions_daily.csv`:

- deriva dal delta tra `trade_state_BD-1` e `trade_state_BD`
- registra BUY, SELL partial e SELL close
- nella colonna `note` uno stop scattato con stop gia' a break-even (dopo `PARTIAL_1`) viene marcato `STOP_LOSS_BE` invece di `STOP_LOSS`; il `close_reason` nel `trade_state` resta `STOP_LOSS`

`portfolio_state_daily.csv`:

- aggrega equity, realized, unrealized, drawdown e posizioni aperte
- `drawdown_mtm_r` (lordo) e `drawdown_mtm_r_net` (netto) sono il drawdown corrente dal picco storico dell'equity, con picco iniziale 0 (`core/portfolio/drawdown.py`); il max drawdown del periodo e' il minimo della colonna. Lo step 3 li ricalcola su tutto lo storico a ogni BD (fino al 2026-10-28 la colonna lorda usava solo l'equity del giorno prima e sottostimava il drawdown)
- include anche `vol_delta_10d` e `overlay_status`, calcolati e persistiti da `3_build_portfolio_day.py` ad ogni BD
- semaforo di mercato della riga: `semaphore_color`, `blue_on`, `blue_on_weak_count` e `semaphore_sd` si riferiscono alla `SD` concatenata alla `BD` (seduta NYSE precedente, indicata in `semaphore_sd`), cioe' al semaforo che ha governato gli ingressi del giorno, come nello step 2. Sono calcolati con le stesse funzioni dello screening (`core/market/semaforo.py`) e quindi valorizzati anche nei giorni senza candidati. Fino al 2026-12-07 lo step 3 scriveva valori fissi (`""`/`False`); lo storico e' stato compilato con `scripts/backfill_state_semaphore.py` (dry-run, poi `--write`), che tocca solo queste quattro colonne

## Forced-Flat Overlay

Layer di risk management sopra il ciclo trade/portfolio, in `core/risk/forced_flat_overlay.py`, integrato dentro `2_run_trade_state_day.py`.

Logica (adattata dal workspace `MLL1_E21PB_FROZEN`, causale per costruzione: il trigger di una BD si basa sempre sul segnale dell'ultima BD gia' chiusa):

- trigger (stesse soglie del Flat-Out Signal: `vol_delta_10d > 80%`, posizioni >= 20) -> chiusura forzata di tutte le posizioni vive al Close della BD di azione, `close_reason = FORCED_FLAT`
- 20 sedute di `active_flat`: nessun nuovo ingresso, i candidati del second screen vengono registrati come `SKIPPED` per audit
- fino a 40 sedute totali dal trigger (`reentry_window`): re-entry selettiva una tantum sui soli ticker aperti al momento del trigger, quando il mercato e' ricalmato su VIX (`VIX < 20` e sotto la propria SMA21) e Close sopra SMA50 — entrambi valutati sulla SD canonica della BD (`BD-1`); l'ingresso vero e proprio applica poi la stessa policy E21 buffer/reclaim dei trade normali (entry all'Open o reclaim, stop di sistema calcolato sulla SD), bypassando solo il second screen, non la policy E21
- lo screening e l'ETF context restano sempre attivi: l'overlay blocca solo la creazione di nuovi trade in step 2, mai lo step 1

Lo stato e' persistito in `output/portfolio_live/full/MLL_PB/base/risk_overlay/flat_overlay_state.json` e riflesso nelle colonne `vol_delta_10d`/`overlay_status` di `portfolio_state_daily.csv`.

## Condizione Di Completezza

La pipeline live e' pronta al lancio sequenziale 2026 quando:

- step 1, 2 e 3 girano in sequenza per ogni giorno operativo
- `trade_sizing` viene scritto per ogni `BD`
- `portfolio_positions_daily.csv`, `portfolio_actions_daily.csv` e `portfolio_state_daily.csv` restano coerenti dopo rerun incrementali
- momentum viene aggiornato dopo ogni build portfolio
- i consumer/app leggono `portfolio_positions_daily.csv` per il valore finale e `trade_sizing` per il dettaglio diagnostico
