# Open questions for Aadish

Ask these in plain words when the work reaches them. Never guess an answer. Move a question to docs/DECISIONS.md once answered.

## Needed before Phase 1 can finish
- Hosting: which provider? Claude Code compares two or three options (cost per month, effort, India region) and Aadish decides. What monthly budget is acceptable?
- Web address: own domain name, or the provider's address to start?
- How many people will log in, roughly, and who is the first floor user and accounts user?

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
