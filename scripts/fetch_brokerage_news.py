#!/usr/bin/env python3
"""
Fetch latest Indian equity brokerage reports, target prices, and analyst calls
from public RSS feeds (Moneycontrol Brokerage Reports, Economic Times Recos,
and Google News India brokerage queries), match against NSE/BSE stocks in
docs/data/stocks.json, and export docs/data/brokerage_news.json.

Usage:
  python scripts/fetch_brokerage_news.py
"""

import email.utils
import html
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import requests

STOCKS_PATH = Path("docs/data/stocks.json")
OUT_PATH = Path("docs/data/brokerage_news.json")

RSS_FEEDS = [
    ("Moneycontrol", "https://www.moneycontrol.com/rss/brokeragereports.xml", False),
    ("Economic Times", "https://economictimes.indiatimes.com/markets/stocks/recos/rssfeeds/3053611.cms", False),
    ("Economic Times", "https://economictimes.indiatimes.com/markets/stocks/news/rssfeeds/2146842.cms", True),
    ("Livemint", "https://www.livemint.com/rss/markets", True),
    ("Business Standard", "https://www.business-standard.com/rss/markets-106.rss", True),
    (
        "Google News",
        "https://news.google.com/rss/search?q=brokerage+target+price+buy+sell+NSE+India&hl=en-IN&gl=IN&ceid=IN:en",
        False,
    ),
    (
        "Google News",
        "https://news.google.com/rss/search?q=(Motilal+Oswal+OR+ICICI+Direct+OR+Jefferies+OR+Nomura+OR+Nuvama+OR+Morgan+Stanley+OR+Goldman+Sachs)+target+price+India&hl=en-IN&gl=IN&ceid=IN:en",
        False,
    ),
]

BROKERAGE_KEYWORD_RE = re.compile(
    r"\b(target\s+price|brokerage|buy\s+rating|sell\s+rating|initiates?\s+coverage|upgrades?|downgrades?|overweight|underweight|outperform|motilal\s+oswal|icici\s+direct|hdfc\s+securities|jefferies|nomura|nuvama|emkay|kotak|morgan\s+stanley|goldman\s+sachs|clsa|citi|hsbc|jpmorgan|jm\s+financial|anand\s+rathi|prabhudas|axis\s+securities|elara|sharekhan|upside|recos?)\b",
    flags=re.IGNORECASE,
)

BROKERS = [
    ("Motilal Oswal", r"\bmotilal\s+oswal\b"),
    ("ICICI Direct", r"\bicici\s*(?:direct|securities)\b"),
    ("HDFC Securities", r"\bhdfc\s+securities\b"),
    ("Axis Securities", r"\baxis\s+(?:securities|direct|capital)\b"),
    ("Kotak Securities", r"\bkotak\s*(?:securities|institutional)?\b"),
    ("Nuvama", r"\bnuvama\b"),
    ("Emkay Global", r"\bemkay\b"),
    ("JM Financial", r"\bjm\s+financial\b"),
    ("Prabhudas Lilladher", r"\b(?:prabhudas\s+lilladher|pl\s+capital)\b"),
    ("Anand Rathi", r"\banand\s+rathi\b"),
    ("Sharekhan", r"\bsharekhan\b"),
    ("Geojit", r"\bgeojit\b"),
    ("Yes Securities", r"\byes\s+securities\b"),
    ("Elara Capital", r"\belara\b"),
    ("Choice Broking", r"\bchoice\s+(?:broking|equity|institutional)\b"),
    ("Systematix", r"\bsystematix\b"),
    ("Ventura", r"\bventura\b"),
    ("IIFL Securities", r"\biifl\b"),
    ("Antique", r"\bantique\b"),
    ("Nirmal Bang", r"\bnirmal\s+bang\b"),
    ("KRChoksey", r"\bkr\s*choksey\b"),
    ("Jefferies", r"\bjefferies\b"),
    ("Nomura", r"\bnomura\b"),
    ("Morgan Stanley", r"\bmorgan\s+stanley\b"),
    ("Goldman Sachs", r"\bgoldman\s+sachs\b"),
    ("CLSA", r"\bclsa\b"),
    ("Bernstein", r"\bbernstein\b"),
    ("UBS", r"\bubs\b"),
    ("Citi", r"\bciti(?:group)?\b"),
    ("HSBC", r"\bhsbc\b"),
    ("Macquarie", r"\bmacquarie\b"),
    ("JPMorgan", r"\bjp\s*morgan\b"),
    ("BofA Securities", r"\b(?:bofa|bank\s+of\s+america)\b"),
    ("Investec", r"\binvestec\b"),
    ("DAM Capital", r"\bdam\s+capital\b"),
    ("SBI Securities", r"\bsbi\s+securities\b"),
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "application/rss+xml,application/xml,text/xml,*/*",
}


