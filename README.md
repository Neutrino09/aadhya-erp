# Aadhya ERP (version 1.2)

A small web app for Aadhya's stock, production and sales. It runs on one office
computer; everyone else opens it in a browser (laptop or phone) on the office network.
The data is kept in **PostgreSQL**.

Menu: **Home** (live dashboard) · **New** (Part Create, Party Create) ·
**Module** (Inventory, Purchase: Part Master | Party Master | Bill of Material) · **Production Planning** ·
**Sales** (sale entries).

What it does:

- **Home** shows stock value, critical stock value, total sales, stock health,
  low and out-of-stock parts, and the latest stock movements and sales. It refreshes on its own.
- **Part Master / Party Master**: create, edit, search, filter, sort, import from Excel, export to Excel.
  Parts that were ever used can't be deleted, only made Inactive.
- **Bill of Material**: the component list for each item (Sr. No., Part No., Component Name,
  Material, Qty, Unit, Rate/nos, Cost = Qty × Rate, Remark), with import and export.
- **Inventory**: stock on hand, Stock In (material received, with invoice/GRN no.),
  stock-count adjustments, low and critical levels, and the full movement history.
- **Production Planning**: **Record a set** after each finished set (for T2: 1 LH + 1 RH hatrack), or
  record a **single item**. It shows every component needed against stock; confirming takes the
  components out of stock and adds the finished hatracks. If anything is short it says
  **Insufficient Stock**, names the short parts and posts nothing. The **Sets** button defines which items
  make up a set.
- **Sales**: date, party, item, quantity, rate, amount. Finished stock goes down; Home updates.
- **Columns**: add your own columns (text, number or date) to parts, parties or item lines
  from the Columns button. No programmer needed.

---

## 1. First start on a Windows computer

You need two programs, installed once:

1. **PostgreSQL 16 or newer** from <https://www.postgresql.org/download/windows/> (the installer from EDB).
   Keep the suggested choices: port **5432**, and leave **Command Line Tools** ticked (backups need them).
   When it asks for a **password for the database superuser (postgres)**, choose one and write it down.
   You can skip Stack Builder at the end. PostgreSQL then runs as a Windows service and starts with the computer.
2. **Python 3.12** from <https://www.python.org/downloads/>.
   On the first setup screen tick **"Add python.exe to PATH"**.

Then:

3. Unzip this folder somewhere permanent, for example `D:\AadhyaERP`.
4. Double-click **`start.bat`**. The first time it
   - downloads what it needs (a few minutes, needs internet once),
   - asks **once** for the password of the PostgreSQL user `postgres` (the one from step 1; typing is hidden),
   - creates the database `aadhya` with its own user and a random password, and saves that in the file `.env`.

   The password of `postgres` is used once and not stored.
5. The browser opens <http://localhost:8000>. Keep the black window open; closing it stops the app.

Every day after that: double-click `start.bat`. It checks the database in a second and starts the app.

If Windows Firewall asks, allow access on **private networks** so other devices can connect.

If something is wrong (PostgreSQL not running, wrong password) `start.bat` says what to check and does not start.

On a Mac: see section 2. Linux: install PostgreSQL, then run `./start.sh`.

**Where is my data?** In PostgreSQL's own data folder (normally `C:\Program Files\PostgreSQL\16\data`), not in the
app folder. So unzipping a new version of the app never touches it. The file `.env` in the app folder holds the
database password: keep it private. If it is ever lost, run `start.bat` again and enter the `postgres` password:
it reconnects the same database (nothing is deleted) and writes a new `.env`.

**Upgrading** (your data stays in PostgreSQL, not in the app folder): unzip the new version into a new folder,
copy your old `.env` file into it (and the `data\backups` folder if you want to keep the old backups), run
`start.bat` (Mac: `./start.sh`). The first start of the new folder installs what it needs again, and changes to
the database structure are applied automatically.

## 2. First start on a Mac

You need two programs, installed once:

1. **Postgres.app** from <https://postgresapp.com/> (PostgreSQL 16 or newer). Move it into **Applications**, open it
   and click **Initialize**. It runs PostgreSQL with your Mac login name as the administrator, without a password.
   (Or with Homebrew: `brew install postgresql@16` and `brew services start postgresql@16`.)
2. **Python 3.10 or newer**. Check in Terminal with `python3 --version`; if it is older, install Python 3.12 from
   <https://www.python.org/downloads/> and open a new Terminal window.

Then:

