"""
property.co.zw house scraper  (resumable, polite)

Usage (venv active):
    python scraper.py list [start_page] [sort]   # Stage 1 -> data/listings.jsonl
                                            # sort: listeddesc (default), listedasc, pricedesc, priceasc
    python scraper.py detail 3      # Stage 2 dry run on 3 listings (prints what it found)
    python scraper.py detail        # Stage 2: full description + amenities for every listing
    python scraper.py photos        # Stage 3: download first MAX_PHOTOS photos per listing
    python scraper.py export        # Stage 4: merge everything -> houses.csv

Every stage can be stopped (Ctrl+C) and re-run: finished listings are skipped.
"""
import sys
import re
import json
import math
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import requests
from bs4 import BeautifulSoup

# ------------------------------------------------------------------ settings
BASE = "https://www.property.co.zw"
# sortby=listeddesc gives a stable order; the default order is "random",
# which would shuffle listings between pages and cause duplicates/gaps.
LIST_URL = BASE + "/houses-for-sale?sortby={sort}&page={page}"
HEADERS = {"User-Agent": "Mozilla/5.0 (student research project)"}
DELAY = 1.0          # seconds between page requests
PHOTO_DELAY = 0.3    # seconds between image downloads
MAX_PHOTOS = 5       # photos downloaded per listing (all URLs are still saved)
PER_PAGE = 20

HERE = Path(__file__).resolve().parent   # always the folder this script is in
DATA = HERE / "data"
LIST_FILE = DATA / "listings.jsonl"
DETAIL_FILE = DATA / "details.jsonl"
IMG_DIR = DATA / "images"
OUT_CSV = HERE / "houses.csv"

session = requests.Session()
session.headers.update(HEADERS)


# ------------------------------------------------------------------ helpers
def get(url, tries=6):
    """GET with retries and long backoff (survives short internet drops)."""
    for i in range(tries):
        try:
            r = session.get(url, timeout=(15, 45))
            if r.status_code == 200:
                return r
            print(f"  HTTP {r.status_code}: {url}")
            if r.status_code in (403, 429):   # blocked / rate limited
                time.sleep(30)
        except requests.RequestException as e:
            print(f"  network error ({type(e).__name__}); retry {i + 1}/{tries}")
        time.sleep(min(10 * 2 ** i, 120))
    return None


def num(text):
    """'2,000 m²' -> 2000.0 ; None if no number."""
    m = re.search(r"[\d,]+(?:\.\d+)?", text or "")
    return float(m.group().replace(",", "")) if m else None


def read_jsonl(path):
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def done_ids(path):
    return {r["listing_id"] for r in read_jsonl(path)}


def append_jsonl(path, rec):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


# ------------------------------------------------------- stage 1: list pages
def parse_card(card):
    """One .ResultCardItem -> dict. Most fields come from the card's JSON-LD."""
    ld = {}
    s = card.find("script", type="application/ld+json")
    if s:
        try:
            ld = json.loads(s.string or s.get_text(), strict=False)
        except json.JSONDecodeError:
            pass
    offers = ld.get("offers") or {}
    about = ld.get("about") or {}
    addr = about.get("address") or {}

    el = card.select_one("[data-href]")
    path = (el["data-href"] if el else ld.get("url", "")).replace(BASE, "")
    slug = path.rstrip("/").split("/")[-1]

    texts = card.select(".result-details-container .text-graypurpledark")
    location = texts[0].get_text(" ", strip=True) if texts else None
    type_label = texts[1].get_text(" ", strip=True) if len(texts) > 1 else None

    price_el = card.select_one(".result-price")
    price = num(offers.get("price")) if offers.get("price") else num(
        price_el.get_text(" ", strip=True) if price_el else None)

    logo_links = card.select(".gold-logo-top a")
    agent = logo_links[1] if len(logo_links) > 1 else None

    def txt(sel):
        e = card.select_one(sel)
        return e.get_text(" ", strip=True) if e else None

    desc = (ld.get("description") or "").strip()
    video = card.select_one("[data-load-youtube]")

    if card.find("img", alt="Top listing"):
        tier = "top"
    elif card.select_one('[aria-label="Gold listing"]'):
        tier = "gold"
    else:
        tier = "standard"

    images = ld.get("image") or about.get("image") or []

    return {
        "listing_id": card.get("id"),
        "listing_ref": ld.get("identifier"),
        "listing_url": BASE + path if path else None,
        "category": slug.split("-")[0] if slug else None,   # houses / townhouses
        "title": ld.get("name") or txt("h2"),
        "type_label": type_label,
        "price": price,
        "currency": offers.get("priceCurrency"),
        "date_posted": ld.get("datePosted"),
        "location": location,
        "suburb": addr.get("addressLocality"),
        "region": addr.get("addressRegion"),
        "bedrooms": about.get("numberOfBedrooms") or num(txt(".bed")),
        "bathrooms": about.get("numberOfBathroomsTotal") or num(txt(".bath")),
        "floor_area_sqm": (about.get("floorSize") or {}).get("value")
                          or num(txt(".building-area")),
        "land_area_sqm": num(txt(".land-size")),   # only in the card HTML
        "agency": (offers.get("seller") or {}).get("name"),
        "agent_name": agent.get_text(" ", strip=True) if agent else None,
        "agent_url": agent["href"] if agent else None,
        "listing_tier": tier,
        "sole_mandate": "Sole Mandate" in card.get_text(" "),
        "video_url": video.get("data-load-youtube") if video else None,
        "description_list": desc,
        "description_truncated": desc.endswith("..."),
        "n_images": len(images),
        "image_urls": images,
        "scraped_at": datetime.now().isoformat(timespec="seconds"),
    }


