import os
import time
import random
import logging
from playwright.sync_api import sync_playwright, Page

logger = logging.getLogger(__name__)


def human_delay(min_sec: float = 1.5, max_sec: float = 3.5):
    time.sleep(random.uniform(min_sec, max_sec))


class BrowserManager:
    def __init__(self, cdp_url: str = "http://127.0.0.1:9222"):
        self.cdp_url = cdp_url
        self.playwright = None
        self.browser = None
        self.context = None
        self.is_ci = os.getenv("GITHUB_ACTIONS") == "true"

    def start(self) -> Page:
        self.playwright = sync_playwright().start()

        if self.is_ci:
            logger.info("[Browser] GitHub Actions mode detected. Launching Chromium...")
            self.browser = self.playwright.chromium.launch(
                headless=False,  # xvfb-run ke saath real browser ki tarah chalega
                args=["--disable-blink-features=AutomationControlled", "--no-sandbox"]
            )
            state_path = "storage_state.json"
            if os.path.exists(state_path):
                self.context = self.browser.new_context(
                    storage_state=state_path,
                    viewport={"width": 1366, "height": 768},
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                )
            else:
                logger.warning("[Browser] storage_state.json nahi mili! Login ke bina chal raha hai.")
                self.context = self.browser.new_context(viewport={"width": 1366, "height": 768})
            return self.context.new_page()
        else:
            logger.info(f"[Browser] Connecting to local Chrome at {self.cdp_url}...")
            self.browser = self.playwright.chromium.connect_over_cdp(self.cdp_url)
            self.context = self.browser.contexts[0]
            return self.context.new_page()

    def close(self):
        try:
            if self.is_ci and self.browser:
                self.browser.close()
        except Exception:
            pass
        try:
            if self.playwright:
                self.playwright.stop()
        except Exception:
            pass