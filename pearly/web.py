"""The PEARLY app staff use in the browser.
On the PEARLY PC: http://localhost:8765   From other office PCs (if network access is on): http://<pc-name>:8765"""
import json
import os
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from . import ai, auth, config, db, ocr, pipeline, promo, promo_staff, settings_files, updates, usage
from .config import BASE, DATA, TEMPLATES_XLSX, VERSION

app = FastAPI(title="PEARLY")
templates = Jinja2Templates(directory=str(BASE / "pearly" / "templates"))
OPEN_PATHS = ("/login", "/setup", "/api/status")


@app.middleware("http")
async def require_login(request: Request, call_next):
    path = request.url.path
    if not path.startswith(OPEN_PATHS):
        if not auth.any_users():
            return RedirectResponse("/setup", status_code=303)
        if not auth.current(request):
            return RedirectResponse("/login", status_code=303)
    return await call_next(request)


def user(request):
    return (auth.current(request) or {}).get("name", "")


def counts_open():
    tc = db.query("SELECT COUNT(*) n FROM documents WHERE status='TO CHECK'")[0]["n"]
    ap = db.query("SELECT COUNT(*) n FROM approvals WHERE status='open'")[0]["n"]
    return tc, ap


def page(request, name, **ctx):
    cfg = config.load()
    tc, ap = counts_open()
    files = promo_staff.files()
    ctx.update(request=request, cfg=cfg, status=pipeline.STATUS, n_tocheck=tc, n_approvals=ap,
               nav=name.split(".")[0], me=auth.current(request) or {}, version=VERSION,
               promo_now=files[0] if files else None)
    return templates.TemplateResponse(request, name, ctx)


def back(url, msg=""):
    sep = "&" if "?" in url else "?"
    return RedirectResponse(url + ((sep + "msg=" + msg) if msg else ""), status_code=303)


# ---------------- login ----------------

@app.get("/setup", response_class=HTMLResponse)
def setup_page(request: Request, msg: str = ""):
    if auth.any_users():
        return back("/login")
    return templates.TemplateResponse(request, "setup.html", {"request": request, "msg": msg})


@app.post("/setup")
def setup_save(name: str = Form(...), pin: str = Form(...)):
    if auth.any_users():
        return back("/login")
    try:
        auth.create_user(name, pin, "admin")
    except Exception as e:
        return back("/setup", str(e))
    return back("/login", "Account created. Log in now.")


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, msg: str = ""):
    names = [u["name"] for u in db.query("SELECT name FROM users WHERE active=1 ORDER BY name")]
    return templates.TemplateResponse(request, "login.html", {"request": request, "msg": msg, "names": names})


@app.post("/login")
def login_do(name: str = Form(...), pin: str = Form(...)):
    tok = auth.login(name, pin)
    if not tok:
        time.sleep(1)
        return back("/login", "Wrong name or PIN")
    db.log_event(name, "login")
    r = RedirectResponse("/", status_code=303)
    r.set_cookie(auth.COOKIE, tok, httponly=True, samesite="lax", max_age=auth.MAX_AGE)
    return r


@app.get("/logout")
def logout():
    r = RedirectResponse("/login", status_code=303)
    r.delete_cookie(auth.COOKIE)
    return r


# ---------------- home ----------------

def day_counts(prefix):
    rows = db.query("SELECT status, COUNT(*) n FROM documents WHERE substr(processed_at,1,?)=? AND doc_type!='Docket' "
                    "GROUP BY status", (len(prefix), prefix))
    d = {r["status"]: r["n"] for r in rows}
    d["total"] = sum(d.values())
    return d


def warnings(cfg):
    w = []
    if not Path(cfg["stores_root"]).exists():
        w.append(f"The store folders cannot be found: {cfg['stores_root']}. Check OneDrive sync, or set the folder in Settings.")
    if not promo_staff.covers(datetime.now().date().isoformat()):
        w.append("No staff promotion Excel covers today. Add it on the Promotions page.")
    try:
        missing = [s["Site name"] for s in settings_files.load_sites() if not s.get("State")]
        if missing:
            w.append(f"{len(missing)} stores in Sites.xlsx have no State yet (e.g. {', '.join(map(str, missing[:3]))}).")
    except Exception as e:
        w.append(f"Sites.xlsx could not be read: {e}")
    if cfg["azure"].get("enabled") and usage.over_budget(cfg):
        w.append("Azure has reached today's or this month's limit. Hard pages go to To check until it resets.")
    return w


