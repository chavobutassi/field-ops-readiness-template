#!/usr/bin/env python3
"""Send the daily briefing. Every channel is optional: it only runs when its secrets exist.

E-mail (daily):   SMTP_HOST, SMTP_PORT (default 587), SMTP_USER, SMTP_PASS, MAIL_TO, MAIL_FROM (optional)
Telegram:         TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID  (only when there is a NEW critical alert,
                  or always if TELEGRAM_ALWAYS=1)
"""
import json
import os
import smtplib
import sys
import urllib.parse
import urllib.request
from email.message import EmailMessage
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "app" / "data"


def send_mail(b: dict) -> None:
    host, to = os.environ.get("SMTP_HOST"), os.environ.get("MAIL_TO")
    if not (host and to):
        print("mail: skipped (no SMTP_HOST / MAIL_TO)")
        return
    msg = EmailMessage()
    msg["Subject"], msg["To"] = b["subject"], to
    msg["From"] = os.environ.get("MAIL_FROM") or os.environ.get("SMTP_USER", "readiness@localhost")
    site = os.environ.get("SITE_URL", "")
    msg.set_content(b["text"] + (f"\n\nOpen the command view: {site}\n" if site else "\n"))
    with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", "587")), timeout=30) as s:
        s.starttls()
        if os.environ.get("SMTP_USER"):
            s.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASS", ""))
        s.send_message(msg)
    print("mail: sent")


def send_telegram(b: dict) -> None:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat):
        print("telegram: skipped (no token / chat id)")
        return
    if not (b["has_new_critical"] or os.environ.get("TELEGRAM_ALWAYS") == "1"):
        print("telegram: skipped (no new critical alert)")
        return
    lines = [b["subject"]] + [f"🔺 {a['title']}" for a in b["new_critical"][:8]]
    if os.environ.get("SITE_URL"):
        lines.append(os.environ["SITE_URL"])
    body = urllib.parse.urlencode({"chat_id": chat, "text": "\n".join(lines)}).encode()
    urllib.request.urlopen(urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=body), timeout=30).read()
    print("telegram: sent")


if __name__ == "__main__":
    brief = json.loads((OUT / "briefing.json").read_text(encoding="utf-8"))
    for fn in (send_mail, send_telegram):
        try:
            fn(brief)
        except Exception as exc:  # one broken channel must not stop the others
            print(f"{fn.__name__} failed: {exc}", file=sys.stderr)
