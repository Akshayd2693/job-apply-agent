import os
import json
import time
import random
import base64
import logging
from playwright.sync_api import sync_playwright, Page, BrowserContext

logger = logging.getLogger(__name__)


def human_delay(min_sec: float = 1.5, max_sec: float = 3.5):
    time.sleep(random.uniform(min_sec, max_sec))


def save_session_from_context(
    context: BrowserContext,
    state_path: str = "storage_state.json",
    b64_path: str = "session_base64.txt"
) -> bool:
    """Current browser cookies ko storage_state.json aur GitHub-safe (<48KB) base64 mein save karta hai."""
    try:
        context.storage_state(path=state_path)
        with open(state_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        filtered = {
            "cookies": [
                c for c in data.get("cookies", [])
                if any(k in c.get("domain", "").lower() for k in ("linkedin", "naukri"))
            ],
            "origins": [
                o for o in data.get("origins", [])
                if any(k in o.get("origin", "").lower() for k in ("linkedin", "naukri"))
            ],
        }

        encoded = base64.b64encode(
            json.dumps(filtered, separators=(",", ":")).encode("utf-8")
        ).decode("ascii")

        if len(encoded) > 44000:
            filtered["origins"] = []
            encoded = base64.b64encode(
                json.dumps(filtered, separators=(",", ":")).encode("utf-8")
            ).decode("ascii")

        with open(b64_path, "w", encoding="ascii") as f:
            f.write(encoded)

        logger.info(f"[Session] Saved {state_path} & {b64_path} ({len(encoded)} bytes).")
        return True
    except Exception as e:
        logger.error(f"[Session] Failed to save session: {e}")
        return False


def _has_valid_storage_state(path: str) -> bool:
    if not os.path.exists(path) or os.path.getsize(path) < 10:
        return False
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return isinstance(data, dict) and "cookies" in data
    except Exception:
        return False


class BrowserManager:
    def __init__(self, state_path: str = "storage_state.json"):
        self.state_path = state_path
        self.playwright = None
        self.browser = None
        self.context = None
        self.is_ci = os.getenv("GITHUB_ACTIONS") == "true"

    def start(self) -> Page:
        self.playwright = sync_playwright().start()

        launch_args = ["--disable-blink-features=AutomationControlled"]
        if self.is_ci:
            launch_args.extend(["--no-sandbox", "--disable-dev-shm-usage"])
        else:
            launch_args.append("--start-maximized")

        mode_label = "GitHub Actions" if self.is_ci else "Local Live"
        logger.info(f"[Browser] Launching browser ({mode_label} mode)...")
        self.browser = self.playwright.chromium.launch(
            headless=False,
            args=launch_args
        )

        context_kwargs = {
            "user_agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            )
        }
        if self.is_ci:
            context_kwargs["viewport"] = {"width": 1366, "height": 768}
        else:
            context_kwargs["no_viewport"] = True

        if _has_valid_storage_state(self.state_path):
            context_kwargs["storage_state"] = self.state_path
        else:
            logger.warning(f"[Browser] Valid {self.state_path} nahi mili; fresh session start ho raha hai.")

        self.context = self.browser.new_context(**context_kwargs)
        self.context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )

        page = self.context.new_page()
        page.set_default_timeout(10000)
        page.set_default_navigation_timeout(25000)
        return page

    def save_session(self) -> bool:
        if not self.context:
            return False
        return save_session_from_context(self.context, self.state_path)

    def close(self, interrupted: bool = False):
        if interrupted:
            return
        for obj in (self.context, self.browser):
            try:
                if obj:
                    obj.close()
            except BaseException:
                pass
        try:
            if self.playwright:
                self.playwright.stop()
        except BaseException:
            pass