@app.get("/", response_class=HTMLResponse)
def home(request: Request, msg: str = ""):
    cfg = config.load()
    today = day_counts(datetime.now().strftime("%Y-%m-%d"))
    latest = db.query("SELECT * FROM documents ORDER BY id DESC LIMIT 6")
    runs = db.query("SELECT * FROM runs ORDER BY id DESC LIMIT 1")
    if not pipeline.STATUS.get("last_run") and runs:
        pipeline.STATUS["last_run"] = runs[0]["finished"]
    up = updates.available(cfg)
    m = usage.month_totals()
    return page(request, "home.html", msg=msg, today=today, latest=latest, warns=warnings(cfg), update=up,
                azure_inr=m["azure"]["usd"] * float(cfg["azure"]["usd_to_inr"]), ai_today=usage.today_totals()["ai"],
                ai_on=ai.available(cfg), stores=len(settings_files.load_sites()))


@app.get("/api/status")
def api_status():
    s = dict(pipeline.STATUS)
    if s.get("started") and s.get("running"):
        s["elapsed"] = round(time.time() - s["started"])
    return JSONResponse(s)


@app.post("/run")
def run_now(request: Request):
    started = pipeline.start_in_background()
    db.log_event(user(request), "run now")
    return back("/", "Checking started" if started else "Already checking")


@app.post("/autorun")
def autorun(request: Request, enabled: str = Form("off"), minutes: int = Form(15)):
    cfg = config.load()
    cfg["auto_run"], cfg["auto_run_minutes"] = enabled == "on", max(1, minutes)
    config.save(cfg)
    db.log_event(user(request), "auto run", f"{cfg['auto_run']} every {minutes} min")
    return back("/", "Automatic checking " + ("on" if cfg["auto_run"] else "paused"))


# ---------------- to check ----------------

@app.get("/tocheck", response_class=HTMLResponse)
def tocheck(request: Request, doc: int = 0, kind: str = "", msg: str = ""):
    docs = db.query("SELECT * FROM documents WHERE status='TO CHECK' ORDER BY id DESC LIMIT 300")
    for d in docs:
        d["kind"] = reason_kind(d["reason"] or "")
    kinds = {}
    for d in docs:
        kinds[d["kind"]] = kinds.get(d["kind"], 0) + 1
    shown = [d for d in docs if not kind or d["kind"] == kind]
    sel = next((d for d in shown if d["id"] == doc), shown[0] if shown else None)
    lines, items = [], []
    if sel:
        lines = db.query("SELECT * FROM lines WHERE doc_id=? ORDER BY idx", (sel["id"],))
        items = db.query("SELECT * FROM review WHERE doc_id=? AND status='open' ORDER BY line_idx", (sel["id"],))
        for it in items:
            it["data"] = json.loads(it["data"] or "{}")
    return page(request, "tocheck.html", docs=shown, all_count=len(docs), kinds=kinds, kind=kind, sel=sel,
                lines=lines, items=items, msg=msg)


def reason_kind(reason):
    r = reason.lower()
    if "not linked" in r:
        return "Product not linked"
    if "two promo" in r:
        return "Two promo prices"
    if "supplier not recognised" in r or "reader for" in r:
        return "New supplier or layout"
    if "ai" in r and "price error" in r:
        return "Confirm price error"
    if "docket" in r:
        return "Docket"
    if "deliver to" in r or "state missing" in r:
        return "Store"
    return "Unreadable"


@app.post("/review/{rid}/product")
def review_product(request: Request, rid: int, choice: str = Form(...), barcode: str = Form("")):
    it = db.query("SELECT * FROM review WHERE id=?", (rid,))
    if not it:
        return back("/tocheck")
    it = it[0]
    data = json.loads(it["data"] or "{}")
    who = user(request)
    if choice == "none":
        settings_files.add_mapping(data["supplier"], data["code"], "", data["description"], "Not on promo list", who)
    else:
        apn = barcode.strip() if choice == "manual" else choice
        if not apn:
            return back(f"/tocheck?doc={it['doc_id']}", "Please type the barcode")
        settings_files.add_mapping(data["supplier"], data["code"], apn, data["description"], "Confirmed", who)
    db.execute("UPDATE review SET status='done' WHERE id=?", (rid,))
    db.log_event(who, "linked product", f"{data['supplier']} {data['code']} -> {choice if choice != 'manual' else barcode}")
    left = db.query("SELECT COUNT(*) n FROM review WHERE doc_id=? AND status='open' AND kind='new_product'",
                    (it["doc_id"],))[0]["n"]
    if left == 0:
        pipeline.start_in_background([it["doc_id"]])
        return back("/tocheck", "Saved. That document is being checked again.")
    return back(f"/tocheck?doc={it['doc_id']}", "Saved. PEARLY will remember this product.")


