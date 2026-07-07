"""
Bot Telegram MLL1_E21PB_LIVE.

Dipendenza: python-telegram-bot==13.15
Installazione:
    "/Users/andreacecchini/SISTEMI DI TRADING/MLL1_E21PB_LIVE/venv/bin/pip" install "python-telegram-bot==13.15"

Avvio:
    "/Users/andreacecchini/SISTEMI DI TRADING/MLL1_E21PB_LIVE/venv/bin/python" telegram_bot_live.py

Env var necessarie (in .env o esportate nel terminale):
    TELEGRAM_BOT_TOKEN=<token>
    TELEGRAM_ALLOWED_CHAT_IDS=<chat_id1>,<chat_id2>
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# Carica .env prima di tutto il resto
from core.trade_console.telegram_notifier import _load_dotenv  # noqa: E402
_load_dotenv()

from telegram import Update  # noqa: E402
from telegram.ext import CallbackContext, CommandHandler, Updater  # noqa: E402

from core.trade_console.mobile_service import (  # noqa: E402
    build_buy_day_message,
    build_buy_message,
    build_check_message,
    build_latest_second_screen_message,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

CHUNK_SIZE = 3800

HELP_TEXT = """\
Comandi MLL1_E21PB_LIVE:

/second — secondo screen più recente (tutti i ticker passati)
/check TICKER [YYYY-MM-DD] — analisi ticker su una screen date
/buy TICKER YYYY-MM-DD — dettagli buy per una BD specifica
/bd [YYYY-MM-DD] — tutti i buy per una BD (default: ultima BD portfolio)
/portfolio [N] — storico portfolio live (default: ultimi 15 giorni)
/status — snapshot rapido: ultima BD, equity, posizioni aperte
/help — questo messaggio\
"""


def _allowed_ids() -> set[str]:
    raw = os.environ.get("TELEGRAM_ALLOWED_CHAT_IDS", "").strip()
    return {cid.strip() for cid in raw.split(",") if cid.strip()}


def _auth(update: Update) -> bool:
    allowed = _allowed_ids()
    return not allowed or str(update.effective_chat.id) in allowed


def _send(update: Update, text: str) -> None:
    for i in range(0, len(text), CHUNK_SIZE):
        update.message.reply_text(text[i : i + CHUNK_SIZE])


# ── comandi ──────────────────────────────────────────────────────────────────

def cmd_help(update: Update, context: CallbackContext) -> None:
    if not _auth(update):
        return
    _send(update, HELP_TEXT)


def cmd_second(update: Update, context: CallbackContext) -> None:
    if not _auth(update):
        return
    try:
        msg = build_latest_second_screen_message()
    except Exception as exc:
        msg = f"Errore: {exc}"
    _send(update, msg)


def cmd_check(update: Update, context: CallbackContext) -> None:
    if not _auth(update):
        return
    args = context.args
    if not args:
        _send(update, "Uso: /check TICKER [YYYY-MM-DD]")
        return
    ticker = args[0].upper()
    screen_date = None
    if len(args) > 1:
        try:
            import pandas as pd
            screen_date = pd.Timestamp(args[1]).normalize()
        except Exception:
            _send(update, f"Data non valida: {args[1]}")
            return
    try:
        msg = build_check_message(ticker, screen_date)
    except Exception as exc:
        msg = f"Errore: {exc}"
    _send(update, msg)


def cmd_buy(update: Update, context: CallbackContext) -> None:
    if not _auth(update):
        return
    args = context.args
    if len(args) < 2:
        _send(update, "Uso: /buy TICKER YYYY-MM-DD")
        return
    ticker = args[0].upper()
    try:
        import pandas as pd
        bd = pd.Timestamp(args[1]).normalize()
    except Exception:
        _send(update, f"Data non valida: {args[1]}")
        return
    try:
        msg = build_buy_message(ticker, bd)
    except Exception as exc:
        msg = f"Errore: {exc}"
    _send(update, msg)


def cmd_bd(update: Update, context: CallbackContext) -> None:
    if not _auth(update):
        return
    import pandas as pd

    args = context.args
    if args:
        try:
            bd = pd.Timestamp(args[0]).normalize()
        except Exception:
            _send(update, f"Data non valida: {args[0]}")
            return
    else:
        try:
            from core.trade_console.live_portfolio_service import _load_state
            df = _load_state()
            if df.empty:
                _send(update, "Portfolio vuoto, specifica una BD: /bd YYYY-MM-DD")
                return
            bd = pd.Timestamp(df.iloc[-1]["date"]).normalize()
        except Exception as exc:
            _send(update, f"Impossibile determinare ultima BD: {exc}")
            return
    try:
        msg = build_buy_day_message(bd)
    except Exception as exc:
        msg = f"Errore: {exc}"
    _send(update, msg)


def cmd_portfolio(update: Update, context: CallbackContext) -> None:
    if not _auth(update):
        return
    n = 15
    if context.args:
        try:
            n = int(context.args[0])
        except ValueError:
            pass
    try:
        from core.trade_console.live_portfolio_service import build_portfolio_message
        msg = build_portfolio_message(n)
    except Exception as exc:
        msg = f"Errore: {exc}"
    _send(update, msg)


def cmd_status(update: Update, context: CallbackContext) -> None:
    if not _auth(update):
        return
    try:
        from core.trade_console.live_portfolio_service import build_status_message
        msg = build_status_message()
    except Exception as exc:
        msg = f"Errore: {exc}"
    _send(update, msg)


# ── main ─────────────────────────────────────────────────────────────────────

def main() -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN non impostato. Aggiungilo in .env o esportalo nel terminale.")

    updater = Updater(token=token)
    dp = updater.dispatcher
    dp.add_handler(CommandHandler("help", cmd_help))
    dp.add_handler(CommandHandler("second", cmd_second))
    dp.add_handler(CommandHandler("check", cmd_check))
    dp.add_handler(CommandHandler("buy", cmd_buy))
    dp.add_handler(CommandHandler("bd", cmd_bd))
    dp.add_handler(CommandHandler("portfolio", cmd_portfolio))
    dp.add_handler(CommandHandler("status", cmd_status))

    logger.info("Bot MLL1_E21PB_LIVE avviato. CTRL+C per fermare.")
    updater.start_polling()
    updater.idle()


if __name__ == "__main__":
    main()
