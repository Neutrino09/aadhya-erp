# Current state: Aadhya ERP v1.2.1 (T2 only)

Last updated 30 Sep 2026. Runs on Aadish's Mac only (Postgres.app, Python 3.11). Update this file after every task.

## What the app does
- Home dashboard (live, refreshes every 15 s): stock value, critical stock value, total sales, total items, low stock, out of stock, stock by category, recent movements, recent sales.
- New: Part Create, Party Create. Module: Part Master, Party Master, Item Master Data, Inventory, Production Planning. Sales: one-line sale entries.
- Part/Party Master: create, edit, search, filter, sort, Excel/CSV import (check first, all-or-nothing), Excel export, Active/Inactive. Used parts cannot be deleted.
- Item Master Data in the cost break-up layout: Sr. No., Part No., Component Name, Material, Qty, Unit, Rate/nos, Cost (= Qty x Rate), Remark. Columns button adds custom text/number/date columns.
- Inventory: Stock In (invoice/GRN no., rate), stock-count adjustments (reason required), low and critical levels, movement history, stock-count import.
- Production Planning: "Record a set" (LH + RH in one all-or-nothing step, stock of the whole set checked first, errors name the first three short parts) and a Single item tab.
- Sets: create, edit, deactivate. T2-SET = 1 x AS-60110 (LH) + 1 x AS-60111 (RH).
- "Insufficient Stock" blocks anything that would go negative.
- Phone layout for the floor person, desktop-first for accounts. Indian number format.

## Architecture
- FastAPI, SQLAlchemy 2, Alembic (0001 initial, 0002 item sets; run on start), PostgreSQL 16, psycopg 3.
- Stock ledger `stock_transactions` plus a balance table `inventory` per part. Every change goes through `post_movements()` with PostgreSQL row locks.
- Sets: tables `item_sets`, `item_set_lines`; `production_orders.set_id` and `set_count` mark runs posted as a set.
- Front end: plain JavaScript modules, no build step, no CDN.
- Security today: only an optional shared login (`APP_USERNAME` / `APP_PASSWORD`) and a required header `X-Requested-With: aadhya-erp` on changes. This is NOT enough for the internet; Phase 1 replaces it.
- Docker compose with PostgreSQL 16 exists. Backups with pg_dump (30 kept), restore with pg_restore.

## Running on the Mac today
- Open Postgres.app, then double-click `start.command` (or `./start.sh`). It waits up to 2 minutes for PostgreSQL, opens http://localhost:8000, keeps the Mac awake.
- Mac database administrator is the Mac login name `amitjain`, no password. `.env` holds the generated database password; running start again recovers a lost `.env`.
- If macOS blocks `start.command` the first time: right-click > Open, or `xattr -dr com.apple.quarantine .` in the folder.
- Staff on the same Wi-Fi can open `http://<Mac's address>:8000`. This is what Phase 1 replaces.

## Starter data (loaded into an empty database)
- 47 components plus AS-60110 (LH, FML T00686830000358) and AS-60111 (RH, FML T00686830000458), same 47 Child BOM lines. Cost per hatrack Rs 17,547.96. Set T2-SET. Aluminium AL10001/AL10002 is 1 piece per hatrack at the Child BOM line total.
- 11 temporary codes, edited in Part Master when the real number exists: TMP-M4X32-CSK (6), TMP-SEALANT (1), TMP-FEVICOL-SP6 (1 kg), TMP-DSA-25X2 (2 m), TMP-LED-WIRE (2.1 m), TMP-M5-TEE-NUT (14), TMP-M5X12-BOLT (14), TMP-M4X32-RH (11), TMP-STAPLER-PIN (100), TMP-RESIN-COAT (1), TMP-STRETCH-WRAP (1, unit set to Nos). Quantities are per hatrack. End Cover Support Plate = ABS10007.
- Finished goods are valued at material cost. All stock starts at 0.

## Testing status
- pytest: 71 pass on PostgreSQL 16 (2 SQLite-only skipped), 63 on SQLite. Browser check `tests/ui_check.py` (21 steps) passes on both.
- NOT run: a real Mac or Windows PC, Docker images. Mac behaviour was only simulated.

## Known limits
- No separate users or permissions. No undo for a confirmed production run, set or sale (correct with a stock adjustment).
- Single-level BOM, single-line sales, no purchase orders, vendors or lead times yet.