@app.post("/tocheck/{doc_id}/again")
def check_again(request: Request, doc_id: int):
    ok = pipeline.start_in_background([doc_id])
    db.log_event(user(request), "check again", str(doc_id))
    return back("/tocheck", "Checking again" if ok else "PEARLY is busy, try again in a minute")


@app.post("/tocheck/{doc_id}/byhand")
def by_hand(request: Request, doc_id: int, result: str = Form(...)):
    """Staff checked it themselves: record the result; the file stays where staff put it."""
    if result not in ("PRICE OK", "PRICE ERROR", "NO PC"):
        return back("/tocheck")
    who = user(request)
    db.execute("UPDATE documents SET status=?, checked_by=?, reason=COALESCE(reason,'') || ' | checked by hand' "
               "WHERE id=?", (result, who, doc_id))
    db.execute("UPDATE review SET status='done' WHERE doc_id=? AND status='open'", (doc_id,))
    db.log_event(who, "checked by hand", f"{doc_id}: {result}")
    return back("/tocheck", f"Recorded as {result} by {who}")


# ---------------- approvals ----------------

@app.get("/approvals", response_class=HTMLResponse)
def approvals(request: Request, msg: str = ""):
    items = db.query("SELECT * FROM approvals WHERE status='open' ORDER BY id DESC")
    for it in items:
        it["data"] = json.loads(it["data"] or "{}")
    learned = db.query("SELECT * FROM events WHERE action='linked product' ORDER BY id DESC LIMIT 10")
    done = db.query("SELECT * FROM approvals WHERE status!='open' ORDER BY id DESC LIMIT 10")
    sites = settings_files.load_sites()
    return page(request, "approvals.html", items=items, learned=learned, done=done, sites=sites, msg=msg)


@app.post("/approvals/{aid}")
async def approval_decide(request: Request, aid: int):
    form = await request.form()
    it = db.query("SELECT * FROM approvals WHERE id=? AND status='open'", (aid,))
    if not it:
        return back("/approvals")
    it, who = it[0], user(request)
    data = json.loads(it["data"] or "{}")
    decision = form.get("decision")
    if decision == "approve":
        try:
            if it["kind"] == "supplier":
                settings_files.add_supplier(form.get("name", "").strip(), form.get("account_name", "").strip(),
                                            form.get("words", "").strip().lower(), form.get("folder", "").strip(),
                                            form.get("gst", "Ex GST"), "Invoice", float(form.get("tol") or 0.21),
                                            "CTN", who)
            elif it["kind"] == "site":
                settings_files.add_site_alias(form.get("folder") or data["folder"], data["alias"])
        except Exception as e:
            return back("/approvals", f"Could not save: {e}")
    db.execute("UPDATE approvals SET status=?, decided_by=?, decided_at=? WHERE id=?",
               ("approved" if decision == "approve" else "rejected", who, db.now(), aid))
    db.log_event(who, f"{decision} {it['kind']}", it["title"])
    if decision == "approve" and it["doc_id"]:
        pipeline.start_in_background([it["doc_id"]])
    return back("/approvals", "Approved" if decision == "approve" else "Rejected")


# ---------------- documents ----------------

@app.get("/documents", response_class=HTMLResponse)
def documents(request: Request, status: str = "", q: str = "", when: str = "week", n: int = 0):
    sql, args = "SELECT * FROM documents WHERE 1=1", []
    if status:
        sql += " AND status=?"; args.append(status)
    if q:
        sql += " AND (site LIKE ? OR supplier LIKE ? OR doc_no LIKE ? OR original_name LIKE ?)"; args += [f"%{q}%"] * 4
    if when == "today":
        sql += " AND substr(processed_at,1,10)=?"; args.append(datetime.now().strftime("%Y-%m-%d"))
    elif when == "month":
        sql += " AND substr(processed_at,1,7)=?"; args.append(datetime.now().strftime("%Y-%m"))
    elif when == "week":
        sql += " AND processed_at >= datetime('now','-7 days','localtime')"
    total = db.query(sql.replace("SELECT *", "SELECT COUNT(*) c", 1), args)[0]["c"]
    docs = db.query(sql + " ORDER BY id DESC LIMIT 100 OFFSET ?", args + [max(0, n)])
    return page(request, "documents.html", docs=docs, f_status=status, q=q, when=when, n=n, total=total)


