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

## 3 Oct 2026 (Phase 1, task 1: logins). Technical choices made by Claude Code; Aadish can change any of them
- Passwords are hashed with scrypt from Python's standard library (no extra package). At least 10 characters, not the user name, not something like "aaaaaaaaaa".
- Logins are server-side sessions in an HttpOnly cookie, not tokens kept in the browser's storage. Only a hash of the session token is stored, so a copy of the database can't be used to log in.
- A login lasts 14 days without use and 30 days at most (SESSION_IDLE_DAYS, SESSION_MAX_DAYS), so floor staff don't log in every shift. Changing or resetting a password, or switching a login off, logs that person out everywhere at once.
- Wrong passwords, within 15 minutes: 5 for one user name from one address make that address wait for that name; 30 from one address make that address wait; 50 for one name from all addresses together make that name wait. So someone guessing from outside can't lock a person out of their own phone. A password reset clears the count, and `python -m app.create_owner --reset` on the server always gets the owner back in. (Changed after the reviewer showed that a plain per-name lock let anyone lock the owner out.)
- Online, the app must run behind the HTTPS proxy with FORWARDED_ALLOW_IPS set to the proxy's address, or every login looks like it comes from one address.
- Known browsers: a phone or PC that logged in as a person in the last 30 days (it keeps a device cookie) is not stopped by the 50-per-name lock. So someone with many internet addresses can't keep a person out of their own device. A new device can still be held up for 15 minutes at a time during such an attack. (Reviewer's second pass.)
- IPv6 addresses are counted per /64 network, because one home or server usually has a whole /64.
- At most 4 logins are checked at the same moment; more wait up to 2 seconds and then get "the server is busy", so a flood of logins can't use up the database connections everyone else needs. Rate-limiting /api/auth/login at the HTTPS proxy is still worth adding when the app goes online.
- FORWARDED_ALLOW_IPS is read by start.sh and Docker. On DigitalOcean App Platform the load balancer has no fixed address, so it would be "*", which is safe only because the app can't be reached except through that load balancer. To record when hosting is chosen.
- Security headers on every response: no framing by other sites, no content-type guessing, and HSTS once COOKIE_SECURE=true.
- The first owner is created from the command line (`python -m app.create_owner`), never with a default password. Everyone else is added by the owner in the app with a temporary password and must choose their own at first login.
- Users are never deleted, only switched off, so the audit trail always knows who did what. There must always be at least one active owner.
- The shared APP_USERNAME/APP_PASSWORD login is removed.

## 3 Oct 2026 (Aadish's answers on roles, for Phase 1 task 2)
- Viewer sees quantities only: no money anywhere (stock value, sales totals, rates), the same as Floor.
- Owner and Accounts may change master data: Part Master, Item Master Data (component lists and rates per piece) and Sets.
- Floor may do Stock In against an invoice (without a rate), stock count corrections and the stock-count Excel import. Floor may not set low and critical levels. Floor never sees rates.
- Accounts may do Stock In against a supplier invoice with its rate. Accounts may not correct stock counts.

## 3 Oct 2026 (hosting, decided by Aadish)
- Hosting: DigitalOcean, Bangalore (BLR1). The app runs on App Platform (Docker image, 1 GB) and the data in a managed PostgreSQL database (1 GB), about US$25 a month before GST. Daily database backups are kept 7 days, with restore to any point in time.
- Web address: a subdomain of Aadish's own domain aadhyashaktitechnocraft.com (registered at GoDaddy). Proposed: erp.aadhyashaktitechnocraft.com.
- DNS stays at GoDaddy. The only change there is one CNAME record for the subdomain. The domain's email runs on Google Workspace (MX, SPF and DKIM records), and those records must not be touched. Moving the nameservers to DigitalOcean is not needed.
- HTTPS certificate: issued and renewed by App Platform for free.
- FORWARDED_ALLOW_IPS="*" on App Platform: its load balancer has no fixed address, and the app can't be reached except through it.
- Floor and Viewer see a sale's stock movement as "Dispatch", with the quantity and date but no customer, sale number or price (Aadish, 3 Oct 2026).
- Custom columns (the Columns button) are hidden from Floor and Viewer for now, because any of them could hold a price. That covers the screen, the API and the Part Master export. (Claude Code, after review; see OPEN_QUESTIONS.md.)

