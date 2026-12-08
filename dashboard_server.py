import argparse
import csv
from datetime import datetime
import math
from pathlib import Path
import re
import subprocess
import sys
import threading

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
import uvicorn

from config import BASE_DIR, DEMO_PROFILES, load_real_profiles

HTML_PATH = BASE_DIR / "dashboard" / "index.html"

REAL_PROFILES = load_real_profiles()
DEMO_MODE = "--demo" in sys.argv or not any(
    cfg["csv_path"].exists() for cfg in REAL_PROFILES.values()
)
PROFILES = DEMO_PROFILES if DEMO_MODE else REAL_PROFILES

app = FastAPI(title="Biedronka Spending Analytics")

sync_states = {
    key: {"status": "idle", "message": "", "last_sync": None}
    for key in PROFILES
}
sync_lock = threading.Lock()

# Ordered category rules (more specific buckets first so e.g. nectarines aren't caught as juice)
CATEGORY_RULES: list[tuple[str, list[str]]] = [
    ("Bags & Deposits", [r"torba", r"kaucja", r"but plastik"]),
    ("Household & Hygiene", [
        r"szamp", r"papier queen", r"past.*colg", r"szcz.*colg", r"szczlolg", r"szczot",
        r"kremgarnie", r"perfum", r"worki", r"patycz", r"d/nacl", r"ludwik", r"bella",
        r"zmywak", r"mydło", r"mydlo", r"konckden",
    ]),
    ("Meat & Fish", [
        r"kur400", r"kur\b", r"indyk", r"łosoś", r"losos", r"tuńczyk", r"tunczyk",
        r"rybn", r"piersi k", r"fil k", r"fil ku", r"ros kur", r"sushi", r"kebab", r"curry95",
    ]),
    ("Fruits & Veggies", [
        r"pomid", r"pom ", r"banan", r"cebul", r"pieczar", r"ziemniak", r"kiwi",
        r"mandaryn", r"pomarańcz", r"jabł", r"jab ", r"malin", r"brokuł", r"borowka",
        r"2000 y", r"200m y", r"śliwk", r"sliwk", r"ogórek", r"ogórk", r"ogrek",
        r"arbuz", r"pietruszk", r"gru kon", r"czosnek", r"papryk", r"papr ", r"marchew",
        r"cytryn", r"awokado", r"granat", r"sałat", r"sałros", r"sałruk", r"sałwłos",
        r"brzoskwin", r"nektar wyselekc", r"burczerwon", r"trio.*warz", r"miesz wiosenna",
    ]),
    ("Dairy & Eggs", [
        r"jaja", r"mleko", r"mlekzag", r"ser\b", r"sertop", r"serched", r"sergoud", r"serek",
        r"ser>ał", r"oseruoud", r"masł", r"maslo", r"maślank", r"jogob", r"jogurt",
        r"jog[a-ząćęłńóśźż]", r"śmiet", r"smiet", r"duuyazkijog",
    ]),
    ("Bakery", [
        r"spody.*pizz", r"tortill", r"bułk", r"bulka", r"bułś", r"tost", r"donut",
        r"bagietk", r"półbagietk", r"pączek", r"ciabatt", r"kajzerk", r"biobuł",
    ]),
    ("Drinks", [
        r"nap[a-ząćęłńóśźż]", r"sok", r"nektar", r"nektym", r"lemonia", r"smoth",
        r"smoma", r"woda", r"remsey", r"cappucc",
    ]),
    ("Snacks & Sweets", [
        r"czek", r"tortczek", r"krówk", r"lody", r"lodbig", r"krak", r"ciastk",
        r"rolad", r"chips", r"chipprin", r"cukierk", r"cuk ", r"płatki", r"platki",
        r"granol", r"orzech", r"pestki", r"nasion.*chi", r"kremduo", r"chrupk",
        r"lhrupk", r"lnrupk", r"kanakkind", r"paluszki", r"prażynk", r"baton",
        r"sticks", r"kindek", r"peowriany", r"przekąsk", r"przekąs", r"dżem", r"dzem",
    ]),
    ("Pantry & Cooking", [
        r"fryt", r"passat", r"konc.*pom", r"konpom", r"ryż", r"majonez", r"majo",
        r"lasagn", r"olej", r"sos", r"pizza", r"glazbals", r"ketchup", r"cukier",
        r"makaron", r"makspag", r"makar", r"makexp", r"fix", r"kukur", r"pierog",
        r"prz", r"grosz", r"urosz", r"p 9", r"mąk", r"hummus", r"zupa", r"muszt",
        r"sól", r"fasol", r"kurkum", r"200$", r"4p$", r"źupt", r"brzoskwnspiż",
        r"papry\.mix",
    ]),
]

