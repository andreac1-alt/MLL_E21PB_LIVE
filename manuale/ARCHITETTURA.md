# Architettura

## Perimetro

`LIVE_MLL1` e' un workspace dedicato esclusivamente all'operativita' live di
`MLL1_E21PB_BLUE`.

Vincoli:

- focus temporale operativo: `2026`
- nessun layer frozen
- nessun laboratorio strategico multi-variante
- nessun uso di output prodotti da altri workspace

## Principi

- dati esterni condivisi letti da `MARKET_DATA_ROOT`
- output prodotti salvati internamente nel workspace
- semantica temporale esplicita: `SD -> BD`
- `SD` = screen date, cioe' la seduta appena chiusa usata per lo screening
- `BD` = buy date, cioe' la prima seduta di mercato successiva alla `SD` nel modello generale del sistema
- separazione netta tra screening, lifecycle del trade e portfolio

## Blocchi principali

- `1_run_day.py`
- `2_run_trade_state_day.py`
- `3_build_portfolio_day.py`
- `scripts/run_live_sd.py`
- `scripts/run_live_bd.py`
- `run_day.py`
- `app.py`
- `core/trade_state.py`
- `core/portfolio/`
- `core/trade_console/`
- `core/market/`
- `core/risk/`

## Pipeline Live

La pipeline live deve funzionare senza conoscere il futuro.

Alla chiusura di una `SD`:

- si lancia `1_run_day.py`
- vengono prodotti `first_screen` e `second_screen`
- i candidati finali sono nel `second_screen_passed`

Alla chiusura di una `BD`:

- si lancia `2_run_trade_state_day.py --buy-date YYYY-MM-DD`
- vengono aggiornati i trade gia' aperti
- vengono creati i nuovi trade derivati dalle `SD` che mappano a quella `BD`
- viene salvato uno snapshot completo del `trade_state`

Il portfolio legge il `trade_state` e applica sizing, moltiplicatore e viste aggregate.

Il wrapper operativo principale e' `scripts/run_live_sd.py`:

- chiede la `SD`
- propone la prima `SD` senza screening completi
- esegue lo screening sulla `SD`
- genera (forzatamente) l'ETF context per la `SD` corrente sui ticker del `second_screen_passed`
- usa la stessa data anche come `BD`
- aggiorna trade state e portfolio su quella `BD`
- verifica la continuita' della sequenza
- invia notifica Telegram con i nuovi candidati del `second_screen_passed`

Il wrapper fa due cose contemporaneamente:
- **pianifica la prossima sessione**: Step 1 produce il `second_screen_passed` con i candidati da comprare alla prossima apertura
- **esegue il piano di ieri**: Step 2 e Step 3 applicano i prezzi della seduta appena chiusa ai trade aperti e dimensionano i nuovi ingressi pianificati il giorno precedente

Nota sulla semantica temporale:

- nel sistema generale la `BD` canonica di una `SD` e' la prima seduta di mercato successiva e, viceversa, la `SD` canonica di una `BD` e' la seduta di mercato precedente che la genera
- `scripts/run_live_sd.py` usa `BD = SD`
- step 2 e step 3 risalgono autonomamente alla `SD` concatenata che genera quella `BD`
- la relazione canonica `SD -> BD` del sistema resta comunque risolta tramite market calendar NYSE, senza scorciatoie tipo `+1 day` o fallback locali

Per rilanciare solo portfolio/trade state su una `BD` specifica resta disponibile
`scripts/run_live_bd.py`.

La variante operativa corrente del layer live e':

`base`

### Costi di transazione

- `config/broker_costs.py`: profili costi broker con `valid_from`, unico punto da modificare
- `core/portfolio/costs.py`: costo per BUY/SELL e colonne nette di actions/positions/state, chiamato da step 3 e da `scripts/recompute_costs.py`
- le colonne lorde restano la base di Flat-Out Signal, forced-flat overlay e momentum signal

## Layer Legacy

Il vecchio layer `trading_day` e gli script `run_trading_day.py` /
`run_trading_day_live.py` sono stati archiviati per sola consultazione storica.

Il backup operativo piu' recente pre-rerun vive invece in:

`archivio/20260606_114225/`

Motivo:

