import os
import re
import time
import logging
from playwright.sync_api import Page
from core.browser import human_delay, save_session_from_context

logger = logging.getLogger(__name__)

AUTH_WALL_MARKERS = ("/login", "/uas/", "/authwall", "/checkpoint", "/signup")


def _has_li_at_cookie(page: Page) -> bool:
    try:
        cookies = page.context.cookies("https://www.linkedin.com")
        return any(c.get("name") == "li_at" and len(c.get("value", "")) > 20 for c in cookies)
    except Exception:
        return False


def _is_on_auth_wall(url: str) -> bool:
    low = (url or "").lower()
    return any(m in low for m in AUTH_WALL_MARKERS)


def _ensure_authenticated(page: Page) -> bool:
    is_ci = os.getenv("GITHUB_ACTIONS") == "true"

    try:
        page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded", timeout=25000)
        human_delay(2.5, 4.0)
    except Exception as e:
        logger.warning(f"[LinkedIn] Feed check navigation issue: {e}")

    if _has_li_at_cookie(page) and not _is_on_auth_wall(page.url):
        logger.info("[LinkedIn] Session verified (logged in).")
        return True

    if is_ci:
        logger.error(
            f"[LinkedIn] Session expired on GitHub Actions (URL: {page.url}). "
            "Local PC par 'python main.py --login' chalakar BROWSER_STORAGE_STATE update karein."
        )
        return False

    logger.warning("[LinkedIn] Session expired hai! Khule hue browser window mein LinkedIn login karein (3 min wait)...")
    if "/login" not in page.url and "/checkpoint" not in page.url:
        try:
            page.goto("https://www.linkedin.com/login", wait_until="domcontentloaded", timeout=25000)
        except Exception:
            pass

    deadline = time.time() + 180
    while time.time() < deadline:
        time.sleep(2)
        if _has_li_at_cookie(page) and not _is_on_auth_wall(page.url):
            human_delay(2, 3)
            save_session_from_context(page.context)
            logger.info("[LinkedIn] Login detected & fresh session saved! Continuing...")
            return True

    logger.error("[LinkedIn] Login timeout (3 min). Skipping LinkedIn run.")
    return False


def _harvest_job_ids(page: Page, search_url: str) -> list[str]:
    """New & old LinkedIn dono UI se saare job IDs extract karta hai (DOM + embedded JSON fallback)."""
    page.goto(search_url, wait_until="domcontentloaded", timeout=25000)

    # React job list hydrate hone ka wait (max 10s)
    try:
        page.wait_for_function(
            r"""() => {
                const domCards = document.querySelectorAll(
                    "[data-occludable-job-id], [data-job-id], a[href*='/jobs/view/'], a[href*='currentJobId=']"
                ).length;
                return domCards >= 3 || document.body.innerHTML.includes('jobPosting:');
            }""",
            timeout=10000
        )
    except Exception:
        pass

    human_delay(2.0, 3.0)

    if _is_on_auth_wall(page.url):
        logger.error(f"[LinkedIn] Auth wall hit on search URL: {page.url}")
        return []

    try:
        page.keyboard.press("Escape")
    except Exception:
        pass

    # Virtualized job list ko scroll karein taaki saare 25 cards render hon
    for _ in range(5):
        try:
            page.evaluate(r"""
                () => {
                    const lists = document.querySelectorAll(
                        '.jobs-search-results-list, .scaffold-layout__list, [data-results-list-top-scroll-sentinel], ul'
                    );
                    lists.forEach(el => {
                        if (el.scrollHeight > el.clientHeight + 200) {
                            el.scrollTop += 600;
                        }
                    });
                    window.scrollBy(0, 600);
                }
            """)
        except Exception:
            pass
        human_delay(0.8, 1.4)

    raw_ids = page.evaluate(r"""
        () => {
            const ids = [];
            const seen = new Set();
            const add = (id) => {
                if (id && /^\d{8,12}$/.test(id) && !seen.has(id)) {
                    seen.add(id);
                    ids.push(id);
                }
            };

            // 1. Standard DOM attributes & links
            document.querySelectorAll('[data-occludable-job-id], [data-job-id], [data-entity-urn]').forEach(el => {
                add(el.getAttribute('data-occludable-job-id'));
                add(el.getAttribute('data-job-id'));
                const urn = el.getAttribute('data-entity-urn') || '';
                const m = urn.match(/jobPosting:(\d{8,12})/);
                if (m) add(m[1]);
            });

            document.querySelectorAll("a[href*='/jobs/view/'], a[href*='currentJobId=']").forEach(a => {
                const href = a.getAttribute('href') || '';
                const m1 = href.match(/\/jobs\/view\/(\d{8,12})/);
                const m2 = href.match(/currentJobId=(\d{8,12})/);
                if (m1) add(m1[1]);
                if (m2) add(m2[1]);
            });

            // 2. Fallback: LinkedIn new React SDUI embedded JSON / HTML scan
            if (ids.length < 5) {
                const html = document.body ? document.body.innerHTML : '';
                const patterns = [
                    /urn:li:(?:fsd_)?jobPosting:(\d{8,12})/g,
                    /currentJobId=(\d{8,12})/g,
                    /\/jobs\/view\/(\d{8,12})/g
                ];
                for (const re of patterns) {
                    let m;
                    while ((m = re.exec(html)) !== null) {
                        add(m[1]);
                    }
                }
            }
            return ids;
        }
    """)
    return raw_ids or []


