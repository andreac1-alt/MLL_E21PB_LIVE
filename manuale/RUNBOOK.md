# Runbook

## Obiettivo

Definire i run operativi canonici del workspace `LIVE_MLL1`.

## Flussi attesi

1. aggiornamento dati condivisi disponibili tramite `MARKET_DATA_ROOT`
2. `1_run_day.py` sulla `SD`
3. `2_run_trade_state_day.py` sulla `BD`
4. `3_build_portfolio_day.py` sulla `BD`
5. review operativa tramite app / trade console

## Wrapper Operativo Consigliato

Comando dalla root del workspace:

`venv/bin/python scripts/run_live_sd.py`

Lo script:

- chiede la `SD` con prompt
- suggerisce la prima `SD` per cui non vede screening completi
- lancia `1_run_day.py` sulla `SD`
- genera (forzatamente) l'ETF context per la `SD` corrente sui ticker del `second_screen_passed`
- usa la stessa data anche come `BD`
- lancia `2_run_trade_state_day.py` su quella data
- lancia `3_build_portfolio_day.py` su quella data
- controlla la continuita' della sequenza `BD`, permettendo il rerun di una `BD` gia' prodotta

Questo wrapper e' il flusso normale quando si opera "oggi":

- si fa screening sull'ultima `SD` disponibile
- si aggiorna trade state e portfolio sulla stessa data operativa del prompt

Nota importante:

- nel sistema generale la `BD` canonica di una `SD` e', per calendario di mercato, la prima seduta successiva e, viceversa, la `SD` canonica di una `BD` e' la seduta precedente che la genera
- `scripts/run_live_sd.py` usa ora `BD = SD`
- step 2 e step 3 risalgono poi autonomamente alla `SD` concatenata che genera quella `BD`

## Step 1 - Screening

Comando:

`venv/bin/python 1_run_day.py`

Input:

- `SD`

Output:

- `output/screening_day/YYYY/MM/YYYYMMDD/first_screen_*.csv`
- `output/screening_day/YYYY/MM/YYYYMMDD/second_screen_*.csv`

## Step 2 - Trade State

Comando:

`venv/bin/python 2_run_trade_state_day.py --buy-date YYYY-MM-DD`

Input:

- `BD`

Lo script ricava da solo:

- lo snapshot `trade_state` della `BD` precedente
- le `SD` che mappano alla `BD`
- i `second_screen_passed` collegati a quelle `SD`
- le barre prezzo necessarie dalla cache locale

Output:

- `output/trade_state/YYYY/MM/YYYYMMDD/trade_state_YYYYMMDD.csv`

Lo snapshot e' completo: contiene tutti i trade noti a fine `BD`.

Lo step 2 resta lifecycle puro:

- non calcola `quantity`
- non calcola moltiplicatori
- non calcola target di partial dipendenti dalla size reale
- non produce aggregazioni portfolio

## Step 3 - Portfolio

Comando:

`venv/bin/python 3_build_portfolio_day.py --buy-date YYYY-MM-DD`

Input:

- `BD`

Responsabilita':

- leggere il `trade_state` di `BD-1` e `BD`
- calcolare moltiplicatori e size effettiva
- applicare la regola minima di 3 azioni
- calcolare il target di `PARTIAL_1` dopo avere la `quantity`
- derivare azioni BUY/SELL dal delta tra snapshot trade
- aggiornare `portfolio_positions_daily.csv`
- aggiornare `portfolio_actions_daily.csv`
- aggiornare `portfolio_state_daily.csv`
- scrivere il diagnostico `trade_sizing_YYYYMMDD.csv`

Output:

- `output/portfolio_live/full/MLL_PB/base/portfolio_positions_daily.csv`
- `output/portfolio_live/full/MLL_PB/base/portfolio_actions_daily.csv`
- `output/portfolio_live/full/MLL_PB/base/portfolio_state_daily.csv`

Variante live corrente:

`base`

## App Operativa

Sul Mac mini (server, unica copia di lavoro) l'app e' un servizio: **dal
2026-12-08 gira come LaunchAgent** (`com.mll1live.streamlit`), in ascolto solo
sull'IP Tailscale del mini, e si apre dagli altri dispositivi con
`http://100.108.41.3:8503`. Prima era lanciata a mano via `ssh mini` con
`nohup` e andava rilanciata dopo ogni riavvio.

