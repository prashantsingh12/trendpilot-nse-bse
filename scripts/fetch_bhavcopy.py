#!/usr/bin/env python3
"""
Download daily NSE & BSE UDiFF Cash Market (CM) Bhavcopy files,
filter regular equity shares, deduplicate by ISIN (preferring NSE and
retaining all BSE-exclusive listed equities), and store OHLCV in SQLite.

Usage:
  python scripts/fetch_bhavcopy.py              # Fetch latest trading day (looks back up to 5 days)
  python scripts/fetch_bhavcopy.py --days 260   # Backfill last 260 calendar days
  python scripts/fetch_bhavcopy.py --date 2026-12-18
"""

import argparse
import io
import sqlite3
import time
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import requests

DB_PATH = Path("data/market.db")
NSE_URL_TMPL = "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{ymd}_F_0000.csv.zip"
BSE_URL_TMPL = "https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_{ymd}_F_0000.CSV"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def init_db(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS eod_prices (
            trade_date TEXT NOT NULL,
            isin TEXT NOT NULL,
            exchange TEXT NOT NULL,
            symbol TEXT NOT NULL,
            name TEXT,
            open REAL NOT NULL,
            high REAL NOT NULL,
            low REAL NOT NULL,
            close REAL NOT NULL,
            prev_close REAL,
            volume INTEGER NOT NULL,
            turnover REAL,
            PRIMARY KEY (trade_date, isin)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_eod_isin_date ON eod_prices (isin, trade_date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_eod_date ON eod_prices (trade_date)")
    conn.commit()


def is_equity_isin(series: pd.Series) -> pd.Series:
    s = series.astype(str).str.strip().str.upper()
    return s.str.startswith("INE") & (s.str.slice(7, 9) == "01")


def normalize_udiff_df(df: pd.DataFrame, exchange: str) -> pd.DataFrame:
    """Normalize NSE or BSE UDiFF CM Bhavcopy DataFrame into a common schema."""
    df.columns = [c.strip() for c in df.columns]
    required = ["TradDt", "ISIN", "TckrSymb", "OpnPric", "HghPric", "LwPric", "ClsPric", "TtlTradgVol"]
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise ValueError(f"{exchange} UDiFF CSV missing columns: {missing}")

    mask = is_equity_isin(df["ISIN"])
    if exchange == "NSE" and "SctySrs" in df.columns:
        mask = mask & df["SctySrs"].astype(str).str.strip().isin(["EQ", "BE", "BZ"])

    sub = df.loc[mask].copy()
    if sub.empty:
        return pd.DataFrame()

    out = pd.DataFrame(
        {
            "trade_date": pd.to_datetime(sub["TradDt"]).dt.strftime("%Y-%m-%d"),
            "isin": sub["ISIN"].astype(str).str.strip().str.upper(),
            "exchange": exchange,
            "symbol": sub["TckrSymb"].astype(str).str.strip().str.upper(),
            "name": sub["FinInstrmNm"].astype(str).str.strip() if "FinInstrmNm" in sub.columns else sub["TckrSymb"].astype(str).str.strip(),
            "open": pd.to_numeric(sub["OpnPric"], errors="coerce"),
            "high": pd.to_numeric(sub["HghPric"], errors="coerce"),
            "low": pd.to_numeric(sub["LwPric"], errors="coerce"),
            "close": pd.to_numeric(sub["ClsPric"], errors="coerce"),
            "prev_close": pd.to_numeric(sub["PrvsClsgPric"], errors="coerce") if "PrvsClsgPric" in sub.columns else None,
            "volume": pd.to_numeric(sub["TtlTradgVol"], errors="coerce").fillna(0).astype(int),
            "turnover": pd.to_numeric(sub["TtlTrfVal"], errors="coerce").fillna(0.0) if "TtlTrfVal" in sub.columns else 0.0,
        }
    )
    out = out.dropna(subset=["open", "high", "low", "close"])
    out = out[out["close"] > 0]
    return out


def fetch_nse_day(session: requests.Session, dt: date) -> pd.DataFrame:
    ymd = dt.strftime("%Y%m%d")
    url = NSE_URL_TMPL.format(ymd=ymd)
    resp = session.get(url, headers={**HEADERS, "Referer": "https://www.nseindia.com/all-reports"}, timeout=25)
    if resp.status_code == 404:
        return pd.DataFrame()
    resp.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not csv_names:
            return pd.DataFrame()
        with zf.open(csv_names[0]) as fh:
            raw = pd.read_csv(fh, low_memory=False)
    return normalize_udiff_df(raw, "NSE")


def fetch_bse_day(session: requests.Session, dt: date) -> pd.DataFrame:
    ymd = dt.strftime("%Y%m%d")
    url = BSE_URL_TMPL.format(ymd=ymd)
    resp = session.get(url, headers={**HEADERS, "Referer": "https://www.bseindia.com/markets/MarketInfo/BhavCopy.aspx"}, timeout=25)
    if resp.status_code == 404:
        return pd.DataFrame()
    resp.raise_for_status()
    raw = pd.read_csv(io.BytesIO(resp.content), low_memory=False)
    return normalize_udiff_df(raw, "BSE")


def merge_exchanges(nse_df: pd.DataFrame, bse_df: pd.DataFrame) -> pd.DataFrame:
    """Prefer NSE rows when an ISIN trades on both exchanges; keep all BSE-exclusive ISINs."""
    if nse_df.empty and bse_df.empty:
        return pd.DataFrame()
    if nse_df.empty:
        return bse_df.drop_duplicates(subset=["trade_date", "isin"])
    if bse_df.empty:
        return nse_df.drop_duplicates(subset=["trade_date", "isin"])

    nse_isins = set(nse_df["isin"])
    bse_only = bse_df[~bse_df["isin"].isin(nse_isins)]
    combined = pd.concat([nse_df, bse_only], ignore_index=True)
    return combined.drop_duplicates(subset=["trade_date", "isin"])


def upsert_rows(conn: sqlite3.Connection, df: pd.DataFrame) -> int:
    if df.empty:
        return 0
    rows = df[
        ["trade_date", "isin", "exchange", "symbol", "name", "open", "high", "low", "close", "prev_close", "volume", "turnover"]
    ].itertuples(index=False, name=None)
    conn.executemany(
        """
        INSERT INTO eod_prices (
            trade_date, isin, exchange, symbol, name,
            open, high, low, close, prev_close, volume, turnover
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(trade_date, isin) DO UPDATE SET
            exchange=excluded.exchange,
            symbol=excluded.symbol,
            name=excluded.name,
            open=excluded.open,
            high=excluded.high,
            low=excluded.low,
            close=excluded.close,
            prev_close=excluded.prev_close,
            volume=excluded.volume,
            turnover=excluded.turnover
        """,
        rows,
    )
    conn.commit()
    return len(df)


def already_loaded(conn: sqlite3.Connection, dt: date) -> bool:
    cur = conn.execute("SELECT 1 FROM eod_prices WHERE trade_date = ? LIMIT 1", (dt.strftime("%Y-%m-%d"),))
    return cur.fetchone() is not None


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch daily NSE & BSE UDiFF Bhavcopy into SQLite.")
    parser.add_argument("--db", type=Path, default=DB_PATH, help="Path to SQLite database")
    parser.add_argument("--days", type=int, default=5, help="Number of past calendar days to check/backfill")
    parser.add_argument("--date", type=str, default=None, help="Specific trade date YYYY-MM-DD")
    parser.add_argument("--skip-bse", action="store_true", help="Fetch NSE only")
    parser.add_argument("--force", action="store_true", help="Re-download dates already in DB")
    args = parser.parse_args()

    args.db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(args.db)
    init_db(conn)

    if args.date:
        target_dates = [datetime.strptime(args.date, "%Y-%m-%d").date()]
    else:
        today = date.today()
        target_dates = [today - timedelta(days=offset) for offset in range(args.days - 1, -1, -1)]

    session = requests.Session()
    loaded_days = 0
    total_rows = 0

    for dt in target_dates:
        if dt.weekday() >= 5:  # Skip Saturday/Sunday
            continue
        if not args.force and already_loaded(conn, dt):
            continue

        nse_df = pd.DataFrame()
        bse_df = pd.DataFrame()
        try:
            nse_df = fetch_nse_day(session, dt)
        except Exception as exc:
            print(f"[WARN] NSE fetch failed for {dt}: {exc}")

        if not args.skip_bse:
            try:
                bse_df = fetch_bse_day(session, dt)
            except Exception as exc:
                print(f"[WARN] BSE fetch failed for {dt}: {exc}")

        merged = merge_exchanges(nse_df, bse_df)
        if not merged.empty:
            count = upsert_rows(conn, merged)
            loaded_days += 1
            total_rows += count
            print(f"[OK] {dt}: stored {count} equities (NSE={len(nse_df)}, BSE-only={count - len(nse_df)})")
            time.sleep(0.4)  # Polite pacing for exchange servers
        else:
            print(f"[SKIP] {dt}: holiday or Bhavcopy not published yet")

    conn.close()
    print(f"Done. Loaded {loaded_days} new trading day(s), {total_rows} total rows into {args.db}.")


if __name__ == "__main__":
    main()
