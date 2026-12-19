#!/usr/bin/env python3
"""
Compute 4-stage Market Cycle (Accumulation, Markup, Distribution, Markdown),
RSI(14), Relative Strength percentile (1-99), 20-day Relative Volume, breakout
flags, support/resistance levels, and 20-point normalized price shapes from
data/market.db, then export docs/data/stocks.json for TrendPilot.

Usage:
  python scripts/compute_markup.py
  python scripts/compute_markup.py --min-turnover-cr 0.5 --max-stocks 1500
"""

import argparse
import io
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests

DB_PATH = Path("data/market.db")
OUT_PATH = Path("docs/data/stocks.json")

NSE_INDEX_CSVS = [
    "https://www.niftyindices.com/IndexConstituent/ind_niftytotalmarket_list.csv",
    "https://archives.nseindia.com/content/indices/ind_nifty500list.csv",
    "https://www.niftyindices.com/IndexConstituent/ind_niftymicrocap250_list.csv",
]

SECTOR_NORMALIZE = {
    "financial services": "Financial Services",
    "information technology": "Information Technology",
    "healthcare": "Healthcare",
    "capital goods": "Capital Goods",
    "automobile and auto components": "Automobile & Auto",
    "fast moving consumer goods": "FMCG",
    "chemicals": "Chemicals",
    "oil gas & consumable fuels": "Oil, Gas & Energy",
    "oil, gas & consumable fuels": "Oil, Gas & Energy",
    "metals & mining": "Metals & Mining",
    "construction": "Construction & Infra",
    "construction materials": "Construction & Infra",
    "consumer durables": "Consumer Durables",
    "consumer services": "Consumer Services",
    "power": "Power & Utilities",
    "utilities": "Power & Utilities",
    "realty": "Realty",
    "telecommunication": "Telecommunication",
    "textiles": "Textiles",
    "media entertainment & publication": "Media & Entertainment",
    "media, entertainment & publication": "Media & Entertainment",
    "services": "Services & Logistics",
    "forest materials": "Forest & Paper",
    "diversified": "Diversified",
}

