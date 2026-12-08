import argparse
from collections import Counter, defaultdict
import csv
import json
import logging
import os
import re
import sys
from pathlib import Path

import pypdfium2 as pdfium
import pytesseract
import requests

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("biedronka-ocr")

WORK_DIR = Path("biedronka_export")
TRANSACTIONS_FILE = WORK_DIR / "transactions.json"
PDFS_DIR = WORK_DIR / "pdfs"
OCR_CACHE_DIR = WORK_DIR / "ocr_text"
TESSDATA_DIR = WORK_DIR / "tessdata"
CSV_OUT = WORK_DIR / "biedronka_items_ocr.csv"

POL_MODEL_URL = "https://github.com/tesseract-ocr/tessdata_fast/raw/main/pol.traineddata"

# Auto-detect Tesseract on Windows even if not added to PATH
DEFAULT_TESS_EXE = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
if DEFAULT_TESS_EXE.exists():
    pytesseract.pytesseract.tesseract_cmd = str(DEFAULT_TESS_EXE)

# Matches item lines like: "Pomid gał luz C 0.725 x 7,99 5,79"
# Anchor from the right side: <qty> [optional x / noise] <unit_price> <line_total>
LINE_TAIL_PATTERN = re.compile(
    r"^(?P<prefix>.+?)\s+"
    r"(?P<qty>\d+[.,-]\d{1,3})\s*"
    r"(?:[x×X*]\s*)?(?:[—\-*•·]\s*)?"
    r"(?P<price>\d+(?:[.,]|\s)\d{2})\s+"
    r"(?P<total>\d+(?:[.,]|\s)\d{2})$"
)
# Matches "Rabat -0,72" or "Rabat -0,72 1,73"
RABAT_PATTERN = re.compile(r"^Rabat\b(.*)$", re.IGNORECASE)
# Matches standalone net price after a discount (e.g. "1,73")
STANDALONE_PRICE_PATTERN = re.compile(r"^(?P<net>\d+[.,]\d{2})$")
# Matches multi-page receipt footers like "1104/12/1042/15.10.2026 Strona 1 z 2"
PAGE_FOOTER_PATTERN = re.compile(r"Strona\s+\d+\s*z", re.IGNORECASE)
# Matches store header like "Sklep 1104 MARSZAŁKOWSKA 104"
STORE_ADDR_PATTERN = re.compile(r"\bSklep\s+\d+\s+(?P<addr>.+)", re.IGNORECASE)

# OCR misreads of Biedronka's VAT letter "C" (Polish fiscal receipts only use A/B/C/D/brak, never G)
PTU_C_ALIASES = {
    "c", "cc", "[©", "[e", "[c", "[0", "[2", "|©", "|c", "|e", "|0",
    "/c", "(c", "(2", "(0", "_c€c", "€", "©", "¢", "e", "ę", "0", "o", "g",
}


def ensure_polish_model() -> Path:
    """Downloads Tesseract's Polish language model into the project folder if missing."""
    TESSDATA_DIR.mkdir(parents=True, exist_ok=True)
    pol_file = TESSDATA_DIR / "pol.traineddata"
    if not pol_file.exists() or pol_file.stat().st_size == 0:
        log.info("[SETUP] Downloading Polish OCR model (pol.traineddata)...")
        resp = requests.get(POL_MODEL_URL, timeout=60)
        resp.raise_for_status()
        pol_file.write_bytes(resp.content)
        log.info(f"[SETUP] Saved {pol_file} ({len(resp.content) / 1024:.0f} KB).")
    return TESSDATA_DIR


def ocr_pdf(pdf_path: Path, cache_path: Path, tessdata_dir: Path) -> str:
    """Returns cached OCR text if present; otherwise renders PDF at 300 DPI and runs Polish OCR."""
    if cache_path.exists() and cache_path.stat().st_size > 0:
        return cache_path.read_text(encoding="utf-8")

    os.environ["TESSDATA_PREFIX"] = str(tessdata_dir.resolve())
    config = "--psm 6"
    pages_text: list[str] = []

    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        for i in range(len(pdf)):
            page = pdf[i]
            pil_img = page.render(scale=300 / 72).to_pil().convert("L")
            text = pytesseract.image_to_string(pil_img, lang="pol", config=config)
            pages_text.append(text)
    finally:
        pdf.close()

    full_text = "\n".join(pages_text)
    cache_path.write_text(full_text, encoding="utf-8")
    return full_text


def _split_name_and_ptu(prefix: str) -> tuple[str, str]:
    """Extracts and normalizes the PTU tax token sitting at the end of the item prefix."""
    cleaned = re.sub(r"[\s_\-|]+$", "", prefix).strip()
    parts = cleaned.rsplit(" ", 1)
    if len(parts) != 2:
        return cleaned, ""

    name, token = parts[0].strip(), parts[1].strip()
    tok_lower = token.lower()

    if tok_lower == "brak":
        return name, "brak"
    if tok_lower in PTU_C_ALIASES:
        return name, "C"
    if re.fullmatch(r"[A-Da-d]", token):
        return name, token.upper()

    return cleaned, ""