3. Unzip this folder somewhere permanent, for example in your home folder.
4. In Terminal, go into the folder and start it:
   ```
   cd ~/aadhya-erp
   ./start.sh
   ```
   (or double-click `start.command` in Finder). The first time it downloads what it needs (a few minutes),
   finds the PostgreSQL administrator by itself,
   creates the database `aadhya` with its own user and a random password, and saves that in `.env`.
   It only asks for a password if your PostgreSQL has one.
5. Open <http://localhost:8000>. Keep the Terminal window open; **Ctrl+C** stops the app.

Every day after that: open Postgres.app (it must show the server running), then **double-click `start.command`**
in the folder (or `./start.sh` in Terminal). It opens a Terminal window, starts the app and opens
<http://localhost:8000> in your browser. Double-clicking it again while the app runs just opens the browser.
Keep that Terminal window open; closing it (or Ctrl+C) stops the app. While the app runs, the Mac is kept awake
(closing the lid still puts it to sleep). The Terminal window shows the address other computers and phones on
the same Wi-Fi open. If macOS asks whether Python may accept incoming network connections, click **Allow**.

**Start it by itself at every login**: System Settings → General → Login Items → under "Open at Login" click **+**
and add **Postgres.app**, then click **+** again and add **start.command** from the app folder. After a restart,
check once that Postgres.app shows the server running; if it doesn't, click Start in Postgres.app. start.command
waits up to 2 minutes for PostgreSQL, so the order they open in doesn't matter.

If macOS refuses to open `start.command` the first time ("cannot be opened" / "could not verify"), because it
came from the internet: right-click it → **Open** → **Open**, or run this once in Terminal inside the folder:
`xattr -dr com.apple.quarantine .`

Backups: double-click **`backup.command`** (or `./backup.sh`, section 6). The data is in Postgres.app's data
folder, not in the app folder.

## 3. Or start it with Docker (PostgreSQL included)

1. Create a file named `.env` next to `docker-compose.yml` with one line (letters and digits only):
   `POSTGRES_PASSWORD=choose-a-password`
2. Run `docker compose up -d --build`, then open <http://localhost:8000>.

The data lives in the Docker volume `aadhya-pgdata` and survives restarts and rebuilds. Stop with
`docker compose down` (the data stays). The database is not reachable from outside Docker.
Backups with Docker: see section 6.

## 4. Use it from other computers and phones

The app computer must be on and running the app. On it, find its address:
open Command Prompt and type `ipconfig` (look for **IPv4 Address**, e.g. `192.168.1.20`).
On a Mac, `./start.sh` prints it (or type `ipconfig getifaddr en0` in Terminal).
On any other computer or phone on the same office Wi-Fi/network, open
`http://192.168.1.20:8000` (with your address). Add it to the phone's home screen for quick access.

Tip: ask whoever manages the router to give the app computer a fixed IP address, so the link never changes.

## 5. Starter data (loaded on the first start)

When the database is empty, the app loads the **T2 hatrack** from the Child Part BOM (27 Sep 2026):
47 components and two items, **AS-60110 Hatrack Assembly LH T2** and **AS-60111 Hatrack Assembly RH T2**,
each with the same 47 lines. Cost per hatrack: **₹17,547.96**. All stock starts at zero;
each part's valuation rate is its Child BOM rate. The set **T2-SET** (1 × AS-60110 + 1 × AS-60111) is what
**Record a set** posts for one bus.

Decisions you can change in the app:

- **Aluminium rails** (AL10001, AL10002) are counted in pieces: 1 per hatrack, rate = the Child BOM
  line total (kg × ₹485/kg), because they are ordered as 4.1 m pieces.
- **Rows without a part number** got temporary codes starting with `TMP-` (11 parts, e.g.
  TMP-SEALANT, TMP-STAPLER-PIN). They are marked **Temporary code** in Part Master, Bill of Material and
  Inventory. When a real number exists: **Module → Purchase → Part Master**, click the pencil on that part, change the
  **Part No.**, Save. Stock, history and the item lines follow the new number. Tip: type `TMP-` in the
  Part Master search to list all of them. The End Cover Support Plate uses **ABS10007**.
- **Finished goods** are valued at material cost (₹17,547.96) until a costing method is chosen.
- **Please check** (see the Remark column in Bill of Material):
  ABS10003 rate 3.07 (looks like a weight in kg), AM10303 rate 0,
  the units of AP10003 Lens Cover (5 Nos or metres?) and WF10001/WF10002 fabric (Nos or sq m?).

To start with an empty database instead, set `AUTO_SEED=false` in `.env` before the first start.