@app.get("/documents/{doc_id}", response_class=HTMLResponse)
def document(request: Request, doc_id: int, msg: str = ""):
    d = db.query("SELECT * FROM documents WHERE id=?", (doc_id,))
    if not d:
        return back("/documents")
    lines = db.query("SELECT * FROM lines WHERE doc_id=? ORDER BY idx", (doc_id,))
    reviews = db.query("SELECT * FROM review WHERE doc_id=? ORDER BY id DESC", (doc_id,))
    return page(request, "document.html", d=d[0], lines=lines, reviews=reviews, msg=msg)


@app.get("/file/{doc_id}")
def file(doc_id: int, original: int = 0):
    d = db.query("SELECT * FROM documents WHERE id=?", (doc_id,))
    if not d:
        return back("/documents")
    p = Path(d[0]["backup_path"] if original else d[0]["current_path"])
    if not p.exists():
        return HTMLResponse(f"File not found (it may have been moved in SharePoint): {p}", status_code=404)
    return FileResponse(p, media_type="application/pdf", filename=p.name,
                        headers={"Content-Disposition": f'inline; filename="{p.name}"'})


# ---------------- promotions ----------------

@app.get("/promotions", response_class=HTMLResponse)
def promotions(request: Request, msg: str = "", q: str = "", sup: str = ""):
    files = promo_staff.files()
    cur = files[0] if files else None
    items, sups = [], []
    if cur:
        sql, args = "SELECT * FROM staff_promo WHERE period=? AND skip=''", [cur["period"]]
        sups = db.query("SELECT supplier, COUNT(*) n FROM staff_promo WHERE period=? AND skip='' GROUP BY supplier "
                        "ORDER BY n DESC", (cur["period"],))
        if sup:
            sql += " AND supplier=?"; args.append(sup)
        if q:
            sql += " AND description LIKE ?"; args.append(f"%{q}%")
        items = db.query(sql + " ORDER BY description LIMIT 300", args)
    unlinked = db.query("SELECT * FROM staff_promo WHERE period=? AND skip='' AND (nsg_title IS NULL OR nsg_title='') "
                        "ORDER BY supplier, description LIMIT 400", (cur["period"],)) if cur else []
    return page(request, "promotions.html", files=files, cur=cur, items=items, sups=sups, q=q, sup=sup,
                unlinked=unlinked, nsg=promo.periods(), msg=msg)


@app.post("/promotions/upload")
async def promotions_upload(request: Request, file: UploadFile = File(...), kind: str = Form("staff")):
    folder = DATA / "promos"; folder.mkdir(parents=True, exist_ok=True)
    dest = folder / Path(file.filename).name
    with open(dest, "wb") as f:
        shutil.copyfileobj(file.file, f)
    try:
        if kind == "nsg":
            p, rows = promo.load_nsg_excel(dest)
            n = promo.save(p, rows)
            for fi in promo_staff.files():          # re-link staff rows now that NSG barcodes are known
                info, items = promo_staff.load(fi["source_file"])
                promo_staff.save(fi["source_file"], info, items, promo_staff.link(items))
            msg = f"NSG Excel loaded: {n} products for {p}"
        else:
            info, items, un = promo_staff.import_file(dest)
            msg = (f"Staff promotion Excel loaded for {info['period']}: "
                   f"{sum(1 for i in items if not i['skip'])} items, {un} not linked to NSG barcodes yet")
            if info["stale"]:
                msg += f". Skipped old sheets: {', '.join(info['stale'])}"
    except Exception as e:
        return back("/promotions", f"Could not read that file: {e}")
    db.log_event(user(request), f"promo upload {kind}", dest.name)
    return back("/promotions", msg)


# ---------------- reports ----------------