# Groups frequent OCR spelling variants into one clean label for Top Products & Price Tracking
CANONICAL_RULES: list[tuple[str, str]] = [
    (r"pomid\s*gał", "Pomidory gałązka (luz)"),
    (r"banan\s*luz", "Banany (luz)"),
    (r"cebula\s*mix", "Cebula mix"),
    (r"cebula\s*żółta", "Cebula żółta (luz)"),
    (r"mleko\s*bez\s*lakt", "Mleko bez laktozy 1L"),
    (r"mleko\s*mleczdol", "Mleko Mleczna Dolina 1L"),
    (r"torba\s*t-shirt", "Torba T-shirt"),
    (r"but\s*plastik\s*kaucja", "Kaucja (butelka plastikowa)"),
    (r"jogurtrruwysjago", "Jogurt Fruvita Jagoda 150g"),
    (r"jogurtfruwyśbrzo", "Jogurt Fruvita Brzoskwinia 150g"),
    (r"jogurtfruwyśgrus", "Jogurt Fruvita Gruszka 150g"),
    (r"jogobelexotic", "Jogobella Exotic 175g"),
    (r"tost\s*pszenny", "Chleb Tost Pszenny 500g"),
    (r"tost\s*maślany", "Chleb Tost Maślany 500g"),
    (r"tost\s*pełnozia", "Chleb Tost Pełnoziarnisty 500g"),
    (r"tortillapszenn", "Tortilla Pszenna 306g"),
    (r"sertop.*tost.*250", "Ser topiony Tost Światowid 250g"),
    (r"sertop.*tost.*130", "Ser topiony Tost Światowid 130g"),
    (r"sertop.*śmiet.*180", "Ser topiony Śmietankowy Hochland 180g"),
    (r"sertop.*goud.*13", "Ser topiony Gouda Światowid 130g"),
    (r"śmiet\s*md\s*12|smiet\s*md\s*12", "Śmietana 12% Mleczna Dolina 500g"),
    (r"szampbotanicthwęgi", "Szampon Botanic Therapy Węgiel"),
    (r"jaja.*ściół.*m\s*1[0o]szt", "Jaja ściółkowe M (10 szt.)"),
    (r"jaja.*ściół.*l\s*1[0o]szt", "Jaja ściółkowe L (10 szt.)"),
    (r"naplem.*lyt.*|naplem.*cyt.*", "Napój Riviva Lemoniada 1.5L"),
    (r"sokmultiwriviva", "Sok Multiwitamina Riviva 1L"),
    (r"naprivia.*multi", "Napój Riviva Multiwitamina 2L"),
    (r"masłextra.*200g|masloekstra200g", "Masło Ekstra 200g"),
    (r"borowka.*|2000\s*y|200m\s*y", "Borówka Amerykańska"),
    (r"grosz\s*nasz|urosz\s*nasz", "Groszek Nasza Spiżarnia 400g"),
    (r"frytki\s*proste", "Frytki Proste 1kg"),
    (r"frytdłcien", "Frytki Długie Cienkie 1kg"),
    (r"ziemniaki\s*1,5kg", "Ziemniaki 1.5kg"),
    (r"ziemniaki\s*jad\s*luz", "Ziemniaki jadalne (luz)"),
    (r"mandarynka\s*luz", "Mandarynki (luz)"),
    (r"pomarańcze\s*des\s*luz", "Pomarańcze deserowe (luz)"),
    (r"jabłpolskiegala", "Jabłka Gala (luz)"),
    (r"bułkaporanna", "Bułka Poranna 65g"),
    (r"bułk[ai]hamburger|bułkiburger", "Bułki do burgerów"),
    (r"spodydopizzy", "Spody do Pizzy 280g"),
    (r"m\s*miel\s*nog\s*kur", "Mięso mielone z nóg kurczaka 400g"),
    (r"mie\s*z\s*indyka", "Mięso z indyka 500g"),
    (r"konc?pom.*culineo|konc?pompudl", "Koncentrat pomidorowy 190g"),
    (r"passataclasycz|passatazzioł|passatagustbel|passataczosnk", "Passata pomidorowa 700g"),
    (r"czekgorzk64", "Czekolada Gorzka 64% Wedel 90g"),
    (r"czeki?lekkogorz", "Czekolada Lekko Gorzka Wedel 80g"),
    (r"maślanka\s*natur", "Maślanka naturalna 1L"),
    (r"d/naclidmiet", "Płyn do naczyń Ludwik Miętowy 1.35kg"),
    (r"chrupki.*cheetos|lhrupki.*lneetos|lnrupki.*cneetos", "Chrupki Cheetos"),
]