def ocr_pdf_spatial(pdf_path: Path, cache_path: Path, tessdata_dir: Path) -> str:
    """Runs --psm 11 OCR with word bounding boxes and reconstructs horizontal rows by Y-coordinate."""
    if cache_path.exists() and cache_path.stat().st_size > 0:
        return cache_path.read_text(encoding="utf-8")

    os.environ["TESSDATA_PREFIX"] = str(tessdata_dir.resolve())
    pages_lines: list[str] = []

    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        for i in range(len(pdf)):
            pil_img = pdf[i].render(scale=300 / 72).to_pil().convert("L")
            data = pytesseract.image_to_data(
                pil_img, lang="pol", config="--psm 11", output_type=pytesseract.Output.DICT
            )

            words = []
            for j, word in enumerate(data["text"]):
                word = word.strip()
                if not word or int(float(data["conf"][j])) < 0:
                    continue
                y_center = data["top"][j] + data["height"][j] / 2.0
                words.append((y_center, data["left"][j], word))

            words.sort(key=lambda w: w[0])

            # Group words whose vertical centers sit within 20px (~1 line at 300 DPI)
            rows: list[list[tuple[float, int, str]]] = []
            for w in words:
                if not rows:
                    rows.append([w])
                    continue
                row_y = sum(item[0] for item in rows[-1]) / len(rows[-1])
                if abs(w[0] - row_y) <= 20:
                    rows[-1].append(w)
                else:
                    rows.append([w])

            for row in rows:
                row.sort(key=lambda item: item[1])
                pages_lines.append(" ".join(item[2] for item in row))
    finally:
        pdf.close()

    full_text = "\n".join(pages_lines)
    cache_path.write_text(full_text, encoding="utf-8")
    return full_text


def _to_float(num_str: str) -> float:
    cleaned = num_str.strip().replace(",", ".")
    cleaned = re.sub(r"(?<=\d)[-\s]+(?=\d)", ".", cleaned)
    return float(cleaned)
def _belongs_to_next_item(orphan: str, next_name: str) -> bool:
    """Decides whether a standalone wrapped text line belongs to the item below it instead of above."""
    if len(next_name) <= 6:
        return True
    if not re.match(r"^[A-Za-zĄĆĘŁŃÓŚŹŻąćęłńóśźż]", next_name):
        return True
    if next_name.startswith(("D/", "d/")):
        return True
    if orphan.strip().lower() in {"pł", "pl"}:
        return True
    return False


def parse_ocr_text(text: str) -> list[dict]:
    """Parses cached OCR receipt text into structured item rows with discounts and net totals."""
    items: list[dict] = []
    pending_orphans: list[str] = []
    in_items = False

    def flush_orphans_to_prev() -> None:
        if pending_orphans and items and not items[-1]["raw_unparsed"]:
            items[-1]["item_name"] = f"{items[-1]['item_name']} {' '.join(pending_orphans)}".strip()
        pending_orphans.clear()

    for raw_line in text.splitlines():
        line = " ".join(raw_line.split())
        if not line:
            continue

        if PAGE_FOOTER_PATTERN.search(line):
            continue

        if "Nazwa" in line and ("Wartość" in line or "Cena" in line):
            in_items = True
            continue

        if in_items and (
            line.startswith("Sprzedaż opodatkowana")
            or line.startswith("Sprzedaz opodatkowana")
            or line.startswith("Suma PLN")
            or line.startswith("Suma PTU")
        ):
            flush_orphans_to_prev()
            break

        if not in_items:
            continue

        # 1. Handle "Rabat" discount lines (any buffered text before Rabat belongs to the item above)
        rabat_match = RABAT_PATTERN.match(line)
        if rabat_match:
            flush_orphans_to_prev()
            nums = re.findall(r"-?\d+[.,]\d{2}", rabat_match.group(1))
            if items and nums:
                discount_val = abs(_to_float(nums[0]))
                items[-1]["item_discount"] = round(items[-1]["item_discount"] + discount_val, 2)
                if len(nums) >= 2:
                    items[-1]["net_total"] = round(_to_float(nums[-1]), 2)
                elif isinstance(items[-1]["line_total"], float):
                    items[-1]["net_total"] = round(
                        items[-1]["line_total"] - items[-1]["item_discount"], 2
                    )
            continue

        # 2. Absorb standalone post-discount net price lines like "1,73" or "1,40"
        standalone_match = STANDALONE_PRICE_PATTERN.match(line)
        if standalone_match and items and items[-1]["item_discount"] > 0:
            items[-1]["net_total"] = round(_to_float(standalone_match.group("net")), 2)
            continue

        # 3. Main item row match (anchored on right-side numeric columns)
        match = LINE_TAIL_PATTERN.match(line)
        if match:
            item_name, ptu = _split_name_and_ptu(match.group("prefix"))
            qty = _to_float(match.group("qty"))
            unit_price = _to_float(match.group("price"))
            line_total = _to_float(match.group("total"))

            # Recompute unit_price if OCR mangled it (e.g. 12.99 read as 2.93)
            if qty > 0 and abs(round(qty * unit_price, 2) - line_total) > 0.02:
                unit_price = round(line_total / qty, 2)

            if pending_orphans:
                orphan_text = " ".join(pending_orphans)
                if not items or _belongs_to_next_item(orphan_text, item_name):
                    item_name = f"{orphan_text} {item_name}".strip()
                    pending_orphans.clear()
                else:
                    flush_orphans_to_prev()

            items.append({
                "item_name": item_name,
                "ptu": ptu,
                "quantity": qty,
                "unit_price": unit_price,
                "line_total": line_total,
                "item_discount": 0.0,
                "net_total": line_total,
                "raw_unparsed": "",
            })
            continue

        # 4. Buffer standalone product-name fragments until the next line clarifies direction
        if not re.search(r"\d+[.,]\d{2}", line):
            pending_orphans.append(line)
        else:
            flush_orphans_to_prev()
            items.append({
                "item_name": "",
                "ptu": "",
                "quantity": "",
                "unit_price": "",
                "line_total": "",
                "item_discount": 0.0,
                "net_total": "",
                "raw_unparsed": line,
            })

    flush_orphans_to_prev()
    return items


