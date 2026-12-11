import logging
from playwright.sync_api import Page
from core.browser import human_delay

logger = logging.getLogger(__name__)


def run_naukri(page: Page, db, ai, search_urls: list[str], daily_limit: int):
    applied_today = db.get_today_applied_count("naukri")
    logger.info(f"[Naukri] Aaj ab tak applied: {applied_today}/{daily_limit}")

    if applied_today >= daily_limit:
        logger.info("[Naukri] Daily limit poori ho chuki hai. Skipping.")
        return

    for url in search_urls:
        if applied_today >= daily_limit:
            break

        logger.info(f"[Naukri] Opening search URL: {url}")
        page.goto(url, wait_until="domcontentloaded")
        human_delay(3, 5)

        try:
            page.wait_for_selector("div.srp-jobtuple-wrapper, article.jobTuple", timeout=12000)
        except Exception:
            logger.warning(f"[Naukri] Jobs load nahi hui is URL par: {url}")
            continue

        job_cards = page.locator("div.srp-jobtuple-wrapper, article.jobTuple")
        count = job_cards.count()
        logger.info(f"[Naukri] {count} jobs mili is page par.")

        for i in range(count):
            if applied_today >= daily_limit:
                break

            job_page = None
            try:
                card = job_cards.nth(i)
                job_id = card.get_attribute("data-job-id")
                title_el = card.locator("a.title").first
                company_el = card.locator("a.comp-name, a.subTitle").first

                title = title_el.inner_text().strip() if title_el.count() else "Unknown"
                company = company_el.inner_text().strip() if company_el.count() else "Unknown"
                job_url = title_el.get_attribute("href") if title_el.count() else ""

                if not job_id:
                    job_id = job_url.split("-")[-1].split("?")[0] if job_url else f"naukri_{i}"

                if not job_url or db.is_already_processed("naukri", job_id):
                    continue

                # Job detail page new tab mein kholein
                job_page = page.context.new_page()
                job_page.goto(job_url, wait_until="domcontentloaded")
                human_delay(2, 4)

                # Check karein ki pehle se applied toh nahi hai
                if job_page.locator("span:has-text('Applied'), button:has-text('Applied')").count():
                    db.save_job("naukri", job_id, title, company, job_url, 100, "applied", "Already applied on Naukri")
                    continue

                jd_locator = job_page.locator("section.styles_job-desc-container__txpYf, div.job-desc, div.dang-inner-html")
                jd_text = jd_locator.first.inner_text().strip() if jd_locator.count() else job_page.locator("body").inner_text()[:5000]

                eval_res = ai.evaluate_job(title, company, jd_text)
                score = eval_res["match_score"]
                logger.info(f"[Naukri] {title} @ {company} -> Score: {score} ({eval_res['reason']})")

                if not eval_res["should_apply"]:
                    db.save_job("naukri", job_id, title, company, job_url, score, "skipped", eval_res["reason"])
                    continue

                # Sirf visible Apply button dhoondhein
                apply_btn = job_page.locator("#apply-button:visible, button:has-text('Apply'):visible").first
                if apply_btn.count() and "company site" not in apply_btn.inner_text().lower():
                    apply_btn.scroll_into_view_if_needed()
                    apply_btn.click()
                    human_delay(2, 4)

                    # Agar screening chatbot drawer khule toh handle karein
                    _handle_naukri_chatbot(job_page, ai)

                    db.save_job("naukri", job_id, title, company, job_url, score, "applied", eval_res["reason"])
                    applied_today += 1
                    logger.info(f"[Naukri] APPLIED ({applied_today}/{daily_limit}): {title} @ {company}")
                else:
                    db.save_job("naukri", job_id, title, company, job_url, score, "skipped", "External site or no visible Apply button")

                human_delay(3, 6)

            except Exception as e:
                logger.error(f"[Naukri] Error on job index {i}: {e}")
                continue
            finally:
                if job_page and not job_page.is_closed():
                    job_page.close()


def _handle_naukri_chatbot(job_page: Page, ai):
    """Naukri ke right-side screening chatbot ke questions answer karta hai."""
    for _ in range(6):
        chatbot = job_page.locator("div.chatbot_DrawerContentWrapper, div[class*='chatbot']")
        if not chatbot.count() or not chatbot.first.is_visible():
            break

        try:
            questions = chatbot.locator("li.botItem, div[class*='botMsg']")
            if not questions.count():
                break
            q_text = questions.last.inner_text().strip()

            # Radio / option buttons check karein
            radio_labels = chatbot.locator("label.ssrc__label, div.ssrc__radio-btn-container label")
            if radio_labels.count():
                options = [radio_labels.nth(j).inner_text().strip() for j in range(radio_labels.count())]
                ans = ai.answer_question(q_text, options)
                clicked = False
                for j, opt in enumerate(options):
                    if ans.lower() in opt.lower() or opt.lower() in ans.lower():
                        radio_labels.nth(j).click()
                        clicked = True
                        break
                if not clicked:
                    radio_labels.first.click()

                save_btn = chatbot.locator("div.sendMsg, button:has-text('Save')").first
                if save_btn.count():
                    save_btn.click()
                human_delay(1.5, 3)
                continue

            # Text input check karein
            text_input = chatbot.locator("div[contenteditable='true'], input[type='text']").first
            if text_input.count() and text_input.is_visible():
                ans = ai.answer_question(q_text)
                text_input.fill(ans)
                save_btn = chatbot.locator("div.sendMsg, button:has-text('Save')").first
                if save_btn.count():
                    save_btn.click()
                human_delay(1.5, 3)
                continue

            break
        except Exception:
            break