FRUIT_PAT = r"banan|jabł|jab |kiwi|mandaryn|pomarańcz|borówk|borowka|2000 y|200m y|malin|truskawk|śliwk|sliwk|arbuz|awokado|granat|brzoskwin|nektar wyselekc|cytryn|gru kon"
VEG_PAT = r"pomid|pom |cebul|pieczar|ziemniak|brokuł|ogór|ogrek|pietruszk|czosnek|papryk|papr |marchew|sałat|sałros|sałruk|sałwłos|burczerwon|trio.*warz|miesz wiosenna"
LEAN_PROTEIN_PAT = r"kur400|kur\b|indyk|łosoś|losos|tuńczyk|tunczyk|piersi k|fil k|fil ku|ros kur|sushi|rybn"
DAIRY_PROTEIN_PAT = r"mleko|maślank|jogurt|jogob|jog[a-ząćęłńóśźż]|skyr|duuyaz|ser\b|sertop|serched|sergoud|serek|ser>ał|oseruoud"
SNACK_PAT = r"czek|tortczek|krówk|lody|lodbig|krak|ciastk|rolad|chips|chipprin|cukierk|cuk |chrupk|lhrupk|lnrupk|kanakkind|paluszki|prażynk|baton|sticks|kindek|donut|pączek|kremduo|peowriany|kebab|zapiek|fryt"


def categorize_item(name: str) -> str:
    low = name.lower().strip()
    for category, patterns in CATEGORY_RULES:
        for pat in patterns:
            if re.search(pat, low):
                return category
    return "Other"


def canonicalize_name(name: str) -> str:
    cleaned = name.strip().rstrip(":;")
    low = cleaned.lower()
    for pat, label in CANONICAL_RULES:
        if re.search(pat, low):
            return label
    return cleaned