## 3 Oct 2026 (Phase 1, task 3: audit trail; technical choices by Claude Code)
- One audit_log table, written in the same database transaction as the change it describes, so there is never a change without its record or a record without its change.
- PostgreSQL triggers refuse UPDATE, DELETE and TRUNCATE on it, so the app (or a bug in it) can't change or delete it. It is kept forever.
- What that does not stop: anyone with the database password, which the app itself uses and which owns the table, or with shell access to the server, can switch the triggers off. Done on 5 Oct 2026 for online use: see the entry below.
- A backup restore and loading the starter data are recorded as "server" entries. A restore takes the trail back to the backup's time; newer entries stay in the copy the restore sets aside.
- Imports record which rows changed, with old and new values, not just counts.
- Each entry stores the user, plus their name and role at that moment, the area, a plain-words summary, details (old and new values for edits), the time and the network address. Passwords are never recorded.
- Trial runs of imports (Check) and refused actions (Insufficient Stock, no permission) record nothing, because nothing changed.
- Only the owner can read it.

## 4 Oct 2026 (gap-free document numbers; technical choice by Claude Code)
- PRD- and SAL- numbers come from a counter table (doc_counters), read with a row lock and raised in the same transaction as the document, after the stock check. A failed save gives its number back, so numbers have no gaps (CLAUDE.md; GST invoices in Phase 3 need consecutive numbers too). They used to be the database row ids, which PostgreSQL never gives back.
- Documents made before this keep the number they already showed. A gap that already exists stays as it is.
- Saves of the same kind of document now wait for each other for a moment (the counter's row lock). At Aadhya's volume this is not noticeable.
- Never step the database back below migration 0006 once new production or sales have been saved. The downgrade drops doc_no, and the numbers would fall back to row ids that may differ from the numbers already printed on stock movements and in the audit trail. (Reviewer. Migration 0006 already ran on the Mac, so its file is not edited.)
- Restoring a backup brings back that backup's counters: numbers used after the backup are given out again. The restore says so. With GST invoices (Phase 3) that needs a rule from the accountant, such as cancelling and re-entering those invoices.

## 5 Oct 2026 (code location, decided by Aadish)
- The code is in a private GitHub repository, https://github.com/Neutrino09/aadhya-erp (branch main). DigitalOcean App Platform will deploy from it. Checked after the first push: it is private, and no .env, data, backups or virtualenv were uploaded.
- The project folder on the Mac is now /Users/amitjain/Downloads/cc (renamed from "aadhya-erp 3").

## 5 Oct 2026 (two database logins online; technical choice by Claude Code)
- Online there are two logins.
  - The owner login (MIGRATION_DATABASE_URL) owns the tables. It is used only by the upgrade step `python -m app.prepare_db`, which runs before each deploy, and by backup restores.
  - The app login (DATABASE_URL) owns nothing. It can read and change the business data, but on audit_log it can only add and read, and alembic_version is read-only to it.
  - The running app is given only the app login. So not even someone who took over the app could change or delete the audit trail, switch its guard off or change tables. Tests prove the database refuses each of those.
- The rights are set again after every upgrade and restore. A restore loads tables without their permissions, so they can't go missing.
- On the Mac, one login still does everything (MIGRATION_DATABASE_URL empty).
- Accepted: the app login can still add audit rows with any content, and can create a temporary table that hides audit_log for its own connection. Neither changes or removes existing entries. Anyone in control of the app could simply not write entries anyway. (Reviewer and tester, 5 Oct 2026.)

## 5 Oct 2026 (PostgreSQL version online, decided by Aadish)
- The DigitalOcean database runs PostgreSQL 18, the same as the Mac (Postgres.app 18.6). DigitalOcean offers 14 to 18. With both on 18, a backup made on the Mac restores online and back; a backup from 18 may not restore into 16. All tests already pass on 18.
- docker-compose.yml still uses postgres:16-alpine. It is not used for the Mac or online, and switching it would make an existing Docker database volume unreadable, so it stays until someone uses Docker again.

## 6 Oct 2026 (answers from Aadish)
- Database passwords stay as they are for now, even though they were typed in the chat; Aadish will clear the chat log himself. deploy/fill-app-spec.sh is there for when they are changed.
- In the vendor sheet, "1.0" as the delivery time for Plates 01 to 03 (AM10304, AM10001, AM10002) means 1 day.
- "15-20" without a unit (air vent AP10002, lens cover AP10003) means 15 to 20 days.
- ACE and IN (Indore) parts: delivery time 1 day.
- OV-BLR means Bangalore. WF10002 (AC duct cover fabric) comes from the same Bangalore supplier as WF10001 (top carpet), 15 to 20 days.
- Floor may see a part's source and delivery time (it is not money).
- T2 volume: about 250-300 sets (LH + RH); the period is still to be confirmed (OPEN_QUESTIONS.md).
- T2 volume for planning: 300 sets (LH + RH) a month. "Plan Qty 750" in the sheet is, Aadish thinks, the total number of hatracks (LH + RH) on the order.
- Delivery-time ranges are stored as the longer end, for safety (15-20 days = 20, 15-30 days = 30).
- Option B: each part gets a Source (ACE, Indore, Madhya Pradesh, Bangalore, Outside) and Delivery days. From the monthly plan, the app suggests low and critical levels per part. A full vendor list (option C) comes later.
- Load the T2 starter data online (python -m app.seed).

## 6 Oct 2026 (suggested stock levels, option B; margin and apply rule decided by Aadish, the rest technical by Claude Code)
- Each part has "Comes from" (Ace, Indore, Madhya Pradesh, Bangalore, Outside) and "Delivery days". Floor sees both. The sheet's codes are read as ACE = Ace, IN = Indore, OV-MP = Madhya Pradesh, OV-BLR = Bangalore, OV = Outside.
- Each set has "Sets a month" (the plan). Daily use of a part = sets a month x the part's quantity in one set / 30. A month counts as 30 days because delivery days are calendar days. "1 month" in the sheet is read as 30 days.
- Critical = daily use x delivery days (below it, stock runs out before an order arrives). Low = daily use x (delivery days + safety days). Safety days: 7 to start (Aadish), changed by the owner on the Suggested levels screen. Suggestions are rounded up to whole units.
- The app only suggests; the owner applies them per part or all at once, and the server works them out again when applying. A level set by hand never changes without the owner.
- Only the owner sees the Suggested levels screen, as only the owner sets levels.

## 6 Oct 2026 (review of suggested stock levels; technical choices by Claude Code)
- The column is called "Source" everywhere (screens, Excel files, messages, audit trail). Its values: Ace, Indore, Madhya Pradesh, Bangalore, Outside.
- Every header the Part Master import reads (including "Source", "Delivery days", "Lead time", "Code", "Name", "UOM") is a standard column name: no custom part column can use it. Names are compared the way the import matches headers, so "Lead-time" or "Source:" count as the same. "Vendor" is not read as Source; it is kept for a real vendor list later (option C).
- Viewer also sees a part's source and delivery days (not money), like Floor.
- Floor does not get a set's "Sets a month" (the monthly plan) until Aadish decides: the answer is built without it (OPEN_QUESTIONS.md).
- Floor's stock-count import leaves level columns as they are, and says so, instead of refusing the row (until now a changed level was refused). Floor's level cells aren't even read as numbers. A count sheet exported before the owner changed levels then still imports. Floor still can't change levels or rates; a rate in Floor's file is still refused.
- The owner's stock-count import says before saving, in a separate warning that names the parts, when the file would lower a low or critical level, which usually means an old file. Raising a level is not flagged.
- Using suggested levels asks first when a chosen part already has levels. The levels are worked out again at that moment: if the plan or a delivery time changed meanwhile, the new numbers are used and shown.
- An item that can't be produced (inactive, or its part inactive) adds nothing to the suggestions, even inside a planned set.
- Floor seeing "Sets a month": Aadish doesn't mind either way (6 Oct 2026), so it stays hidden from Floor as built.

## 6 Oct 2026 (new look: "space terminal"; asked for by Aadish, design choices by Claude Code)
- First a dark "space" theme; the same day Aadish shared a Bloomberg Launchpad screenshot ("make something like this"), so the default became a Bloomberg-terminal look: a blue desktop, black panels with amber title bars and window buttons, red menu tabs with the current page lit amber, yellow entry boxes (always clear where to type), part numbers in yellow like tickers, amber column headings, solid colour blocks for Low (yellow), Critical (orange) and Out of stock (red), even-width numbers, a live clock. All text pairs checked at 4.6:1 or better.
- Nothing about how the app works changed: the same words, layouts, buttons and steps. Only the stylesheet, a tiny theme script (js/theme.js) and the clock and screen switch in the menu are new.
- No text is turned into capitals: mixed case is easier to read for the floor and accounts staff, and the browser check reads screen text (a capitalised "SALES" would slip past a check for "Sales").
- The earlier light look stays available as "Bright screen (for daylight)" in the user menu, chosen per device (kept in that browser). A dark screen can be hard to read in a sunny workshop.
- Status colours keep their meaning in both themes: green in stock, yellow low, orange critical, red out of stock.
- Aadish didn't like the Bloomberg look ("the orange looks sooo ugly"), then showed his own terminal as the colours he likes. The default became a terminal look: black, phosphor green for main buttons, the current page and part numbers, yellow for Low, pink-red for Critical, red for Out of stock, grey for secondary text, even-width (monospace) letters everywhere. No orange in the dark look. Bright screen keeps the earlier light look; printing always uses it.
- From the reviewer (6 Oct 2026): the top-bar date follows the local clock and rolls over at midnight; 00:05 not 24:05; the date, clock and version hide below 960 px so the bar fits tablets; Delete buttons stay red; imports lock the chosen file while it is checked; the audit trail's "Show older" waits for a new filter's list.
- Aadish chose the exact colours: green #2AFE14 (main buttons, current page, part numbers) and pink #FF96BF (Critical). Out of stock is a deeper red (#C62828, white text 5.6:1) so Critical and Out of stock stay apart. Text on the main button 13:1, green on black 15:1.

## 6 Oct 2026 (answers built without money; technical choice by Claude Code, from the review of task 2)
- Floor and Viewer get answers built without money, sales and customers; before, every answer was built with them and a filter removed them afterwards. Serializers that can emit money have a required `money` argument (no default), so a new caller has to decide. The old filter stays as a second layer.
- Their dashboard is built without stock value, sales and customers, and never reads the sales table. Its version number no longer includes the last sale for them.
- Stock that went out in a sale still shows as "Dispatch" for them (no sale number, reference or note), now built that way in the movement lists and the dashboard.
- No change to what Floor and Viewer see on screen: the tests check the unfiltered answers equal the filtered ones that were sent before.

## 6 Oct 2026 (restore rehearsal; technical choice by Claude Code)
- A backup is only proven when it has been restored, so `python -m app.rehearse_restore` does a whole rehearsal without touching the real database: backup (read-only), restore into a temporary database on the Mac (refused anywhere but 127.0.0.1), the app's own migrations on it, then checks. It removes exactly the temporary database it made, never by pattern.
- Checks that decide PASS: every table back, row counts equal to the source (the source may grow while the backup is taken: a count between before and after is accepted and said), same database version, the audit trail's guard back and still refusing deletes, migrations run, every part's stock equals the sum of its movements, no negative stock, document counters at or above the highest number used.
- The live database is rehearsed with the app login (it can read everything and change nothing important), never with the administrator's password. The rehearsal needs the Mac's address in the database's Trusted sources, added for the run and removed after.
- Tests that looked for a rate such as 37.5 in the raw text of an answer sometimes failed by chance (a timestamp such as ...:37.512 contains those characters). They now compare real numbers. This was most likely the "unexplained one-off failure" the tester saw on 5 Oct.
- From the review: the backup tool's own connections now honour `?sslmode=` in a database address (before, `?sslmode=require` was dropped and libpq's "try TLS" applied); the rehearsal refuses an admin address with no host (it would have meant "whatever PGHOST says"); every way the rehearsal can fail ends with a plain message and "RESTORE REHEARSAL FAILED", never a traceback; a stock-sum FAIL says it may be old data.