def _score_parse(items: list[dict], api_total: float) -> tuple[float, int, float]:
    """Returns (abs_diff, unparsed_count, parsed_sum) so lower tuples always win."""
    parsed_sum = round(
        sum(it["net_total"] for it in items if isinstance(it["net_total"], float)), 2
    )
    unparsed = sum(1 for it in items if it["raw_unparsed"])
    return (round(abs(parsed_sum - api_total), 2), unparsed, parsed_sum)


def extract_store_address(text: str) -> str:
    """Extracts the street address from the 'Sklep <id> <ADDRESS>' receipt header."""
    for raw_line in text.splitlines()[:15]:
        line = " ".join(raw_line.split())
        match = STORE_ADDR_PATTERN.search(line)
        if match:
            addr = re.sub(r"[^\w\s./-]", "", match.group("addr")).strip()
            if addr:
                return addr.title()
    return ""


def _normalize_store_addresses(all_rows: list[dict]) -> dict[str, str]:
    """Picks the most frequent OCR address per store ID to eliminate typos and fill blanks."""
    addr_counts: dict[str, Counter] = defaultdict(Counter)
    for row in all_rows:
        store = str(row["store"]).strip()
        addr = str(row["store_address"]).strip()
        if store and addr:
            addr_counts[store][addr] += 1

    store_map = {store: counts.most_common(1)[0][0] for store, counts in addr_counts.items()}

    for row in all_rows:
        store = str(row["store"]).strip()
        if store in store_map:
            row["store_address"] = store_map[store]
    return store_map


def _backfill_missing_ptu(all_rows: list[dict]) -> int:
    """Fills empty PTU cells using the most frequent known PTU for the exact same item_name."""
    ptu_counts: dict[str, Counter] = defaultdict(Counter)
    for row in all_rows:
        name_key = str(row["item_name"]).strip().lower()
        ptu = str(row["ptu"]).strip()
        if name_key and ptu:
            ptu_counts[name_key][ptu] += 1

    known_ptu = {name: counts.most_common(1)[0][0] for name, counts in ptu_counts.items()}

    filled = 0
    for row in all_rows:
        if not str(row["ptu"]).strip():
            name_key = str(row["item_name"]).strip().lower()
            if name_key in known_ptu:
                row["ptu"] = known_ptu[name_key]
                filled += 1
    return filled
