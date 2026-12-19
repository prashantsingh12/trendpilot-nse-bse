# TrendPilot — Automated NSE & BSE EOD Bhavcopy Pipeline

Fully automated, zero-API-cost end-of-day (EOD) pipeline that downloads official **NSE** and **BSE UDiFF CM Bhavcopy** files every trading day, deduplicates dual-listed stocks by `ISIN` (keeping NSE primary + all BSE-exclusive equities), computes 4-stage **Markup** classifications, Relative Strength (RS), RSI(14), relative volume, breakouts, and 20-point price shapes, and publishes `docs/data/stocks.json` directly to **GitHub Pages** for the TrendPilot frontend.

## Architecture

1. **`scripts/fetch_bhavcopy.py`** — Downloads official NSE UDiFF `.csv.zip` and BSE UDiFF `.CSV` cash-market Bhavcopy files, filters regular equity shares (`ISIN` matching `INE....01...`), merges NSE + BSE-exclusive stocks by `ISIN`, and stores daily OHLCV rows in SQLite (`data/market.db`).
2. **`scripts/compute_markup.py`** — Computes 20/50/150/200-DMA, 50-DMA slope, 14-day Wilder RSI, 6-month Relative Strength percentile (1–99), 20-day relative volume, breakout signals, support/resistance zones, 4-stage Market Cycle (`Accumulation`, `Markup`, `Distribution`, `Markdown`), and exports `docs/data/stocks.json`.
3. **`.github/workflows/daily_eod_pipeline.yml`** — Runs automatically Mon–Fri at **18:45 IST** (`15 13 * * 1-5` UTC) and supports manual backfill runs via GitHub Actions UI.
4. **`docs/index.html`** — The TrendPilot web app configured to auto-load `./data/stocks.json` on GitHub Pages (with automatic fallback to the built-in sample dataset if opened offline).

## Quick Setup (5 Minutes)

### 1. Create a GitHub Repository & Push
```bash
git init
git add .
git commit -m "Initial TrendPilot NSE/BSE Bhavcopy pipeline"
git branch -M main
git remote add origin https://github.com/<your-username>/<your-repo>.git
git push -u origin main
```

### 2. Enable GitHub Pages
1. Go to **Settings → Pages** in your GitHub repository.
2. Under **Build and deployment**, set **Source** to `Deploy from a branch`.
3. Choose branch `main` and folder `/docs`, then click **Save**.

### 3. Run Initial Historical Backfill (260 Calendar Days ≈ ~180 Trading Days)
To compute accurate 50-DMA, 150-DMA, and 6-month Relative Strength, seed history once:
- **Via GitHub Actions UI:** Go to **Actions → Daily NSE/BSE EOD Pipeline → Run workflow**, set `backfill_days` to `260`, and run.
- **Or locally:**
  ```bash
  pip install -r requirements.txt
  python scripts/fetch_bhavcopy.py --days 260
  python scripts/compute_markup.py
  ```

After the backfill finishes, the scheduled GitHub Action updates `data/market.db` and `docs/data/stocks.json` automatically every weekday evening after market close.

## Notes on Exchange Data & Limits
- **Holidays & weekends** are skipped automatically when exchanges return HTTP 404.
- **Corporate actions (splits/bonuses):** Raw Bhavcopy prices are unadjusted. For production-grade swing screening across splits, you can layer NSE corporate-action adjustments or re-seed affected symbols.
- **Data rights:** NSE and BSE Bhavcopy files are for personal analytical/educational research; review exchange redistribution terms before publishing publicly.
