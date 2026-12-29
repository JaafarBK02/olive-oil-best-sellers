"""Collect daily best sellers from Amazon and TikTok Shop through Apify.

Writes data/YYYY-MM-DD.csv and REPORT.md. Uses only the standard library.
"""
import csv
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
API = "https://api.apify.com/v2"
ACTORS = {
    "amazon": "vncntlabs~amazon-best-sellers",
    "tiktok": "memo23~tiktok-shop-sales-scraper",
}
RUN_LIMIT_SECONDS = 600
MIN_HOURS_FOR_RATE = 6  # a shorter gap says too little about a full day
FIELDS = ["date", "source", "site", "rank", "previous_rank", "is_new", "product_id",
          "title", "ceramic", "price", "currency", "rating", "reviews", "sold_total",
          "sold_per_day", "seller", "url", "collected_at"]


def api(method, path, token, body=None):
    request = urllib.request.Request(
        API + path, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    # Only reads are retried: repeating a POST could start, and charge for, a second run.
    attempts = 4 if method == "GET" else 1
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if attempt == attempts - 1 or (error.code != 429 and error.code < 500):
                detail = error.read().decode(errors="replace")[:300]
                raise RuntimeError(f"Apify returned {error.code}: {detail}") from error
        except (urllib.error.URLError, TimeoutError) as error:
            if attempt == attempts - 1:
                raise RuntimeError(f"Could not reach Apify: {error}") from error
        time.sleep(5 * (attempt + 1))


def run_actor(site, payload, token, max_cost):
    run = api("POST", f"/acts/{ACTORS[site]}/runs?timeout={RUN_LIMIT_SECONDS}"
              f"&maxTotalChargeUsd={max_cost}", token, payload)["data"]
    deadline = time.time() + RUN_LIMIT_SECONDS + 120
    while run["status"] in ("READY", "RUNNING", "TIMING-OUT", "ABORTING"):
        if time.time() > deadline:
            raise RuntimeError("the data provider took too long")
        time.sleep(5)
        run = api("GET", f"/actor-runs/{run['id']}", token)["data"]
    if run["status"] != "SUCCEEDED":
        raise RuntimeError(f"the data provider's run ended as {run['status']}")
    return api("GET", f"/datasets/{run['defaultDatasetId']}/items?format=json", token)


def fetch_amazon(source, token, max_cost):
    items = run_actor("amazon", {
        # "categories" must be set: left out, the collector adds its own default, Books.
        "categories": [source["url"]],
        "maxItemsPerList": source["max_products"],
    }, token, max_cost)
    rows = [{
        "rank": item.get("rank"), "product_id": item.get("asin"), "title": item.get("title"),
        "price": item.get("price"), "currency": item.get("currency"),
        "rating": item.get("rating"), "reviews": item.get("reviewsCount"),
        "url": item.get("url"),
    } for item in items if item.get("type") == "product" and item.get("asin") and item.get("rank")
        and source["url"].rsplit("/", 1)[1] in (item.get("listUrl") or "")]
    if not rows:
        statuses = sorted({str(i.get("status")) for i in items if i.get("type") == "list"})
        raise RuntimeError(f"no products returned (list status: {', '.join(statuses) or 'none'})")
    return sorted(rows, key=lambda row: row["rank"])


def fetch_tiktok(source, token, max_cost):
    items = run_actor("tiktok", {
        "keywords": [source["keyword"]], "maxResultsPerKeyword": source["max_products"],
        "sortBySales": source.get("sort_by_sales", True), "includeSalesTrend": False,  # the trend costs extra; we work it out
    }, token, max_cost)
    include = [word.lower() for word in source.get("title_must_include", [])]
    exclude = [word.lower() for word in source.get("title_must_exclude", [])]
    products = {}
    for item in items:
        title = (item.get("title") or "").lower()
        if (item.get("productId") and title
                and all(word in title for word in include)
                and not any(word in title for word in exclude)):
            products[str(item["productId"])] = item
    if not products:
        for item in items[:5]:
            print("  not matched:", json.dumps(item)[:300])
        raise RuntimeError(f"no matching products among {len(items)} results")
    ranked = sorted(products.values(), key=lambda item: -(item.get("soldCount") or 0))
    return [{
        "rank": rank, "product_id": str(item["productId"]), "title": item.get("title"),
        "price": item.get("price"), "currency": item.get("currency"),
        "rating": item.get("rating"), "reviews": item.get("reviewCount"),
        "sold_total": item.get("soldCount"), "seller": item.get("shopName"),
        "url": item.get("productUrl"),
    } for rank, item in enumerate(ranked, 1)]


FETCH = {"amazon": fetch_amazon, "tiktok": fetch_tiktok}


def read_day(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def collected_time(path, row):
    """When a row was collected. Files from before the column existed use their commit time."""
    text = row.get("collected_at")
    if not text:
        result = subprocess.run(["git", "log", "-1", "--format=%cI", "--", str(path)],
                                cwd=ROOT, capture_output=True, text=True)
        text = result.stdout.strip()
    return datetime.fromisoformat(text) if text else None


def previous_run(source_name, key):
    """Rows and collection time of the latest earlier file that has data for this source."""
    for path in sorted(DATA.glob("????-??-??*.csv"), key=lambda p: p.stem, reverse=True):
        if path.stem < key:
            rows = [row for row in read_day(path) if row["source"] == source_name]
            if rows:
                return {row["product_id"]: row for row in rows}, collected_time(path, rows[0])
    return {}, None


def add_changes(rows, source, key, now, ceramic_words):
    before, before_time = previous_run(source["name"], key)
    hours = (now - before_time).total_seconds() / 3600 if before_time else 0
    for row in rows:
        row.update(date=key[:10], source=source["name"], site=source["site"],
                   collected_at=now.isoformat(timespec="seconds"))
        title = (row["title"] or "").lower()
        row["ceramic"] = "yes" if any(word in title for word in ceramic_words) else ""
        old = before.get(row["product_id"])
        row["is_new"] = "yes" if before and not old else ""
        if old:
            row["previous_rank"] = old["rank"]
            if hours >= MIN_HOURS_FOR_RATE and row.get("sold_total") is not None and old["sold_total"]:
                sold = float(row["sold_total"]) - float(old["sold_total"])
                if sold >= 0:
                    row["sold_per_day"] = round(sold / hours * 24, 1)
    return rows


def clean(value):
    """One-line text that a spreadsheet will not treat as a formula."""
    if not isinstance(value, str):
        return "" if value is None else value
    value = " ".join(value.split())
    return "'" + value if value[:1] in ("=", "+", "-", "@") else value


def save_day(key, rows_by_source):
    """Replace only the sources that succeeded, so a re-run never loses data."""
    path = DATA / f"{key}.csv"
    kept = [row for row in (read_day(path) if path.exists() else [])
            if row["source"] not in rows_by_source]
    fresh = [{field: clean(row.get(field)) for field in FIELDS}
             for rows in rows_by_source.values() for row in rows]
    DATA.mkdir(exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, FIELDS)
        writer.writeheader()
        writer.writerows(kept + fresh)
    return read_day(path)


def movement(row):
    if row["is_new"]:
        return "new"
    if not row["previous_rank"]:
        return "-"
    change = int(row["previous_rank"]) - int(row["rank"])
    return f"up {change}" if change > 0 else f"down {-change}" if change < 0 else "same"


def cell(text, limit=80):
    text = text if len(text) <= limit else text[:limit - 3] + "..."
    for char in "\\|[]<>`*_":
        text = text.replace(char, "\\" + char)
    return text


def write_report(today, rows, sources, errors, top):
    lines = [f"# Olive oil best sellers: {today}", ""]
    ceramic = [row for row in rows if row["ceramic"]]
    lines += ["## Ceramic products in today's lists", ""]
    lines += [f"- {row['source']}, #{row['rank']}: {cell(row['title'])}" for row in ceramic] or ["None today."]
    lines.append("")
    for source in sources:
        name = source["name"]
        lines += [f"## {name}", ""]
        if name in errors:
            lines += [f"**Could not be updated today:** {cell(errors[name], 300)}", ""]
        mine = [row for row in rows if row["source"] == name]
        if not mine:
            continue
        tiktok = source["site"] == "tiktok"
        lines += ["| # | Change | Product | Price | Rating |" + (" Sold per day | Sold in total |" if tiktok else ""),
                  "|---|---|---|---|---|" + ("---|---|" if tiktok else "")]
        for row in mine[:top]:
            title = cell(row["title"])
            product = f"[{title}]({row['url']})" if row["url"].startswith("https://") else title
            price = f"{row['price']} {row['currency']}" if row["price"] else "-"
            line = f"| {row['rank']} | {movement(row)} | {product} | {price} | {row['rating'] or '-'} |"
            if tiktok:
                line += f" {row['sold_per_day'] or '-'} | {row['sold_total'] or '-'} |"
            lines.append(line)
        lines.append("")
        if tiktok:
            fastest = sorted((row for row in mine if row["sold_per_day"] and float(row["sold_per_day"]) > 0),
                             key=lambda row: -float(row["sold_per_day"]))[:3]
            if fastest:
                lines += ["**Selling fastest now:** " + "; ".join(
                    f"{cell(row['title'], 50)} ({row['sold_per_day']}/day)" for row in fastest), ""]
    (ROOT / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")


def main():
    token = os.environ.get("APIFY_TOKEN", "").strip()
    if not token:
        sys.exit("APIFY_TOKEN is missing. Add it under Settings > Secrets and variables > Actions.")
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    now = datetime.now(ZoneInfo(config["timezone"]))
    today = now.date().isoformat()
    # GitHub can start hours late, so two scheduled runs can land on one date. Keep both.
    key = today
    if os.environ.get("GITHUB_EVENT_NAME") == "schedule" and (DATA / f"{today}.csv").exists():
        key = f"{today}_{now:%H%M}"
    only = os.environ.get("ONLY_SITE", "")
    collected, errors = {}, {}
    for source in config["sources"]:
        name = source["name"]
        if only in ACTORS and source["site"] != only:
            continue
        try:
            rows = FETCH[source["site"]](source, token, config["max_cost_per_source_usd"])
            collected[name] = add_changes(rows, source, key, now, config["ceramic_words"])
            print(f"{name}: {len(rows)} products")
        except Exception as error:  # one broken source must not stop the others
            errors[name] = str(error)
            print(f"::error::{name}: {error}")
    rows = save_day(key, collected)
    write_report(today, rows, config["sources"], errors, config["report_top"])
    if errors:
        sys.exit(1)  # marks the run as failed, so GitHub notifies you


if __name__ == "__main__":
    main()
