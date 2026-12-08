import argparse
import json
import logging
import os
import sys
import time
from datetime import date
from pathlib import Path

from dotenv import load_dotenv
from patchright.sync_api import sync_playwright
import requests

from config import load_real_profiles
import ocr_to_csv

load_dotenv()

# Force immediate line-by-line flushing in PowerShell
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("biedronka")

BASE_URL = "https://moja.biedronka.pl"
PARAGONS_URL = f"{BASE_URL}/panel/ajax/paragons"
DOWNLOAD_URL = f"{BASE_URL}/panel/download/{{receipt_id}}"

BEGIN_DATA = os.getenv("BEGIN_DATA", "2023-09-01").strip()
END_DATA = os.getenv("END_DATA", "").strip() or date.today().isoformat()
HEADLESS = os.getenv("HEADLESS", "true").strip().lower() != "false"

PROFILES = load_real_profiles()



def _try_click_turnstile(page) -> bool:
    """Clicks the Cloudflare Turnstile checkbox inside its cross-origin iframe if present."""
    frame_el = page.locator("iframe[src*='challenges.cloudflare.com']").first
    if frame_el.count() == 0 or not frame_el.is_visible():
        return False

    box = frame_el.bounding_box()
    if not box or box["width"] == 0 or box["height"] == 0:
        return False

    # The checkbox sits ~28-35px from the left edge, vertically centered in the widget
    click_x = box["x"] + 32
    click_y = box["y"] + (box["height"] / 2)
    log.info(f"[1/4 AUTH] Turnstile iframe detected — clicking checkbox at ({click_x:.0f}, {click_y:.0f})...")
    page.mouse.move(click_x, click_y, steps=10)
    page.mouse.click(click_x, click_y)
    return True


def _wait_for_enabled_button(
    page, selector: str, step_name: str, work_dir: Path, timeout_sec: int = 25
) -> None:
    """Polls until Turnstile enables the submit button, clicking the widget if it stalls."""
    start = time.time()
    last_log = -2.0
    clicked_turnstile = False
    btn = page.locator(selector).first

    while time.time() - start < timeout_sec:
        if btn.count() > 0 and btn.is_visible() and btn.is_enabled():
            log.info(f"[1/4 AUTH] ({step_name}) Button enabled after {time.time() - start:.1f}s.")
            return

        elapsed = time.time() - start

        # Give silent Turnstile 3s to auto-pass; if still disabled, click the checkbox once
        if not clicked_turnstile and elapsed >= 3.0:
            if _try_click_turnstile(page):
                clicked_turnstile = True

        if elapsed - last_log >= 2.0:
            log.info(f"[1/4 AUTH] ({step_name}) Waiting for Turnstile to enable button ({elapsed:.0f}s/{timeout_sec}s)...")
            last_log = elapsed
        time.sleep(0.3)

    debug_shot = work_dir / "auth_debug.png"
    page.screenshot(path=str(debug_shot))
    raise RuntimeError(
        f"({step_name}) Submit button stayed disabled for {timeout_sec}s. "
        f"Inspect screenshot at {debug_shot.resolve()}"
    )



def _dismiss_cookie_banner(page) -> None:
    """Clicks OneTrust's Accept button if it appears and waits for the backdrop to clear."""
    accept_btn = page.locator("#onetrust-accept-btn-handler").first
    try:
        accept_btn.wait_for(state="visible", timeout=5000)
        log.info("[1/4 AUTH] OneTrust cookie banner detected — clicking Accept...")
        accept_btn.click()
        page.locator(".onetrust-pc-dark-filter").wait_for(state="hidden", timeout=5000)
        log.info("[1/4 AUTH] Cookie banner dismissed.")
    except Exception:
        log.info("[1/4 AUTH] No blocking cookie banner detected.")


