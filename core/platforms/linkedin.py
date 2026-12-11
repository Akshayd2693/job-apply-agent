import re
import logging
from playwright.sync_api import Page
from core.browser import human_delay

logger = logging.getLogger(__name__)


def run_linkedin(page: Page, db, ai, search_urls: list[str], daily_limit: int):
    applied_today = db.get_today_applied_count("linkedin")
    logger.info(f"[LinkedIn] Aaj ab tak applied: {applied_today}/{daily_limit}")

    if applied_today >= daily_limit:
        logger.info("[LinkedIn] Daily limit poori ho chuki hai. Skipping.")
        return

    for url in search_urls:
        if applied_today >= daily_limit:
            break

        logger.info(f"[LinkedIn] Opening search URL: {url}")
        page.goto(url, wait_until="domcontentloaded")
        human_delay(4, 6)

        # Universal selector: har LinkedIn job card mein /jobs/view/<id> link hota hai
        try:
            page.wait_for_selector("a[href*='/jobs/view/']", timeout=15000)
        except Exception:
            logger.warning(f"[LinkedIn] Job links load nahi hue (Current URL: {page.url})")
            continue

        job_links = page.locator("a[href*='/jobs/view/']")
        count = job_links.count()
        logger.info(f"[LinkedIn] {count} job links mile is page par.")

        seen_ids = set()
        for i in range(count):
            if applied_today >= daily_limit:
                break

            try:
                link_el = job_links.nth(i)
                href = link_el.get_attribute("href") or ""
                match = re.search(r"/jobs/view/(\d+)", href)
                if not match:
                    continue

                job_id = match.group(1)
                if job_id in seen_ids or db.is_already_processed("linkedin", job_id):
                    continue
                seen_ids.add(job_id)

                link_el.scroll_into_view_if_needed()
                link_el.click()
                human_delay(2.5, 4.5)

                # Agar pehle se applied hai toh skip karein
                if page.locator("span.artdeco-inline-feedback__message:has-text('Applied')").count():
                    db.save_job("linkedin", job_id, "Already Applied", "LinkedIn", f"https://www.linkedin.com/jobs/view/{job_id}/", 100, "applied", "Already applied on LinkedIn")
                    continue

                title_el = page.locator("h1, div.job-details-jobs-unified-top-card__job-title").first
                company_el = page.locator("div.job-details-jobs-unified-top-card__company-name, a[href*='/company/']").first
                jd_el = page.locator("div#job-details, div.jobs-description__content, article").first

                title = title_el.inner_text().strip() if title_el.count() else "Unknown"
                company = company_el.inner_text().strip() if company_el.count() else "Unknown"
                jd_text = jd_el.inner_text().strip() if jd_el.count() else ""
                job_url = f"https://www.linkedin.com/jobs/view/{job_id}/"

                if len(jd_text) < 50:
                    continue

                eval_res = ai.evaluate_job(title, company, jd_text)
                score = eval_res["match_score"]
                logger.info(f"[LinkedIn] {title} @ {company} -> Score: {score} ({eval_res['reason']})")

                if not eval_res["should_apply"]:
                    db.save_job("linkedin", job_id, title, company, job_url, score, "skipped", eval_res["reason"])
                    continue

                # Visible Easy Apply button dhoondhein
                easy_apply_btn = page.locator("button:has-text('Easy Apply'):visible").first
                if not easy_apply_btn.count():
                    db.save_job("linkedin", job_id, title, company, job_url, score, "skipped", "No visible Easy Apply button")
                    continue

                easy_apply_btn.scroll_into_view_if_needed()
                easy_apply_btn.click()
                human_delay(2, 4)

                success = _complete_easy_apply_modal(page, ai)
                if success:
                    db.save_job("linkedin", job_id, title, company, job_url, score, "applied", eval_res["reason"])
                    applied_today += 1
                    logger.info(f"[LinkedIn] APPLIED ({applied_today}/{daily_limit}): {title} @ {company}")
                else:
                    db.save_job("linkedin", job_id, title, company, job_url, score, "failed", "Complex form or modal stuck")

                human_delay(4, 7)

            except Exception as e:
                logger.error(f"[LinkedIn] Error on job index {i}: {e}")
                _safe_close_modal(page)
                continue


