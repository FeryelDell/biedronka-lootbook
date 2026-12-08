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
```

## 🚀 Quick Start (Demo Mode — No Account Needed)
The repository ships with synthetic mock datasets in `demo_data/` and automatically falls back to Demo Mode when no local `.env` exports are present:

```bash
git clone https://github.com/FeryelDell/biedronka-lootbook.git
cd biedronka-lootbook
pip install -r requirements.txt
python dashboard_server.py --demo
```
Open **`[http://127.0.0.1:8000](http://127.0.0.1:8000)`** in your browser and select **Alex (Demo)** or **Sam (Demo)**.

## 🔄 Running With Real Receipts (Optional)
1. Install [Tesseract OCR](https://github.com/UB-Mannheim/tesseract/wiki).
2. Copy `.env.example` to `.env` and define your profiles under `BIEDRONKA_PROFILES`.
3. Run the extraction pipeline and launch the dashboard:
```bash
python biedronka_pipeline.py --profile primary
python dashboard_server.py
```

## 📂 Project Structure
```text
├── biedronka_pipeline.py   # Patchright SSO auth, AJAX pagination & PDF downloader
├── ocr_to_csv.py           # 300-DPI Polish OCR, spatial --psm 11 fallback & reconciliation
├── dashboard_server.py     # FastAPI backend, regex canonicalization & unit conversion
├── config.py               # 12-factor .env profile loader & demo-mode fallback
├── generate_demo_data.py   # Deterministic synthetic receipt generator for portfolio demos
├── dashboard/
│   └── index.html          # Indie-game UI, Chart.js views & 2D Canvas physics basket
├── demo_data/              # Synthetic multi-profile CSVs for zero-config preview
└── assets/                 # Dashboard screenshots
```

## 🛠️ Tech Stack
`Python` · `FastAPI` · `Uvicorn` · `Patchright (Playwright)` · `Tesseract OCR` · `pypdfium2` · `HTML5 Canvas (2D Physics)` · `Chart.js` · `Tailwind CSS`