- `~/Library/LaunchAgents/com.mll1live.streamlit.plist` — copia sorgente in
  `scripts/com.mll1live.streamlit.plist`. Lancia
  `venv/bin/streamlit run app.py --server.port 8503 --server.address 100.108.41.3
  --server.headless true --browser.gatherUsageStats false`.
- `RunAtLoad` + `KeepAlive`: parte al login e, se il processo muore, `launchd`
  lo rilancia (`ThrottleInterval` 30 s), anche quando all'avvio Tailscale non ha
  ancora l'IP.
- Log (stdout + stderr, in append): `logs/streamlit_app.log`.
- Dopo un riavvio del mini parte solo dopo il login: con FileVault attivo serve
  lo sblocco a mano alla tastiera del mini (lo sblocco fa anche il login).
- L'app `market_data` (porta 8502) gira con lo stesso schema
  (`com.marketdata.streamlit`, vedi il RUNBOOK di `market_data`).

```bash
# Stato (PID e ultimo exit code)
launchctl list | grep com.mll1live.streamlit
curl -s -o /dev/null -w "%{http_code}\n" http://100.108.41.3:8503/_stcore/health   # 200

# Riavvio dopo una modifica a app.py o ai moduli che usa
launchctl kickstart -k gui/$(id -u)/com.mll1live.streamlit

# Stop (senza bootout launchd la rilancia) e riattivazione
launchctl bootout gui/$(id -u)/com.mll1live.streamlit
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.mll1live.streamlit.plist
```

Non lanciarla piu' a mano con `nohup` sul mini: la porta 8503 risulta gia'
occupata. Avvio manuale su un'altra macchina:

`cd "/Users/andreacecchini/SISTEMI DI TRADING/MLL1_E21PB_LIVE" && venv/bin/streamlit run app.py --server.port 8503`

L'app espone:

- `Azioni Oggi`: cosa fare operativamente oggi (buy nuovi candidati, standby se forced-flat attivo, check re-entry)
- `Overview`: stato dei run e contesto generale
- `Market`: semaforo, `Blue On`, breadth e diagnostica mercato
- `First Screen`: artifact del primo screening sulla `SD`
- `Second Screen`: artifact del secondo screening, widget chart ed ETF context
- `Portfolio`: ultimo portfolio disponibile, posizioni aperte e sezione `Andamento ultima BD`
- `Operazioni`: tabella action-level da `portfolio_actions_daily.csv`
- `Trade Console`: vista operativa ticker-level con dati, mercato, moltiplicatori, ETF filter ed entry
- `Mese`: reporting su trade chiusi attribuiti per `BD`
- `Anno`: reporting annuale su trade chiusi attribuiti per `BD`
- `Consuntivo`: aggregati mensili su trade chiusi attribuiti per `BD`
- `Balance`: portfolio balance in `R`
- `Entry Context`: contesto dei trade chiusi classificato per `screen_date`

Nota app:

- la tab `Operazioni` mostra una riga per ogni operazione effettiva
- l'ordinamento di default e' cronologico inverso, con le piu' recenti prima
- nella `Trade Console` i moltiplicatori devono riflettere le stesse fonti usate da `3_build_portfolio_day.py`
- nella tab `Portfolio`, la sezione `Ultimi 5 trade conclusi` evidenzia in rosso solo i trade con `realized_r_total` negativo, non piu' tutti gli stop loss: uno stop a break-even dopo `PARTIAL_1` non viene colorato
- nella tab `Portfolio`, la sezione `Andamento ultima BD` mostra: delta MTM R giornaliero assoluto e in %, realized e unrealized del giorno, vol giorno (variazione unrealized R per posizione, in valore assoluto) con z-score vs la EWMA std span 21 del Flat-Out Signal, chiusure vs BD-1 divise profit/BE/loss (classificate sul total R della posizione, banda BE ±0.2 R), conteggi nuovi ingressi/partial/full exit e best/worst mover del giorno; il vol giorno viene mostrato anche quando il portfolio e' sotto le 10 posizioni che la EWMA del segnale esclude

## Push Su GitHub Dal Mac Mini

Il remote `origin` e' HTTPS (`https://github.com/andreac1-alt/MLL_E21PB_LIVE.git`) e git usa il credential helper `osxkeychain`. Dal 2026-12-08 il token GitHub (lo stesso di `gh auth token` sull'Air, account `andreac1-alt`) e' salvato nel Portachiavi di login del mini. Vale per tutti i repository dell'account, quindi anche per `market_data`.