KEYWORD_SECTOR_RULES = [
    ("Financial Services", r"\b(BANK|FINANCE|FINANCIAL|FINSERV|FINCORP|CAPITAL|SECURIT|INVEST|INSUR|HOUSING FIN|CREDIT|MUTUAL|ASSET MGMT|AMC|BROKING|LEASING|MICROFIN|HOLDINGS?|WEALTH|STOCK|MORTGAGE|CHIT|NBFC|FACTORS?)\b"),
    ("Healthcare", r"\b(PHARMA|HEALTH|HOSP|MEDICA|MEDIC|LABS?|LABORATOR|BIOTECH|BIOSCI|LIFE SCI|DIAGNOSTIC|DRUG|CLINIC|REMED|SURGIC|FORMULAT|THERAPEUT|DENTAL|AYURVED)\b"),
    ("Information Technology", r"\b(TECH|TECHNOLOG|SOFT|SOFTWARE|INFOTECH|INFOSYS|SYSTEMS?|DIGITAL|CYBER|CLOUD|DATA|ANALYTICS|IT SOL|COMPUT|SEMICONDUCT|NETWORKS?|E-COMM|ONLINE|INTERNET|AI |SAAS|SOLUTIONS)\b"),
    ("Automobile & Auto", r"\b(AUTO|AUTOMOT|MOTOR|MOTORS|TYRE|TIRE|FORG|GEARS?|AXLE|BRAKE|CLUTCH|TRANSMISSION|TRACTOR|SCOOTER|BIKE|VEHICLE|MOBILITY|EV |CAR |COMPONENTS?)\b"),
    ("Chemicals", r"\b(CHEM|CHEMICAL|FERTILIZ|AGROCHEM|PESTICID|DYESTUFF|DYES|PIGMENT|POLYMER|PLASTIC|RESIN|PETROCHEM|ACID|ALKALI|SODA|FLUORO|NITRO|PHOSPH|CHLOR|SOLVENT|ADHESIVE|COATING|PAINT)\b"),
    ("Metals & Mining", r"\b(STEEL|METAL|METALS|ALUMIN|COPPER|ZINC|IRON|ALLOY|FERRO|MINING|MINERAL|COAL|SMELT|FOUNDR|CASTING|TUBE|WIRE|FORGING|REFRACTOR|ORE|GOLD|SILVER|DIAMOND|JEWEL)\b"),
    ("Power & Utilities", r"\b(POWER|ENERGY|SOLAR|WIND|HYDRO|THERMAL|ELECTRIC|GRID|RENEWABLE|UTILITY|WATER|WASTE|ENVIRO|GREEN ENERGY|BIOENERGY)\b"),
    ("Oil, Gas & Energy", r"\b(OIL|GAS|PETROL|REFINER|LUBRIC|FUEL|PIPELINE|LNG|CNG|DRILLING|OFFSHORE)\b"),
    ("Construction & Infra", r"\b(INFRA|CONSTR|BUILD|CEMENT|CONCRETE|ROAD|HIGHWAY|BRIDGE|RAIL|METRO|EPC|PROJECT|CONTRACT|DREDG|CIVIL|CERAMIC|TILE|SANITARY|GRANITE|MARBLE|GLASS|PLYWOOD|LAMINATE)\b"),
    ("Realty", r"\b(REALTY|REAL ESTATE|ESTATE|PROPERT|DEVELOPER|LAND|TOWNSHIP|HOUSING|RESIDENC|BUILDTECH|URBAN|HOMES)\b"),
    ("Capital Goods", r"\b(ENGIN|ENGINEER|MACHIN|INDUSTR|DEFENCE|DEFENSE|AERO|ELECTRON|ELECTRICAL|SWITCHGEAR|TRANSFORMER|CABLE|PUMP|VALVE|TURBINE|COMPRESSOR|BEARING|TOOL|ROBOT|AUTOMAT|INSTRUMENT|EQUIP|HEAVY|SHIPYARD|WAGON)\b"),
    ("FMCG", r"\b(FOOD|FOODS|SUGAR|TEA|COFFEE|DAIRY|MILK|BEVERAG|BREW|DISTILL|LIQUOR|SPIRIT|FLOUR|RICE|AGRO|SEED|SPICE|EDIBLE|CONSUMER|PERSONAL CARE|COSMETIC|SOAP|DETERGENT|TOBACCO|SNACK|BAKERY|NUTRIT|FEED|POULTRY|AQUA|MARINE|SHRIMP)\b"),
    ("Textiles", r"\b(TEXTIL|SPINNING|SPINTEX|WEAV|GARMENT|APPAREL|COTTON|YARN|SILK|WOOL|DENIM|FABRIC|KNIT|FASHION|CLOTH|LOOM|SYNTHET|FIBRE|FIBER|THREAD|JUTE|CARPET)\b"),
    ("Consumer Durables", r"\b(APPLIANC|FURNITUR|LIGHTING|FAN|COOLER|AC |FOOTWEAR|SHOE|WATCH|LUGGAGE|KITCHEN|HOME|DECOR|MATTRESS|CYCLE|TOY|OPTICAL|EYEWEAR|ELECTRONICS)\b"),
    ("Consumer Services", r"\b(HOTEL|RESORT|HOSPITALIT|TOUR|TRAVEL|RESTAURANT|CAFE|QSR|RETAIL|MART|SUPERMARKET|MALL|EDUCATION|SCHOOL|UNIVERSITY|EDTECH|EVENT|LEISURE|CLUB|AMUSEMENT|PARK)\b"),
    ("Services & Logistics", r"\b(LOGIST|SHIPPING|SHIP|TRANS|TRANSPORT|CARGO|FREIGHT|COURIER|EXPRESS|PORT|AVIATION|AIRLINE|AIRPORT|WAREHOUS|SUPPLY CHAIN|STAFFING|HR |SECURITY SERV|FACILITY|CONSULT|BPO|TRADING|EXPORT|IMPORT|MERCANTILE|ENTERPRISE)\b"),
    ("Telecommunication", r"\b(TELECOM|COMMUN|BROADBAND|FIBER|TOWER|WIRELESS|MOBILE|SATELLITE)\b"),
    ("Media & Entertainment", r"\b(MEDIA|ENTERTAIN|FILM|STUDIO|CINEMA|MULTIPLEX|TV |TELEVISION|BROADCAST|NEWS|PRINT|PUBLISH|ADVERTIS|MUSIC|GAMING|RADIO)\b"),
    ("Forest & Paper", r"\b(PAPER|PULP|PACKAG|CARTON|BOX|TIMBER|WOOD|FOREST|RUBBER|STATIONERY)\b"),
]