def scrape_list_page(page, seen, sort):
    """Returns (n_cards, n_new, total_properties), or None if the request failed."""
    r = get(LIST_URL.format(sort=sort, page=page))
    if r is None:
        return None
    soup = BeautifulSoup(r.text, "html.parser")
    cards = soup.select(".ResultCardItem")
    m = re.search(r"of ([\d,]+) properties", soup.get_text(" "))
    total = int(m.group(1).replace(",", "")) if m else 0
    new = 0
    for c in cards:
        rec = parse_card(c)
        if rec["listing_id"] and rec["listing_id"] not in seen:
            seen.add(rec["listing_id"])
            append_jsonl(LIST_FILE, rec)
            new += 1
    return len(cards), new, total


def stage_list(start=1, sort="listeddesc"):
    seen = done_ids(LIST_FILE)
    print(f"Already have {len(seen)} listings. Sort order: {sort}")
    total_pages, failed, page = None, [], start
    while total_pages is None or page <= total_pages:
        res = scrape_list_page(page, seen, sort)
        if res is None:
            if total_pages is None:
                print("Could not load the first page. Check your internet and re-run.")
                return
            failed.append(page)
            print(f"page {page:>3}: FAILED (will retry at the end)")
        else:
            n, new, total = res
            if total_pages is None:
                total_pages = math.ceil(total / PER_PAGE) if total else 200
                print(f"Site reports {total} properties -> {total_pages} pages")
            if n == 0:
                print(f"No cards on page {page}: the site stops serving pages here.")
                break
            print(f"page {page:>3}: {n} cards, {new} new, total {len(seen)}")
        page += 1
        time.sleep(DELAY)

    for _ in range(2):                      # retry pages that failed
        if not failed:
            break
        print(f"Retrying {len(failed)} failed pages in 60 s...")
        time.sleep(60)
        still = []
        for p in failed:
            res = scrape_list_page(p, seen, sort)
            if res is None:
                still.append(p)
            else:
                print(f"page {p:>3}: {res[0]} cards, {res[1]} new, total {len(seen)}")
            time.sleep(DELAY)
        failed = still
    if failed:
        print("Pages still failing:", failed, "-> re-run `list` later")
    print("Stage 1 done. Total listings:", len(seen))


# -------------------------------------------------------- stage 2: detail pages
def norm(s):
    return re.sub(r"\W+", " ", s or "").strip().lower()


def parse_detail(html, list_desc):
    """Full description + amenities + full location from a detail page.
    Works on the page's visible text, so it needs no CSS selectors."""
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    lines = [l for l in soup.get_text("\n", strip=True).split("\n") if l.strip()]
    low = [l.strip().lower() for l in lines]

    # description: starts at the line matching the start of the (truncated) list text
    desc, start = None, None
    key = norm(re.sub(r"\.\.\.$", "", list_desc or ""))[:30]
    if key:
        for k, l in enumerate(lines):
            if key in norm(l):
                start = k
                break

    # amenities block sits between the "Amenities" heading and "Explore home offers"
    a_idx = next((k for k in range(start or 0, len(lines)) if low[k] == "amenities"), None)
    if start is not None:
        desc = "\n".join(lines[start:a_idx if a_idx else len(lines)])

    amenities = []
    if a_idx is not None:
        end = next((k for k in range(a_idx + 1, len(lines))
                    if low[k].startswith("explore home offers")), min(a_idx + 80, len(lines)))
        for l in lines[a_idx + 1:end]:
            if l not in amenities:          # items appear twice (icon + label)
                amenities.append(l)

    # full location, e.g. "Mount Pleasant, Harare North, Harare"
    location_full = None
    for k, l in enumerate(lines):
        if low[k].startswith("location"):
            cand = l[8:].strip() or (lines[k + 1] if k + 1 < len(lines) else "")
            if "," in cand:
                location_full = cand
                break

    return {"description_full": desc, "amenities": amenities, "location_full": location_full}


