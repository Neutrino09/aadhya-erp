# Open questions for Aadish

Ask these in plain words when the work reaches them. Never guess an answer. Move a question to docs/DECISIONS.md once answered.

## From Phase 0 (3 Oct 2026)
- This Mac already had a database called `aadhya` (49 parts, the T2 items and set, and 2 stock movements) from an earlier copy of the app, probably the folder "aadhya-erp" or "aadhya-erp 2" in Downloads. Is any of that real data to keep? If not, should the old database and the two old folders be removed? Phase 0 used a new database `aadhya_p0` and left it alone.
- The plan says a private git repository. It is local only right now. Should it go to a private GitHub repository, and under which account?
- PostgreSQL version: the Mac runs 18.6, but the docs and Docker set-up say 16. All tests pass on 18. Which version should the online database use? 18 is suggested, so the Mac and the server match. Backups made on the Mac with PostgreSQL 18 may not restore into a 16 server.

## Needed before Phase 1 can finish
- Hosting is decided: DigitalOcean (see DECISIONS.md). Before deploying, Aadish needs to:
  (1) open a DigitalOcean account with billing;
  (2) decide where the code lives for App Platform to deploy from: a private GitHub repository (which account?) or DigitalOcean's own container registry;
  (3) confirm the address erp.aadhyashaktitechnocraft.com, or name another;
  (4) have access to GoDaddy's DNS settings, to add one CNAME record.
- Is a login lasting 14 days without use (30 days at most) right for the floor phones, or should it be shorter?
- How many people will log in, roughly, and who is the first floor user and accounts user?

## Small, any time
- Custom columns such as "Drawing No." are hidden from Floor and Viewer for now, in case a column holds a price. Should some columns be shown to the floor? If yes, each column gets a "Floor can see this" switch.

## Needed before Phase 3 (sales)
- GST: company GSTIN and state, HSN code for each item, tax rate(s), invoice number format and whether it restarts each financial year, invoice layout and letterhead.
- Does e-invoicing or an e-way bill apply to this company? Confirm with the accountant before building anything for it.
- Customers: full details for FML, Ace and any others that an invoice needs (name, address, GSTIN, payment terms).
- Payments: payment modes, advances, part payments, credit notes or returns?
- Dispatch: is there a delivery challan, and does dispatch happen before or after the invoice?

## From the first build (still open)
- Four flagged rates and units: ABS10003 rate 3.07 (looks like kg), AM10303 rate 0, AP10003 Lens Cover unit, WF10001/WF10002 fabric unit.
- Opening stock count for every part, and low and critical levels.
- FML's daily minimum: 12 sets or 12 hatracks?
- Outside-vendor parts list (vendor, city, lead time, unit and pack, minimum order, order frequency, current stock) and the monthly volume.
- The five questions in the plan doc "Aadhya Stores: plan for T2, T3 and Urbania": same-day logging, current counts, material taken without a production entry, the 10 most critical parts, who enters on which device.
- Real part numbers for the 11 TMP- parts (not urgent).
