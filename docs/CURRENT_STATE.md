# Current state: Aadhya ERP v1.2.1 (T2 only)

Last updated 3 Oct 2026 (Phase 0). Runs on Aadish's Mac only (Postgres.app with PostgreSQL 18.6, Python 3.11.1). Update this file after every task.

## What the app does
- Home dashboard (live, refreshes every 15 s): stock value, critical stock value, total sales, total items, low stock, out of stock, stock by category, recent movements, recent sales.
- New: Part Create, Party Create. Module menu: Inventory, Purchase (Part Master | Party Master | Bill of Material tabs). Production Planning is its own top tab. Sales: one-line sale entries.
- Part/Party Master: create, edit, search, filter, sort, Excel/CSV import (check first, all-or-nothing), Excel export, Active/Inactive. Used parts cannot be deleted.
- Bill of Material (once Item Master Data) in the cost break-up layout: Sr. No., Part No., Component Name, Material, Qty, Unit, Rate/nos, Cost (= Qty x Rate), Remark. Columns button adds custom text/number/date columns.
- Inventory: Stock In (invoice/GRN no., rate), stock-count adjustments (reason required), low and critical levels, movement history, stock-count import.
- Production Planning: "Record a set" (LH + RH in one all-or-nothing step, stock of the whole set checked first, errors name the first three short parts) and a Single item tab.
- Sets: create, edit, deactivate. T2-SET = 1 x AS-60110 (LH) + 1 x AS-60111 (RH).
- "Insufficient Stock" blocks anything that would go negative.
- Phone layout for the floor person, desktop-first for accounts. Indian number format.
- Look (6 Oct 2026): a terminal look by default (black, phosphor green, monospace; yellow Low, pink-red Critical); the earlier light look as "Bright screen" in the user menu, per device, and always for printing (web/css/app.css: tokens, then the dark section under :root:not([data-theme="light"]); web/js/theme.js).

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
- 3 Oct 2026, run on Aadish's real Mac (Apple silicon, macOS 15.2, Postgres.app PostgreSQL 18.6, Python 3.11.1):
  - pytest on PostgreSQL 18.6 (with TEST_PG_ADMIN_URL): 73 pass, 3 skipped (2 SQLite-only; 1 wrong-password check, because Postgres.app trusts local logins and never refuses a password).
  - pytest on SQLite: 65 pass, 11 skipped.
  - Browser check `tests/ui_check.py` on PostgreSQL: 21 of 21 pass.
  - `start.command` opens the app (version 1.2.1, starter data loaded, dashboard loads). `backup.sh` writes a backup to data/backups.
- Before that (30 Sep): 71 pass on PostgreSQL 16 in a simulated set-up.
- NOT run: Windows PC, Docker images, a restore from backup on the Mac.

## Phase 0 set-up on the Mac (3 Oct 2026)
- Git repository in this folder, branch main, local only (no remote yet). Commits are made as "Aadish" with his email, set for this repository only.
- This folder uses its own database `aadhya_p0` (user `aadhya_p0`, password in .env). An older `aadhya` database from an earlier copy of the app also exists on this Mac and was not touched (see docs/OPEN_QUESTIONS.md).
- Postgres.app trusts every connection from the Mac itself (pg_hba.conf "trust"), so database passwords are not checked locally. It only listens on localhost, so other machines can't reach the database. The app on port 8000 can be reached by anyone on the same Wi-Fi without a login. Phase 1 fixes this.
- Test database: `aadhya_test` (wiped by every test run). Run the PostgreSQL tests with
  `TEST_DATABASE_URL=postgresql+psycopg://amitjain@127.0.0.1:5432/aadhya_test TEST_PG_ADMIN_URL=postgresql+psycopg://amitjain@127.0.0.1:5432/postgres .venv/bin/python -m pytest`
- On a server that must check passwords (the cloud database, CI) also set `REQUIRE_PASSWORD_AUTH=1`, so the password tests fail there instead of skipping.

## Phase 1 progress
- Task 1 (3 Oct 2026), user accounts: done. The tester and four reviewer passes found no blockers left; 162 tests pass on PostgreSQL, 152 on SQLite, and the browser check passes 23 of 23. Each person has their own login (migration 0003: users, user_sessions, login_attempts). The owner manages users in the app (user menu → Users). The first owner comes from `python -m app.create_owner`. Every /api/ route needs a login. The roles are stored but not yet enforced, except that only the owner manages users.
- The Mac app (database aadhya_p0, migration 0006) has its owner login `amitjain` (created by Aadish on 5 Oct 2026). A lost password: `.venv/bin/python -m app.create_owner --username amitjain --reset`.
- Task 2 (3 Oct 2026), the four roles: built, waiting for the tester's and reviewer's reports.
  - Every /api/ route names who may use it (app/permissions.py). tests/test_roles.py holds the full who-may-do-what table and checks it against the code and over HTTP.
  - Floor and Viewer get every answer filtered of money, sales and customer fields.
  - The screens show only what each role can use.
