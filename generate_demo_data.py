import csv
from datetime import datetime, timedelta
from pathlib import Path
import random

DEMO_DIR = Path(__file__).resolve().parent / "demo_data"

STORES = [
    ("1104", "Marszałkowska 104"),
    ("2218", "Świętokrzyska 18"),
    ("3305", "Mokotowska 45"),
    ("4412", "Nowy Świat 22"),
]

# (raw_ocr_style_name, ptu, base_price, is_weighed_kg, weight_tag)
CATALOG = [
    ("Pomid gał luz", "C", 9.99, True, "veg"),
    ("Banan Luz", "C", 6.49, True, "fruit"),
    ("Cebula mix", "C", 4.49, True, "veg"),
    ("JabłPolskieGalaLuz", "C", 4.79, True, "fruit"),
    ("Ziemniaki 1,5kg op", "C", 5.99, False, "veg"),
    ("Brokuł 500g szt", "C", 5.49, False, "veg"),
    ("Pieczark 500g opa", "C", 7.49, False, "veg"),
    ("BorowkaAmeryk 200g", "C", 12.99, False, "fruit"),
    ("Kiwi bio 400g", "C", 11.99, False, "fruit"),
    ("JajaŚciół M 10szt", "C", 10.49, False, "eggs"),
    ("JajaWolWyb M 20szt", "C", 20.99, False, "eggs"),
    ("Mleko Bez Lakt 1 I", "C", 4.49, False, "dairy"),
    ("JogobelExotic 175g", "C", 2.29, False, "dairy"),
    ("SerTopTostŚwiato250:", "C", 6.79, False, "dairy"),
    ("MasłExtraMIDol200g", "C", 6.99, False, "dairy"),
    ("M miel nog kur400g", "C", 9.99, False, "protein"),
    ("Mie z Indyka 500g", "C", 12.49, False, "protein"),
    ("Łosoś atl fil kg", "C", 74.90, True, "protein"),
    ("Tuńczyk3x70g", "C", 9.19, False, "protein"),
    ("Tost Pszenny 500g", "C", 3.19, False, "bakery"),
    ("TortillaPszenn306g", "C", 3.99, False, "bakery"),
    ("PassataClasycz700g", "C", 6.49, False, "pantry"),
    ("RyżBiałPINat4x125g", "C", 5.49, False, "pantry"),
    ("Frytki Proste 1kg", "C", 8.99, False, "treat"),
    ("CzekGorzk64 Wedel90g", "A", 8.49, False, "treat"),
    ("CiastkaOreo154g", "C", 4.49, False, "treat"),
    ("SokMultiwRiviva 1l", "C", 3.99, False, "drink"),
    ("NapLemkivLytLim 1,5l", "C", 2.99, False, "drink"),
    ("SzampBotanicThWęgi:", "A", 14.99, False, "household"),
    ("Torba T-SHIRT", "A", 0.79, False, "bag"),
    ("But Plastik kaucja", "brak", 0.50, False, "bag"),
]

FIELDNAMES = [
    "transaction_id", "receipt_number", "datetime", "store", "store_address",
    "transaction_total", "transaction_discount", "item_name", "ptu",
    "quantity", "unit_price", "line_total", "item_discount", "net_total", "raw_unparsed",
]


def generate_profile_csv(out_path: Path, seed: int, num_trips: int, healthy_bias: float) -> None:
    rng = random.Random(seed)
    start_dt = datetime(2025, 10, 1, 10, 0)
    end_dt = datetime(2026, 11, 28, 20, 0)
    span_days = (end_dt - start_dt).days

    trip_dates = sorted(
        start_dt + timedelta(days=rng.randint(0, span_days), hours=rng.randint(0, 11), minutes=rng.randint(0, 59))
        for _ in range(num_trips)
    )

    all_rows = []
    for idx, dt in enumerate(trip_dates, start=1):
        # Simulate slight real-world inflation (~0% -> +12%) over the year
        progress = (dt - start_dt).days / max(span_days, 1)
        inflation = 1.0 + (0.10 * progress)

        store_code, store_addr = rng.choices(STORES, weights=[65, 20, 10, 5], k=1)[0]
        rid = f"{dt.strftime('%y%m%d')}{1000 + idx}{store_code}"
        receipt_num = f"{1000 + idx}"

        # Make the latest month intentionally lower on eggs & higher on treats for an interesting demo
        is_last_month = (dt.year == 2026 and dt.month == 11)
        basket_size = rng.randint(4, 13)

        weights = []
        for _, _, _, _, tag in CATALOG:
            w = 1.0
            if tag in ("veg", "fruit", "protein"):
                w *= healthy_bias
            elif tag == "treat":
                w *= (2.2 if is_last_month else (1.8 - healthy_bias * 0.5))
            elif tag == "eggs":
                w *= (0.35 if is_last_month else 1.2)
            weights.append(max(w, 0.1))

        picked = rng.choices(CATALOG, weights=weights, k=basket_size)
        trip_items = []

        for name, ptu, base_price, is_weighed, _ in picked:
            qty = round(rng.uniform(0.32, 1.35), 3) if is_weighed else float(rng.choices([1, 2], weights=[85, 15])[0])
            unit_price = round(base_price * inflation * rng.uniform(0.95, 1.06), 2)
            line_total = round(qty * unit_price, 2)
            # ~20% chance of a Biedronka promo discount
            discount = round(line_total * rng.choice([0.15, 0.20, 0.30]), 2) if (rng.random() < 0.20 and line_total >= 3.0) else 0.0
            net_total = round(line_total - discount, 2)
            trip_items.append({
                "item_name": name, "ptu": ptu, "quantity": qty,
                "unit_price": unit_price, "line_total": line_total,
                "item_discount": discount, "net_total": net_total, "raw_unparsed": "",
            })

        tx_total = round(sum(i["net_total"] for i in trip_items), 2)
        tx_discount = round(sum(i["item_discount"] for i in trip_items), 2)

        for item in trip_items:
            all_rows.append({
                "transaction_id": rid,
                "receipt_number": receipt_num,
                "datetime": dt.strftime("%Y-%m-%dT%H:%M:%S+01:00"),
                "store": store_code,
                "store_address": store_addr,
                "transaction_total": tx_total,
                "transaction_discount": tx_discount,
                **item,
            })

    DEMO_DIR.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(all_rows)
    print(f"[DEMO] Wrote {len(all_rows)} rows ({num_trips} trips) to {out_path}")


if __name__ == "__main__":
    generate_profile_csv(DEMO_DIR / "demo_alex.csv", seed=42, num_trips=90, healthy_bias=1.4)
    generate_profile_csv(DEMO_DIR / "demo_sam.csv", seed=99, num_trips=65, healthy_bias=0.9)