def stage_detail(limit=None):
    listings = read_jsonl(LIST_FILE)
    done = done_ids(DETAIL_FILE)
    todo = [x for x in listings if x["listing_id"] not in done]
    if limit:
        todo = todo[:limit]
    print(f"{len(todo)} detail pages to fetch (~{len(todo) * (DELAY + 0.7) / 60:.0f} min)")
    for n, rec in enumerate(todo, 1):
        r = get(rec["listing_url"])
        if r is None:
            continue
        if n == 1:
            (DATA / "detail_sample.html").write_text(r.text, encoding="utf-8")
        d = parse_detail(r.text, rec["description_list"])
        append_jsonl(DETAIL_FILE, {"listing_id": rec["listing_id"], **d})
        if limit:   # dry run: show what was found
            print("\n---", rec["listing_url"])
            print("location_full:", d["location_full"])
            print("amenities    :", d["amenities"])
            print("description  :", (d["description_full"] or "NOT FOUND")[:300].replace("\n", " "))
            print("desc length  :", len(d["description_full"] or ""),
                  "| list length:", len(rec["description_list"]))
        elif n % 25 == 0:
            print(f"  {n}/{len(todo)} done")
        time.sleep(DELAY)
    print("Stage 2 done.")


# ----------------------------------------------------------- stage 3: photos
def stage_photos(limit=None):
    # clean up anything left half-written by a crash or shutdown
    for f in IMG_DIR.rglob("*"):
        if f.is_file() and (f.suffix == ".part" or f.stat().st_size == 0):
            f.unlink()
    listings = read_jsonl(LIST_FILE)
    if limit:
        listings = listings[:limit]
    existing = sum(1 for f in IMG_DIR.rglob("*") if f.is_file()) if IMG_DIR.exists() else 0
    print("Saving to:", IMG_DIR)
    print("Photos already on disk:", existing)
    total = skipped = 0
    for n, rec in enumerate(listings, 1):
        folder = IMG_DIR / rec["listing_id"]
        folder.mkdir(parents=True, exist_ok=True)
        for k, url in enumerate(rec["image_urls"][:MAX_PHOTOS], 1):
            ext = Path(url.split("?")[0]).suffix or ".webp"
            fp = folder / f"{k:02d}{ext}"
            if fp.exists():
                skipped += 1
                continue
            r = get(url, tries=2)
            if r is not None:
                tmp = fp.with_name(fp.name + ".part")   # write then rename: no half files
                tmp.write_bytes(r.content)
                tmp.replace(fp)
                total += 1
            time.sleep(PHOTO_DELAY)
        if n % 50 == 0:
            print(f"  {n}/{len(listings)} listings | new {total} | already had {skipped}")
    print("Stage 3 done. New photos:", total)


# ----------------------------------------------------------- stage 4: export
def stage_export():
    import pandas as pd

    df = pd.DataFrame(read_jsonl(LIST_FILE)).drop_duplicates("listing_id")
    det = pd.DataFrame(read_jsonl(DETAIL_FILE))
    if not det.empty:
        df = df.merge(det.drop_duplicates("listing_id"), on="listing_id", how="left")
    else:
        df["description_full"], df["amenities"], df["location_full"] = None, None, None

    # best available description
    df["description"] = df["description_full"].fillna(df["description_list"])

    # one 0/1 column per common amenity
    df["amenities"] = df["amenities"].apply(lambda x: x if isinstance(x, list) else [])
    counts = Counter(a for lst in df["amenities"] for a in lst)
    for a, c in counts.items():
        if c >= 25:
            col = "has_" + re.sub(r"\W+", "_", a.lower()).strip("_")
            df[col] = df["amenities"].apply(lambda lst, a=a: int(a in lst))

    df["n_amenities"] = df["amenities"].apply(len)
    df["amenities"] = df["amenities"].apply("; ".join)
    df["description_len"] = df["description"].fillna("").str.len()
    df["image_urls"] = df["image_urls"].apply(lambda x: " | ".join(x) if isinstance(x, list) else x)
    df["n_photos_downloaded"] = df["listing_id"].apply(
        lambda i: len(list((IMG_DIR / i).glob("*"))) if (IMG_DIR / i).exists() else 0)
    df["photo_folder"] = df["listing_id"].apply(lambda i: str(IMG_DIR / i))
    df["price_per_sqm_floor"] = (df["price"] / df["floor_area_sqm"]).round(2)

    df = df.drop(columns=["description_list", "description_full"])
    df.to_csv(OUT_CSV, index=False, encoding="utf-8-sig")

    print(f"Saved {OUT_CSV}: {df.shape[0]} rows x {df.shape[1]} columns")
    print("\nMissing share per key column:")
    print(df[["price", "bedrooms", "bathrooms", "floor_area_sqm", "land_area_sqm",
              "description", "amenities"]].replace("", None).isna().mean().round(2))
    print("\nCategories:\n", df["category"].value_counts())
    print("\nCurrencies:\n", df["currency"].value_counts())


# ---------------------------------------------------------------------- main
if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    arg = int(sys.argv[2]) if len(sys.argv) > 2 else None
    arg2 = sys.argv[3] if len(sys.argv) > 3 else None
    stages = {
        "list": lambda: stage_list(arg or 1, arg2 or "listeddesc"),
        "detail": lambda: stage_detail(arg),
        "photos": lambda: stage_photos(arg),
        "export": stage_export,
    }
    if cmd in stages:
        stages[cmd]()
    else:
        print(__doc__)
        