- Task 3 (3-4 Oct 2026), audit trail: done. Two reviewer passes left no blockers. The tester's tests found the SQLite date-filter bug at Indian midnight (fixed) and the older number-gap issue (below). Tests: 235 pass on PostgreSQL and 224 on SQLite; the browser check passes 27 of 27.
  - Migration 0005 adds audit_log, written in the same transaction as each change. Database triggers refuse UPDATE, DELETE and TRUNCATE on it.
  - Every route that changes data records itself, and a test enforces that.
  - The owner reads it on the Audit trail page.
- Two database logins (5 Oct 2026): done. Reviewer: one blocker (owner login in the running app), fixed; the app now refuses to start online with it. Tester: no app bugs; tests cover both layouts (the owner owns the database, and DigitalOcean's admin-owned one). Tests: 303 pass on PostgreSQL and 244 on SQLite (one unexplained one-off SQLite failure seen by the tester, not reproduced in 4 reruns); the browser check passes 27 of 27. Setup steps: docs/DEPLOY_DIGITALOCEAN.md.
- Online since 5 Oct 2026 (DigitalOcean, Bangalore; docs/DEPLOY_DIGITALOCEAN.md, spec in deploy/digitalocean-app-spec.yaml):
  - App https://aadhya-app-grt2y.ondigitalocean.app, own address erp.aadhyashaktitechnocraft.com (CNAME `erp` at GoDaddy added 5-6 Oct 2026; HTTPS certificate issued 6 Oct 2026 by Google Trust Services via DigitalOcean, renewed by DigitalOcean).
  - Database aadhya-db, PostgreSQL 18.6, database `aadhya`, logins aadhya_owner (upgrade step only) and aadhya_app (web service). doadmin grants and checks run and passed.
  - Checked from outside: HTTPS with HSTS, http redirects to https, /api/health ok, /api/ without a login refused (401).
  - A failed upgrade step stopped the deploy (seen on the first deploy, when the app was missing from Trusted sources).
  - Still to do: Aadish's online owner login; reset both database passwords (they were typed in the chat); remove the Mac's address from Trusted sources; opening setup (parts, items, T2-SET) and stock count; phone check per role; prepare_db prints a raw traceback when it can't connect (should be one plain sentence).
- Gap-free document numbers (4 Oct 2026): done. Reviewer: no blockers. Tester: no bugs in the numbering; about 20 new tests, including parallel saves on PostgreSQL. Tests: 260 pass on PostgreSQL and 244 on SQLite; one documented limitation (never step back below migration 0006) is marked xfail. Migration 0006 adds doc_counters and doc_no on production orders and sales. Numbers are taken in the same transaction, after the stock check, so a failed save gives its number back. Existing documents keep their numbers.
- Suggested stock levels (6 Oct 2026, option B): migration 0007 adds parts.source and parts.lead_days, item_sets.monthly_plan and app_settings (reorder_safety_days = 7). Part Master shows, edits, imports and exports "Source" and "Delivery days" (standard column names, no custom column may use them); the set form has "Sets a month"; Inventory → Suggested levels (owner) shows and applies the suggestions (app/services/reorder.py, /api/reorder), asking first when a part already has levels. The import file built from Aadish's sheet: ~/Downloads/T2 source and delivery days (import).xlsx (not in the repository).
  - Floor gets every answer about sets without the monthly plan (permissions.sees_plan); Aadish doesn't mind either way. Floor's stock-count import leaves level columns as they are and says how many; the owner's import warns when a file would lower a level.
  - Tested 6 Oct 2026 (tester twice, reviewer twice, all findings fixed): 386 pass on PostgreSQL (plus the documented xfail), 325 on SQLite, browser check 31 of 31 on both. One SQLite run had 1 failure that did not repeat in 6 more full runs (test name not caught); the same kind of one-off was seen on 5 Oct. Not run on the live DigitalOcean database yet.
  - Online since 6 Oct 2026 (push 49eb052): the PRE_DEPLOY job ran migration 0007 (live database at 0007, reorder_safety_days = 7; the app login can update app_settings and still can't update audit_log). Done on the live app by Aadish (6 Oct 2026): T2 starter data loaded (python -m app.seed), T2-SET at 300 sets a month, source and delivery days imported for all 47 components, suggested levels applied to all 47 (e.g. AL10001 critical 600 / low 740). All stock is still 0: the opening stock count is next (Phase 2).
- Answers for Floor and Viewer are built without money (6 Oct 2026, done before any sales or GST route): the serializers (parts, inventory, movements, item lists) and the dashboard take a required `money` flag, and the dashboard never reads the sales table for those roles. The key-name filter in app/main.py stays as a second layer. tests/test_money_flag.py switches the filter off and checks every answer they can get is already clean, so a new GST field (taxable_value, cgst, igst, balance_due) can't reach them by being left off the filter's list. A new route that returns money must take `money` from permissions.sees_money.
- Menu and Bill of Material (13 Oct 2026): the top menu is Home | New | Module (Inventory, Purchase) | Production Planning | Sales. Purchase shows a tab bar: Part Master | Party Master | Bill of Material (Floor and Viewer see Part Master only, no bar). HR joins the Module menu with its first real screen. "Item Master Data" is now "Bill of Material" everywhere (screens, messages, the audit area, the Columns dialog; routes and the API keep their addresses, #/items and /api/items). The Bill of Material screen lists PRODUCTS on the left (each product is a Set, e.g. T2-SET with its cost per set); a product opens to one tab per item (LH, RH), each with its component list as before; items that are in no product are listed under "Items not in a product". The "Products (sets)" button opens the same Sets dialog as Production Planning. No change to what anyone can do.
- Party details (13 Oct 2026, migration 0008): a party has GSTIN, PAN, state, MSME category and Udyam number, address, city, pincode, payment days and terms, and bank details (account holder, bank, account number, IFSC, branch), besides its type (Customer, Supplier, Customer & Supplier, Job Worker, Other). app/services/party_rules.py checks only formats: GSTIN (15 characters, GST state code, checksum), PAN, IFSC, Udyam, pincode, account number; a GSTIN fills in the state and PAN, and a GSTIN that disagrees with the state or PAN is refused. One GSTIN belongs to one party. Bank details can be changed by the owner only (Accounts see them; the server refuses a change, in the form, an import or the API); the owner's Excel export has bank columns, Accounts' has not; the audit trail keeps only the last 4 digits of an account number. Floor and Viewer never reach parties. An older screen that sends only the old fields leaves the new ones as they are. "GSTIN", "Bank", "State", "Payment Days" and the other import headers are now standard column names (no custom column can use them).
- Restore rehearsal (6 Oct 2026): `python -m app.rehearse_restore` (app/rehearse_restore.py) backs up a database (read-only), restores it into a temporary database on the Mac, upgrades it with the app's migrations, and checks tables, row counts, the audit trail's guard, stock sums and document numbers; the temporary database is always removed. Run on the Mac's own database: all checks passed (the version-0006 backup was brought up to 0007 by the migrations). Not yet run against the live DigitalOcean database: needs the Mac's address in the database's Trusted sources (steps in docs/DEPLOY_DIGITALOCEAN.md, section 4). Tests: tests/test_rehearse_restore.py and test_rehearse_restore_more.py (empty, foreign, missing and unreachable databases fail with a plain message and a final verdict; the source is byte-for-byte unchanged; no password is ever printed).
- Tested 6 Oct 2026 (tester and reviewer, all findings fixed): 443 pass on PostgreSQL (plus the documented xfail), 354 on SQLite, browser check 32 of 32 on both.
- Must-dos when the app goes online (from the reviews of task 1):
  - Set COOKIE_SECURE=true.
  - Set FORWARDED_ALLOW_IPS to the proxy's address, or "*" when only the platform's load balancer can reach the app.
  - Rate-limit /api/auth/login per address at the proxy.
  - Add an index on login_attempts.at if that table grows large.
  - Optional later: make the login route async, so logins waiting for a slot hold no worker thread.

## Known limits
- No undo for a confirmed production run, set or sale (correct with a stock adjustment).
- Single-level BOM, single-line sales, no purchase orders or vendor list yet (each part has a source and delivery days since 6 Oct 2026).

- Production print (13 Oct 2026): Production Planning has a Print button: choose From/To (or Today, Last 7 days, This month, Last month, All history), it prints date, PRD number, item, qty, from set, recorded by, note, with totals per item. Each run keeps the name of who recorded it (migration 0009, production_orders.recorded_by; runs before it show an empty name). GET /api/production accepts date_from, date_to (422 if from is after to) and limit up to 5000.