def _extract_job_details(page: Page) -> tuple[str, str, str]:
    """Hydration wait + multi-selector + 'About the job' text fallback (CSS change-proof)."""
    try:
        page.wait_for_function(
            r"""() => {
                const txt = (document.querySelector('main')?.innerText || document.body?.innerText || '');
                return txt.includes('About the job') ||
                       document.querySelector('#job-details, .jobs-description__content, [data-testid="expandable-text-box"]') !== null ||
                       txt.length > 800;
            }""",
            timeout=10000
        )
    except Exception:
        pass

    human_delay(1.0, 2.0)

    try:
        see_more = page.locator("button:has-text('See more'), button:has-text('Show more')").first
        if see_more.count() and see_more.is_visible(timeout=1200):
            see_more.click(timeout=2000)
            human_delay(0.5, 1.0)
    except Exception:
        pass

    data = page.evaluate(r"""
        () => {
            const pick = (selectors) => {
                for (const s of selectors) {
                    const el = document.querySelector(s);
                    if (el && el.innerText && el.innerText.trim().length > 2) {
                        return el.innerText.trim();
                    }
                }
                return "";
            };

            let title = pick([
                'h1.t-24',
                '.job-details-jobs-unified-top-card__job-title h1',
                '.job-details-jobs-unified-top-card__job-title',
                'main h1',
                'h1'
            ]);
            if (!title && document.title) {
                title = document.title.split('|')[0].trim();
            }

            let company = pick([
                '.job-details-jobs-unified-top-card__company-name a',
                '.job-details-jobs-unified-top-card__company-name',
                'main a[href*="/company/"]',
                'a[href*="/company/"]'
            ]);

            let jd = pick([
                '#job-details',
                '.jobs-description__content',
                '.jobs-box__html-content',
                '[data-testid="expandable-text-box"]',
                '.show-more-less-html__markup',
                'section.description',
                'article'
            ]);

            // Fallback: Universal 'About the job' marker inside <main>
            if (jd.length < 100) {
                const mainText = (document.querySelector('main')?.innerText || document.body?.innerText || '').trim();
                const idx = mainText.toLowerCase().indexOf('about the job');
                if (idx !== -1) {
                    jd = mainText.slice(idx, idx + 5000).trim();
                } else if (mainText.length > 250) {
                    jd = mainText.slice(0, 5000).trim();
                }
            }

            const debugSample = (document.body?.innerText || '').replace(/\s+/g, ' ').slice(0, 180);
            return { title, company, jd, debugSample };
        }
    """)

    title = (data.get("title") or "Unknown").splitlines()[0].strip()
    company = (data.get("company") or "Unknown").splitlines()[0].strip()
    jd = (data.get("jd") or "").strip()

    if len(jd) < 50:
        logger.warning(f"[LinkedIn] Debug sample ({page.url}): {data.get('debugSample', '')}")

    return title, company, jd


def _find_easy_apply_button(page: Page):
    selectors = [
        "button.jobs-apply-button:has-text('Easy Apply')",
        "button[id*='jobs-apply-button']:has-text('Easy Apply')",
        "button[aria-label*='Easy Apply']",
        "a[aria-label*='Easy Apply']",
        "button:has-text('Easy Apply')",
    ]
    for sel in selectors:
        loc = page.locator(sel)
        cnt = loc.count()
        for i in range(min(cnt, 4)):
            btn = loc.nth(i)
            try:
                if btn.is_visible(timeout=1000) and btn.is_enabled(timeout=1000):
                    return btn
            except Exception:
                continue
    return None


