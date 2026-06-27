# WizzTrip Planner

Local Python tool that scans **Wizz Air** round-trip availability from **Warsaw Chopin (WAW)** across destinations, for date ranges you choose. Results are saved to **Excel** (plus JSON backup).

## What it checks

For each destination from WAW:

- Outbound dates available between your `outbound_from` and `outbound_to`
- Return dates available between your `return_from` and `return_to`
- **Earliest outbound** and **latest return** in those windows (highlighted in Excel)
- Other available dates listed as secondary columns
- Flight departure/arrival times when Wizz Air returns them (best effort)

## Setup

```powershell
cd "c:\_MOJE\_1_MOJE\CS Computer Science\_coding projects\Cursor_projects\WizzTrip_planner"
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
copy config.example.yaml config.yaml
```

Edit `config.yaml` with your travel dates.

For **bookable flight times** (departure + arrival), install Chromium once with `playwright install chromium`. This is on by default (`browser_times: true`). Use `--no-headless` if Wizz blocks the hidden browser.

## Run

**Interactive (simplest)** — run and answer prompts:

```powershell
python main.py
```

At the top you'll see: `← → month | ↑ ↓ day | Enter confirm | Esc cancel`

Then set:
- **Outbound date** (arrow keys adjust; last choice is remembered in `.wizztrip_session.json`)
- **Earliest take-off** `HH:MM` — press Enter for no limit (any time)
- **Return date** (same arrow controls)
- **Latest return** `HH:MM` — press Enter for no limit

**One-line command** (no prompts):

```powershell
python main.py --outbound-date 2026-07-05 --return-date 2026-07-12 --earliest-departure 08:00 --limit 3
```

**Fare-finder Anywhere** — used automatically when scanning all destinations (empty `--destinations`). One HTTP call returns every destination for your exact dates, sorted by price:

```powershell
python main.py --outbound-date 2026-07-30 --return-date 2026-08-02 --latest-return 18:00
```

Force the slow per-route farechart scan with `--all-routes` (77 separate API calls; often rate-limited).

**Batch mode** — use `config.yaml` without prompts:

```powershell
python main.py --batch
```

If `config.yaml` exists, its values appear as defaults in the interactive prompts.

## Output

Files are written to the `output/` folder:

| File | Contents |
|------|----------|
| `wizztrip_YYYYMMDD_HHMMSS.xlsx` | **Summary** sheet (one row per destination), **Daily availability**, **Flight times** |
| `wizztrip_YYYYMMDD_HHMMSS.json` | Same data in JSON |

Open the Excel file in Excel or LibreOffice.

## Config options

| Key | Description |
|-----|-------------|
| `origin` | Departure airport IATA code (default `WAW`) |
| `outbound_date` | Outbound flight date |
| `earliest_departure` | Earliest take-off `HH:MM` (empty = any time) |
| `return_date` | Return flight date |
| `latest_return` | Latest return `HH:MM` (empty = any time) |
| `destinations` | Empty = all routes from origin; or a list like `[BCN, MAD]` |
| `delay_seconds` | Pause between routes (default 2) |
| `waw_arrivals` | Fetch return landings from Warsaw Chopin Airport site (default `true`) |
| `browser_times` | Load bookable dep/arr times from wizzair.com (default `true`) |
| `headless` | Hidden browser when using `browser_times` (default `true`; use `--no-headless` if blocked) |
| `anywhere` | Use fare-finder Anywhere instead of scanning every route (default `false`) |

## Flight times

- By default, **departure and arrival times** come from the same **Wizz booking pages** you see on wizzair.com (one page load per day in your window). The timetable API is **not** used by default because it can list flights that are not actually bookable (e.g. a phantom 11:40 on 31 Jul when only 05:40 and 15:55 are sold).
- Missing **arrival times** are estimated from great-circle distance (or averaged from real times on the same route pair), rounded **up to the nearest 5 minutes**, cached in `output/route_durations.json`, and shown as `HH:MM (est.)`.
- **Trip schedule** sheet: outbound row + return row per destination. **Green** = exact anchor dates and return before `latest_return`; **orange** = ±2 day window or return before anchor date; **red** = return after `latest_return` on the anchor return date.
- Use **`--no-browser-times`** only if you accept timetable data (take-offs only; landings filled from the WAW airport board when possible).
- No estimated or calculated times are used.

```powershell
python main.py --outbound-date 2026-07-30 --return-date 2026-08-02 --destinations BCN
```

The airport board lists scheduled arrivals for upcoming days. If your return dates are not listed yet, **Return arr.** stays blank until they appear on [lotnisko-chopina.pl](https://lotnisko-chopina.pl/en/arrivals-and-departures/).

## Notes

- Prices and availability use Wizz HTTP APIs; return landings use the WAW airport website.
- A full scan of every destination can take a long time; use `--limit` or a short `destinations` list first.
- Wizz Air may show a “Critical error” banner sometimes; re-run if a route looks wrong.

## Future (Android)

The same logic can later be wrapped in a Termux script or a small mobile UI; the core scraper stays in Python.