def extract_health_metrics(raw_name: str, qty: float) -> tuple[str, float, str]:
    """Maps a receipt item into a nutrition group and converts packs/weights into real units."""
    low = raw_name.lower().strip()

    # 1. Eggs -> actual egg count (10szt / 20szt / 30szt)
    if "jaja" in low:
        if re.search(r"30\s*[0o]?szt", low):
            pcs = 30.0 * qty
        elif re.search(r"20\s*[0o]?szt", low):
            pcs = 20.0 * qty
        elif re.search(r"6\s*szt", low):
            pcs = 6.0 * qty
        else:
            pcs = 10.0 * qty
        return "Eggs", round(pcs, 1), "eggs"

    def parse_weight_kg() -> float | None:
        m_multi = re.search(r"(\d+)\s*[x×]\s*(\d+)\s*g", low)
        if m_multi:
            return (int(m_multi.group(1)) * int(m_multi.group(2)) / 1000.0) * qty
        m_kg = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:kg|lkg)", low)
        if m_kg:
            return float(m_kg.group(1).replace(",", ".")) * qty
        if re.search(r"\b1kg\b|\blkg\b", low):
            return 1.0 * qty
        m_g = re.search(r"(\d{2,4})\s*g\b|(\d{2,4})g", low)
        if m_g:
            grams = int(m_g.group(1) or m_g.group(2))
            if 20 <= grams <= 5000:
                return (grams / 1000.0) * qty
        if "luz" in low or " kg" in low or (qty % 1 != 0):
            return qty
        return None

    # 2. Poultry & Fish -> kg
    if re.search(LEAN_PROTEIN_PAT, low):
        w = parse_weight_kg()
        return "Poultry & Fish", round(w if w is not None else qty * 0.3, 3), "kg"

    # 3. Veggies -> kg
    if re.search(VEG_PAT, low) and not re.search(r"passat|konc|ketchup|sos", low):
        w = parse_weight_kg()
        return "Veggies", round(w if w is not None else qty * 0.35, 3), "kg"

    # 4. Fruits -> kg
    if re.search(FRUIT_PAT, low) and not re.search(r"sok|nap|nektar(?!\s*wyselekc)|dżem|jog|lody|cappucc|mydło", low):
        w = parse_weight_kg()
        return "Fruits", round(w if w is not None else qty * 0.3, 3), "kg"

    # 5. Dairy -> pcs/packs
    if re.search(DAIRY_PROTEIN_PAT, low):
        return "Dairy", float(math.ceil(qty)) if qty > 0 else 1.0, "pcs"

    # 6. Treats & Snacks -> whole treats/packs
    if re.search(SNACK_PAT, low):
        return "Treats & Snacks", float(math.ceil(qty)) if qty > 0 else 1.0, "pcs"

    # Fallback: loose weighed items stay in kg, everything else in pcs
    if qty % 1 != 0:
        return "", round(qty, 3), "kg"
    return "", round(qty, 2), "pcs"


def _get_profile_cfg(profile: str) -> dict:
    key = profile.strip().lower()
    if key not in PROFILES:
        raise HTTPException(status_code=404, detail=f"Unknown profile: {profile}")
    return PROFILES[key]


def _default_profile() -> str:
    return next(iter(PROFILES))


def load_dataset(profile: str | None = None) -> dict:
    cfg = _get_profile_cfg(profile or _default_profile())
    csv_path: Path = cfg["csv_path"]

    if not csv_path.exists():
        return {
            "profile": cfg["id"],
            "profile_label": cfg["label"],
            "items": [],
            "stores": [],
            "store_labels": {},
            "years": [],
            "categories": [],
        }

    items = []
    stores = set()
    store_labels: dict[str, str] = {}
    years = set()
    categories = set()

    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            dt = datetime.fromisoformat(row["datetime"])
            iso = dt.isocalendar()
            week_key = f"{iso.year}-W{iso.week:02d}"

            raw_name = row["item_name"].strip()
            clean_name = canonicalize_name(raw_name)
            category = categorize_item(raw_name)
            store = row["store"].strip()
            store_address = (row.get("store_address") or "").strip()
            qty = float(row["quantity"] or 0)
            health_group, unit_amount, unit_label = extract_health_metrics(raw_name, qty)

            stores.add(store)
            if store_address and store not in store_labels:
                store_labels[store] = store_address
            years.add(dt.year)
            categories.add(category)

            items.append({
                "transaction_id": row["transaction_id"],
                "receipt_number": row["receipt_number"],
                "datetime": row["datetime"],
                "date": dt.strftime("%Y-%m-%d"),
                "month": dt.strftime("%Y-%m"),
                "week": week_key,
                "year": dt.year,
                "weekday": dt.weekday(),
                "hour": dt.hour,
                "store": store,
                "store_address": store_address,
                "transaction_total": float(row["transaction_total"] or 0),
                "transaction_discount": float(row["transaction_discount"] or 0),
                "raw_name": raw_name,
                "name": clean_name,
                "category": category,
                "health_group": health_group,
                "unit_amount": unit_amount,
                "unit_label": unit_label,
                "ptu": row["ptu"].strip(),
                "quantity": qty,
                "unit_price": float(row["unit_price"] or 0),
                "line_total": float(row["line_total"] or 0),
                "item_discount": float(row["item_discount"] or 0),
                "net_total": float(row["net_total"] or 0),
            })

    return {
        "profile": cfg["id"],
        "profile_label": cfg["label"],
        "items": items,
        "stores": sorted(stores),
        "store_labels": store_labels,
        "years": sorted(years, reverse=True),
        "categories": sorted(categories),
    }