**Opening stock**: Inventory → Import stock count takes an Excel file with *Part No.* and
*Counted Qty* (optional *Rate*, *Low Level*, *Critical Level*). Tip: Inventory → Export gives you
a file in the right shape to fill in.

## 6. Backups (do this every day)

Double-click **`backup.bat`**. It saves the whole database as one file in `data\backups\`
(named `aadhya-YYYYMMDD-HHMMSS.dump`) and keeps the latest 30. It is safe while the app is running.
It uses `pg_dump`, which came with PostgreSQL; if it says it can't find it, put the folder that holds it
into `.env` as `PG_BIN_DIR=C:\Program Files\PostgreSQL\16\bin`.

Other places or more copies: `backup.bat --dir E:\Backups --keep 90` (a USB drive or a synced folder).

To run it every evening, add it to Windows **Task Scheduler**: program `D:\AadhyaERP\backup.bat`,
arguments `--dir E:\Backups`, start in `D:\AadhyaERP`.
**Keep at least one copy off this computer.** The Excel exports are a second safety net.

**Restore** (for example after a wrong mass import): close the app's window first, then

```
.venv\Scripts\python -m app.backup --restore data\backups\aadhya-20261001-190000.dump
```

(Mac: `.venv/bin/python -m app.backup --restore data/backups/aadhya-20261001-190000.dump`)

It asks you to type YES. What was there before is first saved as `data\backups\before-restore-….dump`, so a
restore can itself be undone the same way. It refuses to run while the app is still open, and if loading the
backup fails it puts the previous data back. Then start the app again.

Docker: back up with

```
docker compose exec -T db pg_dump -U aadhya -Fc --no-owner --no-privileges -f /tmp/aadhya.dump aadhya
docker compose cp db:/tmp/aadhya.dump aadhya-backup.dump
```

and restore with

```
docker compose stop app
docker compose cp aadhya-backup.dump db:/tmp/restore.dump
docker compose exec -T db pg_restore -U aadhya -d aadhya --clean --if-exists --no-owner --no-privileges --single-transaction /tmp/restore.dump
docker compose start app
```

**Moving to another computer or a server**: install PostgreSQL there, run `start.bat` once (it creates an empty
database), close the app, then restore your latest backup with the command above. Or keep the database where it
is and set `DATABASE_URL` in the other computer's `.env` to point at it.

## 7. Settings (`.env`)

`start.bat` creates `.env` for you. Change values with Notepad and restart the app. `.env.example` lists every setting.

| Setting | What it does |
|---|---|
| `COMPANY_NAME` | Name in the top bar |
| `DATABASE_URL` | The PostgreSQL connection. Written by the first start; normally leave it alone |
| `AUTO_SEED` | Load the T2 starter data when the database is empty (`true`/`false`) |
| `MIGRATION_DATABASE_URL` | Online only: the owner login, for the upgrade step (`python -m app.prepare_db`) and restores. Only on that step, never on the running app, which refuses to start online with it. The app's own login (`DATABASE_URL`) can then only add to the audit trail. Empty on the Mac. See docs/DEPLOY_DIGITALOCEAN.md |
| `SESSION_IDLE_DAYS`, `SESSION_MAX_DAYS` | A login lasts 14 days without use and 30 days at most, then the person logs in again |
| `COOKIE_SECURE` | `true` once the app is online behind HTTPS; `false` on the Mac |
| `PG_BIN_DIR` | Only if backups can't find `pg_dump`: the `bin` folder of your PostgreSQL install |
| `POSTGRES_PASSWORD` | Docker only: the password of the built-in PostgreSQL |

### Logins

Everyone has their own user name and password. Nothing in the app (except the login screen) opens without one.

- **First owner** (once, on the computer or server where the app runs):
  `.venv/bin/python -m app.create_owner --username amitjain --name "Aadish Jain"`. It asks for the
  password twice. There is no default password.
- **Everyone else**: the owner opens the user menu (top right) → **Users** → **Add user**, picks a role and
  gives the person the temporary password shown. They choose their own password the first time they log in.
- **Forgotten password**: the owner uses **Reset password** on the Users page. If the owner forgets their own:
  `.venv/bin/python -m app.create_owner --username amitjain --reset`.
- **Someone leaves**: **Switch off login** on the Users page. They are logged out at once; their past work stays.
- Five wrong passwords in a row lock that user name for 15 minutes.

Until the app is online with HTTPS (Phase 1), keep it on the office network: no port forwarding on the router.

### Audit trail

Every change is recorded with who did it, when, and from which address. That covers stock in, count corrections, imports, levels and rates, production, sets, sales, parts, parties, item lists, columns, users, logins and password changes. Edits record the old and the new value.

The owner reads the trail from the user menu → **Audit trail**, filtered by person, area, date or text. Nobody can change or delete it from the app, and the database itself refuses to, so a bug can't rewrite it either. Online, the app uses its own database login that can only add to the trail: even someone who took over the running app couldn't change it. Only the owner login (used for upgrades and restores, kept out of the running app) or shell access to the database server could. On the Mac, one login does everything, so keep `.env` private. Changes made on the server (`python -m app.create_owner`, a backup restore, the starter data) are recorded as "server". A restore takes the trail back to the backup's time, and the newer entries are kept in the copy set aside.

## 8. Adding fields

- **Without code**: the **Columns** button on Part Master, Party Master and Bill of Material
  adds a column (text, number or date). It shows in the table, forms, import and export.
  Hide it any time; the values are kept.
- **By a developer** (a real database column, new rules or screens): change `app/models.py`, then
  `alembic revision --autogenerate -m "what changed"` and review the new file in `migrations/versions/`.
  The app applies new migrations on start.

## 9. Limits of version 1.2

- Four roles, checked by the server on every request (app/permissions.py):
  - Owner: everything.
  - Accounts: sales, parties, rates, reports, parts, item lists and sets, Stock In with a rate. No count corrections, no low/critical levels.
  - Floor: production, Stock In without a rate, count corrections and the count import. Never sees rates, costs, sales or customers.
  - Viewer: dashboard and stock, read-only, quantities only.
- A confirmed production run or sale can't be undone from the screen. Correct mistakes with
  Inventory → Adjust stock (it asks for a reason and is kept in the history).
- Sales are single-line entries. Quotations, orders, invoices and customer history are marked "Later".
- One level of components per item (no sub-assemblies yet).
- A restore brings back the whole database, not single records.

---

## For developers

- **Stack**: FastAPI, SQLAlchemy 2, Alembic, PostgreSQL (psycopg 3), openpyxl.
  Front end: plain JavaScript modules, no build step and no CDN, so it works on an office network without internet.
- **Database**: `DATABASE_URL` is required (the app never falls back to another database on its own).
  `python -m app.setup_db` checks it and, when it is empty, creates the PostgreSQL database and user and writes `.env`
  (`--admin-password` or `PGPASSWORD` for scripts). SQLite (`DATABASE_URL=sqlite:///data/aadhya.db`) still works for
  trying things out and is what the tests use by default; nothing else depends on it.
