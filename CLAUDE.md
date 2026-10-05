# Aadhya ERP: guide for Claude Code

## What this project is
A simple manufacturing ERP for Aadish's company (Aadhya): real-time inventory, production and sales. Today it makes the T-2 bus hatrack (LH + RH) for FML; T-3 and the URBANIA project (with Ace) come later.

Stack: FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 18 (psycopg 3; the Mac and DigitalOcean both run 18), plain JavaScript front end (no build step, no CDN), pytest. Current version: v1.2.1, built and tested outside a real Mac, running on Aadish's Mac only.

## Current goal (read docs/PROJECT_PLAN.md before starting any work)
1. Put the app online so the owner, floor staff and accounts can use it from anywhere (any network, phone or PC), with logins and roles.
2. Keep inventory simple and real time.
3. Then build sales: GST invoices, customer payments and outstanding balance, dispatch against the FML plan, sales reports.

## Roles (enforced on the server, never only hidden in the screen)
- Owner (Aadish): everything, including users, settings, rates and reports.
- Floor: record production and stock only. Never sees rates, costs, sales or customer data.
- Accounts: sales, parties, rates and reports. Cannot change stock counts or settings.
- Viewer: read-only dashboard and stock.

## How to work with Aadish
- He wants the finished thing, not a draft with gaps. Never leave placeholders or "fill this in yourself" in anything he will use or send.
- Never guess a business detail (rates, units, GST details, part numbers, vendor data, volumes). Ask him, using docs/OPEN_QUESTIONS.md as the running list.
- He is technical (Python, FastAPI, AWS, Docker) but the floor and accounts staff are not. Screens and messages for them use plain words.
- Say clearly what was tested and what was not (for example "not run on a real Mac").

## Workflow for every task
1. Read docs/PROJECT_PLAN.md and docs/CURRENT_STATE.md. Do one small task at a time.
2. Implement it. Commit in small steps with clear messages.
3. Hand the change to the **tester** agent (writes and runs tests, reports real results).
4. Hand it to the **reviewer** agent (read-only review for stock/money correctness, permissions, security, migrations).
5. Fix what they find, then report to Aadish in two or three sentences: what changed, what was tested, what is still open.
6. Update docs/CURRENT_STATE.md and docs/DECISIONS.md. Add any new question for Aadish to docs/OPEN_QUESTIONS.md.

## Rules that must never be broken
- Every stock change goes through `post_movements()`. Never write the inventory balance directly.
- Stock can never go negative. Anything that would do so is blocked with "Insufficient Stock".
- Sales, production and sets check stock before taking a document number, so numbers have no gaps.
- Database changes only through new Alembic migrations. Never edit a migration that has already run.
- Money and quantities use Decimal, never float. Show numbers in Indian format.
- A recorded set, a used part and an item in a set cannot be deleted; make them inactive instead.
- No secrets in the repository. No default or shared passwords once the app is online.
- Permission checks live on the server for every route that changes or reveals data.

## Useful commands (check README.md for the rest)
- Start on the Mac: double-click `start.command`, or `./start.sh`
- Backup: `backup.command` or `./backup.sh`
- Tests: `pytest` (PostgreSQL; some tests are SQLite-only and skipped), browser check: `tests/ui_check.py`
- Mac database set-up (first time only): `.venv/bin/python -m app.setup_db --admin-user amitjain`

## Where things are written down
- docs/PROJECT_PLAN.md: phases, what "done" means for each, what is out of scope
- docs/CURRENT_STATE.md: what v1.2.1 does, architecture, starter data
- docs/DECISIONS.md: decisions made and why
- docs/OPEN_QUESTIONS.md: what Aadish still has to answer
- .claude/agents/: the tester and reviewer agents
