# 🐞 Biedronka Lootbook — Automated Receipt OCR & Nutrition Analytics

An end-to-end Python ETL pipeline and interactive indie-game-styled web dashboard that authenticates with Biedronka's portal, downloads digital PDF receipts, extracts line items via dual-pass Polish OCR with 100% financial reconciliation, and visualizes spending, unit-price inflation, and weekly/monthly nutrition habits across multiple isolated user profiles.

![Health & Habit Pulse](assets/health-pulse.png)
![Physics Basket & Food Inventory](assets/basket-inventory.png)
![Staple Consistency Heatmap](assets/consistency-heatmap.png)
![Digital Receipt Inspector](assets/receipt-modal.png)

## ✨ Key Engineering Highlights
- **Resilient Browser Automation (`biedronka_pipeline.py`):** Uses Patchright (Playwright) with isolated per-profile persistent browser contexts to handle SSO login, OneTrust consent banners, and Cloudflare Turnstile verification, caching `PHPSESSID` cookies with automatic expiry refresh and exponential-backoff retries.
- **Dual-Pass Self-Verifying OCR (`ocr_to_csv.py`):** Renders receipt PDFs at 300 DPI (`pypdfium2` + Polish Tesseract) using fast `--psm 6`, then automatically triggers a custom **spatial bounding-box `--psm 11` fallback** (reconstructing rows by word Y-coordinates) whenever a parsed receipt deviates from the API's official `TotalValue` by > 0.02 PLN. Achieves **100% receipt total reconciliation** and **0 bad line-math rows**.
- **Nutrition & Canonicalization Engine (`dashboard_server.py`):** Maps fragmented/clipped Polish receipt strings into clean canonical product names, categories, ISO calendar weeks, and real physical units (converting `10szt`/`20szt`/`30szt` egg cartons to egg counts and weighed produce/protein into `kg`).
- **Interactive Indie-Game Frontend (`dashboard/index.html`):** FastAPI + Tailwind CSS + Chart.js + a custom zero-dependency **2D HTML5 Canvas physics engine** (gravity, circle-to-circle impulse collisions, drag-and-throw grocery haul basket), staple consistency heatmap, unit-price inflation tracker, and multi-profile switcher.

## 🏗️ Architecture
```text
moja.biedronka.pl (SSO + AJAX API + PDF receipts)
        │
        ▼  biedronka_pipeline.py (Patchright + requests)
transactions.json + pdfs/*.pdf
        │
        ▼  ocr_to_csv.py (pypdfium2 + Tesseract pol + spatial --psm 11 fallback)
biedronka_items_ocr.csv  (verified 0.00 PLN diff vs API totals)
        │
        ▼  dashboard_server.py (FastAPI + regex canonicalization + unit parser)
dashboard/index.html     (Health Pulse, Heatmap, Charts, 2D Physics Basket)