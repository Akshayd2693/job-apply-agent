import os
import argparse
import logging
from datetime import datetime
from dotenv import load_dotenv

from db.mongo import JobDB
from core.ai_brain import AIBrain
from core.browser import BrowserManager
from core.notifier import send_all_notifications
from core.platforms.naukri import run_naukri
from core.platforms.linkedin import run_linkedin

load_dotenv()

os.makedirs("logs", exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler("logs/agent.log", encoding="utf-8"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


def parse_urls(env_var: str) -> list[str]:
    raw = os.getenv(env_var, "")
    return [u.strip() for u in raw.split(",") if u.strip()]


def print_daily_summary(db: JobDB):
    """Aaj ka platform-wise detailed breakdown aur company list print karta hai."""
    today_str = datetime.now().strftime("%d %b %Y")
    naukri_jobs = db.get_today_applied_jobs("naukri")
    linkedin_jobs = db.get_today_applied_jobs("linkedin")
    naukri_stats = db.get_today_stats("naukri")
    linkedin_stats = db.get_today_stats("linkedin")

    print("\n" + "=" * 65)
    print(f"            AAJ KA JOB APPLY SUMMARY ({today_str})")
    print("=" * 65)

    print(
        f"\n[NAUKRI] Applied: {naukri_stats['applied']} | "
        f"Skipped: {naukri_stats['skipped']} | Failed: {naukri_stats['failed']}"
    )
    if naukri_jobs:
        for idx, j in enumerate(naukri_jobs, 1):
            print(f"  {idx}. {j['company']} - {j['title']} (Score: {j['match_score']})")
    else:
        print("  Koi job apply nahi hui.")

    print(
        f"\n[LINKEDIN] Applied: {linkedin_stats['applied']} | "
        f"Skipped: {linkedin_stats['skipped']} | Failed: {linkedin_stats['failed']}"
    )
    if linkedin_jobs:
        for idx, j in enumerate(linkedin_jobs, 1):
            print(f"  {idx}. {j['company']} - {j['title']} (Score: {j['match_score']})")
    else:
        print("  Koi job apply nahi hui.")

    print("\n" + "-" * 65)
    print(f"GRAND TOTAL APPLIED TODAY: {len(naukri_jobs) + len(linkedin_jobs)}")
    print("=" * 65 + "\n")


def main():
    parser = argparse.ArgumentParser(description="LinkedIn + Naukri Auto Apply Agent")
    parser.add_argument("--login", action="store_true", help="Browser kholein manual login ke liye")
    parser.add_argument("--summary", action="store_true", help="Bina bot chalaye aaj ki summary dekhein")
    parser.add_argument("--test-notify", "--test-email", dest="test_notify", action="store_true", help="Email + Telegram notification test karein")
    parser.add_argument("--no-notify", "--no-email", dest="no_notify", action="store_true", help="Run ke baad Email/Telegram mat bhejein")
    parser.add_argument("--platform", choices=["naukri", "linkedin", "all"], default="all")
    args = parser.parse_args()

    # 1. Quick utility modes (bina browser khole)
    if args.summary or args.test_notify:
        db = JobDB()
        try:
            print_daily_summary(db)
            if args.test_notify:
                send_all_notifications(db)
        finally:
            db.close()
        return

    # 2. Main browser automation run
    browser = BrowserManager()
    db = None

    try:
        page = browser.start()

        if args.login:
            logger.info("Browser ready hai. LinkedIn aur Naukri dono mein login kar lein.")
            page.goto("https://www.linkedin.com/login")
            page2 = browser.context.new_page()
            page2.goto("https://www.naukri.com/nlogin/login")
            input("\nDono mein login complete karne ke baad yahan ENTER dabayein...")
            logger.info("Login session save ho gaya hai!")
            return

        db = JobDB()
        ai = AIBrain()

        # Naukri Run (isolated try/except taaki error aane par LinkedIn na ruke)
        if args.platform in ("naukri", "all"):
            naukri_urls = parse_urls("NAUKRI_SEARCH_URL")
            naukri_limit = int(os.getenv("NAUKRI_DAILY_LIMIT", 25))
            if naukri_urls:
                try:
                    run_naukri(page, db, ai, naukri_urls, naukri_limit)
                except Exception as e:
                    logger.error(f"[Naukri] Platform run failed: {e}")
            else:
                logger.warning("[Naukri] NAUKRI_SEARCH_URL .env mein empty hai.")

        # LinkedIn Run
        if args.platform in ("linkedin", "all"):
            linkedin_urls = parse_urls("LINKEDIN_SEARCH_URL")
            linkedin_limit = int(os.getenv("LINKEDIN_DAILY_LIMIT", 15))
            if linkedin_urls:
                try:
                    run_linkedin(page, db, ai, linkedin_urls, linkedin_limit)
                except Exception as e:
                    logger.error(f"[LinkedIn] Platform run failed: {e}")
            else:
                logger.warning("[LinkedIn] LINKEDIN_SEARCH_URL .env mein empty hai.")

    except KeyboardInterrupt:
        logger.warning("User ne script manually stop kar di (Ctrl+C).")
    except Exception as e:
        logger.error(f"Fatal error: {e}")
    finally:
        browser.close()
        if db:
            print_daily_summary(db)
            if not args.no_notify:
                send_all_notifications(db)
            db.close()
        logger.info("Agent run complete.")


if __name__ == "__main__":
    main()