- erano utili per ricostruzioni ex-post
- non erano adatti a una pipeline live incrementale
- potevano usare implicitamente dati successivi alla chiusura operativa della `BD`

## Direzione

Il workspace deve evolvere come sistema operativo di supporto al trading reale:

- screening
- lifecycle incrementale dei trade
- aggiornamento portfolio live
- trade console
- app minimale dedicata

## App

L'app locale `app.py` e' una shell Streamlit operativa.

Sul Mac mini gira come LaunchAgent sempre attivo (`com.mll1live.streamlit`, sorgente in `scripts/com.mll1live.streamlit.plist`) su `http://100.108.41.3:8503`; gestione in `RUNBOOK.md`, sezione `App Operativa`.

Avvio manuale su un'altra macchina:

`cd "/Users/andreacecchini/SISTEMI DI TRADING/MLL1_E21PB_LIVE" && venv/bin/streamlit run app.py --server.port 8503`

Tabs principali correnti:

- `Azioni Oggi`
- `Overview`
- `Market`
- `First Screen`
- `Second Screen`
- `Portfolio`
- `Operazioni`
- `Trade Console`
- `Mese`
- `Anno`
- `Consuntivo`
- `Balance`
- `Entry Context`

Responsabilita' principali:

- `Azioni Oggi`: riepilogo operativo del giorno, in base allo stato del Forced-Flat Overlay — candidati da comprare se inattivo, standby se `active_flat`, checklist di re-entry se `reentry_window`
- `Overview`: stato generale del workspace live
- `Market`: semaforo, `Blue On`, breadth e contesto mercato sulla `SD`
- `First Screen` e `Second Screen`: lettura degli artifact `output/screening_day/`
- l'app espone solo valori netti costi (equity, realized, drawdown, R dei trade); le colonne lorde restano nei CSV ma non vengono mostrate
- `Portfolio`: stato live del portfolio e posizioni aperte, con costi aggregati (cumulati, anno, ultima BD, costo medio per ordine) e colonne Costi R / Costi $ sulle posizioni, e la sezione `Andamento ultima BD`: delta MTM R giornaliero (assoluto e %), realized/unrealized del giorno, vol giorno con z-score vs EWMA21, chiusure vs BD-1 divise profit/BE/loss, conteggi ingressi/exit e best/worst mover
- `Operazioni`: una riga per ogni action di `portfolio_actions_daily.csv`, in ordine cronologico inverso
- `Trade Console`: console ticker-level per verifica baseline, mercato, moltiplicatori, ETF filter ed entry
- `Mese`, `Anno`, `Consuntivo`: reporting su soli trade chiusi, attribuiti per `BD`, con Realized R netto, costi del periodo e colonne Costi R / Costi $ per trade
- `Balance`: vista portfolio balance in `R` netti, con costi cumulati
- `Entry Context`: analisi dei soli trade chiusi con classificazione causale su `screen_date`

La `Trade Console` deve restare allineata alla pipeline live:

- usa `SD` come data di screening e ricava la `BD`
- legge `screening_day`, `etf_context`, `trade_state` e `portfolio_live`
- i moltiplicatori mostrati devono usare le stesse fonti canoniche dello step 3 portfolio

## Flat-Out Signal

Il modulo `core/risk/flat_out_signal.py` implementa un segnale di stress sul portfolio live.

Logica: misura uno spike di volatilita' sulle variazioni giornaliere degli R non-realizzati, normalizzate per il numero di posizioni aperte.

Parametri:
- EWMA span: 21 sessioni
- Lookback: 10 sessioni
- Soglia trigger: vol_delta_10d > 80%
- Posizioni minime (correnti e 10 sessioni fa): >= 20

Funzione pubblica: `compute_flat_out_signal(df)` — accetta il `portfolio_state_daily.csv` e restituisce il DataFrame arricchito con le colonne `vol_delta_10d` e `flat_out_triggered`.

Visualizzazione in app:
- `Overview`: metrica `vol_delta_10d` corrente + badge OK / TRIGGERED
- `Portfolio`: grafico a linea dell'intera serie con linea soglia a 80% e marker rossi sui giorni di trigger

Il segnale e' solo osservativo: non blocca la pipeline e non invia notifiche automatiche.