@app.get("/reports", response_class=HTMLResponse)
def reports(request: Request, month: str = "", msg: str = ""):
    cfg = config.load()
    rep = Path(cfg["reports_dir"])
    files = sorted(rep.glob("*.xlsx"), key=lambda p: p.stat().st_mtime, reverse=True) if rep.exists() else []
    m = month or datetime.now().strftime("%Y-%m")
    days = db.query("SELECT substr(processed_at,1,10) day, COUNT(*) n, "
                    "SUM(status='PRICE OK') ok, SUM(status='PRICE ERROR') err, SUM(status='NO PC') nopc, "
                    "SUM(status='TO CHECK') tc FROM documents WHERE substr(processed_at,1,7)=? AND doc_type!='Docket' "
                    "GROUP BY day ORDER BY day DESC", (m,))
    errs = db.query("SELECT COUNT(*) n, SUM((l.invoice_value-l.promo_value)*l.qty) amt FROM lines l "
                    "JOIN documents d ON d.id=l.doc_id WHERE l.result='PRICE ERROR' AND d.status='PRICE ERROR' "
                    "AND substr(d.processed_at,1,7)=?", (m,))[0]
    months = [r["m"] for r in db.query("SELECT DISTINCT substr(processed_at,1,7) m FROM documents ORDER BY m DESC")]
    return page(request, "reports.html", files=files, days=days, errs=errs, month=m, months=months or [m], msg=msg)


@app.get("/report")
def report(name: str):
    cfg = config.load()
    p = Path(cfg["reports_dir"]) / Path(name).name
    return FileResponse(p, filename=p.name) if p.exists() else back("/reports", "Not found")


# ---------------- settings ----------------

SETTING_FILES = {"suppliers": settings_files.SUPPLIERS_FILE, "sites": settings_files.SITES_FILE,
                 "mapping": settings_files.MAPPING_FILE, "special": settings_files.SPECIAL_FILE,
                 "master": TEMPLATES_XLSX / "MASTER.xlsx"}


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, msg: str = ""):
    cfg = config.load()
    users = db.query("SELECT id,name,role,active FROM users ORDER BY name")
    return page(request, "settings.html", msg=msg, files=SETTING_FILES, users=users, update=updates.available(cfg),
                installed=updates.installed(), previous=updates.previous_version(),
                speed=json.loads((DATA / "speedtest.json").read_text()) if (DATA / "speedtest.json").exists() else None,
                cores=os.cpu_count(), workers=config.read_workers(cfg))


def admin_only(request):
    return (auth.current(request) or {}).get("role") == "admin"


@app.post("/settings/save")
async def settings_save(request: Request):
    if not admin_only(request):
        return back("/settings", "Only an admin can change settings")
    f = await request.form()
    cfg = config.load()
    for k in ("stores_root", "reports_dir", "backup_dir", "updates_dir", "checker_name"):
        if k in f:
            cfg[k] = str(f[k]).strip()
    for k in ("backup_days", "auto_run_minutes", "docket_wait_days"):
        if f.get(k):
            cfg[k] = max(1, int(f[k]))
    cfg["allow_network"] = f.get("allow_network") == "on"
    cfg["local_ai"]["enabled"] = f.get("local_ai") == "on"
    if f.get("ai_limit"):
        cfg["local_ai"]["daily_limit"] = max(0, int(f["ai_limit"]))
    cfg["azure"]["enabled"] = f.get("azure") == "on"
    for k in ("endpoint", "key"):
        if f.get(f"azure_{k}"):
            cfg["azure"][k] = str(f[f"azure_{k}"]).strip()
    if f.get("azure_cap"):
        cfg["azure"]["monthly_cap_inr"] = min(2000, max(0, int(f["azure_cap"])))
    if f.get("workers") is not None and str(f.get("workers")).strip() != "":
        cfg["reading"]["workers"] = max(0, int(f["workers"]))
    config.save(cfg)
    db.log_event(user(request), "settings saved")
    return back("/settings", "Saved")


@app.post("/settings/test-ai")
def test_ai():
    ok, m = ai.test(config.load())
    return back("/settings", ("OK: " if ok else "Not working: ") + m)


@app.post("/settings/test-azure")
def test_azure():
    try:
        ok, m = ocr.test_azure(config.load())
    except Exception as e:
        ok, m = False, str(e)
    return back("/settings", ("OK: " if ok else "Not working: ") + m)


@app.get("/settings/file/{key}")
def settings_file(key: str):
    p = SETTING_FILES.get(key)
    return FileResponse(p, filename=p.name) if p and p.exists() else back("/settings", "Not found")