def run_linkedin(page: Page, db, ai, search_urls: list[str], daily_limit: int):
    applied_today = db.get_today_applied_count("linkedin")
    logger.info(f"[LinkedIn] Aaj ab tak applied: {applied_today}/{daily_limit}")

    if applied_today >= daily_limit:
        logger.info("[LinkedIn] Daily limit poori ho chuki hai. Skipping.")
        return

    if not _ensure_authenticated(page):
        return

    candidate_ids = []
    seen = set()
    for url in search_urls:
        try:
            logger.info(f"[LinkedIn] Harvesting jobs from: {url}")
            ids = _harvest_job_ids(page, url)
            new_ids = [jid for jid in ids if jid not in seen and not db.is_already_processed("linkedin", jid)]
            for jid in new_ids:
                seen.add(jid)
                candidate_ids.append(jid)
            logger.info(f"[LinkedIn] Found {len(ids)} links -> {len(new_ids)} fresh jobs.")
        except Exception as e:
            logger.error(f"[LinkedIn] Failed harvesting {url}: {e}")

    if not candidate_ids:
        logger.info("[LinkedIn] Koi nayi unprocessed job nahi mili.")
        return

    for idx, job_id in enumerate(candidate_ids, 1):
        if applied_today >= daily_limit:
            logger.info("[LinkedIn] Daily limit reached. Stopping.")
            break

        job_url = f"https://www.linkedin.com/jobs/view/{job_id}/"
        try:
            logger.info(f"[LinkedIn] ({idx}/{len(candidate_ids)}) Opening {job_url}")
            page.goto(job_url, wait_until="domcontentloaded", timeout=25000)

            if _is_on_auth_wall(page.url):
                logger.error("[LinkedIn] Session expired mid-run (auth wall). Stopping LinkedIn cleanly.")
                break

            if page.locator("span.artdeco-inline-feedback__message:has-text('Applied')").count():
                db.save_job("linkedin", job_id, "Already Applied", "LinkedIn", job_url, 100, "applied", "Already applied on LinkedIn")
                continue

            title, company, jd_text = _extract_job_details(page)
            if len(jd_text) < 50:
                logger.warning(f"[LinkedIn] JD load nahi hua for {job_id}, skipping.")
                continue

            eval_res = ai.evaluate_job(title, company, jd_text)
            score = int(eval_res.get("match_score", 0))
            reason = str(eval_res.get("reason", ""))
            should_apply = bool(eval_res.get("should_apply", False))
            logger.info(f"[LinkedIn] {title} @ {company} -> Score: {score} ({reason})")

            if not should_apply:
                db.save_job("linkedin", job_id, title, company, job_url, score, "skipped", reason)
                continue

            easy_apply_btn = _find_easy_apply_button(page)
            if not easy_apply_btn:
                db.save_job("linkedin", job_id, title, company, job_url, score, "skipped", "No visible Easy Apply button")
                continue

            easy_apply_btn.scroll_into_view_if_needed(timeout=3000)
            easy_apply_btn.click(timeout=5000)
            human_delay(2.0, 3.5)

            success = _complete_easy_apply_modal(page, ai)
            if success:
                db.save_job("linkedin", job_id, title, company, job_url, score, "applied", reason)
                applied_today += 1
                logger.info(f"[LinkedIn] APPLIED ({applied_today}/{daily_limit}): {title} @ {company}")
            else:
                db.save_job("linkedin", job_id, title, company, job_url, score, "failed", "Complex form or validation error")

            human_delay(3.5, 6.0)

        except Exception as e:
            logger.error(f"[LinkedIn] Error on job {job_id}: {e}")
            _safe_close_modal(page)
            continue