def fetch_nse_sector_maps() -> tuple[dict[str, str], dict[str, str]]:
    """Fetch official NSE index constituent CSVs to map ISIN and Symbol -> Sector."""
    isin_map: dict[str, str] = {}
    sym_map: dict[str, str] = {}
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
        ),
        "Accept": "text/csv,text/plain,*/*",
    }
    session = requests.Session()
    for url in NSE_INDEX_CSVS:
        try:
            resp = session.get(url, headers=headers, timeout=15)
            if resp.status_code != 200 or not resp.text.strip():
                continue
            cdf = pd.read_csv(io.StringIO(resp.text))
            cdf.columns = [c.strip() for c in cdf.columns]
            if "Industry" not in cdf.columns:
                continue
            for _, row in cdf.iterrows():
                raw_ind = str(row.get("Industry", "")).strip()
                if not raw_ind or raw_ind.lower() == "nan":
                    continue
                norm = SECTOR_NORMALIZE.get(raw_ind.lower(), raw_ind)
                isin_val = str(row.get("ISIN Code", "")).strip().upper()
                sym_val = str(row.get("Symbol", "")).strip().upper()
                if isin_val and isin_val != "NAN" and isin_val not in isin_map:
                    isin_map[isin_val] = norm
                if sym_val and sym_val != "NAN" and sym_val not in sym_map:
                    sym_map[sym_val] = norm
        except Exception as exc:
            print(f"[WARN] Could not fetch sector CSV {url}: {exc}")
    print(f"[OK] Loaded official NSE sector mappings: {len(isin_map)} ISINs, {len(sym_map)} symbols")
    return isin_map, sym_map


def infer_sector(isin: str, symbol: str, name: str, isin_map: dict[str, str], sym_map: dict[str, str]) -> str:
    if isin in isin_map:
        return isin_map[isin]
    if symbol in sym_map:
        return sym_map[symbol]
    upper_name = f" {name.upper()} {symbol.upper()} "
    for sector_name, pattern in KEYWORD_SECTOR_RULES:
        if re.search(pattern, upper_name):
            return sector_name
    return "Diversified"


def compute_rsi(close: pd.Series, period: int = 14) -> float:
    if len(close) < period + 1:
        return 50.0
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean().iloc[-1]
    avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean().iloc[-1]
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(float(100.0 - (100.0 / (1.0 + rs))), 1)


def classify_stage(close: float, dma50: float, dma50_prev: float, dma150: float, dma200: float) -> str:
    """Weinstein-inspired 4-stage market-cycle classifier."""
    slope_up = dma50 > dma50_prev
    above_50 = close > dma50
    above_150 = close > dma150
    above_200 = close > dma200

    if above_50 and above_150 and above_200 and slope_up and dma50 >= dma150 * 0.99:
        return "Markup"
    if (not above_50) and (not above_150) and (not slope_up) and close < dma200:
        return "Markdown"
    if above_200 and (not above_50 or not slope_up):
        return "Distribution"
    return "Accumulation"