@app.post("/settings/upload/{key}")
async def settings_upload(request: Request, key: str, file: UploadFile = File(...)):
    p = SETTING_FILES.get(key)
    if not p:
        return back("/settings")
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".upload.xlsx")
    with open(tmp, "wb") as fh:
        shutil.copyfileobj(file.file, fh)
    loader = {"suppliers": settings_files.load_suppliers, "sites": settings_files.load_sites,
              "mapping": settings_files.load_mapping, "special": settings_files.load_special,
              "master": lambda: None}[key]
    old = p.with_suffix(f".backup-{datetime.now():%Y%m%d%H%M}.xlsx")
    try:
        if p.exists():
            shutil.copyfile(p, old)
        shutil.move(tmp, p)
        loader()
    except Exception as e:
        if old.exists():
            shutil.copyfile(old, p)
        return back("/settings", f"That file could not be used (old file put back): {e}")
    db.log_event(user(request), "settings file replaced", p.name)
    return back("/settings", f"{p.name} replaced (old copy kept)")


@app.post("/settings/users")
def add_user(request: Request, name: str = Form(...), pin: str = Form(...), role: str = Form("staff")):
    if not admin_only(request):
        return back("/settings", "Only an admin can add people")
    try:
        auth.create_user(name, pin, "admin" if role == "admin" else "staff")
    except Exception as e:
        return back("/settings", f"Not added: {e}")
    db.log_event(user(request), "user added", name)
    return back("/settings", f"{name} can log in now")


@app.post("/settings/users/{uid}/toggle")
def toggle_user(request: Request, uid: int):
    if not admin_only(request):
        return back("/settings")
    db.execute("UPDATE users SET active=1-active WHERE id=?", (uid,))
    return back("/settings", "Updated")


@app.post("/settings/speedtest")
def speedtest(request: Request):
    threading.Thread(target=_speedtest, daemon=True).start()
    return back("/settings", "Speed test started. Refresh this page in about a minute.")


def _speedtest():
    """Times reading on a made-up invoice page (no company data): text layer vs local OCR."""
    import fitz
    cfg = config.load()
    doc = fitz.open()
    pg = doc.new_page(width=595, height=842)
    y = 60
    pg.insert_text((40, y), "TAX INVOICE   Invoice No: 1234567   Date: 21.12.2026", fontsize=12)
    for i in range(25):
        y += 26
        pg.insert_text((40, y), f"{100200 + i}  2  CTN  SAMPLE PRODUCT VARIETIES 600ML  {27.61 + i:.2f}  "
                                f"{55.22 + 2 * i:.2f}  5.52  60.74", fontsize=9)
    t = time.time()
    ocr.read_page_text(pg, 150)
    text_s = time.time() - t
    pix = pg.get_pixmap(dpi=200)
    scan = fitz.open()                       # an image-only copy, like a real scan
    img = scan.new_page(width=595, height=842)
    img.insert_image(img.rect, pixmap=pix)
    ocr.read_page_local(img, int(cfg["reading"]["dpi"]))          # warm-up (loads the OCR models)
    times = []
    for _ in range(3):
        t = time.time()
        ocr.read_page_local(img, int(cfg["reading"]["dpi"]))
        times.append(time.time() - t)
    per = sorted(times)[1]
    workers = config.read_workers(cfg)
    res = {"when": db.now(), "text_layer_s": round(text_s, 4), "ocr_page_s": round(per, 2), "workers": workers,
           "cores": os.cpu_count(), "effective_s": round(per / workers, 2),
           "hours_for_7500": round(7500 * per / workers / 3600, 1)}
    if ai.available(cfg):
        try:
            t = time.time()
            ai.read_number(cfg, ocr.crop(ocr.read_page_local(img, 150), 300, 100, 600, 140))
            res["ai_crop_s"] = round(time.time() - t, 1)
        except Exception as e:
            res["ai_crop_s"] = f"not run: {e}"
    (DATA / "speedtest.json").write_text(json.dumps(res))


@app.post("/settings/update")
def do_update(request: Request):
    if not admin_only(request):
        return back("/settings", "Only an admin can install updates")
    if pipeline.STATUS["running"]:
        return back("/settings", "PEARLY is checking right now. The update will be possible when it finishes.")
    ok, m = updates.install(config.load())
    db.log_event(user(request), "update", m)
    if ok:
        threading.Timer(1.5, lambda: os._exit(updates.RESTART_CODE)).start()
    return back("/settings", m)


@app.post("/settings/rollback")
def do_rollback(request: Request):
    if not admin_only(request) or pipeline.STATUS["running"]:
        return back("/settings", "Not now")
    ok, m = updates.rollback()
    db.log_event(user(request), "rollback", m)
    if ok:
        threading.Timer(1.5, lambda: os._exit(updates.RESTART_CODE)).start()
    return back("/settings", m)


@app.get("/help", response_class=HTMLResponse)
def help_page(request: Request):
    return page(request, "help.html")
