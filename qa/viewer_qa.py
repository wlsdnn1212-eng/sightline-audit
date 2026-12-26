#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local QA for single.html: serve the repo, drive it with Chrome headless shell
(Playwright), assert behaviour, capture screenshots."""
import functools
import http.server
import os
import socketserver
import threading
import time

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
SHOTS = os.path.abspath(os.path.join(HERE, "shots"))
CHROME = os.environ.get("CHROME_BIN", "/workspace/.tools/chrome-headless-shell-linux64/chrome-headless-shell")


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def serve():
    handler = functools.partial(Quiet, directory=ROOT)
    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, port


def main():
    os.makedirs(SHOTS, exist_ok=True)
    httpd, port = serve()
    url = "http://127.0.0.1:%d/single.html" % port
    results = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox", "--disable-dev-shm-usage"])

        # ---------------- desktop ----------------
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)))
        page.on("console", lambda m: errors.append("console." + m.type + ": " + m.text) if m.type == "error" else None)

        page.goto(url, wait_until="load")
        page.wait_for_function("document.querySelectorAll('#decList .dec[data-id]').length === 20", timeout=20000)
        time.sleep(0.4)

        results["list_count"] = page.eval_on_selector_all("#decList .dec[data-id]", "els => els.length")
        results["default_id"] = page.evaluate("document.querySelector('#decList .dec.on')?.dataset.id")
        results["title"] = page.inner_text(".d-title")
        results["pill"] = page.inner_text(".d-pills .pill")
        results["answer"] = page.inner_text(".answer p")[:80]
        assert results["list_count"] == 20
        assert results["default_id"] == "PR-1042", results["default_id"]
        assert results["title"].startswith("40 laptops"), results["title"]
        assert "BLOCKED" in results["pill"]
        assert results["answer"].startswith("Blocked.")

        page.screenshot(path=os.path.join(SHOTS, "d01_decision_1042.png"), full_page=False)

        # verify record (browser SHA-256 over canonical JSON == python digest)
        page.click("#btnVerifyRec")
        page.wait_for_function("document.querySelector('#verifyOut').textContent.includes('INTACT')", timeout=10000)
        results["verify_record"] = page.inner_text("#verifyOut")

        # tamper -> TAMPERED, restore
        page.click("#btnTamper")
        page.click("#btnVerifyRec")
        page.wait_for_function("document.querySelector('#verifyOut').textContent.includes('TAMPERED')", timeout=10000)
        results["tamper_record"] = page.inner_text("#verifyOut")
        page.click("#btnRestore")
        page.wait_for_selector("#btnVerifyRec")
        page.click("#btnVerifyRec")
        page.wait_for_function("document.querySelector('#verifyOut').textContent.includes('INTACT')", timeout=10000)
        results["restored_record"] = page.inner_text("#verifyOut")

        # citation jump
        page.click('.cite[data-ev="E3"]')
        time.sleep(0.3)
        results["cite_flash"] = page.evaluate("document.getElementById('ev-E3').classList.contains('open') && document.getElementById('ev-E3').classList.contains('flash')")
        assert results["cite_flash"]
        page.screenshot(path=os.path.join(SHOTS, "d02_evidence_jump.png"), full_page=False)

        # expand evidence item, robustness
        page.evaluate("window.scrollTo(0, 0)")
        page.click("#onlyCited")
        time.sleep(0.2)
        results["only_cited_count"] = page.eval_on_selector_all("#detail .ev", "els => els.length")
        page.click("#onlyCited")

        # filter + search
        page.click('#filters .chip[data-f="BLOCKED"]')
        time.sleep(0.2)
        results["blocked_list"] = page.eval_on_selector_all("#decList .dec[data-id]", "els => els.length")
        assert results["blocked_list"] == 6, results["blocked_list"]
        page.click('#filters .chip[data-f="ALL"]')
        page.fill("#search", "CloudHarbor")
        time.sleep(0.2)
        results["search_hits"] = page.eval_on_selector_all("#decList .dec[data-id]", "els => els.map(e=>e.dataset.id)")
        assert results["search_hits"] == ["PR-1048"], results["search_hits"]
        page.fill("#search", "")
        time.sleep(0.2)

        # select PR-1046 (resumed) and check the retry turn appears
        page.click('#decList .dec[data-id="PR-1046"]')
        time.sleep(0.3)
        results["p1046_turns"] = page.eval_on_selector_all("#detail .turn", "els => els.length")
        results["p1046_has_failed"] = page.evaluate("Array.from(document.querySelectorAll('#detail .t-status')).some(e=>e.textContent.includes('FAILED'))")
        assert results["p1046_turns"] == 7, results["p1046_turns"]
        assert results["p1046_has_failed"]
        page.screenshot(path=os.path.join(SHOTS, "d03_decision_1046_resumed.png"), full_page=False)

        # verify all
        page.click("#btnVerifyAll")
        page.wait_for_function("document.querySelector('#btnVerifyAll').textContent.includes('Bundle intact')", timeout=20000)
        results["verify_all"] = page.inner_text("#btnVerifyAll")

        # tabs
        page.click('#tabs .tab[data-tab="resume"]')
        time.sleep(0.3)
        results["resume_h"] = page.inner_text("#view-resume h1")
        results["resume_steps"] = page.eval_on_selector_all("#view-resume .rstep", "els => els.length")
        results["resume_text_20_20"] = "20 / 20" in page.inner_text("#view-resume")
        assert results["resume_steps"] == 7, results["resume_steps"]
        assert results["resume_text_20_20"]
        page.screenshot(path=os.path.join(SHOTS, "d04_resume_tab.png"), full_page=False)

        page.click('#tabs .tab[data-tab="report"]')
        time.sleep(0.3)
        results["report_h"] = page.inner_text("#view-report h1")
        page.click("#btnVerifyReport")
        page.wait_for_function("document.querySelector('#reportVerifyOut').textContent.includes('INTACT')", timeout=10000)
        results["verify_report"] = page.inner_text("#reportVerifyOut")
        page.screenshot(path=os.path.join(SHOTS, "d05_report_tab.png"), full_page=False)

        page.click('#tabs .tab[data-tab="method"]')
        time.sleep(0.3)
        results["method_h"] = page.inner_text("#view-method h1")
        page.screenshot(path=os.path.join(SHOTS, "d06_method_tab.png"), full_page=False)

        results["console_errors"] = errors
        results["overflow_desktop"] = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        assert not errors, errors
        assert results["overflow_desktop"] <= 1, results["overflow_desktop"]
        ctx.close()

        # ---------------- mobile 390 ----------------
        m = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True)
        mp = m.new_page()
        merr = []
        mp.on("pageerror", lambda e: merr.append(str(e)))
        mp.on("console", lambda msg: merr.append(msg.text) if msg.type == "error" else None)
        mp.goto(url, wait_until="load")
        mp.wait_for_function("document.querySelectorAll('#decList .dec[data-id]').length === 20", timeout=20000)
        time.sleep(0.4)
        results["mobile_overflow"] = mp.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        results["mobile_overflow_detail"] = mp.evaluate("document.querySelector('#detail').scrollWidth - document.querySelector('#detail').clientWidth")
        mp.screenshot(path=os.path.join(SHOTS, "m01_decision_mobile.png"), full_page=False)
        for tab in ("resume", "report", "method"):
            mp.click(f'#tabs .tab[data-tab="{tab}"]')
            time.sleep(0.25)
            ov = mp.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            results[f"mobile_overflow_{tab}"] = ov
            mp.screenshot(path=os.path.join(SHOTS, f"m02_{tab}_mobile.png"), full_page=False)
        mp.click('#tabs .tab[data-tab="decisions"]')
        time.sleep(0.2)
        mp.click('#decList .dec[data-id="PR-1057"]')
        time.sleep(0.3)
        results["mobile_overflow_1057"] = mp.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        mp.screenshot(path=os.path.join(SHOTS, "m03_decision_1057_mobile.png"), full_page=False)
        results["mobile_errors"] = merr
        assert not merr, merr
        assert results["mobile_overflow"] <= 1, results["mobile_overflow"]
        assert results["mobile_overflow_detail"] <= 1, results["mobile_overflow_detail"]
        for k in ("mobile_overflow_resume", "mobile_overflow_report", "mobile_overflow_method", "mobile_overflow_1057"):
            assert results[k] <= 1, (k, results[k])
        m.close()
        browser.close()

    httpd.shutdown()
    import json
    print(json.dumps(results, ensure_ascii=False, indent=1))
    print("QA PASSED")


if __name__ == "__main__":
    main()