def compute_technical_trend(
    dates: pd.Series,
    closes: pd.Series,
    rsi: float,
    dma50_pct: float,
) -> dict:
    """Compute Moneycontrol-style Technical Trend (Uptrend/Downtrend, Bullish/Turning Bullish,
    trend change date & price, and performance since trend change) via 20-EMA vs 50-SMA crossover."""
    ema20 = closes.ewm(span=20, adjust=False).mean()
    sma50 = closes.rolling(50, min_periods=15).mean()

    valid_mask = sma50.notna()
    if valid_mask.sum() < 2:
        first_dt = str(dates.iloc[0])
        first_px = float(closes.iloc[0])
        curr_px = float(closes.iloc[-1])
        perf = ((curr_px - first_px) / first_px) * 100.0 if first_px > 0 else 0.0
        is_up = curr_px >= first_px
        return {
            "trend": "Uptrend" if is_up else "Downtrend",
            "trendSub": "Bullish" if is_up else "Bearish",
            "trendStrength": "Bullish" if is_up else "Bearish",
            "trendChangeDate": first_dt,
            "trendChangePrice": round(first_px, 2),
            "trendPerfPct": round(perf, 2),
            "trendDays": int(len(closes)),
        }

    is_up_series = (ema20 >= sma50).loc[valid_mask].to_numpy()
    valid_dates = dates.loc[valid_mask].astype(str).to_numpy()
    valid_closes = closes.loc[valid_mask].to_numpy(dtype=float)

    current_up = bool(is_up_series[-1])
    # Walk backwards to find the most recent flip into the current trend
    flip_idx = 0
    for i in range(len(is_up_series) - 1, 0, -1):
        if is_up_series[i] != is_up_series[i - 1]:
            flip_idx = i
            break

    change_date = str(valid_dates[flip_idx])
    change_price = float(valid_closes[flip_idx])
    curr_price = float(valid_closes[-1])
    perf_pct = ((curr_price - change_price) / change_price) * 100.0 if change_price > 0 else 0.0
    trend_days = int(len(is_up_series) - flip_idx)
    is_turning = trend_days <= 10

    if current_up:
        trend = "Uptrend"
        trend_sub = "Turning Bullish" if is_turning else "Bullish"
        very_strong = (dma50_pct >= 3.0 and rsi >= 55.0) or perf_pct >= 12.0
        trend_strength = "Very Bullish" if very_strong else "Bullish"
    else:
        trend = "Downtrend"
        trend_sub = "Turning Bearish" if is_turning else "Bearish"
        very_weak = (dma50_pct <= -3.0 and rsi <= 45.0) or perf_pct <= -12.0
        trend_strength = "Very Bearish" if very_weak else "Bearish"

    return {
        "trend": trend,
        "trendSub": trend_sub,
        "trendStrength": trend_strength,
        "trendChangeDate": change_date,
        "trendChangePrice": round(change_price, 2),
        "trendPerfPct": round(perf_pct, 2),
        "trendDays": trend_days,
    }


def resample_shape_20(closes: np.ndarray) -> list[int]:
    """Normalize recent close series to 20 points scaled between 15 and 95 for Draw to Scan."""
    if len(closes) == 0:
        return [50] * 20
    if len(closes) == 1:
        return [50] * 20
    x_old = np.linspace(0, 1, len(closes))
    x_new = np.linspace(0, 1, 20)
    interp = np.interp(x_new, x_old, closes)
    lo, hi = float(np.min(interp)), float(np.max(interp))
    span = max(hi - lo, 1e-6)
    scaled = 15.0 + ((interp - lo) / span) * 80.0
    return [int(round(v)) for v in scaled]


def detect_pattern(stage: str, breakout: bool, rel_vol: float, dma50_pct: float, near_52w: bool) -> tuple[str, str, str]:
    if breakout and rel_vol >= 1.5 and near_52w:
        return (
            "52W High Breakout",
            "Clearing multi-week resistance near 52-week highs backed by expanding volume.",
            "Strong · 88/100",
        )
    if breakout:
        return (
            "Range Breakout",
            "Breaking above recent 20-day resistance with constructive follow-through.",
            "Solid · 82/100",
        )
    if stage == "Markup" and 0 <= dma50_pct <= 8:
        return (
            "Ascending Base",
            "Holding tightly above a rising 50-day average with controlled pullbacks.",
            "Strong · 84/100",
        )
    if stage == "Accumulation":
        return (
            "Base Building",
            "Sideways consolidation near long-term support as overhead supply dries up.",
            "Developing · 72/100",
        )
    if stage == "Distribution":
        return (
            "Momentum Fade",
            "Extended prior advance losing momentum near the 50-day average.",
            "Caution · 45/100",
        )
    return (
        "Lower-High Downtrend",
        "Trading below declining moving averages with persistent overhead supply.",
        "Weak · 30/100",
    )


