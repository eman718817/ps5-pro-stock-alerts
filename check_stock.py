#!/usr/bin/env python3
"""Check PS5 Pro stock across US retailers and send alerts via ntfy.

Uses only the Python standard library so GitHub Actions runs need no installs.
Sources:
  - PlayStation Direct (official SAP Commerce OCC JSON API)
  - GameStop (schema.org JSON-LD Offer on product page)
  - Walmart (schema.org JSON-LD Offer on product page, price-filtered)
  - NowInStock.net (Amazon, Best Buy, Walmart, Newegg, Sam's Club)
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Retailer product URLs used directly or as fallback links
PS_DIRECT_SKU = "1000050805"
PS_DIRECT_API_URL = (
    "https://api.direct.playstation.com/commercewebservices/ps-direct-us/products/"
    f"{PS_DIRECT_SKU}?fields=code,name,stock(FULL),price(FULL)"
)
PS_DIRECT_PRODUCT_URL = (
    "https://direct.playstation.com/en-us/buy-consoles/playstation5-pro-console"
)
GAMESTOP_URL = (
    "https://www.gamestop.com/consoles-hardware/playstation-5/consoles/"
    "products/sony-playstation-5-pro-console/20015604.html"
)
WALMART_URL = (
    "https://www.walmart.com/ip/Sony-PlayStation-5-Pro-Console-PS5-Pro/18235967161"
)
NOWINSTOCK_URL = "https://www.nowinstock.net/videogaming/consoles/sonyps5/"
TARGET_URL = "https://www.target.com/p/playstation-5-pro-console/-/A-93620188"
BESTBUY_URL = (
    "https://www.bestbuy.com/product/playstation-5-pro-console/JXHQ37TR86/sku/6601524"
)

DEFAULT_MAX_PRICE = 950.0  # MSRP is ~$899.99; filters out scalper listings
DEFAULT_ALERT_COOLDOWN_MINUTES = 30
STATE_FILE = Path(os.environ.get("STATE_FILE", "state.json"))


@dataclass
class StockResult:
    key: str
    source: str
    retailer: str
    name: str
    in_stock: bool
    price: float | None
    price_text: str
    url: str
    status_text: str


def http_get(url: str, accept: str = "text/html,application/xhtml+xml,*/*", timeout: int = 15) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": accept,
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def parse_price(text: str | int | float | None) -> float | None:
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    cleaned = str(text).strip().replace(",", "")
    m = re.search(r"(\d+(?:\.\d{1,2})?)", cleaned)
    return float(m.group(1)) if m else None


def is_price_allowed(price: float | None, max_price: float) -> bool:
    """Allow unknown prices (e.g. 'See Site') or prices within max_price."""
    if price is None:
        return True
    return price <= max_price


def extract_json_ld_products(page_html: str) -> list[dict[str, Any]]:
    products: list[dict[str, Any]] = []
    pattern = re.compile(
        r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        re.S | re.I,
    )
    for match in pattern.finditer(page_html):
        raw = match.group(1).strip()
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if isinstance(item, dict) and item.get("@type") == "Product":
                products.append(item)
    return products


def normalize_offers(offers: Any) -> list[dict[str, Any]]:
    if isinstance(offers, dict):
        return [offers]
    if isinstance(offers, list):
        return [o for o in offers if isinstance(o, dict)]
    return []


def check_ps_direct() -> list[StockResult]:
    raw = http_get(PS_DIRECT_API_URL, accept="application/json")
    data = json.loads(raw)
    stock = data.get("stock") or {}
    status = str(stock.get("stockLevelStatus") or "unknown")
    in_stock = status.lower() in {"instock", "lowstock"}
    price_info = data.get("price") or {}
    price = parse_price(price_info.get("value"))
    price_text = str(price_info.get("formattedValue") or (f"${price:.2f}" if price else "See Site"))
    name = str(data.get("name") or "PlayStation 5 Pro Console")
    return [
        StockResult(
            key="ps_direct:1000050805",
            source="ps_direct",
            retailer="PlayStation Direct",
            name=name,
            in_stock=in_stock,
            price=price,
            price_text=price_text,
            url=PS_DIRECT_PRODUCT_URL,
            status_text=status,
        )
    ]


def check_gamestop(max_price: float) -> list[StockResult]:
    page_html = http_get(GAMESTOP_URL)
    products = extract_json_ld_products(page_html)
    results: list[StockResult] = []
    for product in products:
        for offer in normalize_offers(product.get("offers")):
            condition = str(offer.get("itemCondition") or "")
            if condition and "NewCondition" not in condition:
                continue
            seller_name = ""
            seller = offer.get("seller")
            if isinstance(seller, dict):
                seller_name = str(seller.get("name") or "")
            availability = str(offer.get("availability") or "")
            price = parse_price(offer.get("price"))
            price_text = f"${price:.2f}" if price is not None else "See Site"
            in_stock = "InStock" in availability and is_price_allowed(price, max_price)
            sku = str(offer.get("sku") or "20015604")
            url = str(offer.get("url") or GAMESTOP_URL)
            label = "New" if not seller_name else f"New ({seller_name})"
            results.append(
                StockResult(
                    key=f"gamestop:{sku}",
                    source="gamestop",
                    retailer="GameStop",
                    name=f"PS5 Pro Console - {label}",
                    in_stock=in_stock,
                    price=price,
                    price_text=price_text,
                    url=url,
                    status_text=availability.rsplit("/", 1)[-1] or "Unknown",
                )
            )
    if not results:
        raise RuntimeError("No Product JSON-LD offers found on GameStop page")
    return results


def check_walmart(max_price: float) -> list[StockResult]:
    page_html = http_get(WALMART_URL)
    products = extract_json_ld_products(page_html)
    results: list[StockResult] = []
    matching_in_stock = False
    lowest_new_price: float | None = None
    best_url = WALMART_URL
    status_note = "OutOfStock"

    for product in products:
        for offer in normalize_offers(product.get("offers")):
            condition = str(offer.get("itemCondition") or "")
            if "NewCondition" not in condition:
                continue
            price = parse_price(offer.get("price"))
            availability = str(offer.get("availability") or "")
            if price is not None and (lowest_new_price is None or price < lowest_new_price):
                lowest_new_price = price
            if "InStock" in availability and is_price_allowed(price, max_price):
                matching_in_stock = True
                best_url = str(offer.get("url") or WALMART_URL)
                status_note = f"InStock (${price:.2f})" if price is not None else "InStock"
            elif "InStock" in availability and price is not None:
                status_note = f"Above max price (${price:.2f} > ${max_price:.0f})"

    if not products:
        raise RuntimeError("No Product JSON-LD found on Walmart page")

    price_text = f"${lowest_new_price:.2f}" if lowest_new_price is not None else "See Site"
    results.append(
        StockResult(
            key="walmart:18235967161",
            source="walmart",
            retailer="Walmart",
            name="PS5 Pro Console (New)",
            in_stock=matching_in_stock,
            price=lowest_new_price,
            price_text=price_text,
            url=best_url,
            status_text=status_note,
        )
    )
    return results


def check_nowinstock(max_price: float) -> list[StockResult]:
    page_html = http_get(NOWINSTOCK_URL)
    results: list[StockResult] = []
    row_pattern = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
    link_pattern = re.compile(r'<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)
    status_td_pattern = re.compile(r'<td[^>]*class="([^"]*stockStatus[^"]*)"[^>]*>(.*?)</td>', re.S | re.I)
    price_td_pattern = re.compile(r'<td[^>]*class="[^"]*trackerPrice[^"]*"[^>]*>(.*?)</td>', re.S | re.I)

    def strip_tags(s: str) -> str:
        return html_lib.unescape(re.sub(r"<[^>]+>", "", s)).strip()

    for m in row_pattern.finditer(page_html):
        row = m.group(1)
        if "stockStatus" not in row:
            continue
        link_match = link_pattern.search(row)
        if not link_match:
            continue
        raw_url = html_lib.unescape(link_match.group(1))
        label = strip_tags(link_match.group(2))
        if "Pro" not in label:
            continue
        label_lower = label.lower()
        if any(word in label_lower for word in ("refurb", "used", "pre-owned", "preowned", "open box", "open-box", "renewed")):
            continue

        status_match = status_td_pattern.search(row)
        if not status_match:
            continue
        status_cls = status_match.group(1).lower()
        status_text = strip_tags(status_match.group(2))

        price_match = price_td_pattern.search(row)
        price_text = strip_tags(price_match.group(1)) if price_match else "See Site"
        price = parse_price(price_text)

        # Label format: "Console: Pro 2TB (CFI-7119) : Amazon"
        parts = [p.strip() for p in label.split(":")]
        retailer = parts[-1] if len(parts) >= 2 else "NowInStock"
        product_name = " : ".join(parts[:-1]) if len(parts) >= 2 else label

        # Determine stock status conservatively
        is_out = "stockstatusout" in status_cls or any(
            phrase in status_text.lower()
            for phrase in ("out of stock", "not available", "sold out")
        )
        raw_in_stock = ("stockstatusin" in status_cls or "in stock" in status_text.lower()) and not is_out
        in_stock = raw_in_stock and is_price_allowed(price, max_price)

        key_slug = re.sub(r"[^a-z0-9]+", "_", f"{retailer}_{product_name}".lower()).strip("_")
        effective_status = status_text
        if raw_in_stock and not in_stock and price is not None:
            effective_status = f"{status_text} (above max ${max_price:.0f})"

        results.append(
            StockResult(
                key=f"nowinstock:{key_slug}",
                source="nowinstock",
                retailer=retailer,
                name=product_name,
                in_stock=in_stock,
                price=price,
                price_text=price_text if price_text and price_text != "-" else "See Site",
                url=raw_url,
                status_text=effective_status,
            )
        )

    if not results:
        raise RuntimeError("No PS5 Pro rows parsed from NowInStock page")
    return results


def send_ntfy(
    server: str,
    topic: str,
    title: str,
    message: str,
    click_url: str | None = None,
    priority: str = "high",
    tags: str = "video_game,rotating_light",
    token: str | None = None,
) -> None:
    endpoint = f"{server.rstrip('/')}/{urllib.parse.quote(topic, safe='')}"
    headers = {
        "Title": title,
        "Priority": priority,
        "Tags": tags,
        "Content-Type": "text/plain; charset=utf-8",
    }
    if click_url:
        headers["Click"] = click_url
        headers["Actions"] = f"view, Open Store, {click_url}"
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(
        endpoint,
        data=message.encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        if not (200 <= resp.status < 300):
            raise RuntimeError(f"ntfy returned HTTP {resp.status}")


def load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"items": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("items"), dict):
            return data
    except (json.JSONDecodeError, OSError):
        pass
    return {"items": {}}


def save_state(path: Path, state: dict[str, Any]) -> None:
    path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def should_alert(
    result: StockResult,
    prev: dict[str, Any] | None,
    now_ts: float,
    cooldown_seconds: int,
) -> bool:
    if not result.in_stock:
        return False
    if not prev:
        return True
    was_in_stock = bool(prev.get("in_stock"))
    last_alert_ts = float(prev.get("last_alert_ts") or 0)
    if not was_in_stock:
        return True
    return (now_ts - last_alert_ts) >= cooldown_seconds


def main() -> int:
    parser = argparse.ArgumentParser(description="Check PS5 Pro stock and alert via ntfy.")
    parser.add_argument("--dry-run", action="store_true", help="Do not send ntfy alerts.")
    parser.add_argument("--test-ntfy", action="store_true", help="Send a test ntfy notification and exit.")
    args = parser.parse_args()

    ntfy_server = os.environ.get("NTFY_SERVER", "https://ntfy.sh").strip()
    ntfy_topic = os.environ.get("NTFY_TOPIC", "").strip()
    ntfy_token = os.environ.get("NTFY_TOKEN", "").strip() or None
    max_price = float(os.environ.get("MAX_PRICE", DEFAULT_MAX_PRICE))
    cooldown_minutes = int(os.environ.get("ALERT_COOLDOWN_MINUTES", DEFAULT_ALERT_COOLDOWN_MINUTES))
    cooldown_seconds = cooldown_minutes * 60

    if args.test_ntfy:
        if not ntfy_topic:
            print("ERROR: NTFY_TOPIC environment variable is required for --test-ntfy.", file=sys.stderr)
            return 1
        send_ntfy(
            server=ntfy_server,
            topic=ntfy_topic,
            title="PS5 Pro Stock Alert Test",
            message=(
                "Your GitHub Actions -> ntfy stock watcher is connected!\n"
                f"Price filter: <= ${max_price:.2f}\n"
                f"Cooldown: {cooldown_minutes} min"
            ),
            click_url=PS_DIRECT_PRODUCT_URL,
            priority="default",
            tags="white_check_mark,video_game",
            token=ntfy_token,
        )
        print("Test notification sent successfully.")
        return 0

    checkers = [
        ("PlayStation Direct", check_ps_direct),
        ("GameStop", lambda: check_gamestop(max_price)),
        ("Walmart", lambda: check_walmart(max_price)),
        ("NowInStock (Amazon, Best Buy, Walmart, Newegg, Sam's Club)", lambda: check_nowinstock(max_price)),
    ]

    all_results: list[StockResult] = []
    errors: list[str] = []

    for label, fn in checkers:
        try:
            items = fn()
            all_results.extend(items)
            print(f"[OK] {label}: checked {len(items)} listing(s)")
        except Exception as exc:  # noqa: BLE001
            msg = f"[WARN] {label}: {exc}"
            errors.append(msg)
            print(msg, file=sys.stderr)

    if not all_results:
        print("ERROR: All stock checkers failed.", file=sys.stderr)
        return 1

    print("\nCurrent PS5 Pro Stock Summary:")
    for item in all_results:
        badge = "IN STOCK" if item.in_stock else "out"
        print(f"  - [{badge:8s}] {item.retailer:18s} | {item.price_text:9s} | {item.name} ({item.status_text})")

    state = load_state(STATE_FILE)
    prev_items: dict[str, Any] = state.get("items", {})
    now_ts = time.time()
    new_items: dict[str, Any] = dict(prev_items)
    alerts_to_send: list[StockResult] = []

    for item in all_results:
        prev = prev_items.get(item.key)
        alert_now = should_alert(item, prev, now_ts, cooldown_seconds)
        entry = {
            **asdict(item),
            "last_checked_ts": now_ts,
            "last_alert_ts": (prev or {}).get("last_alert_ts", 0),
        }
        if alert_now:
            alerts_to_send.append(item)
            if not args.dry_run and ntfy_topic:
                entry["last_alert_ts"] = now_ts
        new_items[item.key] = entry

    if alerts_to_send:
        print(f"\nDetected {len(alerts_to_send)} alertable in-stock listing(s)!")
        if args.dry_run:
            print("Dry run enabled; skipping ntfy notifications.")
        elif not ntfy_topic:
            print("WARNING: NTFY_TOPIC is not set; skipping ntfy notifications.", file=sys.stderr)
        else:
            for item in alerts_to_send:
                title = f"PS5 Pro IN STOCK at {item.retailer} ({item.price_text})"
                body = (
                    f"{item.name}\n"
                    f"Retailer: {item.retailer}\n"
                    f"Price: {item.price_text}\n"
                    f"Status: {item.status_text}\n"
                    f"Link: {item.url}"
                )
                try:
                    send_ntfy(
                        server=ntfy_server,
                        topic=ntfy_topic,
                        title=title,
                        message=body,
                        click_url=item.url,
                        priority="urgent",
                        tags="video_game,rotating_light",
                        token=ntfy_token,
                    )
                    print(f"  -> Sent ntfy alert for {item.retailer}: {item.name}")
                except Exception as exc:  # noqa: BLE001
                    print(f"  -> Failed to send ntfy alert for {item.retailer}: {exc}", file=sys.stderr)
    else:
        print("\nNo new in-stock alerts to send.")

    state["items"] = new_items
    state["last_run_ts"] = now_ts
    state["errors"] = errors
    if not args.dry_run:
        save_state(STATE_FILE, state)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
