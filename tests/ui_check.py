"""Browser check of the real UI on a fresh database (the T2 starter data loads on start).

It starts the app on a spare port, creates an owner login, then clicks through: the login
screen (wrong password, then right), Part Create (with
validation and a duplicate), Party Create, stock-count import, Stock In,
production (allowed and blocked), sales (blocked and saved), the Home
dashboard, delete rules, a custom column, Excel export, suggested stock levels (delivery days,
sets a month, apply), and Users (the owner adds a floor user, who logs in with the temporary
password and must choose their own).

    pip install playwright && playwright install chromium
    python tests/ui_check.py

Options (environment variables):
    UI_CHECK_DATABASE_URL  run against PostgreSQL instead of a temporary SQLite file.
                           Its public schema is wiped first, so use an empty test database.
    UI_CHECK_PORT          port for the temporary server (default 8766)
    CHROMIUM_PATH          use this Chromium instead of Playwright's own
"""
import asyncio
import contextlib
import http.cookiejar
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import openpyxl
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
SCR = Path(tempfile.mkdtemp(prefix="aadhya-ui-check-"))
PORT = int(os.getenv("UI_CHECK_PORT", "8766"))
BASE = f"http://127.0.0.1:{PORT}"
DATABASE_URL = os.getenv("UI_CHECK_DATABASE_URL", "")

passed = []
SHOT = {}  # the browser page, for a screenshot when a step fails
SERVER_LOG = SCR / "server.log"  # the app's own output (a pipe nobody reads can fill up and stall it)
API_LOG = []  # the last API responses the browser saw, printed when a step fails


@contextlib.asynccontextmanager
async def playwright_kept_open():
    """Like `async with async_playwright()`, but a failing step gets its screenshot taken
    while the browser is still open (afterwards it is too late)."""
    p = await async_playwright().start()
    try:
        yield p
    except BaseException:
        await save_failure()
        raise
    finally:
        await p.stop()


async def save_failure():
    page = SHOT.pop("page", None)
    if page is None:
        return
    try:
        await page.screenshot(path=str(SCR / "failure.png"), full_page=True)
        print(f"Screenshot of the failing step: {SCR / 'failure.png'}", flush=True)
        dialogs = page.locator(".dialog")
        if await dialogs.count():
            print("Open dialog text:\n" + (await dialogs.last.inner_text())[:1500], flush=True)
    except Exception as exc:  # noqa: BLE001 - the browser may already be gone
        print(f"(no screenshot: {exc})", flush=True)
    print("Last API responses:\n  " + "\n  ".join(API_LOG[-12:]), flush=True)
    print(f"Server output: {SERVER_LOG}", flush=True)
OWNER, OWNER_PASSWORD = "owner", "ui-check-owner-pass"
JAR = http.cookiejar.CookieJar()
OPENER = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(JAR))


def ok(msg):
    passed.append(msg)
    print("PASS", msg, flush=True)


def get(path):
    with OPENER.open(BASE + path) as r:
        return json.loads(r.read())


def post(path, body):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "X-Requested-With": "aadhya-erp"})
    with OPENER.open(req) as r:
        return json.loads(r.read())


def inv(part_no):
    return next(r for r in get("/api/inventory") if r["part_no"] == part_no)


