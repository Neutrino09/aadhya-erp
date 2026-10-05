# Project plan: Aadhya ERP v2 (online, multi-user, then sales)

Decided with Aadish on 3 Oct 2026. Update this file as phases finish.

## The aim in one paragraph
Everyone (Aadish, floor staff, accounts) opens the same web address from any network and sees the same live stock. Keep it simple. Inventory first, then sales.

## Phase 0: Get set up (small)
- Put the code in a git repository (private). Unzip v1.2.1 into the project folder next to this file.
- Run the existing tests and the app on the real Mac. v1.2.1 was never run on a real Mac, so fix whatever breaks.
- Done when: pytest passes on the Mac, `start.command` opens the app, and the result is committed.

## Phase 1: Online with logins and roles (foundation, do before anything else)
- Choose hosting with Aadish (see docs/OPEN_QUESTIONS.md): a cloud server with a managed PostgreSQL database. Compare two or three simple options on cost and effort, recommend one, and wait for his decision.
- Containerise the app (a Docker setup already exists) and deploy it with HTTPS on one web address.
- Real user accounts: each person has their own login, hashed passwords, safe sessions, login rate limiting, owner can add, disable and reset users. Replace the single shared login.
- The four roles in CLAUDE.md, enforced on the server for every route. Screens hide what a role cannot use, but the server is the real gate.
- Audit trail: who did what and when for stock movements, production, sales and user changes.
- Automatic daily database backups with a tested restore. Secrets in environment settings only.
- Start fresh online: copy the setup only (parts, items, set T2-SET, parties if any). Opening stock is entered again through the stock count import.
- Done when: owner, a floor user and an accounts user can each log in from a phone on mobile data, each sees only what their role allows, a backup restores correctly, and the tester and reviewer agents both pass it.

## Phase 2: Inventory, simple and real time
- Opening stock count entered for every part, low and critical levels set.
- Floor flow on a phone: Record a set, stock in against an invoice, with as few taps as possible.
- Dashboard updates live for everyone (it refreshes every 15 seconds today; keep it that way unless it proves too slow).
- Done when: floor staff record real production for a week and stock matches a physical count.

## Phase 3: Sales
Build in this order, each one usable on its own:
1. Customers (parties) with the details an invoice needs.
2. Sales invoices with GST: numbering, tax lines, printable PDF. Stock reduces when the invoice is confirmed. Invoice fields and tax rules come from Aadish and his accountant (see open questions); do not assume them.
3. Customer payments and outstanding balance per customer.
4. Dispatch against the FML plan: planned vs produced vs dispatched, per day and per month.
5. Sales reports and dashboard: sales by customer, item and month, and margin against material cost.
- Done when: accounts can raise an invoice, record the payment, and see what each customer owes, without help.

## Later, not now
- Outside-vendor vs local-consumable stock split with reorder points and "order now" warnings. Done in part on 6 Oct 2026: each part's source and delivery days, and suggested low and critical levels from the monthly plan. Still later: vendor names, pack size, minimum order and order frequency (option C).
- Purchase orders from the FML plan, GRN vs invoice matching.
- T3 hatrack and the URBANIA project.
- Multi-level BOM, undo for confirmed documents.

## Out of scope unless Aadish asks
- Native phone apps, payroll, full accounting ledgers.

## How agents are used
- tester: writes and runs tests after each change and reports real results.
- reviewer: reads each change before Aadish hears it is done and checks stock and money logic, permissions and security.
- No other agents for now. Add more only if the app grows enough to need them.