def strip_html(text: str) -> str:
    cleaned = re.sub(r"<[^>]+>", " ", text or "")
    cleaned = html.unescape(cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def detect_broker(text: str) -> str:
    for name, pat in BROKERS:
        if re.search(pat, text, flags=re.IGNORECASE):
            return name
    return "Brokerage Research"


def detect_rating(text: str) -> str:
    low = text.lower()
    if re.search(r"\b(strong\s+buy|buy|outperform|overweight|add)\b", low):
        return "Buy"
    if re.search(r"\b(sell|reduce|underperform|underweight|avoid)\b", low):
        return "Sell"
    if re.search(r"\b(accumulate|hold|neutral|equalweight|equal-weight)\b", low):
        return "Hold"
    return "Report"


def extract_target_price(text: str) -> str | None:
    # Matches patterns like "target of Rs 1,450", "target price ₹2,100", "TP Rs 850", "Rs 1,200 target"
    patterns = [
        r"(?:target(?:\s+price)?|tp)\s*(?:of|at|to|:|-|price)?\s*(?:rs\.?|inr|₹)\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
        r"(?:rs\.?|inr|₹)\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(?:target|tp)\b",
    ]
    for pat in patterns:
        m = re.search(pat, text, flags=re.IGNORECASE)
        if m:
            raw = m.group(1).replace(",", "")
            try:
                val = float(raw)
                if 1 <= val <= 200000:
                    return f"₹{val:,.0f}" if val >= 100 else f"₹{val:,.2f}"
            except ValueError:
                pass
    return None


def parse_pubdate(raw: str) -> tuple[str, float]:
    if not raw:
        now = datetime.now(timezone.utc)
        return now.strftime("%Y-%m-%dT%H:%M:%SZ"), now.timestamp()
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt_utc = dt.astimezone(timezone.utc)
        return dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), dt_utc.timestamp()
    except Exception:
        now = datetime.now(timezone.utc)
        return now.strftime("%Y-%m-%dT%H:%M:%SZ"), now.timestamp()


def load_stock_matcher() -> tuple[dict[str, str], list[tuple[str, str]]]:
    """Load ticker and normalized company name lookup from docs/data/stocks.json."""
    ticker_set: dict[str, str] = {}
    name_pairs: list[tuple[str, str]] = []
    if not STOCKS_PATH.exists():
        return ticker_set, name_pairs
    try:
        payload = json.loads(STOCKS_PATH.read_text(encoding="utf-8"))
        stocks = payload.get("stocks", [])
        # Prefer more liquid stocks first
        stocks = sorted(stocks, key=lambda s: float(s.get("avgTurnoverCr") or 0), reverse=True)
        for s in stocks:
            ticker = str(s.get("ticker", "")).strip().upper()
            name = str(s.get("name", "")).strip()
            if not ticker:
                continue
            if len(ticker) >= 3:
                ticker_set[ticker] = ticker
            short_name = re.sub(
                r"\b(LIMITED|LTD\.?|INDIA|INDUSTRIES|CORP\.?|CORPORATION|PVT\.?|PRIVATE|ENTERPRISES|SOLUTIONS|SERVICES)\b",
                "",
                name,
                flags=re.IGNORECASE,
            )
            short_name = re.sub(r"[^A-Za-z0-9\s&]", " ", short_name)
            short_name = re.sub(r"\s+", " ", short_name).strip()
            if len(short_name) >= 4:
                name_pairs.append((short_name.lower(), ticker))
    except Exception as exc:
        print(f"[WARN] Could not load stocks.json for ticker matching: {exc}")
    return ticker_set, name_pairs[:1800]