- **API docs**: <http://localhost:8000/api/docs>. Changes must send the header `X-Requested-With: aadhya-erp`
  (blocks cross-site form posts).
- **Stock rule**: every stock change goes through `post_movements()` in `app/services/inventory.py`.
  It checks the net change per part and refuses anything that would go below zero.
  PostgreSQL uses `SELECT … FOR UPDATE` row locks (SQLite runs writes one at a time with `BEGIN IMMEDIATE`).
  Sales and production check stock before they take a document number, so numbers have no gaps.
- **Tests**:
  ```
  pip install -r requirements-dev.txt
  pytest                                                  # SQLite, no server needed
  TEST_DATABASE_URL=postgresql+psycopg://…/aadhya_test \
  TEST_PG_ADMIN_URL=postgresql+psycopg://postgres:…@127.0.0.1:5432/postgres pytest   # PostgreSQL (wipes the test database)
  playwright install chromium && UI_CHECK_DATABASE_URL=postgresql+psycopg://…/aadhya_test python tests/ui_check.py
  ```

```
app/
  main.py            app, request guard (login required under /api/), error messages
  auth.py            passwords (scrypt), login sessions, wrong-password limit
  permissions.py     who is asking: current_user, require_owner
  create_owner.py    first owner / lost owner password (python -m app.create_owner)
  config.py          settings from environment / .env
  database.py        engines and sessions, plain-language connection errors
  setup_db.py        first-run database set-up and start-up check (python -m app.setup_db)
  models.py          tables
  schemas.py         request validation
  services/          business rules: inventory, production, sales, masters, import/export, dashboard
  routers/           HTTP endpoints (/api/...)
  seed.py, seed_data/  T2 starter data
  backup.py          backup and restore (python -m app.backup)
migrations/          Alembic migrations (run automatically on start)
web/                 the browser app (index.html, css/, js/pages/, js/ui/)
tests/               pytest suite and ui_check.py
start.bat, start.sh, start.command, backup.bat, backup.sh, backup.command, docker-compose.yml
```