def _complete_easy_apply_modal(page: Page, ai) -> bool:
    """Easy Apply modal ke steps (Next -> Review -> Submit) aur saare form fields handle karta hai."""
    for _ in range(10):
        modal = page.locator("div.jobs-easy-apply-modal, div[role='dialog']:has-text('Apply')")
        if not modal.count() or not modal.first.is_visible():
            return False

        active_modal = modal.first

        # 1. Empty text / number / textarea inputs fill karein
        inputs = active_modal.locator("input[type='text'], input[type='number'], textarea")
        for idx in range(inputs.count()):
            inp = inputs.nth(idx)
            if inp.is_visible() and not inp.input_value().strip():
                inp_id = inp.get_attribute("id")
                label = active_modal.locator(f"label[for='{inp_id}']").first if inp_id else None
                q_text = label.inner_text().strip() if (label and label.count()) else (inp.get_attribute("aria-label") or "Experience or detail")
                ans = ai.answer_question(q_text)
                if ans:
                    inp.fill(ans)
                    human_delay(0.5, 1.0)

        # 2. Dropdowns (select) handle karein
        selects = active_modal.locator("select")
        for idx in range(selects.count()):
            sel = selects.nth(idx)
            if sel.is_visible() and sel.input_value() in ("", "Select an option"):
                sel_id = sel.get_attribute("id")
                label = active_modal.locator(f"label[for='{sel_id}']").first if sel_id else None
                q_text = label.inner_text().strip() if (label and label.count()) else "Select option"
                opts = [
                    o.inner_text().strip()
                    for o in sel.locator("option").all()
                    if o.inner_text().strip() and "select" not in o.inner_text().lower()
                ]
                if opts:
                    ans = ai.answer_question(q_text, opts)
                    matched = next((o for o in opts if ans.lower() in o.lower() or o.lower() in ans.lower()), opts[0])
                    sel.select_option(label=matched)
                    human_delay(0.5, 1.0)

        # 3. Radio button groups handle karein
        fieldsets = active_modal.locator("fieldset")
        for idx in range(fieldsets.count()):
            fs = fieldsets.nth(idx)
            if fs.is_visible() and fs.locator("input[type='radio']:checked").count() == 0:
                legend = fs.locator("legend").first
                q_text = legend.inner_text().strip() if legend.count() else "Choose Yes or No"
                labels = fs.locator("label")
                opts = [labels.nth(j).inner_text().strip() for j in range(labels.count())]
                if opts:
                    ans = ai.answer_question(q_text, opts)
                    clicked = False
                    for j, opt in enumerate(opts):
                        if ans.lower() in opt.lower() or opt.lower() in ans.lower():
                            labels.nth(j).click()
                            clicked = True
                            break
                    if not clicked:
                        labels.first.click()
                    human_delay(0.5, 1.0)

        # 4. Submit button check karein
        submit_btn = active_modal.locator("button[aria-label='Submit application'], button:has-text('Submit application')").first
        if submit_btn.count() and submit_btn.is_visible():
            submit_btn.click()
            human_delay(2, 4)
            dismiss_btn = page.locator("button[aria-label='Dismiss']").first
            if dismiss_btn.count() and dismiss_btn.is_visible():
                dismiss_btn.click()
            return True

        # 5. Next ya Review button click karein
        next_btn = active_modal.locator(
            "button[aria-label='Continue to next step'], button[aria-label='Review your application'], button:has-text('Next'), button:has-text('Review')"
        ).first
        if next_btn.count() and next_btn.is_visible():
            next_btn.click()
            human_delay(1.5, 3)
        else:
            break

    _safe_close_modal(page)
    return False


def _safe_close_modal(page: Page):
    """Agar form atak jaaye toh modal cleanly band karke discard karta hai."""
    try:
        close_btn = page.locator("button[aria-label='Dismiss']").first
        if close_btn.count() and close_btn.is_visible():
            close_btn.click()
            human_delay(1, 2)
            discard_btn = page.locator("button[data-control-name='discard_application_confirm_btn'], button:has-text('Discard')").first
            if discard_btn.count() and discard_btn.is_visible():
                discard_btn.click()
                human_delay(1, 1.5)
    except Exception:
        pass