async def main():
    url = DATABASE_URL or f"sqlite:///{SCR / 'ui-check.db'}"
    if DATABASE_URL:
        from sqlalchemy import create_engine, text

        engine = create_engine(DATABASE_URL)
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
        engine.dispose()
    env = {**os.environ, "DATABASE_URL": url, "AUTO_SEED": "true", "COOKIE_SECURE": "false"}
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(PORT), "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=SERVER_LOG.open("wb"), stderr=subprocess.STDOUT,
    )
    try:
        for _ in range(120):
            try:
                get("/api/health")
                break
            except Exception:
                if server.poll() is not None:
                    sys.exit("The app didn't start:\n" + SERVER_LOG.read_text(errors="replace"))
                time.sleep(0.25)
        subprocess.run(
            [sys.executable, "-m", "app.create_owner", "--username", OWNER, "--name", "Test Owner"],
            cwd=ROOT, env={**env, "OWNER_PASSWORD": OWNER_PASSWORD}, check=True, capture_output=True,
        )
        post("/api/auth/login", {"username": OWNER, "password": OWNER_PASSWORD})
        # ---- fresh database: seed loaded
        parts = get("/api/parts")
        items = get("/api/items")
        assert len(parts) == 49, len(parts)
        assert [i["item_code"] for i in items] == ["AS-60110", "AS-60111"], items
        assert all(abs(i["total_cost"] - 17547.96) < 0.005 for i in items), items
        assert get("/api/parties") == [], "no parties expected on a fresh start"
        ok("fresh start: 49 parts, 2 items at 17,547.96, no parties")

        # stock-count file for 3 hatracks' worth of every component, Lens Cover left at 0
        lines = get(f"/api/items/{items[0]['id']}")["lines"]
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["Aadhya opening stock"])  # title row above the header
        ws.append(["Part No.", "Counted Qty", "Rate", "Low Level", "Critical Level"])
        for ln in lines:
            counted = 0 if ln["part_no"] == "AP10003" else round(ln["qty"] * 3, 4)
            ws.append([ln["part_no"], counted, ln["rate"], round(ln["qty"] * 2, 4), round(ln["qty"], 4)])
        xlsx = SCR / "opening_stock.xlsx"
        wb.save(xlsx)

        async with playwright_kept_open() as p:
            chromium = os.getenv("CHROMIUM_PATH")
            browser = await p.chromium.launch(executable_path=chromium) if chromium else await p.chromium.launch()
            ctx = await browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
            pg = await ctx.new_page()
            SHOT["page"] = pg
            pg.on("response", lambda r: API_LOG.append(f"{r.request.method} {r.url.replace(BASE, '')} -> {r.status}")
                  if "/api/" in r.url else None)
            errors = []
            pg.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
            pg.on("console", lambda m: errors.append(f"console {m.type}: {m.text}") if m.type == "error" else None)

            async def goto(route):
                await pg.goto(f"{BASE}/#/{route}")
                await pg.wait_for_load_state("networkidle")
                await pg.wait_for_timeout(300)

            async def toast(text):
                await pg.locator(".toast", has_text=text).first.wait_for(timeout=5000)

            dlg = pg.locator(".dialog").last

            async def dialog_ready():
                # The dialog moves focus to its first field on the next animation frame. On a busy page that
                # frame can come late and pull focus away mid-typing (text lands in the wrong field), so
                # wait for the focus to arrive before filling anything.
                await dlg.wait_for()
                await pg.wait_for_function(
                    "() => { const d = [...document.querySelectorAll('.dialog')].pop();"
                    " return !!d && d.contains(document.activeElement); }"
                )

            # ---- Login screen: nothing shows before logging in
            await goto("home")
            await pg.locator(".login-card").wait_for()
            assert await pg.locator("#menu").is_hidden()
            await pg.get_by_label("User name").fill(OWNER)
            await pg.get_by_label("Password").fill("not-the-password")
            await pg.locator(".login-form .btn.primary").click()
            await pg.locator(".login-card .strip.error", has_text="Wrong user name or password").wait_for()
            await pg.get_by_label("Password").fill(OWNER_PASSWORD)
            await pg.locator(".login-form .btn.primary").click()
            await pg.locator(".user-btn", has_text="Test Owner").wait_for()
            ok("login screen: wrong password refused, right password opens the app")

            # ---- Home on an empty stock
            await goto("home")
            assert await pg.locator(".kpi", has_text="Total items").locator(".kpi-value").inner_text() == "49"
            assert "₹0" in await pg.locator(".kpi", has_text="Inventory stock value").inner_text()
            ok("home dashboard loads on a fresh database")

            # ---- New -> Part Create (validation, create, duplicate)
            await pg.click("button.menu-btn:has-text('New')")
            await pg.click(".dropdown-item:has-text('Part Create')")
            await dialog_ready()
            await dlg.locator(".dialog-foot .btn.primary").click()
            assert await dlg.locator(".field-error:visible").count() == 4
            await dlg.get_by_label("Part No.").fill("E2E-001")
            await dlg.get_by_label("Part Name").fill("Test Bracket")
            await dlg.get_by_label("Category").fill("Sheet Metal")
            await dlg.get_by_label("Unit").fill("Nos")
            await dlg.locator(".dialog-foot .btn.primary").click()
            await toast("Part E2E-001 created")
            ok("Part Create: required-field errors, then create")

            await pg.click("button.menu-btn:has-text('New')")
            await pg.click(".dropdown-item:has-text('Part Create')")
            await dialog_ready()
            await dlg.get_by_label("Part No.").fill("ap10001")
            await dlg.get_by_label("Part Name").fill("Duplicate")
            await dlg.get_by_label("Category").fill("Plastic Moulded")
            await dlg.get_by_label("Unit").fill("Nos")
            await dlg.locator(".dialog-foot .btn.primary").click()
            await dlg.locator(".strip.error").wait_for()
            dup = await dlg.locator(".strip.error").inner_text()
            assert re.search(r"already", dup, re.I), dup
            await pg.keyboard.press("Escape")
            ok(f"Part Create blocks a duplicate Part No. (case-insensitive): {dup.strip()}")

            # ---- New -> Party Create
            await pg.click("button.menu-btn:has-text('New')")
            await pg.click(".dropdown-item:has-text('Party Create')")
            await dialog_ready()
            await dlg.get_by_label("Party Code").fill("FML")
            await dlg.get_by_label("Party Name").fill("Force Motors Ltd")
            await dlg.get_by_label("Party Type").select_option("Customer")
            await dlg.get_by_label("Email").fill("not-an-email")
            await dlg.locator(".dialog-foot .btn.primary").click()
            await dlg.locator(".field-error:visible", has_text="Email").wait_for()
            await dlg.get_by_label("Email").fill("purchase@example.com")
            await dlg.locator(".dialog-foot .btn.primary").click()
            await toast("Party FML created")
            ok("Party Create: email check, then create")

            # ---- Party details: a mistyped GSTIN is refused; a right one fills state and PAN; the owner saves bank details
            await goto("parties")
            await pg.locator("tr", has_text="FML").get_by_title("Edit", exact=True).click()
            await dialog_ready()
            await dlg.get_by_label("GSTIN").fill("27AAPFU0939F1ZX")  # looks right, but its last character doesn't match
            await dlg.locator(".dialog-foot .btn.primary").click()
            await dlg.locator(".strip.error", has_text="doesn't look right").wait_for()
            await dlg.get_by_label("GSTIN").fill("27aapfu0939f1zv")
            await dlg.get_by_label("GSTIN").press("Tab")
            assert await dlg.get_by_label("State", exact=True).input_value() == "27"
            assert await dlg.get_by_label("PAN", exact=True).input_value() == "AAPFU0939F"
            await dlg.get_by_label("Payment days").fill("30")
            await dlg.get_by_label("Account holder").fill("Force Motors Ltd")
            await dlg.get_by_label("Bank name").fill("HDFC Bank")
            await dlg.get_by_label("Account number").fill("50100123456789")
            await dlg.get_by_label("IFSC").fill("HDFC0001234")
            await dlg.locator(".dialog-foot .btn.primary").click()
            await toast("Party FML saved")
            fml = next(p for p in get("/api/parties") if p["party_code"] == "FML")
            assert (fml["gstin"], fml["state_code"], fml["pan"], fml["payment_days"], fml["bank_ifsc"]) == \
                ("27AAPFU0939F1ZV", "27", "AAPFU0939F", 30, "HDFC0001234"), fml
            await pg.locator("tr", has_text="FML").locator("td", has_text="27AAPFU0939F1ZV").wait_for()
            ok("Party details: a mistyped GSTIN is refused; the right one fills state and PAN; bank details and payment days saved")

            # a corrected GSTIN replaces the state and PAN that the old one gave (no need to clear them by hand)
            await pg.locator("tr", has_text="FML").get_by_title("Edit", exact=True).click()
            await dialog_ready()
            await dlg.get_by_label("GSTIN").fill("29AAGCB7383J1Z4")
            await dlg.get_by_label("GSTIN").press("Tab")
            assert await dlg.get_by_label("State", exact=True).input_value() == "29"
            assert await dlg.get_by_label("PAN", exact=True).input_value() == "AAGCB7383J"
            await dlg.locator(".dialog-foot .btn.primary").click()
            await pg.locator("tr", has_text="FML").locator("td", has_text="29AAGCB7383J1Z4").wait_for()  # the table shows the saved GSTIN
            fml = next(p for p in get("/api/parties") if p["party_code"] == "FML")
            assert (fml["gstin"], fml["state_code"], fml["pan"], fml["bank_ifsc"]) == ("29AAGCB7383J1Z4", "29", "AAGCB7383J", "HDFC0001234"), fml
            ok("Party details: correcting the GSTIN replaces the state and PAN it had filled in; the bank details stay")

            # ---- Inventory: import opening stock (title row above header)
            await goto("inventory")
            await pg.click("button:has-text('Import stock count')")
            await dialog_ready()
            await dlg.locator("input[type=file]").set_input_files(str(xlsx))
            await dlg.locator("button:has-text('Check file')").click()
            await dlg.locator(".strip.success", has_text="File looks good").wait_for()
            await dlg.locator("button:has-text('Import')").click()
            await toast("Imported:")
            assert inv("AP10001")["qty_on_hand"] == 15 and inv("AP10003")["qty_on_hand"] == 0
            assert inv("AP10001")["min_level"] == 10 and inv("AP10001")["critical_level"] == 5
            ok("stock-count import via the dialog (check, then import)")

            # ---- Stock In through the dialog
            await pg.click(".page-actions button:has-text('Stock In')")
            await dialog_ready()
            combo = dlg.get_by_placeholder("Search part no. or name")
            await combo.fill("AP10003")
            await pg.keyboard.press("Enter")
            await dlg.get_by_label("Quantity received").fill("15")
            await dlg.get_by_label("Rate per unit").fill("63")
            await dlg.get_by_label("Invoice / GRN no.").fill("GRN-001")
            await dlg.locator("button:has-text('Save Stock In')").click()
            await toast("AP10003: +15")
            assert inv("AP10003")["qty_on_hand"] == 15
            ok("Stock In: +15 Lens Cover")

            # ---- Production Planning
            await goto("production")
            assert await pg.locator(".tab[aria-selected=true]").inner_text() == "Record a set"  # the daily action comes first
            await pg.click(".tab:has-text('Single item')")
            qty = pg.locator(".prod-form input[type=number]")
            await qty.fill("2")
            await pg.locator(".strip.success", has_text="All 47 components are in stock").wait_for()
            await pg.click("button:has-text('Confirm production')")
            await dialog_ready()
            await dlg.locator(".dialog-foot .btn.primary").click()
            await toast("PRD-000001 posted")
            assert inv("AS-60110")["qty_on_hand"] == 2
            assert inv("AP10001")["qty_on_hand"] == 5  # 15 - 2 x 5
            assert inv("AP10003")["qty_on_hand"] == 5  # 15 - 2 x 5
            ok("production of 2 x AS-60110 consumed components and added finished stock")

            await qty.fill("5")
            await pg.locator(".strip.error", has_text="Insufficient Stock").wait_for()
            assert await pg.locator("button:has-text('Confirm production')").is_disabled()
            short_rows = await pg.locator("tr.row-short").count()
            assert short_rows == 47, short_rows
            ok("production of 5 is blocked: Insufficient Stock, confirm disabled, 47 short rows")

            # ---- Record a set: LH + RH together; one hatrack's worth is left, a set needs two
            await pg.click(".tab:has-text('Record a set')")
            await qty.fill("1")
            short = pg.locator(".strip.error", has_text="short for 1 × T2-SET (1 × AS-60110 + 1 × AS-60111)")
            await short.wait_for()
            assert "and 44 more parts" in await short.inner_text()  # names the first three short parts
            assert await pg.locator("button:has-text('Record set')").is_disabled()
            assert await pg.locator("tr.row-short").count() == 47
            await pg.click(".tab:has-text('Single item')")  # the screen remembers the last tab (checked further down)
            ok("Record a set: 1 × T2-SET blocked while stock covers only one hatrack; short parts named")

            # ---- Sales
            await goto("sales")
            await pg.click(".page-actions button:has-text('New Sale')")
            await dialog_ready()
            await dlg.get_by_placeholder("Search party code or name").fill("FML")
            await pg.keyboard.press("Enter")
            await dlg.get_by_placeholder("Search part no. or name").fill("AS-60110")
            await pg.keyboard.press("Enter")
            await dlg.get_by_label("Quantity").fill("5")
            await dlg.get_by_label("Rate per unit").fill("25381.53")
            await dlg.locator("button:has-text('Save Sale')").click()
            await dlg.locator(".strip.error", has_text="Insufficient Stock").wait_for()
            ok("sale of 5 blocked: " + (await dlg.locator(".strip.error").inner_text()).strip())
            await dlg.get_by_label("Quantity").fill("1")
            amount = await dlg.locator("input[readonly]").input_value()
            assert amount == "₹25,381.53", amount
            await dlg.locator("button:has-text('Save Sale')").click()
            await toast("SAL-000001 saved")
            assert inv("AS-60110")["qty_on_hand"] == 1
            ok("sale of 1 x AS-60110 saved; finished stock 2 -> 1")

            # ---- Home reflects everything
            await goto("home")
            sales_kpi = await pg.locator(".kpi", has_text="Total sales").locator(".kpi-value").inner_text()
            assert sales_kpi == "₹25,382", sales_kpi
            assert await pg.locator("td", has_text="SAL-000001").count() >= 1 or await pg.locator(".cell-main", has_text="SAL-000001").count() >= 1
            assert await pg.locator(".cell-main", has_text="PRD-000001").count() == 0  # production shows in movements by part
            moves = await pg.locator(".card", has_text="Recent inventory transactions").inner_text()
            assert "Sale" in moves and "SAL-000001" in moves, moves[:300]
            await pg.screenshot(path=str(SCR / "home-after.png"), full_page=True)
            ok(f"home: total sales {sales_kpi}, recent sale and movements listed")

            # ---- Part Master: used part can't be deleted, unused one can
            await goto("parts")
            await pg.get_by_placeholder("Search part no., name, description…").fill("AP10001")
            await pg.locator("tr", has_text="AP10001").get_by_title("More actions").click()
            assert await pg.locator(".popmenu button:has-text('Delete')").is_disabled()
            await pg.keyboard.press("Escape")
            await pg.get_by_placeholder("Search part no., name, description…").fill("E2E-001")
            await pg.locator("tr", has_text="E2E-001").get_by_title("More actions").click()
            await pg.click(".popmenu button:has-text('Delete')")
            await dialog_ready()
            await dlg.locator(".dialog-foot .btn.danger").click()
            await toast("E2E-001 deleted")
            ok("Part Master: Delete disabled for a used part; unused part deleted")

            # ---- A temporary (TMP-) code is edited in Part Master; stock, history and item lines follow
            await goto("items/1")
            assert await pg.locator("tbody .temp-note").count() == 11
            await goto("parts")
            search = pg.get_by_placeholder("Search part no., name, description…")
            await search.fill("TMP-")
            await pg.wait_for_timeout(500)
            assert await pg.locator("table.data tbody tr").count() == 11
            assert await pg.locator("table.data tbody .temp-note").count() == 11
            held = inv("TMP-SEALANT")["qty_on_hand"]
            assert held == 1, held  # 3 counted, 2 used by the production above
            await search.fill("TMP-SEALANT")
            await pg.wait_for_timeout(500)
            await pg.locator("tr", has_text="TMP-SEALANT").get_by_title("Edit", exact=True).click()
            await dialog_ready()
            await dlg.get_by_label("Part No.").fill("PU-SEAL-01")
            await dlg.locator(".dialog-foot .btn.primary").click()
            await toast("Part PU-SEAL-01 saved")
            await search.fill("TMP-")
            await pg.wait_for_timeout(500)
            assert await pg.locator("table.data tbody tr").count() == 10
            assert inv("PU-SEAL-01")["qty_on_hand"] == held
            sealant_id = inv("PU-SEAL-01")["part_id"]
            moves = get(f"/api/inventory/transactions?part_id={sealant_id}")
            assert len(moves) >= 2 and all(m["part_no"] == "PU-SEAL-01" for m in moves), moves
            await goto("items/1")
            assert await pg.locator("tr", has_text="PU-SEAL-01").count() == 1
            assert await pg.locator("tr", has_text="TMP-SEALANT").count() == 0
            assert await pg.locator("tbody .temp-note").count() == 10
            await goto("inventory")
            await pg.get_by_placeholder("Search part no. or name…").fill("PU-SEAL-01")
            await pg.wait_for_timeout(500)
            assert await pg.locator("table.data tbody tr", has_text="PU-SEAL-01").count() == 1
            ok("TMP-SEALANT renamed to PU-SEAL-01 in Part Master: stock, history and item lines follow; 10 temporary codes left")
            await goto("parts")  # the steps below work on Part Master

            # ---- Custom column without code changes
            await pg.click(".page-actions button:has-text('Columns')")
            await dialog_ready()
            await dlg.get_by_placeholder("e.g. Drawing Number").fill("Drawing No.")
            await dlg.locator("button:has-text('Add column')").click()
            await toast('Column "Drawing No." added')
            await dlg.locator("button:has-text('Done')").click()
            await pg.locator("th", has_text="Drawing No.").wait_for()
            ok("Columns: 'Drawing No.' added and shown in Part Master")

            # ---- Export
            async with pg.expect_download() as info:
                await pg.click(".page-actions button:has-text('Export')")
            download = await info.value
            out = SCR / "part_master.xlsx"
            await download.save_as(out)
            ws = openpyxl.load_workbook(out).active
            header = [c.value for c in ws[1]]
            assert "Part No." in header and "Drawing No." in header, header
            assert ws.max_row == 50, ws.max_row  # header + 49 parts
            ok(f"Part Master export: {ws.max_row - 1} parts, columns {header}")

            # ---- Bill of Material: products on the left; T2 opens to its LH and RH in tabs
            await goto("items/1")
            foot = await pg.locator("tfoot").inner_text()
            head = await pg.locator(".detail-figs").last.inner_text()  # the item's figures (the product above has its own)
            assert "₹17,547.96" in foot and "₹17,547.96" in head, (foot, head)
            ok("Bill of Material: footer sum equals cost per item (₹17,547.96)")
            await goto("items")
            assert "Bill of Material" in await pg.locator(".page-title").first.inner_text()
            product = pg.locator(".item-list button", has_text="T2-SET")
            await product.wait_for()
            assert "2 items" in await product.inner_text() and "₹35,095.92 per set" in await product.inner_text(), await product.inner_text()
            assert await pg.locator(".item-list button", has_text="AS-60110").count() == 0  # the list shows products, not every item
            tabs = pg.locator(".tabs .tab")
            assert await tabs.count() == 2 and await pg.locator(".tab[aria-selected=true]", has_text="AS-60110").count() == 1
            await tabs.nth(1).click()
            await pg.locator(".tab[aria-selected=true]", has_text="AS-60111").wait_for()
            assert await pg.locator(".detail-head h2", has_text="AS-60111").count() == 1
            ok("Bill of Material: the list shows the product T2-SET (2 items, ₹35,095.92 per set); it opens to LH and RH tabs")
            # two products can share an item: each opens as itself
            lh_item = next(i for i in get("/api/items") if i["item_code"] == "AS-60110")
            spare = post("/api/sets", {"code": "Z-SPARE-LH", "name": "Spare LH hatrack", "notes": "", "lines": [{"item_id": lh_item["id"], "qty": 1}]})
            await goto("items")
            await pg.locator(".item-list button", has_text="Z-SPARE-LH").click()
            await pg.locator(".detail-head h2", has_text="Z-SPARE-LH").wait_for()
            assert await pg.locator(".tabs .tab").count() == 1
            await pg.locator(".item-list button", has_text="T2-SET").click()
            await pg.locator(".detail-head h2", has_text="T2-SET").wait_for()
            assert await pg.locator(".tabs .tab").count() == 2
            post(f"/api/sets/{spare['id']}/status", {"status": "Inactive"})  # out of the way of the production steps below
            ok("Bill of Material: a second product that shares the LH item opens as itself, not as T2-SET")
            menu_names = await pg.locator("#menu > li > .menu-btn").all_inner_texts()
            assert [m.strip() for m in menu_names] == ["Home", "New", "Module", "Production Planning", "Sales"], menu_names
            await pg.click("button.menu-btn:has-text('Module')")
            assert [t.strip() for t in await pg.locator(".dropdown:visible .dropdown-item strong").all_inner_texts()] == ["Inventory", "Purchase"]
            await pg.locator(".dropdown:visible .dropdown-item", has_text="Purchase").click()
            await pg.locator(".page-title", has_text="Part Master").wait_for()
            tabs = pg.locator(".section-tabs .section-tab")
            assert [t.strip() for t in await tabs.all_inner_texts()] == ["Part Master", "Party Master", "Bill of Material"]
            assert await pg.locator(".section-tab[aria-current=page]", has_text="Part Master").count() == 1
            await tabs.nth(2).click()
            await pg.locator(".page-title", has_text="Bill of Material").wait_for()
            assert await pg.locator(".section-tab[aria-current=page]", has_text="Bill of Material").count() == 1
            assert await pg.locator("button.menu-btn.active", has_text="Module").count() == 1
            await goto("production")
            assert await pg.locator("a.menu-btn.active", has_text="Production Planning").count() == 1  # its own tab
            ok("Menu: Home, New, Module (Inventory, Purchase), Production Planning, Sales; Purchase has Part Master | Party Master | Bill of Material tabs")

            # ---- Record a set, for real: receive two hatracks' worth, record 1 × T2-SET from the screen
            for ln in lines:
                post("/api/inventory/receipt", {"part_id": ln["part_id"], "qty": round(ln["qty"] * 2, 4)})
            lh_before, rh_before = inv("AS-60110")["qty_on_hand"], inv("AS-60111")["qty_on_hand"]
            vent_before = inv("AP10002")["qty_on_hand"]
            await goto("production")
            assert await pg.locator(".tab[aria-selected=true]").inner_text() == "Single item"  # remembered from before
            await pg.click(".tab:has-text('Record a set')")
            await pg.locator(".prod-form input[type=number]").fill("1")
            await pg.locator(".strip.success", has_text="All 47 components are in stock for 1 × T2-SET").wait_for()
            await pg.locator(".card-head button:has-text('Record set')").click()
            await dialog_ready()
            await dlg.locator(".dialog-foot .btn.primary").click()
            await toast("1 × T2-SET recorded: PRD-000002, PRD-000003")
            assert inv("AS-60110")["qty_on_hand"] == lh_before + 1 and inv("AS-60111")["qty_on_hand"] == rh_before + 1
            assert inv("AP10002")["qty_on_hand"] == vent_before - 12  # 6 air vents per hatrack x 2
            await pg.locator("td", has_text="1 × T2-SET").first.wait_for()
            assert await pg.locator("td", has_text="1 × T2-SET").count() == 2
            ok("Record a set: 1 × T2-SET posted PRD-000002 (LH) + PRD-000003 (RH); stock and history updated")

            # ---- Print: the history of recorded production for a chosen period
            await goto("production")
            await pg.click(".page-actions button:has-text('Print')")
            await dialog_ready()
            await dlg.locator(".ink-2", has_text="entries").wait_for()
            assert "entries" in await dlg.locator(".ink-2").inner_text()
            await dlg.locator("button:has-text('Last month')").click()
            await dlg.locator(".ink-2", has_text="Nothing was recorded in this period").wait_for()
            assert await dlg.locator(".dialog-foot button:has-text('Print')").is_disabled()
            await dlg.locator("button:has-text('This month')").click()
            await dlg.locator(".ink-2", has_text="entries").wait_for()
            # a headless browser prints (and says "afterprint") at once: record the call instead, so the sheet can be looked at
            await pg.evaluate("() => { window.__printed = 0; window.print = () => { window.__printed += 1; }; }")
            await dlg.locator(".dialog-foot button:has-text('Print')").click()
            await pg.locator(".print-sheet").wait_for(state="attached")
            assert await pg.evaluate("() => window.__printed") == 1  # the browser's print was asked for, once
            await pg.emulate_media(media="print")
            assert await pg.locator("#view").is_hidden() and await pg.locator(".print-sheet").is_visible()
            sheet_text = await pg.locator(".print-sheet").inner_text()
            for must in ("production history", "PRD-000002", "AS-60110", "Test Owner", "Totals for the period"):
                assert must in sheet_text, (must, sheet_text[:400])
            await pg.emulate_media(media="screen")
            await pg.evaluate("() => window.dispatchEvent(new Event('afterprint'))")
            assert await pg.locator(".print-sheet").count() == 0
            await pg.keyboard.press("Escape")
            ok("Print: the period can be chosen (last month is empty), and the printed sheet shows the runs with who recorded them and totals")

            # ---- Sets dialog: create a set, see it offered, delete it
            await pg.click(".page-actions button:has-text('Sets')")
            await dialog_ready()
            await dlg.locator("button:has-text('New set')").click()
            form = pg.locator(".dialog", has=pg.locator(".dialog-title", has_text="New set"))
            await form.get_by_placeholder("e.g. T2-SET").fill("LH-ONLY")
            await form.get_by_placeholder("e.g. T2 hatrack set (LH + RH)").fill("Spare LH hatrack")
            await form.locator(".set-lines select").select_option(label="AS-60110 — Hatrack Assembly LH T2")
            await form.locator("button:has-text('Create set')").click()
            await toast("Set LH-ONLY created")
            sets_dlg = pg.locator(".dialog", has=pg.locator(".dialog-title", has_text="Sets"))
            await sets_dlg.locator("tr", has_text="LH-ONLY").wait_for()
            assert await sets_dlg.locator("tr", has_text="T2-SET").get_by_title("Delete T2-SET").count() == 0  # used: no delete
            await sets_dlg.get_by_title("Delete LH-ONLY").click()
            await pg.locator(".dialog", has_text="Delete set LH-ONLY?").locator(".btn.danger").click()
            await sets_dlg.locator("tr", has_text="LH-ONLY").wait_for(state="detached")
            await pg.keyboard.press("Escape")
            ok("Sets: a new set is created and deleted; the recorded T2-SET can't be deleted")

            # ---- Suggested levels: delivery days on a part, sets a month on T2-SET, the owner applies the suggestion
            await goto("parts")
            search = pg.get_by_placeholder("Search part no., name, description…")
            await search.fill("AL10001")
            await pg.wait_for_timeout(500)
            await pg.locator("tr", has_text="AL10001").get_by_title("Edit", exact=True).click()
            await dialog_ready()
            await dlg.get_by_label("Source").select_option("Outside")
            await dlg.get_by_label("Delivery days").fill("1.5")
            await dlg.locator(".dialog-foot .btn.primary").click()
            await dlg.locator(".field-error:visible", has_text="whole days").wait_for()
            await dlg.get_by_label("Delivery days").fill("30")
            await dlg.locator(".dialog-foot .btn.primary").click()
            await toast("Part AL10001 saved")
            row = pg.locator("table.data tbody tr", has_text="AL10001")
            await row.locator("td", has_text="Outside").wait_for()
            await search.fill("")
            await pg.get_by_label("Source").select_option("Outside")
            await pg.wait_for_timeout(300)
            assert await pg.locator("table.data tbody tr").count() == 1
            await pg.get_by_label("Source").select_option("")
            ok("Part Master: AL10001 set to Outside, 30 delivery days (1.5 refused); the Source filter finds it")

            await goto("production")
            await pg.click(".page-actions button:has-text('Sets')")
            await dialog_ready()
            sets_dlg = pg.locator(".dialog", has=pg.locator(".dialog-title", has_text="Sets"))
            await sets_dlg.get_by_title("Edit T2-SET").click()
            form = pg.locator(".dialog", has=pg.locator(".dialog-title", has_text="Edit set T2-SET"))
            await form.get_by_placeholder("e.g. 300").fill("250")
            await form.locator("button:has-text('Save')").click()
            await toast("Set T2-SET saved")
            await sets_dlg.locator("tr", has_text="T2-SET").locator("td", has_text="250").wait_for()
            await pg.keyboard.press("Escape")
            ok("Sets: T2-SET planned at 250 sets a month")

            await goto("inventory")
            await pg.click(".page-actions button:has-text('Suggested levels')")
            sug = pg.locator(".dialog", has=pg.locator(".dialog-title", has_text="Suggested stock levels"))
            await dialog_ready()
            al_row = sug.locator("tr", has_text="AL10001")
            await al_row.wait_for()
            cells = await al_row.locator("td").all_inner_texts()
            assert "500" in cells and "617" in cells, cells  # 250 x 2 / 30 a day: exactly 500 for 30 days, 616.7 -> 617
            assert await sug.locator(".strip.warning", has_text="no delivery days").count() == 1
            assert "null" not in await sug.inner_text()  # an empty slot must not print as the word "null"
            assert await al_row.get_by_label("Use the suggestion for AL10001").is_checked()
            await sug.locator("button:has-text('Use suggested levels for 1 part')").click()
            replace = pg.locator(".dialog", has=pg.locator(".dialog-title", has_text="Replace the levels of 1 part?"))
            await replace.locator(".btn.primary").click()  # AL10001 had levels from the stock-count import above
            await toast("Levels updated for 1 part")
            assert inv("AL10001")["min_level"] == 617 and inv("AL10001")["critical_level"] == 500
            await sug.get_by_label("Safety days").fill("3")
            await sug.locator("button:has-text('Save')").click()
            await toast("Safety days set to 3")
            await al_row.locator("td", has_text="550").wait_for()  # 16.67 x 33 = 550 exactly
            await pg.keyboard.press("Escape")
            ok("Suggested levels: AL10001 critical 500, low 617 applied; 3 safety days suggest low 550")

            # ---- An old count sheet would lower those levels: the owner is warned, naming the part
            al_qty = inv("AL10001")["qty_on_hand"]
            wb = openpyxl.Workbook()
            wb.active.append(["Part No.", "Counted Qty", "Low Level", "Critical Level"])
            wb.active.append(["AL10001", al_qty, 2, 1])
            old_sheet = SCR / "old_count.xlsx"
            wb.save(old_sheet)
            await pg.click("button:has-text('Import stock count')")
            await dialog_ready()
            await dlg.locator("input[type=file]").set_input_files(str(old_sheet))
            await dlg.locator("button:has-text('Check file')").click()
            await dlg.locator(".strip.success", has_text="File looks good").wait_for()
            await dlg.locator(".strip.warning", has_text="1 part would get a lower low or critical level: AL10001").wait_for()
            await dlg.locator("button:has-text('Import')").click()
            await pg.locator(".toast.warning", has_text="1 part got a lower low or critical level: AL10001").wait_for()
            assert inv("AL10001")["min_level"] == 2 and inv("AL10001")["critical_level"] == 1
            assert inv("AL10001")["qty_on_hand"] == al_qty
            ok("stock-count import: a file that lowers AL10001's levels is flagged by name before and after saving")

            # ---- Users: the owner adds a floor user; they log in and must choose their own password
            await pg.click(".user-btn")
            await pg.click(".popmenu button:has-text('Users')")
            await pg.locator(".page-title", has_text="Users").wait_for()
            await pg.click(".page-actions button:has-text('Add user')")
            await dialog_ready()
            await dlg.get_by_label("User name").fill("ravi")
            await dlg.get_by_label("Full name").fill("Ravi Kumar")
            await dlg.get_by_label("Role").select_option("floor")
            temporary = await dlg.get_by_label("Temporary password").input_value()
            assert len(temporary) >= 10, temporary
            await dlg.locator(".dialog-foot .btn.primary").click()
            shown = pg.locator(".dialog", has_text="Ravi Kumar added")
            await shown.wait_for()
            assert temporary in await shown.inner_text()
            await shown.locator(".btn.primary").click()
            await pg.locator("tr", has_text="ravi").locator(".chip", has_text="Waiting for first login").wait_for()

            await pg.click(".user-btn")
            await pg.click(".popmenu button:has-text('Log out')")
            await pg.locator(".login-card").wait_for()
            await pg.get_by_label("User name").fill("ravi")
            await pg.get_by_label("Password").fill(temporary)
            await pg.locator(".login-form .btn.primary").click()
            await pg.locator(".login-title", has_text="Welcome, Ravi Kumar").wait_for()
            await pg.get_by_label("Current password").fill(temporary)
            await pg.get_by_label("New password", exact=True).fill("ravi-own-password")
            await pg.get_by_label("Type the new password again").fill("ravi-own-password")
            await pg.locator(".login-form .btn.primary").click()
            await pg.locator(".user-btn", has_text="Ravi Kumar").wait_for()
            ok("Users: owner adds Ravi (Floor); Ravi logs in with the temporary password and chooses his own")

            # ---- Floor (Ravi) sees quantities only: no money, sales, customers or master-data changes
            menu = await pg.locator("#menu").inner_text()
            assert "Sales" not in menu and "New" not in menu, menu
            await goto("home")
            await pg.locator(".kpi", has_text="Critical stock").wait_for()
            assert "₹" not in await pg.locator("#view").inner_text()
            await goto("inventory")
            await pg.locator("table.data tbody tr").first.wait_for()
            header = await pg.locator("table.data thead").first.inner_text()
            assert "Rate" not in header and "Value" not in header, header
            assert "₹" not in await pg.locator("#view").inner_text()
            assert await pg.locator(".page-actions button:has-text('Suggested levels')").count() == 0  # owner only
            # Floor's count sheet with a different low level: checked, the level is left as it is (and said so)
            wb = openpyxl.Workbook()
            wb.active.append(["Part No.", "Counted Qty", "Low Level"])
            wb.active.append(["AL10001", inv("AL10001")["qty_on_hand"], 999])
            floor_sheet = SCR / "floor_count.xlsx"
            wb.save(floor_sheet)
            await pg.click("button:has-text('Import stock count')")
            await dialog_ready()
            await dlg.locator("input[type=file]").set_input_files(str(floor_sheet))
            await dlg.locator("button:has-text('Check file')").click()
            await dlg.locator(".strip.success", has_text="Levels in the file left as they are for 1 part").wait_for()
            await pg.keyboard.press("Escape")
            await pg.click(".page-actions button:has-text('Stock In')")
            await dialog_ready()
            assert await dlg.get_by_label("Rate per unit").count() == 0
            await pg.keyboard.press("Escape")
            await goto("production")
            await pg.locator(".tab", has_text="Record a set").wait_for()
            assert await pg.locator(".page-actions button:has-text('Sets')").count() == 0
            await goto("parts")
            await pg.locator("table.data tbody tr").first.wait_for()
            assert await pg.locator(".page-actions button:has-text('Create Part')").count() == 0
            await pg.locator("table.data tbody tr", has_text="AL10001").locator("td", has_text="Outside").wait_for()  # not money
            await pg.goto(f"{BASE}/#/sales")  # typed by hand: sent back home
            await pg.wait_for_function("() => location.hash === '#/home'")
            await pg.click(".user-btn")
            assert await pg.locator(".popmenu button:has-text('Users')").count() == 0  # owner-only entry hidden
            await pg.click(".popmenu button:has-text('Log out')")
            await pg.locator(".login-card").wait_for()
            ok("Floor sees no ₹ anywhere, no Sales or New menu, no rate on Stock In, no Sets, Create Part or Suggested "
               "levels; a count sheet's level column is left as it is; logs out")

            # ---- Accounts and Viewer: every screen in their menu opens without a refused request
            async def first_login(username, temporary, own):
                await pg.get_by_label("User name").fill(username)
                await pg.get_by_label("Password").fill(temporary)
                await pg.locator(".login-form .btn.primary").click()
                await pg.get_by_label("Current password").fill(temporary)
                await pg.get_by_label("New password", exact=True).fill(own)
                await pg.get_by_label("Type the new password again").fill(own)
                await pg.locator(".login-form .btn.primary").click()
                await pg.locator(".user-btn").wait_for()

            for username, role, screens in (
                ("meena", "accounts", ["home", "parts", "parties", "items", "inventory", "production", "sales"]),
                ("vijay", "viewer", ["home", "parts", "inventory"]),
            ):
                post("/api/users", {"username": username, "full_name": username.title(), "role": role,
                                    "password": "temporary-pass-1"})
                await first_login(username, "temporary-pass-1", f"{username}-own-password")
                before = len(errors)
                for screen in screens:
                    await goto(screen)
                    assert await pg.locator(".page-title").first.inner_text(), screen
                    if role == "viewer":
                        assert "₹" not in await pg.locator("#view").inner_text(), screen
                if role == "accounts":  # sees the bank details of a party but can't change them (the server refuses too)
                    await goto("parties")
                    await pg.locator("tr", has_text="FML").get_by_title("Edit", exact=True).click()
                    await dialog_ready()
                    account = dlg.get_by_label("Account number")
                    assert await account.input_value() == "50100123456789"
                    assert await account.get_attribute("readonly") is not None
                    assert await dlg.get_by_label("IFSC").get_attribute("readonly") is not None
                    await dlg.get_by_label("Payment days").fill("45")  # everything else is theirs to change
                    await dlg.locator(".dialog-foot .btn.primary").click()
                    for _ in range(100):  # wait until the save has happened (an earlier message with the same words may still be showing)
                        fml = next(p for p in get("/api/parties") if p["party_code"] == "FML")
                        if fml["payment_days"] == 45:
                            break
                        await asyncio.sleep(0.1)
                    assert fml["payment_days"] == 45 and fml["bank_account_no"] == "50100123456789", fml
                refused = [e for e in errors[before:] if "status of 403" in e]
                assert not refused, (role, refused)
                if role == "viewer":
                    assert "Production" not in await pg.locator("#menu").evaluate("m => m.textContent")
                    assert await pg.locator(".page-actions button:has-text('Stock In')").count() == 0
                await pg.click(".user-btn")
                await pg.click(".popmenu button:has-text('Log out')")
                await pg.locator(".login-card").wait_for()
            ok("Accounts (7 screens) and Viewer (3 screens, no ₹) open everything in their menus with no refused request")

            # ---- Audit trail: the owner sees who did what
            await pg.get_by_label("User name").fill(OWNER)
            await pg.get_by_label("Password").fill(OWNER_PASSWORD)
            await pg.locator(".login-form .btn.primary").click()
            await pg.locator(".user-btn", has_text="Test Owner").wait_for()
            await pg.click(".user-btn")
            await pg.click(".popmenu button:has-text('Audit trail')")
            await pg.locator(".page-title", has_text="Audit trail").wait_for()
            await pg.locator("td", has_text="Recorded 1 × T2-SET").first.wait_for()
            await pg.locator("td", has_text="Ravi Kumar logged in").first.wait_for()
            await pg.get_by_label("Person").select_option(label="Ravi Kumar (ravi)")
            await pg.locator("td", has_text="Recorded 1 × T2-SET").wait_for(state="detached")
            whos = await pg.locator("table.data tbody tr td:nth-child(2) .cell-main").all_inner_texts()
            assert whos and set(whos) == {"ravi"}, whos
            await pg.locator("table.data tbody tr").first.click()
            await dlg.wait_for()  # a read-only dialog: nothing to type, so no need to wait for focus
            assert "ravi" in await dlg.inner_text()
            await pg.keyboard.press("Escape")
            ok(f"Audit trail: owner sees the set recording and logins; filtered to Ravi shows only his {len(whos)} entries")

            # ---- Audit trail: search, area, dates and "Show older" (110 entries, pages of 100)
            part_id = get("/api/parts")[0]["id"]
            for i in range(110):
                post("/api/inventory/receipt", {"part_id": part_id, "qty": 1, "reference": f"UIOLD-{i:03d}"})
            await pg.get_by_label("Person").select_option(label="Everyone")
            rows = pg.locator("table.data tbody tr td:nth-child(2) .cell-main")
            more_btn = pg.locator("button:has-text('Show older')")
            pill = pg.locator("#view .count-pill:visible")

            async def pill_is(text):
                for _ in range(100):
                    if (await pill.inner_text()).strip() == text:
                        return
                    await asyncio.sleep(0.1)
                raise AssertionError(f"count shows {await pill.inner_text()!r}, expected {text!r}")
            async with pg.expect_response(lambda r: "/api/audit" in r.url and "q=UIOLD-" in r.url):
                await pg.get_by_placeholder("Search what happened or who…").fill("UIOLD-")
            await pill_is("100+ entries")
            assert await rows.count() == 100 and await more_btn.is_visible()
            async with pg.expect_response(lambda r: "before_id=" in r.url and "q=UIOLD-" in r.url):
                await more_btn.click()
            await pill_is("110 entries")
            assert await rows.count() == 110 and not await more_btn.is_visible()
            assert await pg.locator("td", has_text="UIOLD-000").count() == 1  # the oldest arrived
            await pg.get_by_label("Area").select_option(label="Logins")
            await pg.locator("text=Nothing recorded for this choice").wait_for()
            await pg.get_by_label("Area").select_option(label="Stock")
            await pill_is("100+ entries")
            await pg.get_by_label("From date").fill("2001-01-01")
            await pg.get_by_label("To date").fill("2001-01-02")
            await pg.locator("text=Nothing recorded for this choice").wait_for()
            await pg.get_by_label("To date").fill("")
            await pill_is("100+ entries")
            ok(f"Audit trail: search, area and date filters work; 'Show older' loads the rest ({await pill.inner_text()})")

            # ---- Screen: dark by default; "Bright screen" switches to the light theme and stays after a reload
            theme = "() => document.documentElement.getAttribute('data-theme')"
            assert await pg.evaluate(theme) is None
            await pg.click(".user-btn")
            await pg.click(".popmenu button:has-text('Bright screen')")
            assert await pg.evaluate(theme) == "light"
            await pg.reload()
            await pg.locator(".user-btn").wait_for()
            assert await pg.evaluate(theme) == "light"
            await pg.click(".user-btn")
            await pg.click(".popmenu button:has-text('Dark screen')")
            assert await pg.evaluate(theme) is None
            ok("Screen: dark by default; Bright screen is kept after a reload; Dark screen switches back")

            # 409s are the expected refusals above (duplicate Part No., sale beyond stock), a 422 the mistyped GSTIN;
            # 401s are the login screen asking who you are (before logging in, the wrong password)
            unexpected = [e for e in errors if "status of 409" not in e and "status of 401" not in e and "status of 422" not in e]
            assert not unexpected, unexpected
            ok(f"no unexpected browser errors ({len(errors)} expected 401/409 refusals logged)")
            await browser.close()
    except BaseException:
        await save_failure()  # a failure before the browser opened, or after it closed
        raise
    finally:
        server.terminate()
        server.wait(timeout=10)
    print(f"\n{len(passed)} checks passed ({'PostgreSQL' if DATABASE_URL else 'SQLite'}); files in {SCR}")


asyncio.run(main())