def main(work_dir: Path | None = None) -> None:
    base_dir = Path(work_dir) if work_dir else WORK_DIR
    transactions_file = base_dir / "transactions.json"
    pdfs_dir = base_dir / "pdfs"
    ocr_cache_dir = base_dir / "ocr_text"
    csv_out = base_dir / "biedronka_items_ocr.csv"

    if not transactions_file.exists():
        raise FileNotFoundError(f"Missing {transactions_file}. Run biedronka_pipeline.py first.")

    tessdata_dir = ensure_polish_model()
    ocr_cache_dir.mkdir(parents=True, exist_ok=True)

    receipts = json.loads(transactions_file.read_text(encoding="utf-8"))
    total = len(receipts)
    log.info(f"[START] Parsing {total} receipts from {base_dir} (with --psm 11 fallback)...")

    fieldnames = [
        "transaction_id",
        "receipt_number",
        "datetime",
        "store",
        "store_address",
        "transaction_total",
        "transaction_discount",
        "item_name",
        "ptu",
        "quantity",
        "unit_price",
        "line_total",
        "item_discount",
        "net_total",
        "raw_unparsed",
    ]

    all_rows: list[dict] = []
    unparsed_rows = 0
    exact_matches = 0
    fallback_fixed = 0
    mismatched_receipts = []

    for idx, r in enumerate(receipts, start=1):
        rid = str(r["Id"])
        pdf_path = pdfs_dir / f"{rid}.pdf"
        cache_path = ocr_cache_dir / f"{rid}.txt"
        spatial_cache_path = ocr_cache_dir / f"{rid}_psm11.txt"

        if not pdf_path.exists():
            log.warning(f"[OCR] [{idx}/{total}] Missing PDF for {rid} — skipping.")
            continue

        api_total = round(float(r.get("TotalValue") or 0), 2)

        text = ocr_pdf(pdf_path, cache_path, tessdata_dir)
        items = parse_ocr_text(text)
        abs_diff, unparsed, parsed_sum = _score_parse(items, api_total)

        if abs_diff > 0.02 or unparsed > 0:
            log.info(
                f"[FALLBACK] [{idx}/{total}] {rid}: psm6 diff={parsed_sum - api_total:+.2f}, "
                f"unparsed={unparsed} -> running spatial psm11..."
            )
            text_11 = ocr_pdf_spatial(pdf_path, spatial_cache_path, tessdata_dir)
            items_11 = parse_ocr_text(text_11)
            score_11 = _score_parse(items_11, api_total)

            if score_11[:2] < (abs_diff, unparsed):
                items = items_11
                abs_diff, unparsed, parsed_sum = score_11
                if abs_diff <= 0.02 and unparsed == 0:
                    fallback_fixed += 1

        unparsed_rows += unparsed
        diff = round(parsed_sum - api_total, 2)

        if abs_diff <= 0.02 and unparsed == 0:
            exact_matches += 1
        else:
            mismatched_receipts.append((rid, api_total, parsed_sum, diff, unparsed))

        store_addr = extract_store_address(text)

        base = {
            "transaction_id": rid,
            "receipt_number": r.get("Number", ""),
            "datetime": r.get("DateTime", ""),
            "store": r.get("Store", ""),
            "store_address": store_addr,
            "transaction_total": api_total,
            "transaction_discount": r.get("Discount", ""),
        }

        for item in items:
            all_rows.append({**base, **item})

    store_map = _normalize_store_addresses(all_rows)
    log.info(f"[STORES] Resolved {len(store_map)} store addresses: {store_map}")

    ptu_filled = _backfill_missing_ptu(all_rows)
    empty_ptu_left = sum(1 for row in all_rows if not str(row["ptu"]).strip())
    bad_line_math = sum(
        1
        for row in all_rows
        if isinstance(row["quantity"], float)
        and abs(round(row["quantity"] * row["unit_price"], 2) - row["line_total"]) > 0.02
    )

    with csv_out.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(all_rows)

    log.info(
        f"[DONE] Wrote {len(all_rows)} rows ({unparsed_rows} unparsed) to {csv_out.resolve()}"
    )
    log.info(
        f"[VERIFY] Receipts: {exact_matches}/{total} exact (psm11 rescued {fallback_fixed}) | "
        f"Bad line math: {bad_line_math} | PTU backfilled: {ptu_filled} ({empty_ptu_left} still blank)."
    )
    if mismatched_receipts:
        log.warning(f"[VERIFY] {len(mismatched_receipts)} receipts still need inspection (up to 10):")
        for rid, api_t, parsed_t, diff, unp in mismatched_receipts[:10]:
            log.warning(
                f"  - {rid}: API={api_t:.2f}, Parsed={parsed_t:.2f}, Diff={diff:+.2f}, Unparsed={unp}"
            )


if __name__ == "__main__":
    from config import load_real_profiles

    profiles = load_real_profiles()
    parser = argparse.ArgumentParser(description="Dual-pass Polish OCR receipt parser")
    parser.add_argument("--profile", default=None, help="Profile ID defined in .env")
    parser.add_argument("--dir", type=Path, default=None, help="Explicit export folder override")
    args = parser.parse_args()

    if args.dir:
        target_dir = args.dir
    elif args.profile and args.profile.lower() in profiles:
        target_dir = profiles[args.profile.lower()]["work_dir"]
    elif profiles:
        target_dir = next(iter(profiles.values()))["work_dir"]
    else:
        target_dir = WORK_DIR

    main(work_dir=target_dir)