Il Portachiavi e' sbloccato solo per la sessione grafica del mini: dalle sessioni SSH (VS Code Remote, `ssh mini`, Claude Code) git non riesce a leggere il token (`failed to get: -25308`) e il push fallisce. Prima di pushare da una sessione SSH:

```bash
security unlock-keychain ~/Library/Keychains/login.keychain-db   # chiede la password del Mac
git push origin main
```

Lo sblocco vale finche' il Portachiavi non si richiude (inattivita' o riavvio): se il push torna a fallire con `-25308`, rilanciare `security unlock-keychain`.

Note:

- dal terminale integrato di VS Code, se git chiede le credenziali va in errore sul socket `vscode-git-*.sock` (`GIT_ASKPASS` di VS Code): con il Portachiavi sbloccato non serve, altrimenti togliere le variabili con `env -u GIT_ASKPASS -u SSH_ASKPASS -u VSCODE_GIT_ASKPASS_NODE -u VSCODE_GIT_ASKPASS_MAIN -u VSCODE_GIT_IPC_HANDLE git push origin main`
- dal Terminale del mini in Condivisione Schermo il push funziona senza sblocco
- se il token cambia (nuovo `gh auth login` sull'Air): da Condivisione Schermo, Terminale del mini, un `git push` con utente `andreac1-alt` e il nuovo token come password lo riscrive nel Portachiavi
- sul mini non ci sono chiavi SSH ne' `gh`: non usare remote `git@github.com:`

## Costi Di Transazione

- i costi del broker sono in `config/broker_costs.py`; se cambi broker o tariffe aggiungi un profilo con un nuovo `valid_from`, non modificare quello vecchio
- dopo ogni modifica della config: `venv/bin/python scripts/recompute_costs.py` (dry-run, mostra l'impatto) e poi `--write` per salvare
- lo step 3 applica i costi in automatico a ogni BD; se segnala azioni storiche senza `price`, lanciare lo script sopra
- nell'app e su Telegram si vedono solo valori netti costi; i costi sono mostrati aggregati e come colonna Costi R / Costi $ su ogni trade

## Stati Trade

Stati supportati da `trade_state`:

- `SKIPPED`
- `OPEN`
- `PARTIAL_1`
- `PARTIAL_2`
- `CLOSED`

`SKIPPED` indica solo un setup selezionato che non ha validato la policy di ingresso. Rientra in questo caso anche il trade il cui prezzo di ingresso e' gia' pari o sotto lo stop di sistema (gap down in apertura sotto lo stop calcolato sulla SD): resta `SKIPPED` con `skip_reason` che riporta entry e stop. Il controllo vale dal 2026-11-07; il caso storico NTAP del 2026-10-30 era entrato con 0 azioni e chiuso a `STOP_LOSS` lo stesso giorno, senza effetti su P&L e costi.

## Nota Operativa

Il moltiplicatore e il sizing non appartengono allo step 2. Restano nel layer portfolio.

Il P&L dopo l'acquisto non usa piu' il moltiplicatore ex ante: viene misurato ex post come cash P&L diviso `risk_amount`.

Nella colonna `note` di `portfolio_actions_daily.csv`, uno stop scattato con stop gia' a break-even (dopo `PARTIAL_1`) viene marcato `STOP_LOSS_BE` invece di `STOP_LOSS`. Il `close_reason` nel `trade_state` resta `STOP_LOSS`: e' lui che pilota il prezzo di vendita in step 3 e la riclassificazione `initial_SL`/`1_SL`/`2_SL` nel reporting app.

## Doppia Natura del Wrapper

Quando si lancia `scripts/run_live_sd.py` sulla `SD` del giorno, il wrapper fa due cose contemporaneamente:

1. **Pianifica la prossima sessione** — Step 1 fa lo screening sulla `SD` e produce il `second_screen_passed` con i candidati che potranno essere comprati alla prossima apertura.

2. **Esegue il piano di ieri** — Step 2 e Step 3 aggiornano `trade_state` e portfolio su `BD = SD`, applicando ai trade aperti i prezzi della seduta appena chiusa e dimensionando eventuali nuovi ingressi che erano stati pianificati il giorno precedente.

Questa distinzione e' critica quando si usa il `trade_sizing_YYYYMMDD.csv` prodotto da Step 3: quel file riguarda l'esecuzione del piano di ieri, non i nuovi candidati di oggi.

## Notifiche Telegram

Al termine del wrapper viene inviata automaticamente una notifica Telegram con il resoconto dei nuovi candidati del `second_screen_passed`.

Il messaggio riguarda i **nuovi candidati** (pianificazione per domani), non i trade eseguiti dagli step 2+3.

Contenuto del messaggio per ogni ticker (max 10):
- prezzi della `SD` (Close, High, Low, Close Range Position)
- pendenza EMA21 slope 5d
- BD prevista
- moltiplicatori calcolati dai segnali di mercato del giorno (E21, MOM5D, %SMA20 p20/p10, ETF, totale)
- trade stimato: tipo entry (Entry at open / U&R), entry, SL, loss, target 2R, quantity, initial value

I moltiplicatori sono calcolati freschi dai segnali, non letti da `trade_sizing`.
La loss stimata e' approssimativamente `R_base x r_multiplier_final`.

Push manuale disponibile dal tab **Second Screen** dell'app tramite il pulsante "Push Telegram".

I messaggi di stato del portfolio (`/status` e storico portfolio, da `core/trade_console/live_portfolio_service.py`) mostrano solo valori netti costi: equity, realized, Day R (variazione dell'equity netta), drawdown, piu' i costi cumulati.

## Flat-Out Signal

Segnale di stress sul portfolio live. Calcolato in `core/risk/flat_out_signal.py`.

Misura `vol_delta_10d`: rapporto tra la volatilita' EWMA corrente delle variazioni giornaliere degli R non-realizzati (normalizzate per le posizioni aperte) e la stessa volatilita' 10 sessioni prima.

Scatta quando:
- `vol_delta_10d > 80%`
- posizioni aperte correnti >= 20
- posizioni aperte 10 sessioni fa >= 20

Dove vederlo:
- `Overview` tab: metrica corrente + badge OK / TRIGGERED
- `Portfolio` tab: grafico storico con soglia e marker di trigger

Il segnale e' puramente osservativo — non blocca la pipeline ne' invia notifiche automatiche.

## Forced-Flat Overlay

Sopra il Flat-Out Signal opera `core/risk/forced_flat_overlay.py`, che traduce il segnale in un'azione operativa reale. E' integrato dentro `2_run_trade_state_day.py`: non serve lanciare nulla di separato, gira automaticamente ad ogni BD.

Cosa succede in pratica, seduta per seduta:

- ad ogni BD lo stato dell'overlay viene valutato usando il segnale dell'ultima BD gia' chiusa (mai la BD corrente)
- se il segnale scatta: quella BD diventa il giorno di azione, tutte le posizioni vive vengono chiuse forzatamente al Close (`close_reason = FORCED_FLAT`), nessun nuovo ingresso quel giorno
- per le 20 sedute successive (`active_flat`): nessun nuovo ingresso normale; i candidati del second screen restano visibili ma vengono registrati come `SKIPPED` (motivo: overlay attivo)
- dopo la finestra flat (`reentry_window`, fino a 40 sedute totali dal trigger): ogni giorno si valuta se far rientrare selettivamente i soli ticker che erano aperti al momento del trigger, quando il mercato si e' ricalmato (VIX < 20 e VIX sotto la propria SMA21) e il ticker e' tornato sopra la propria SMA50 — entrambi valutati sulla SD canonica della BD (`BD-1`), non sulla BD stessa; la re-entry, quando scatta, avviene una sola volta e applica la stessa policy di ingresso E21 buffer/reclaim dei trade normali (puo' quindi risultare `SKIPPED` per singoli ticker)
- lo screening (step 1) e l'ETF context continuano a girare normalmente durante tutta la finestra: l'overlay non tocca la scansione, solo la creazione di nuovi trade

Comando: nessuno specifico, e' parte dello stesso `2_run_trade_state_day.py` gia' lanciato dal wrapper `run_live_sd.py`. In console compare una riga tipo:

`Overlay status: active_flat (ACTION DAY: force close all)`

Stato persistito in:

`output/portfolio_live/full/MLL_PB/base/risk_overlay/flat_overlay_state.json`

`portfolio_state_daily.csv` include ora anche `vol_delta_10d` e `overlay_status` per ogni BD, storicizzati insieme al resto dello stato portfolio.

Dove vederlo in app: badge di stato nel tab `Overview`, subito sotto la metrica del Flat-Out Signal.