## 13 Oct 2026 (Party details; asked for by Aadish, technical choices by Claude Code)
- Aadish asked for GST, MSME, bank details, payment terms and supplier / vendor / both on Create Party. "Supplier" and "vendor" are one type here (Supplier); "both" is the existing "Customer & Supplier". Only the owner edits bank details (his answer to "may Accounts edit them?"); Accounts can view them and edit everything else. If he meant all party details, only the owner's edit rights change.
- Real columns (not custom columns), so a GSTIN can be checked when it is typed. Only formats are checked, never what a business detail should be: GSTIN checksum and state code, PAN, IFSC, Udyam, pincode, account number. GST state codes were checked against Masters India and Zoho Books (26 is Dadra and Nagar Haveli and Daman and Diu).
- One GSTIN belongs to one party (a customer who is also a supplier is one party of type "Customer & Supplier"); a second party with the same GSTIN is refused.
- Bank details are the classic target of payment fraud, so: owner-only changes, enforced on the server for every route that can reach them (form, API, import); the owner's export has them, Accounts' has not; the audit trail keeps only the last 4 digits (it is kept forever and can't be edited, so a full account number must never be written into it).
- The list of states in /api/meta uses the keys `code` and `name`: a key called `value` is one of the money keys the Floor/Viewer filter removes.
- From the review of the party details (13 Oct 2026, all fixed): every Excel export writes text that starts with "=" as text, never as a formula (a name or address typed into the app could otherwise run when the owner opens the file; this covered all exports, not only parties); an account number typed into Excel as a number of more than 15 digits is refused with a message to format the column as Text (Excel keeps only 15 digits, so such a number has already lost its end); payment days accept ASCII digits only; correcting a GSTIN replaces the state and PAN it had filled in; an import row that fails in the database undoes only itself (savepoint per row); at start the app warns about a custom column whose name has since become a standard one (it shows twice and is not read by imports; the live database has none).
- Open: GSTINs starting with 25 (old Daman and Diu) or 28 (Andhra Pradesh before the split) are refused. Asked Aadish on 13 Oct 2026 whether any of his parties have one; recommendation if he does not know: accept them (the checksum already catches typos).

## 13 Oct 2026 (menu split and Bill of Material; asked for by Aadish, technical choices by Claude Code)
- "Item Master Data" is renamed "Bill of Material". Its list shows products only (T2, T3, URBANIA), and a product opens to its LH and RH (Aadish: "T2 opens to its LH and RH lists, as now; URBANIA has the same LH + RH structure"). A product is a Set in the database: no new table; a product is created and edited under Products (sets), the same dialog as in Production Planning. Items that belong to no product stay reachable under "Items not in a product".
- The old Module menu is split as Aadish agreed ("separating purchase from inventory"): Inventory (Inventory, Production Planning) and Masters (Part Master, Party Master, Bill of Material). The Purchase and HR menus are added together with their first real screen, not before: an empty menu entry would be a placeholder.
- Only names and layout changed; routes and API addresses stay (#/items, /api/items), so no link, bookmark or test breaks, and nobody gets or loses access to anything.


## 13 Oct 2026 (menu redo and production print; asked for by Aadish)
- The Inventory/Masters split above is replaced by what Aadish described: Home | New | Module (Inventory, Purchase) | Production Planning | Sales. Purchase = Part Master, Party Master, Bill of Material, shown as a tab bar. HR is added to Module with its first real screen. Routes and API addresses unchanged.
- Print in Production Planning: the user picks the period. Columns (date, PRD no., item, qty, from set, recorded by, note, totals per item) are my assumption, not yet confirmed by Aadish. The recorder's name is stored on the run at the time (migration 0009), so renaming a user later does not change old prints.
