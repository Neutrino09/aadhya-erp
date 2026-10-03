# Decisions

Newest at the bottom. Add a line whenever Aadish decides something.

## Earlier (Sept 2026, from the first build)
- Own web app (FastAPI), not a spreadsheet or the parked "Aadhya Stores" artifact.
- Two items, LH and RH, with the same Child BOM lines; a set (T2-SET) is 1 LH + 1 RH.
- Simple sale entry for now: date, party, item, qty, rate, amount.
- PostgreSQL is the database (decided 29 Sep).
- The 11 TMP- part codes stay in the app and are renamed in Part Master when real numbers exist.
- After each finished set (1 LH + 1 RH) it is recorded in the app with "Record a set". "Update the BOM after each set" meant recording the set, not changing BOM quantities.
- Planning basis: use per day = daily plan x BOM; daily plan = FML monthly plan / working days (mostly 26). FML counts plans in sets and expects at least 12 a day (set or hatrack still to be confirmed).
- Stock plan: split outside-vendor parts (live tracking, weekly count, reorder point) from local consumables (minimum level only). Not built yet.
- Urbania: not now.

## 3 Oct 2026 (planning for Claude Code)
- Planning lives in files inside the project folder (CLAUDE.md and docs/), not in AWS S3. Claude Code reads project files directly; S3 would need AWS keys and extra setup for no gain.
- Only Aadish works on the code. Staff use the app in a browser.
- Two helper agents only: tester and reviewer. Full multi-agent setup is more than this app needs.
- The app goes online on a cloud server with a managed PostgreSQL database so everyone can use it from any network. Provider not yet chosen.
- Four roles: Owner, Floor, Accounts, Viewer (permissions in CLAUDE.md).
- Priority order: online with logins first, then simple real-time inventory, then sales.
- Sales scope: GST invoices, customer payments and outstanding balance, dispatch against the FML plan, sales reports and dashboards.
- Data: start fresh online. Carry over parts, items and sets only; opening stock is entered again.