def build_ai_summary(stage: str, ticker: str, support: float, resistance: float, rel_vol: float, rsi: float) -> tuple[str, str]:
    if stage == "Markup":
        return (
            f"Constructive Markup uptrend in {ticker}",
            f"Trading above rising 50-day and 200-day averages with RSI at {rsi} and {rel_vol:.1f}× relative volume. Key support sits near ₹{support:,.0f} with breakout resistance around ₹{resistance:,.0f}.",
        )
    if stage == "Accumulation":
        return (
            f"Early Accumulation base forming in {ticker}",
            f"Price is stabilizing near ₹{support:,.0f} support. Watch for a volume-backed close above ₹{resistance:,.0f} to confirm a transition into Stage 2 Markup.",
        )
    if stage == "Distribution":
        return (
            f"Momentum slowing in {ticker} after prior advance",
            f"Rallies are meeting supply below ₹{resistance:,.0f} while short-term trend flattens. Tight risk management near ₹{support:,.0f} is warranted.",
        )
    return (
        f"Stage 4 Markdown trend in {ticker}",
        f"Trading beneath declining moving averages with RSI at {rsi}. Avoid long swing entries until a fresh base forms above ₹{resistance:,.0f}.",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Compute Markup stages and export docs/data/stocks.json.")
    parser.add_argument("--db", type=Path, default=DB_PATH, help="SQLite DB path")
    parser.add_argument("--out", type=Path, default=OUT_PATH, help="Output JSON path")
    parser.add_argument("--min-days", type=int, default=20, help="Minimum trading days required per stock")
    parser.add_argument("--min-turnover-cr", type=float, default=0.25, help="Minimum 20D avg daily turnover in ₹ Cr (0 to include all illiquid stocks)")
    parser.add_argument("--max-stocks", type=int, default=2500, help="Max stocks to include in frontend JSON (sorted by RS)")
    args = parser.parse_args()

    conn = sqlite3.connect(args.db)
    df = pd.read_sql_query(
        """
        SELECT trade_date, isin, exchange, symbol, name, open, high, low, close, prev_close, volume, turnover
        FROM eod_prices
        ORDER BY isin, trade_date
        """,
        conn,
    )
    conn.close()

    if df.empty:
        raise SystemExit("No EOD data found in database. Run fetch_bhavcopy.py first.")

    latest_date = str(df["trade_date"].max())
    isin_sector_map, sym_sector_map = fetch_nse_sector_maps()
    records = []

    for isin, grp in df.groupby("isin", sort=False):
        if len(grp) < args.min_days:
            continue
        last = grp.iloc[-1]
        if str(last["trade_date"]) != latest_date:
            continue

        avg_turnover_cr = float(grp["turnover"].tail(20).mean()) / 1e7
        if avg_turnover_cr < args.min_turnover_cr:
            continue

        closes = grp["close"].astype(float)
        highs = grp["high"].astype(float)
        lows = grp["low"].astype(float)
        vols = grp["volume"].astype(float)

        close_val = float(closes.iloc[-1])
        prev_close = float(last["prev_close"]) if pd.notna(last["prev_close"]) and float(last["prev_close"]) > 0 else float(closes.iloc[-2])
        change_pct = ((close_val - prev_close) / prev_close) * 100.0 if prev_close > 0 else 0.0

        dma50 = float(closes.tail(50).mean())
        dma50_prev = float(closes.iloc[:-5].tail(50).mean()) if len(closes) > 10 else dma50
        dma150 = float(closes.tail(150).mean())
        dma200 = float(closes.tail(200).mean())
        dma50_pct = ((close_val - dma50) / dma50) * 100.0 if dma50 > 0 else 0.0

        avg_vol20 = float(vols.iloc[:-1].tail(20).mean()) if len(vols) > 5 else float(vols.mean())
        rel_vol = float(vols.iloc[-1] / avg_vol20) if avg_vol20 > 0 else 1.0

        rsi = compute_rsi(closes, 14)

        # Weighted 6-month / 3-month return for cross-sectional Relative Strength rank
        ret_3m = (close_val / float(closes.iloc[max(0, len(closes) - 63)]) - 1.0) * 100.0
        ret_6m = (close_val / float(closes.iloc[max(0, len(closes) - 126)]) - 1.0) * 100.0
        raw_rs = 0.6 * ret_3m + 0.4 * ret_6m

        high_52w = float(highs.tail(252).max())
        near_52w = close_val >= high_52w * 0.92

        prev_20_high = float(highs.iloc[:-1].tail(20).max()) if len(highs) > 2 else close_val
        support = round(float(lows.tail(20).min()), 2)
        resistance = round(max(prev_20_high, close_val * 1.01), 2)
        breakout = bool(close_val > prev_20_high and rel_vol >= 1.3)

        stage = classify_stage(close_val, dma50, dma50_prev, dma150, dma200)
        trend_info = compute_technical_trend(grp["trade_date"], closes, rsi, dma50_pct)
        pattern, pattern_detail, pattern_score = detect_pattern(stage, breakout, rel_vol, dma50_pct, near_52w)
        ai_headline, ai_summary = build_ai_summary(stage, str(last["symbol"]), support, resistance, rel_vol, rsi)
        sector_name = infer_sector(str(isin), str(last["symbol"]), str(last["name"]), isin_sector_map, sym_sector_map)

        records.append(
            {
                "id": str(last["symbol"]),
                "isin": str(isin),
                "exchange": str(last["exchange"]),
                "ticker": str(last["symbol"]),
                "name": str(last["name"]),
                "sector": sector_name,
                "stage": stage,
                **trend_info,
                "price": round(close_val, 2),
                "changePct": round(change_pct, 2),
                "rawRs": raw_rs,
                "rsi": round(rsi),
                "relVol": round(rel_vol, 2),
                "dma50Pct": round(dma50_pct, 2),
                "near52W": near_52w,
                "breakout": breakout,
                "support": support,
                "resistance": resistance,
                "pattern": pattern,
                "patternDetail": pattern_detail,
                "patternScore": pattern_score,
                "aiHeadline": ai_headline,
                "aiSummary": ai_summary,
                "shape": resample_shape_20(closes.tail(60).to_numpy()),
            }
        )

    if not records:
        raise SystemExit("No stocks met minimum history/turnover filters.")

    # Convert rawRs into 1-99 percentile Relative Strength rating
    out_df = pd.DataFrame(records)
    out_df["rs"] = (out_df["rawRs"].rank(pct=True) * 98 + 1).round().astype(int)
    out_df = out_df.drop(columns=["rawRs"]).sort_values(by=["rs", "relVol"], ascending=[False, False]).head(args.max_stocks)

    stage_counts = out_df["stage"].value_counts().to_dict()
    trend_counts = out_df["trendSub"].value_counts().to_dict()

    # Compute live sector breadth (% of stocks above 50-DMA per sector)
    sector_breadth = []
    for sec_name, sec_grp in out_df.groupby("sector"):
        cnt = int(len(sec_grp))
        if cnt < 5:
            continue
        above50_pct = int(round((sec_grp["dma50Pct"] > 0).mean() * 100))
        markup_cnt = int((sec_grp["stage"] == "Markup").sum())
        sector_breadth.append(
            {
                "name": str(sec_name),
                "count": cnt,
                "pct": above50_pct,
                "markupCount": markup_cnt,
            }
        )
    sector_breadth.sort(key=lambda x: (-x["pct"], -x["count"]))

    payload = {
        "asOfDate": latest_date,
        "generatedAtUtc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "totalTracked": int(len(out_df)),
        "stageCounts": stage_counts,
        "trendCounts": trend_counts,
        "sectorBreadth": sector_breadth,
        "stocks": out_df.to_dict(orient="records"),
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"[OK] Exported {len(out_df)} NSE/BSE stocks (as of {latest_date}) -> {args.out}")
    print(f"     Stage breakdown: {stage_counts}")
    print(f"     Trend breakdown: {trend_counts}")
    print(f"     Sectors ({len(sector_breadth)}): {[(s['name'], s['count']) for s in sector_breadth[:8]]}")


if __name__ == "__main__":
    main()
