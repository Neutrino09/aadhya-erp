# Putting Aadhya ERP online on DigitalOcean (Bangalore)

Decided with Aadish (docs/DECISIONS.md, 3 to 5 Oct 2026): App Platform runs the app from the private
GitHub repository Neutrino09/aadhya-erp, with a managed PostgreSQL database in BLR1, at
erp.aadhyashaktitechnocraft.com. Claude Code does the set-up with Aadish; this file is the checklist,
so the same steps can be repeated or checked later.

## 1. Database (Databases → Create → PostgreSQL 18, Bangalore, 1 GB)
1. Create the database `aadhya` (Users & Databases tab).
2. Create two users on the same tab: `aadhya_owner` (owns the tables; upgrades and restores) and
   `aadhya_app` (what the running app uses). DigitalOcean shows each password once: put them straight
   into the App Platform settings below, and keep them in a password manager. Never in GitHub.
3. Once, as the administrator `doadmin` (from the Mac: `psql "<doadmin connection string>"`):
   ```sql
   GRANT USAGE, CREATE ON SCHEMA public TO aadhya_owner;
   REVOKE CREATE ON SCHEMA public FROM PUBLIC;
   ```
   Check (every column must be false):
   ```sql
   SELECT rolname, rolsuper, rolcreaterole, rolbypassrls FROM pg_roles WHERE rolname LIKE 'aadhya%';
   SELECT pg_has_role('aadhya_app', 'aadhya_owner', 'MEMBER'),
          has_schema_privilege('aadhya_app', 'public', 'CREATE'),
          has_database_privilege('aadhya_app', 'aadhya', 'CREATE');
   ```
   `python -m app.prepare_db` checks the same things and refuses to go on if any is true.
4. The doadmin password is never put into App Platform. It is for one-off administrator work only.
5. Trusted sources (database → Network Access, or Settings → Trusted sources): the app `aadhya-erp`, added
   by hand after the app exists. Linking the database in the app spec did not add it (5 Oct 2026); without it
   the upgrade step fails with "server closed the connection unexpectedly". Add the Mac's address only for
   administrator work or a restore from the Mac, and remove it afterwards.

## 2. App (Create → App Platform → Git repository, GitHub → Neutrino09/aadhya-erp, branch main)
The create screens are a form: skip their database offer (dev database or attaching aadhya-db would hand
over doadmin), create the app with the defaults, then Settings → App Spec → Edit and paste
`deploy/digitalocean-app-spec.yaml` with the two passwords filled in. Everything below is in that file.
- **Job, kind PRE_DEPLOY**, run command `python -m app.prepare_db`. Component-level (not app-level)
  settings, both encrypted:
  - `MIGRATION_DATABASE_URL` = the aadhya_owner connection string
  - `DATABASE_URL` = the aadhya_app connection string
  It upgrades the database and sets the app login's rights before every deploy; if it fails, the
  deploy stops and the running version stays. (DigitalOcean's docs don't spell this out; checked on
  5 Oct 2026 against their community answers. Watch the first failed deploy to confirm.)
- **Web service** (1 GB, 1 instance, port 8000, health check `/api/health`). Settings:
  - `DATABASE_URL` = the aadhya_app connection string (encrypted). Not the bindable
    `${db.DATABASE_URL}`, which would hand over doadmin.
  - `COOKIE_SECURE=true`, `FORWARDED_ALLOW_IPS=*` (only the load balancer can reach the app),
    `AUTO_SEED=false`, `COMPANY_NAME=Aadhya`.
  - **Never `MIGRATION_DATABASE_URL`.** The app refuses to start online if it finds it: the owner
    login in the running app would let anyone who took it over switch the audit trail's guard off.
  - Connect to the database directly (not through a DigitalOcean connection pool).
- Domain: add `erp.aadhyashaktitechnocraft.com`. App Platform shows a CNAME target; add it at GoDaddy:
  type CNAME, name `erp`, value = that target without `https://` (on 5 Oct 2026:
  `aadhya-app-grt2y.ondigitalocean.app`). Nothing else at GoDaddy changes (the Google Workspace
  email records stay as they are). App Platform then issues the HTTPS certificate itself.

## 3. First start
1. Owner login, from the app's Console tab in App Platform:
   `python -m app.create_owner --username amitjain --name "Aadish Jain"`
2. Opening setup: copy parts, items and the set T2-SET; opening stock is counted again through the
   stock-count import (PROJECT_PLAN.md, Phase 1).
3. Check from a phone on mobile data: owner, a floor user and an accounts user each see only what
   their role allows.

## 4. Backups and restore online
- DigitalOcean backs the database up every day and keeps 7 days, with restore to any point in time
  (Databases → Backups). That is the normal way back, and it restores into a new database cluster.
- A restore of one of the app's own backup files (`python -m app.backup --restore FILE`) runs from the
  Mac, because the app's container has no pg_restore:
  1. Stop the app: App Platform → web service → scale to 0, or the restore refuses.
  2. Add the Mac's address to the database's Trusted sources.
  3. In the Mac's `.env`, temporarily: `MIGRATION_DATABASE_URL` = aadhya_owner and `DATABASE_URL` =
     aadhya_app, both for the DigitalOcean database. The restore refuses if the two point at
     different databases, and names the database before it asks for YES.
  4. Run the restore. It sets the app login's rights again and notes the restore in the audit trail.
  5. Put the Mac's `.env` back as it was, remove the Mac from Trusted sources, and scale the app up.
- **Rehearse a restore** (do it once now and then, e.g. monthly: a backup nobody has restored is only a hope). From the Mac,
  with Postgres.app running; nothing online is changed, the live database is only read:
  1. Database → Network Access (Trusted sources): add the Mac's current address (`curl https://api.ipify.org`).
  2. In Terminal, in the project folder, with the app login's connection string from your password manager (the
     leading space keeps it out of the shell history):
     ` DATABASE_URL='postgresql://aadhya_app:PASSWORD@HOST:25060/aadhya?sslmode=require' .venv/bin/python -m app.rehearse_restore`
  3. It takes a backup, restores it into a temporary database on the Mac, runs the app's migrations on it, checks the
     tables, the audit trail's guard, the stock sums and the document numbers, prints PASS or FAIL for each, and removes the
     temporary database. Every line should say PASS.
  4. Remove the Mac's address from Trusted sources again.
  DigitalOcean's own daily backups (point-in-time restore into a new cluster) are a different path: that one is tested by
  doing it once from the control panel when it matters, and costs a second database while it runs.
- The Mac's PostgreSQL client tools must be at least the server's version. Both are 18 (Postgres.app 18.6 on the Mac).