## Forced-Flat Overlay

Il modulo `core/risk/forced_flat_overlay.py` implementa l'azione pratica sopra il Flat-Out Signal, adattando alla cadenza live la logica gia' validata nel workspace `MLL1_E21PB_FROZEN` (`experiments/forced_flat/`).

Stato persistito in:

`output/portfolio_live/full/MLL_PB/base/risk_overlay/flat_overlay_state.json`

State machine a 3 stati:

- `inactive`: flusso normale, il segnale viene rivalutato ogni BD
- `active_flat`: tutte le posizioni vive sono state chiuse forzatamente; nessun nuovo ingresso per 20 sedute dalla BD di azione
- `reentry_window`: dopo la finestra flat, si valuta ogni giorno una re-entry selettiva sui soli ticker aperti al momento del trigger; lo stato resta silenziato fino a 40 sedute totali dal trigger, poi torna `inactive`

Causalita':

- il trigger per la BD corrente viene sempre valutato sull'ultima BD gia' chiusa (mai sulla BD corrente, che non ha ancora un proprio `portfolio_state`): nessun look-ahead
- alla prima BD in cui il segnale risulta scattato, quella stessa BD diventa la "azione day": tutti i trade `OPEN/PARTIAL_1/PARTIAL_2` vengono chiusi con `close_reason = FORCED_FLAT` al Close della giornata (lo step 3 gestisce il prezzo di vendita in modo generico per qualunque `close_reason` diverso da `STOP_LOSS`, quindi non serve logica aggiuntiva li')

Blocco ingressi:

- durante `active_flat` e `reentry_window` nessun nuovo trade normale viene materializzato, indipendentemente dal ticker
- i candidati del second screen in questo periodo vengono comunque registrati come `SKIPPED` con motivo dedicato (audit trail), non spariscono silenziosamente
- lo screening (step 1) e la generazione dell'ETF context restano sempre attivi: l'overlay blocca solo la materializzazione di nuovi trade in step 2, non la scansione

Re-entry selettiva (durante `reentry_window`, una sola volta):

- si applica solo ai ticker che erano aperti al momento del trigger (snapshot)
- il gate (condizione per aprire il rientro) si valuta sulla SD canonica della BD in lavorazione (`BD-1`), non sulla BD stessa: mercato ricalmato su VIX (`VIX < 20` e `VIX` sotto la propria SMA21, sostituisce il vecchio check su `vol_delta_10d` del portfolio, degenere a posizioni azzerate) e Close del ticker sopra la propria SMA50 su quella SD — cosi' il piano e' gia' noto la sera di SD, come un normale screening, e non richiede il Close della BD stessa (non ancora eseguibile in tempo reale)
- al primo giorno in cui il gate VIX+SMA50 e' vero, i ticker che lo passano vengono avviati con la stessa policy di ingresso E21 buffer/reclaim dei trade normali (`resolve_entry_decision_for_bd` su quella SD/BD) e stop di sistema calcolato sulla SD: bypassano solo il second screen (il ticker arriva dallo snapshot, non da `second_screen_passed`), non la policy E21 — quindi un ticker puo' comunque risultare `SKIPPED` quel giorno se l'Open/High della BD non conferma l'ingresso

Il segnale `vol_delta_10d` e lo stato corrente dell'overlay sono anche persistiti come colonne (`vol_delta_10d`, `overlay_status`) in `portfolio_state_daily.csv`, cosi' da avere lo storico visibile senza dover ricalcolare nulla.

Visualizzazione in app: badge di stato nel tab `Overview`, accanto alla metrica del Flat-Out Signal. Nel tab `Azioni Oggi`, la sezione re-entry compare gia' la sera prima del cambio di stato ufficiale (quando la prossima BD supererebbe `flat_end_date`), in anteprima con gli stessi dati SD gia' noti, separata dalla sezione dei candidati normali E21 (mostrati comunque, ma marcati come bloccati dall'overlay).

## Refactor consigliato

Per ridurre l'accoppiamento della UI Streamlit:

- spostare i builder dei dataset in un modulo tipo `core/app_views/reporting.py`
- lasciare `app.py` come consumer della logica e orchestratore dei tab
