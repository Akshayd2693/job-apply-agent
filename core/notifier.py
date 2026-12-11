import os
import smtplib
import logging
import urllib.request
import urllib.parse
from datetime import datetime
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)


def _build_report_text(db) -> tuple[str, str, int]:
    naukri_jobs = db.get_today_applied_jobs("naukri")
    linkedin_jobs = db.get_today_applied_jobs("linkedin")
    total = len(naukri_jobs) + len(linkedin_jobs)
    today_str = datetime.now().strftime("%d %b %Y")

    lines = [
        f"Job Apply Agent Report ({today_str})",
        f"Naukri: {len(naukri_jobs)} | LinkedIn: {len(linkedin_jobs)} | Total: {total}",
        ""
    ]

    if naukri_jobs:
        lines.append("[NAUKRI]")
        for i, j in enumerate(naukri_jobs, 1):
            lines.append(f"{i}. {j['company']} - {j['title']} ({j['match_score']}%)")

    if linkedin_jobs:
        lines.append("\n[LINKEDIN]")
        for i, j in enumerate(linkedin_jobs, 1):
            lines.append(f"{i}. {j['company']} - {j['title']} ({j['match_score']}%)")

    if total == 0:
        lines.append("Aaj koi job apply nahi hui.")

    return today_str, "\n".join(lines), total


def send_email_summary(db):
    sender = os.getenv("EMAIL_SENDER")
    password = os.getenv("EMAIL_APP_PASSWORD")
    receiver = os.getenv("EMAIL_RECEIVER")

    if not all([sender, password, receiver]):
        logger.warning("[Notifier] Email credentials .env mein missing hain.")
        return

    today_str, body, total = _build_report_text(db)

    msg = MIMEMultipart()
    msg["From"] = sender
    msg["To"] = receiver
    msg["Subject"] = f"Job Agent Report ({today_str}): {total} Jobs Applied"
    msg.attach(MIMEText(body, "plain", "utf-8"))

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(sender, password.replace(" ", ""))
            server.sendmail(sender, receiver, msg.as_string())
        logger.info("[Notifier] Email bhej diya gaya!")
    except Exception as e:
        logger.error(f"[Notifier] Email error: {e}")


def send_telegram_summary(db):
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    if not token or not chat_id:
        logger.warning("[Notifier] Telegram credentials .env mein missing hain.")
        return

    _, body, _ = _build_report_text(db)
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": body[:4000]
    }).encode("utf-8")

    try:
        req = urllib.request.Request(url, data=data, method="POST")
        urllib.request.urlopen(req, timeout=15)
        logger.info("[Notifier] Telegram bot alert bhej diya gaya!")
    except Exception as e:
        logger.error(f"[Notifier] Telegram error: {e}")


def send_all_notifications(db):
    """Ek hi call mein Email + Telegram dono bhejta hai."""
    send_email_summary(db)
    send_telegram_summary(db)