def _complete_easy_apply_modal(page: Page, ai) -> bool:
    prev_sig = None
    same_step_hits = 0

    for _ in range(12):
        modal = page.locator("div.jobs-easy-apply-modal, div[role='dialog']:has-text('Apply')")
        if not modal.count():
            return False
        active_modal = modal.first
        try:
            if not active_modal.is_visible(timeout=2500):
                return False
        except Exception:
            return False

        # 1. Empty text / number / tel / textarea inputs
        inputs = active_modal.locator("input[type='text'], input[type='number'], input[type='tel'], textarea")
        for i in range(inputs.count()):
            inp = inputs.nth(i)
            try:
                if not inp.is_visible(timeout=800) or not inp.is_editable(timeout=800):
                    continue
                if inp.input_value(timeout=1000).strip():
                    continue
                inp_id = inp.get_attribute("id", timeout=1000)
                q_text = ""
                if inp_id:
                    lbl = active_modal.locator(f"label[for='{inp_id}']").first
                    if lbl.count():
                        q_text = lbl.inner_text(timeout=1000).strip()
                if not q_text:
                    q_text = inp.get_attribute("aria-label", timeout=1000) or "Experience or detail"
                ans = str(ai.answer_question(q_text) or "").strip()
                if ans:
                    inp.fill(ans, timeout=3000)
                    human_delay(0.4, 0.8)
            except Exception:
                continue

        # 2. Dropdowns
        selects = active_modal.locator("select")
        for i in range(selects.count()):
            sel = selects.nth(i)
            try:
                if not sel.is_visible(timeout=800):
                    continue
                curr = sel.input_value(timeout=1000)
                if curr and curr.lower() not in ("", "select an option"):
                    continue
                sel_id = sel.get_attribute("id", timeout=1000)
                q_text = "Select option"
                if sel_id:
                    lbl = active_modal.locator(f"label[for='{sel_id}']").first
                    if lbl.count():
                        q_text = lbl.inner_text(timeout=1000).strip()
                opts = [
                    o.inner_text(timeout=1000).strip()
                    for o in sel.locator("option").all()
                    if o.inner_text(timeout=1000).strip() and "select" not in o.inner_text(timeout=1000).lower()
                ]
                if opts:
                    ans = str(ai.answer_question(q_text, opts) or "").strip()
                    matched = next(
                        (o for o in opts if ans and (ans.lower() in o.lower() or o.lower() in ans.lower())),
                        opts[0]
                    )
                    sel.select_option(label=matched, timeout=3000)
                    human_delay(0.4, 0.8)
            except Exception:
                continue

        # 3. Radio buttons
        fieldsets = active_modal.locator("fieldset")
        for i in range(fieldsets.count()):
            fs = fieldsets.nth(i)
            try:
                if not fs.is_visible(timeout=800):
                    continue
                if fs.locator("input[type='radio']:checked").count() > 0:
                    continue
                legend = fs.locator("legend").first
                q_text = legend.inner_text(timeout=1000).strip() if legend.count() else "Choose Yes or No"
                labels = fs.locator("label")
                opts = [labels.nth(j).inner_text(timeout=1000).strip() for j in range(labels.count())]
                if opts:
                    ans = str(ai.answer_question(q_text, opts) or "").strip()
                    target_idx = 0
                    for j, opt in enumerate(opts):
                        if ans and (ans.lower() in opt.lower() or opt.lower() in ans.lower()):
                            target_idx = j
                            break
                    labels.nth(target_idx).click(timeout=3000)
                    human_delay(0.4, 0.8)
            except Exception:
                continue

        # 4. Submit button
        submit_btn = active_modal.locator(
            "button[aria-label='Submit application'], button:has-text('Submit application')"
        ).first
        if submit_btn.count():
            try:
                if submit_btn.is_visible(timeout=1000):
                    submit_btn.click(timeout=4000)
                    human_delay(2.0, 3.5)
                    _dismiss_post_apply(page)
                    return True
            except Exception:
                pass

        # 5. Next / Review with stuck-step detection
        next_btn = active_modal.locator(
            "button[aria-label='Continue to next step'], "
            "button[aria-label='Review your application'], "
            "button:has-text('Next'), button:has-text('Review')"
        ).first
        if not next_btn.count():
            break

        try:
            sig = active_modal.inner_text(timeout=1500)[:250]
            if sig == prev_sig:
                same_step_hits += 1
                if same_step_hits >= 2:
                    logger.warning("[LinkedIn] Form same step par atak gaya. Discarding.")
                    break
            else:
                prev_sig = sig
                same_step_hits = 0

            if next_btn.is_visible(timeout=1500):
                next_btn.click(timeout=4000)
                human_delay(1.5, 2.5)
            else:
                break
        except Exception:
            break

    _safe_close_modal(page)
    return False


def _dismiss_post_apply(page: Page):
    try:
        dismiss = page.locator("button[aria-label='Dismiss'], button:has-text('Done')").first
        if dismiss.count() and dismiss.is_visible(timeout=2000):
            dismiss.click(timeout=2500)
            human_delay(0.8, 1.2)
            return
        page.keyboard.press("Escape")
    except Exception:
        pass


def _safe_close_modal(page: Page):
    try:
        close_btn = page.locator("button[aria-label='Dismiss']").first
        if close_btn.count() and close_btn.is_visible(timeout=1500):
            close_btn.click(timeout=2500)
            human_delay(0.8, 1.5)
            discard_btn = page.locator(
                "button[data-control-name='discard_application_confirm_btn'], button:has-text('Discard')"
            ).first
            if discard_btn.count() and discard_btn.is_visible(timeout=1500):
                discard_btn.click(timeout=2500)
                human_delay(0.8, 1.2)
                return
        page.keyboard.press("Escape")
    except Exception:
        pass
