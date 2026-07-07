from __future__ import annotations

import os
from pathlib import Path

import requests

CHUNK_SIZE = 3800
_TELEGRAM_API = "https://api.telegram.org"


def _load_dotenv() -> None:
    env_path = Path(__file__).resolve().parents[2] / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv()


def _token() -> str | None:
    return os.environ.get("TELEGRAM_BOT_TOKEN", "").strip() or None


def _chat_ids() -> list[str]:
    # Supporta sia TELEGRAM_ALLOWED_CHAT_IDS (plurale, LIVE) che TELEGRAM_ALLOWED_CHAT_ID (singolare, backtest2)
    raw = (
        os.environ.get("TELEGRAM_ALLOWED_CHAT_IDS", "")
        or os.environ.get("TELEGRAM_ALLOWED_CHAT_ID", "")
    ).strip()
    return [cid.strip() for cid in raw.split(",") if cid.strip()]


def _send_chunk(token: str, chat_id: str, text: str) -> None:
    url = f"{_TELEGRAM_API}/bot{token}/sendMessage"
    requests.post(url, data={"chat_id": chat_id, "text": text}, timeout=15)


def send_message(text: str) -> None:
    token = _token()
    if not token:
        return
    chat_ids = _chat_ids()
    if not chat_ids:
        return
    chunks = [text[i : i + CHUNK_SIZE] for i in range(0, len(text), CHUNK_SIZE)]
    for chat_id in chat_ids:
        for chunk in chunks:
            try:
                _send_chunk(token, chat_id, chunk)
            except Exception:
                pass


def push_sd_completed(screen_date) -> None:
    """Invia su Telegram il resoconto completo della SD appena completata."""
    try:
        import pandas as pd
        from core.market.semaforo import (
            compute_blue_on_for_date,
            compute_market_street_light_for_date,
        )
        from core.trade_console.mobile_service import (
            build_latest_second_screen_message,
            compute_next_market_date,
        )

        sd_ts = pd.Timestamp(screen_date).normalize()
        bd_ts = compute_next_market_date(sd_ts)

        semaforo_color = "N/D"
        blue_on_str = "N/D"
        try:
            semaforo_result = compute_market_street_light_for_date(sd_ts)
            semaforo_color = semaforo_result.market_street_light or "N/D"
        except Exception:
            pass
        try:
            blue_on, weak_count = compute_blue_on_for_date(sd_ts)
            blue_on_str = f"{'SI' if blue_on else 'NO'}  (weak: {weak_count})"
        except Exception:
            pass

        header = (
            f"SD COMPLETATA\n"
            f"Screen Date: {sd_ts.strftime('%Y-%m-%d')}\n"
            f"BD prevista:  {bd_ts.strftime('%Y-%m-%d')}\n"
            f"Semaforo:     {semaforo_color}\n"
            f"Blue ON:      {blue_on_str}\n"
            + "─" * 30
        )
        body = build_latest_second_screen_message()
        send_message(f"{header}\n\n{body}")
    except Exception as exc:
        try:
            send_message(f"SD {screen_date}: errore notifica Telegram ({exc})")
        except Exception:
            pass