def login_and_get_session_data(email: str, password: str, work_dir: Path) -> dict:
    """Runs real Chrome off-screen with an isolated per-profile browser_profile to grab PHPSESSID."""
    if not email or not password:
        raise RuntimeError("Missing Biedronka email or password in .env for this profile.")

    user_data_dir = work_dir / "browser_profile"
    work_dir.mkdir(parents=True, exist_ok=True)
    user_data_dir.mkdir(parents=True, exist_ok=True)

    chrome_args = ["--window-position=-32000,-32000"] if HEADLESS else []
    log.info(f"[1/4 AUTH] Starting Patchright Chrome (offscreen={HEADLESS}) with profile {user_data_dir}...")

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            channel="chrome",
            headless=False,
            no_viewport=True,
            args=chrome_args,
        )
        page = context.pages[0] if context.pages else context.new_page()
        real_ua = page.evaluate("navigator.userAgent")

        log.info(f"[1/4 AUTH] Navigating to {BASE_URL}/panel/paragons ...")
        page.goto(f"{BASE_URL}/panel/paragons", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(1500)
        log.info(f"[1/4 AUTH] Landed on: {page.url}")

        _dismiss_cookie_banner(page)

        if "/panel/" not in page.url:
            log.info("[1/4 AUTH] Step 1: Locating #username field...")
            identifier_box = page.locator("#username").first
            identifier_box.wait_for(state="visible", timeout=20000)
            identifier_box.click()
            identifier_box.fill("")
            identifier_box.press_sequentially(email, delay=35)
            identifier_box.blur()
            log.info("[1/4 AUTH] Step 1: Typed email from .env and triggered onchange.")

            remember = page.locator("#rememberMe, input[name='rememberMe']").first
            if remember.count() > 0 and remember.is_visible() and not remember.is_checked():
                remember.check()
                log.info("[1/4 AUTH] Step 1: Checked 'Remember me'.")

            _wait_for_enabled_button(page, "#kc-login", "Step 1 - NEXT", work_dir=work_dir, timeout_sec=25)
            log.info("[1/4 AUTH] Step 1: Clicking NEXT...")
            page.locator("#kc-login").first.click()

            log.info("[1/4 AUTH] Step 2: Waiting for password screen...")
            password_box = page.locator("#password, input[type='password']").first
            password_box.wait_for(state="visible", timeout=20000)
            password_box.click()
            password_box.fill("")
            password_box.press_sequentially(password, delay=35)
            password_box.blur()
            log.info("[1/4 AUTH] Step 2: Typed password from .env.")

            remember = page.locator("#rememberMe, input[name='rememberMe']").first
            if remember.count() > 0 and remember.is_visible() and not remember.is_checked():
                remember.check()
                log.info("[1/4 AUTH] Step 2: Checked 'Remember me'.")

            sign_in_selector = "#kc-login, button[type='submit'], input[type='submit']"
            _wait_for_enabled_button(page, sign_in_selector, "Step 2 - SIGN IN", work_dir=work_dir, timeout_sec=25)
            log.info("[1/4 AUTH] Step 2: Clicking SIGN IN...")
            page.locator(sign_in_selector).first.click()

            log.info("[1/4 AUTH] Waiting for redirect to /panel/ ...")
            page.wait_for_url("**/panel/**", timeout=30000)
            log.info(f"[1/4 AUTH] Authenticated! Current URL: {page.url}")
        else:
            log.info("[1/4 AUTH] Active SSO session reused from persistent profile.")

        cookies = context.cookies([BASE_URL])
        context.close()
        log.info("[1/4 AUTH] Closed background browser.")

    for c in cookies:
        if c.get("name") == "PHPSESSID" and c.get("value"):
            log.info("[1/4 AUTH] Grabbed fresh PHPSESSID cookie.")
            return {
                "PHPSESSID": c["value"],
                "user_agent": real_ua,
                "updated_at": int(time.time()),
            }

    raise RuntimeError("Logged into /panel/, but PHPSESSID cookie was missing.")

class BiedronkaClient:
    def __init__(self, session_cache: Path, email: str, password: str, work_dir: Path):
        self.session_cache = session_cache
        self.email = email
        self.password = password
        self.work_dir = work_dir
        self.http = requests.Session()
        self.http.headers.update({
            "Accept": "*/*",
            "Accept-Language": "en-GB,en;q=0.9,pl;q=0.6",
            "Origin": BASE_URL,
            "Referer": f"{BASE_URL}/panel/paragons",
        })
        self._load_or_refresh_cookie(force_refresh=False)

    def _save_session(self, session_data: dict) -> None:
        self.session_cache.write_text(json.dumps(session_data, indent=2), encoding="utf-8")
        log.info(f"[1/4 AUTH] Cached session to {self.session_cache}")

    def _apply_session(self, session_data: dict) -> None:
        self.http.cookies.set("PHPSESSID", session_data["PHPSESSID"], domain="moja.biedronka.pl", path="/")
        if session_data.get("user_agent"):
            self.http.headers["User-Agent"] = session_data["user_agent"]

    def _load_or_refresh_cookie(self, force_refresh: bool) -> None:
        if not force_refresh and self.session_cache.exists():
            try:
                cached = json.loads(self.session_cache.read_text(encoding="utf-8"))
                if cached.get("PHPSESSID", "").strip():
                    log.info(f"[1/4 AUTH] Loaded cached PHPSESSID from {self.session_cache.name}.")
                    self._apply_session(cached)
                    return
            except (json.JSONDecodeError, OSError):
                log.warning(f"[1/4 AUTH] {self.session_cache.name} invalid; running fresh login.")

        fresh = login_and_get_session_data(self.email, self.password, self.work_dir)
        self._save_session(fresh)
        self._apply_session(fresh)

    def request_with_refresh(
        self,
        method: str,
        url: str,
        *,
        expect_json: bool = False,
        expect_pdf: bool = False,
        max_retries: int = 3,
        **kwargs,
    ) -> requests.Response:
        refreshed_once = False

        for attempt in range(1, max_retries + 1):
            resp = self.http.request(method, url, timeout=30, **kwargs)
            content_type = resp.headers.get("Content-Type", "").lower()

            looks_like_login_html = "text/html" in content_type and (expect_json or expect_pdf)
            if resp.status_code in (401, 403) or looks_like_login_html:
                if not refreshed_once:
                    log.warning(
                        f"[AUTH] Session expired/rejected (HTTP {resp.status_code}, {content_type}). "
                        "Re-authenticating automatically..."
                    )
                    self._load_or_refresh_cookie(force_refresh=True)
                    refreshed_once = True
                    continue
                resp.raise_for_status()

            if resp.status_code >= 500 or resp.status_code == 429:
                backoff = min(2 ** attempt, 10)
                log.warning(
                    f"[RETRY] HTTP {resp.status_code} on {url} (attempt {attempt}/{max_retries}), "
                    f"waiting {backoff}s..."
                )
                time.sleep(backoff)
                continue

            resp.raise_for_status()
            return resp

        raise RuntimeError(f"Request failed after {max_retries} attempts: {url}")


def fetch_all_transactions(client: BiedronkaClient, out_path: Path) -> list[dict]:
    all_receipts: list[dict] = []
    seen_ids: set[str] = set()
    page = 1

    log.info(f"[2/4 FETCH] Fetching transaction list ({BEGIN_DATA} -> {END_DATA})...")

    while True:
        payload = {
            "page": str(page),
            "begin_data": BEGIN_DATA,
            "end_data": END_DATA,
            "order": "desc",
            "short": "0",
        }
        log.info(f"[2/4 FETCH] POST /panel/ajax/paragons (page={page})...")
        resp = client.request_with_refresh("POST", PARAGONS_URL, expect_json=True, data=payload)
        data = resp.json()

        receipts = data.get("Receipts") or []
        total_pages = int(data.get("NumberOfPages") or 0)
        log.info(f"[2/4 FETCH] Page {page}: got {len(receipts)} receipts (NumberOfPages={total_pages}).")

        if not receipts:
            break

        for r in receipts:
            rid = str(r["Id"])
            if rid not in seen_ids:
                seen_ids.add(rid)
                all_receipts.append(r)

        page += 1
        if total_pages and page > total_pages:
            break

        time.sleep(0.4)

    out_path.write_text(json.dumps(all_receipts, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info(f"[2/4 FETCH] Saved {len(all_receipts)} unique transactions to {out_path}")
    return all_receipts


def download_pdfs(client: BiedronkaClient, receipts: list[dict], pdf_dir: Path) -> None:
    pdf_dir.mkdir(parents=True, exist_ok=True)
    total = len(receipts)
    downloaded = 0
    skipped = 0

    log.info(f"[3/4 PDF] Starting downloads for {total} receipts...")

    for idx, r in enumerate(receipts, start=1):
        rid = str(r["Id"])
        pdf_path = pdf_dir / f"{rid}.pdf"

        if pdf_path.exists() and pdf_path.stat().st_size > 0:
            skipped += 1
            log.info(f"[3/4 PDF] [{idx}/{total}] {rid}.pdf already cached — skipping.")
            continue

        url = DOWNLOAD_URL.format(receipt_id=rid)
        log.info(f"[3/4 PDF] [{idx}/{total}] GET /panel/download/{rid} ...")
        resp = client.request_with_refresh("GET", url, expect_pdf=True)

        content_type = resp.headers.get("Content-Type", "")
        if "pdf" not in content_type.lower() and not resp.content.startswith(b"%PDF"):
            log.warning(f"[3/4 PDF] [{idx}/{total}] {rid}: unexpected Content-Type ({content_type}), skipping.")
            continue

        pdf_path.write_bytes(resp.content)
        downloaded += 1
        log.info(f"[3/4 PDF] [{idx}/{total}] Saved {rid}.pdf ({len(resp.content) / 1024:.1f} KB).")
        time.sleep(0.5)

    log.info(f"[3/4 PDF] Finished — downloaded: {downloaded}, skipped: {skipped}.")


def main(profile_key: str | None = None) -> None:
    if not PROFILES:
        raise RuntimeError(
            "No profiles configured in .env. Copy .env.example to .env and set BIEDRONKA_PROFILES."
        )

    key = (profile_key or next(iter(PROFILES))).strip().lower()
    if key not in PROFILES:
        raise ValueError(f"Unknown profile '{key}'. Configured profiles: {', '.join(PROFILES)}")

    cfg = PROFILES[key]
    email = os.getenv(cfg["email_env"], "").strip()
    password = os.getenv(cfg["password_env"], "").strip()
    work_dir: Path = cfg["work_dir"]
    session_cache: Path = cfg["session_file"]

    if not email or not password:
        raise RuntimeError(
            f"Missing {cfg['email_env']} or {cfg['password_env']} in .env for profile '{cfg['label']}'."
        )

    log.info(f"[START] Starting Biedronka export pipeline for profile: {cfg['label']} ({work_dir})...")
    work_dir.mkdir(parents=True, exist_ok=True)

    transactions_file = work_dir / "transactions.json"
    pdfs_dir = work_dir / "pdfs"

    client = BiedronkaClient(session_cache, email, password, work_dir)
    receipts = fetch_all_transactions(client, transactions_file)
    download_pdfs(client, receipts, pdfs_dir)
    ocr_to_csv.main(work_dir=work_dir)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Biedronka receipt export pipeline")
    parser.add_argument(
        "--profile",
        default=None,
        help="Profile ID from BIEDRONKA_PROFILES in .env (defaults to the first profile)",
    )
    args = parser.parse_args()
    main(profile_key=args.profile)