STOP_TICKERS = {
    "BUY", "SELL", "HOLD", "ADD", "NEW", "TOP", "MAX", "ALL", "THE", "FOR", "AND",
    "WITH", "FROM", "INDIA", "SHARE", "STOCK", "BANK", "POWER", "GOLD", "OIL",
    "GAS", "AUTO", "TECH", "NEWS", "MORE", "HERE", "OVER", "HIGH", "LOW", "OUT",
    "SET", "GET", "YES", "ONE", "TWO", "KEY", "BIG", "NOW", "MAY", "CAN", "ARE",
    "HAS", "ITS", "WHY", "HOW", "WHO", "WHAT", "NEAR", "NEXT", "POST", "CALL",
    "RATE", "GAIN", "LOSS", "RISE", "FALL", "UP", "DOWN", "TARGET", "PRICE",
}


def match_ticker(headline: str, ticker_set: dict[str, str], name_pairs: list[tuple[str, str]]) -> str | None:
    # 1. Exact uppercase ticker token match
    for tok in re.findall(r"\b[A-Z]{3,12}\b", headline):
        if tok in STOP_TICKERS:
            continue
        if tok in ticker_set:
            return tok
    # 2. Company name substring match (liquid stocks ordered first)
    low = f" {headline.lower()} "
    for cname, ticker in name_pairs:
        if f" {cname} " in low:
            return ticker
    return None


def main() -> None:
    ticker_set, name_pairs = load_stock_matcher()
    session = requests.Session()
    items: list[dict] = []
    seen_titles: set[str] = set()

    for default_source, url, require_kw in RSS_FEEDS:
        try:
            resp = session.get(url, headers=HEADERS, timeout=18)
            if resp.status_code != 200 or not resp.content:
                print(f"[WARN] Feed {default_source} returned HTTP {resp.status_code}")
                continue
            root = ET.fromstring(resp.content)
            channel_items = root.findall(".//item")
            added = 0
            for node in channel_items[:40]:
                raw_title = strip_html(node.findtext("title") or "")
                link = (node.findtext("link") or "").strip()
                desc = strip_html(node.findtext("description") or "")
                pub_raw = (node.findtext("pubDate") or "").strip()
                source_el = node.find("source")
                source_name = strip_html(source_el.text) if (source_el is not None and source_el.text) else default_source

                # Strip trailing " - SourceName" from Google News titles
                if default_source == "Google News" and " - " in raw_title:
                    parts = raw_title.rsplit(" - ", 1)
                    if len(parts[1]) <= 40:
                        raw_title = parts[0].strip()
                        if not source_name or source_name == "Google News":
                            source_name = parts[1].strip()

                if not raw_title or not link:
                    continue

                combined_text = f"{raw_title} {desc}"
                if require_kw and not BROKERAGE_KEYWORD_RE.search(combined_text):
                    continue

                norm_key = re.sub(r"[^a-z0-9]", "", raw_title.lower())[:70]
                if norm_key in seen_titles:
                    continue
                seen_titles.add(norm_key)

                broker = detect_broker(combined_text)
                rating = detect_rating(combined_text)
                target_price = extract_target_price(combined_text)
                pub_iso, pub_ts = parse_pubdate(pub_raw)
                ticker = match_ticker(raw_title, ticker_set, name_pairs)

                items.append(
                    {
                        "title": raw_title,
                        "url": link,
                        "source": source_name,
                        "broker": broker,
                        "rating": rating,
                        "targetPrice": target_price,
                        "ticker": ticker,
                        "publishedAt": pub_iso,
                        "_ts": pub_ts,
                    }
                )
                added += 1
            print(f"[OK] {default_source}: parsed {added} brokerage items")
        except Exception as exc:
            print(f"[WARN] Failed to parse feed {default_source}: {exc}")

    # Sort newest first; prefer fresh items (last 90 days) when enough exist
    items.sort(key=lambda x: x["_ts"], reverse=True)
    now_ts = datetime.now(timezone.utc).timestamp()
    fresh_items = [it for it in items if (now_ts - it["_ts"]) <= 90 * 86400]
    selected = fresh_items if len(fresh_items) >= 12 else items
    top_items = [{k: v for k, v in it.items() if k != "_ts"} for it in selected[:60]]

    payload = {
        "generatedAtUtc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "latestReportAt": top_items[0]["publishedAt"] if top_items else None,
        "count": len(top_items),
        "reports": top_items,
    }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    print(f"[OK] Exported {len(top_items)} brokerage reports -> {OUT_PATH}")


if __name__ == "__main__":
    main()