def _profile_summary(cfg: dict) -> dict:
    csv_path: Path = cfg["csv_path"]
    trips = set()
    total_spent = 0.0
    item_count = 0

    if csv_path.exists():
        with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                trips.add(row["transaction_id"])
                total_spent += float(row["net_total"] or 0)
                item_count += 1

    return {
        "id": cfg["id"],
        "label": cfg["label"],
        "avatar": cfg["avatar"],
        "accent": cfg["accent"],
        "has_data": item_count > 0,
        "trips": len(trips),
        "items": item_count,
        "total_spent": round(total_spent, 2),
    }


def _run_sync_worker(profile: str) -> None:
    try:
        proc = subprocess.run(
            [sys.executable, str(BASE_DIR / "biedronka_pipeline.py"), "--profile", profile],
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            timeout=600,
        )
        with sync_lock:
            state = sync_states[profile]
            if proc.returncode == 0:
                lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
                state["status"] = "done"
                state["message"] = lines[-1] if lines else "Sync completed."
                state["last_sync"] = datetime.now().strftime("%H:%M:%S")
            else:
                err_lines = [ln for ln in (proc.stderr or proc.stdout).splitlines() if ln.strip()]
                state["status"] = "error"
                state["message"] = err_lines[-1] if err_lines else "Pipeline failed."
    except Exception as exc:
        with sync_lock:
            sync_states[profile]["status"] = "error"
            sync_states[profile]["message"] = str(exc)


@app.get("/")
def serve_dashboard():
    return FileResponse(HTML_PATH)


@app.get("/api/profiles")
def list_profiles():
    return {"profiles": [_profile_summary(cfg) for cfg in PROFILES.values()]}


def _default_profile() -> str:
    return next(iter(PROFILES))


@app.get("/api/data")
def get_data(profile: str | None = None):
    return load_dataset(profile or _default_profile())


@app.post("/api/sync")
def trigger_sync(profile: str | None = None):
    cfg = _get_profile_cfg(profile or _default_profile())
    key = cfg["id"]
    if DEMO_MODE:
        with sync_lock:
            sync_states[key]["status"] = "done"
            sync_states[key]["message"] = "Demo mode active — configure .env to sync live receipts."
            sync_states[key]["last_sync"] = datetime.now().strftime("%H:%M:%S")
        return dict(sync_states[key])

    with sync_lock:
        if sync_states[key]["status"] == "running":
            return {"status": "running", "message": f"Sync already running for {cfg['label']}."}
        sync_states[key]["status"] = "running"
        sync_states[key]["message"] = f"Running biedronka_pipeline.py for {cfg['label']}..."

    thread = threading.Thread(target=_run_sync_worker, args=(key,), daemon=True)
    thread.start()
    return {"status": "running", "message": f"Started background sync for {cfg['label']}."}


@app.get("/api/sync/status")
def get_sync_status(profile: str | None = None):
    cfg = _get_profile_cfg(profile or _default_profile())
    with sync_lock:
        return dict(sync_states[cfg["id"]])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Biedronka Lootbook Dashboard Server")
    parser.add_argument("--demo", action="store_true", help="Force synthetic demo_data profiles")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    mode = "DEMO MODE (synthetic data)" if DEMO_MODE else f"LIVE MODE ({len(PROFILES)} local profiles)"
    print(f"Dashboard running at http://127.0.0.1:{args.port} [{mode}]")
    uvicorn.run(app, host="127.0.0.1", port=args.port)