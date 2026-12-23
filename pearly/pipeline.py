"""PEARLY's assembly line. Four stations work at the same time, each with its own queue:

  1. DOWNLOAD  - waits until a scan has finished uploading, pulls it from OneDrive, keeps a backup
  2. READ      - every page on its own: text layer first, else local OCR (several workers)
  3. AI        - only small crops of rows the reading could not prove (one worker, priority queue)
  4. FINISH    - price check result, stamp, rename, file into the month/supplier folder, database

Easy pages never wait for AI: while one document waits in the AI queue, the readers carry on with the next.
"""
import heapq
import itertools
import queue
import re
import shutil
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import fitz
from rapidfuzz import fuzz

from . import ai, config, db, folders, marker, ocr, outputs, pricecheck, settings_files, split
from .parsers import READERS
from .parsers.base import DATE as DATE_RE

STOP = object()
STATUS = {"running": False, "current": "", "done": 0, "total": 0, "last_run": None, "message": "",
          "stations": {"download": 0, "read": 0, "ai": 0, "finish": 0}, "started": None, "pages": 0}
_run_lock = threading.Lock()
_seq = itertools.count()


# ---------------------------------------------------------------- jobs

@dataclass
class DocPart:
    kind: str
    pages: list                      # page indexes in the source file
    number: str = ""
    rule: dict = None
    reader: object = None
    parsed: object = None
    reasons: list = field(default_factory=list)
    results: list = field(default_factory=list)
    check_date: str = ""
    ai_pending: int = 0
    ai_used: bool = False
    status: str = ""


@dataclass
class Job:
    site: dict
    store_dir: Path
    path: Path
    recheck_doc_id: int = None
    source: Path = None              # for a re-check: the backup copy of the original scan
    data: bytes = b""
    backup: str = ""
    reads: dict = field(default_factory=dict)
    npages: int = 0
    parts: list = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    log: list = field(default_factory=list)
    t0: float = field(default_factory=time.time)
    ai_left: int = 0
    failed: bool = False


# ---------------------------------------------------------------- helpers

def identify(text, rules):
    t = text.lower()
    for r in rules:
        if any(k and k in t for k in r["keywords"]):
            return r
    return None


def site_matches(site, deliver_to):
    if not site or not deliver_to:
        return True
    d = deliver_to.upper()
    names = site["aliases"] or [str(site.get("Site name", "")).upper()]
    return any(fuzz.partial_ratio(a, d) >= 85 for a in names if a)


def backup(cfg, store, data, name):
    dest = Path(cfg["backup_dir"]) / datetime.now().strftime("%Y-%m-%d") / folders.safe(store)
    dest.mkdir(parents=True, exist_ok=True)
    target = folders.unique(dest / name)
    target.write_bytes(data)
    return str(target)


def clean_backups(cfg):
    root = Path(cfg["backup_dir"])
    if not root.exists():
        return
    cutoff = datetime.now() - timedelta(days=int(cfg.get("backup_days", 30)))
    for d in root.iterdir():
        try:
            if d.is_dir() and datetime.strptime(d.name, "%Y-%m-%d") < cutoff:
                shutil.rmtree(d)
        except ValueError:
            pass


def page_text(pr):
    return " ".join(w.text for w in sorted(pr.words, key=lambda w: (round(w.cy / max(w.h, 1)), w.x0)))


# ---------------------------------------------------------------- the line

class Line:
    def __init__(self, cfg, rules, sites, mapping):
        self.cfg, self.rules, self.sites, self.mapping = cfg, rules, sites, mapping
        self.download_q, self.read_q, self.finish_q = queue.Queue(), queue.Queue(), queue.Queue()
        self.ai_heap, self.ai_cv = [], threading.Condition()
        self.open_jobs = 0
        self.jobs_lock = threading.Lock()
        self.all_done = threading.Event()
        self.summary = {"found": 0, "ok": 0, "errors": 0, "no_pc": 0, "pending": 0, "failed": 0, "dockets": 0}
        self.logs, self.months = [], set()
        self.ai_on = ai.available(cfg)
        self.threads = []

    # ----- bookkeeping
    def _job_started(self):
        with self.jobs_lock:
            self.open_jobs += 1

    def _job_finished(self):
        with self.jobs_lock:
            self.open_jobs -= 1
            STATUS["done"] += 1
            if self.open_jobs == 0 and self.download_q.empty():
                self.all_done.set()

    def _busy(self, station, delta):
        STATUS["stations"][station] = max(0, STATUS["stations"][station] + delta)

    # ----- station 1: download
    def download_worker(self):
        while True:
            job = self.download_q.get()
            if job is STOP:
                return
            self._busy("download", 1)
            try:
                STATUS["current"] = f"{job.site['Folder name']} / {job.path.name}"
                if job.source:
                    job.data = Path(job.source).read_bytes()
                    job.backup = str(job.source)
                else:
                    job.data = folders.read_bytes(job.path)
                    job.backup = backup(self.cfg, job.site["Folder name"], job.data, job.path.name)
                pdf = fitz.open(stream=job.data, filetype="pdf")
                job.npages = len(pdf)
                pdf.close()
                if job.npages == 0:
                    raise ValueError("empty PDF")
                for i in range(job.npages):
                    self.read_q.put((job, i))
            except Exception as e:
                self._fail(job, e)
            finally:
                self._busy("download", -1)

    # ----- station 2: read
    def read_worker(self):
        while True:
            item = self.read_q.get()
            if item is STOP:
                return
            job, i = item
            self._busy("read", 1)
            try:
                pdf = fitz.open(stream=job.data, filetype="pdf")
                pr = ocr.read_page(pdf[i], self.cfg)
                pr.page_no = i
                pdf.close()
                STATUS["pages"] += 1
                with job.lock:
                    job.reads[i] = pr
                    ready = len(job.reads) == job.npages and not job.failed
                if ready:
                    self.assemble(job)
            except Exception as e:
                self._fail(job, e)
            finally:
                self._busy("read", -1)

    def _reread_ocr(self, job, pages):
        """Text layer did not prove the maths: read those pages again with OCR (scanner text layers can be poor)."""
        pdf = fitz.open(stream=job.data, filetype="pdf")
        for i in pages:
            if job.reads[i].engine == "text":
                pr = ocr.read_page_local(pdf[i], int(self.cfg["reading"]["dpi"]))
                pr.page_no = i
                job.reads[i] = pr
        pdf.close()

    def assemble(self, job):
        """All pages read: split into documents, recognise supplier, read the table, decide what needs AI."""
        texts = [page_text(job.reads[i]) for i in range(job.npages)]
        parts = split.split(texts)
        for sp in parts:
            part = DocPart(sp.kind, sp.pages, sp.number)
            text = " ".join(texts[i] for i in sp.pages)
            part.rule = identify(text, self.rules)
            if not part.rule:
                part.reasons.append("Supplier not recognised")
            if part.kind == "Unknown":
                part.reasons.append("Not sure if this is an invoice or a docket")
            elif part.kind == "Docket":
                self.read_docket(part, text)
            elif part.rule:
                key = str(part.rule.get("Reader") or "").strip().lower()
                part.reader = READERS.get(key)
                if not part.reader:
                    part.reasons.append(f"Reader for {part.rule['Supplier']} not built yet")
                else:
                    self.parse(job, part)
                    if self._has_problems(part) and any(job.reads[i].engine == "text" for i in part.pages):
                        self._reread_ocr(job, part.pages)
                        self.parse(job, part)
                    if self._has_problems(part):
                        self._azure(job, part)
            job.parts.append(part)
        # AI only for rows that still fail, and only if the local AI is on
        ai_jobs = []
        if self.ai_on:
            for pi, part in enumerate(job.parts):
                if part.parsed and part.reader and hasattr(part.reader, "ai_fix") and not part.parsed.problems:
                    for ln in part.parsed.lines:
                        if ln.problems:
                            ai_jobs.append((pi, ln))
        if ai_jobs:
            job.ai_left = len(ai_jobs)
            for pi, ln in ai_jobs:
                # priority: documents with fewer open rows finish first
                prio = len(ai_jobs)
                with self.ai_cv:
                    heapq.heappush(self.ai_heap, (prio, next(_seq), job, pi, ln))
                    self.ai_cv.notify()
        else:
            self.finish_q.put(job)

    def _has_problems(self, part):
        p = part.parsed
        return bool(p and (p.problems or any(ln.problems for ln in p.lines)))

    def parse(self, job, part):
        """Read each page of the part with the supplier's reader and join the lines."""
        merged = None
        for n, i in enumerate(part.pages):
            p = part.reader.parse(job.reads[i].words)
            for ln in p.lines:
                ln.page = n
            if merged is None:
                merged = p
                continue
            if p.lines:
                merged.lines += p.lines
                merged.problems = [x for x in merged.problems if x != "no lines found"]
            for k in ("doc_no", "doc_date", "sales_order_date", "delivery_date", "deliver_to"):
                if not getattr(merged, k) and getattr(p, k):
                    setattr(merged, k, getattr(p, k))
            if p.totals:
                merged.totals = p.totals
                merged.amount = p.amount or merged.amount
        part.parsed = merged

    def _azure(self, job, part):
        if not (self.cfg["azure"].get("enabled")):
            return
        try:
            pdf = fitz.open(stream=job.data, filetype="pdf")
            for i in part.pages:
                pa = ocr.read_page_azure(pdf[i], self.cfg, int(self.cfg["reading"]["dpi"]), k=job.reads[i].k)
                if pa:
                    pa.page_no = i
                    job.reads[i] = pa
            pdf.close()
            self.parse(job, part)
            job.log.append("re-read with Azure")
        except Exception as e:
            job.log.append(f"Azure not used: {e}")

    def read_docket(self, part, text):
        part.number = part.number or split.page_number(text)
        m = DATE_RE.search(text)
        part.check_date = f"{m.group(1)}.{m.group(2)}.{m.group(3)}" if m else ""
        if not part.number:
            part.reasons.append("Docket number not found")

    # ----- station 3: AI
    def ai_worker(self):
        while True:
            with self.ai_cv:
                while not self.ai_heap:
                    self.ai_cv.wait()
                item = heapq.heappop(self.ai_heap)
            if item[2] is STOP:
                return
            _, _, job, pi, ln = item
            self._busy("ai", 1)
            part = job.parts[pi]
            try:
                pdf = fitz.open(stream=job.data, filetype="pdf")
                page_index = part.pages[getattr(ln, "page", 0)]
                ok, why = part.reader.ai_fix(ln, job.reads[page_index], self.cfg, pdf[page_index])
                pdf.close()
                job.log.append(f"line {ln.idx}: AI {'kept' if ok else 'not used'} ({why})")
                if ok:
                    part.ai_used = True
            except Exception as e:
                job.log.append(f"line {ln.idx}: AI not used ({e})")
            finally:
                self._busy("ai", -1)
            with job.lock:
                job.ai_left -= 1
                last = job.ai_left == 0
            if last:
                self.finish_q.put(job)

    # ----- station 4: finish
    def finish_worker(self):
        while True:
            job = self.finish_q.get()
            if job is STOP:
                return
            self._busy("finish", 1)
            try:
                self.finish(job)
            except Exception as e:
                traceback.print_exc()
                self._fail(job, e, counted=False)
            finally:
                self._busy("finish", -1)
                self._job_finished()

    def decide(self, job, part):
        site, cfg = job.site, self.cfg
        if part.kind == "Docket":
            part.status = "TO CHECK" if part.reasons else "DOCKET"
            return
        if part.parsed and part.rule and part.reader:
            p = part.parsed
            part.reasons += p.problems
            if not site.get("State"):
                part.reasons.append(f"State missing for {site.get('Site name')} in Sites.xlsx")
            if not site_matches(site, p.deliver_to):
                part.reasons.append(f"Deliver To says '{p.deliver_to}', not {site.get('Site name')}")
                db.add_approval("site", f"\"{p.deliver_to}\" = {site.get('Site name')}?",
                                {"alias": p.deliver_to, "site": site.get("Site name"), "folder": site["Folder name"]})
            part.check_date, part.results = pricecheck.run(p, part.rule, part.reader, site, self.mapping, cfg)
            for r in part.results:
                for ln in p.lines:
                    if ln.idx == r.idx:
                        r.page = getattr(ln, "page", 0)
            if not part.check_date:
                part.reasons.append("Date for the price check not found")
        status = pricecheck.overall(part.results) if part.results else "TO CHECK"
        # safety rule: never PRICE ERROR from an AI reading alone
        if status == "PRICE ERROR" and any(r.result == pricecheck.ERROR and r.ai_read for r in part.results):
            part.reasons.append("Possible price error on a row read by AI: please confirm")
            status = "TO CHECK"
        if status == "PC PEND" or (part.reasons and status in ("PRICE OK", "NO PC", "PRICE ERROR")):
            status = "TO CHECK"
        part.status = status

    def finish(self, job):
        cfg = self.cfg
        today = datetime.now().strftime("%d.%m.%Y")
        src = fitz.open(stream=job.data, filetype="pdf")
        written = []
        for n, part in enumerate(job.parts):
            self.decide(job, part)
            inv = None
            out = fitz.open()
            for i in part.pages:
                out.insert_pdf(src, from_page=i, to_page=i)
            tmp_in = Path(cfg["backup_dir"]) / f"_part_{next(_seq)}.pdf"
            tmp_in.parent.mkdir(parents=True, exist_ok=True)
            out.save(tmp_in)
            out.close()
            reads = [job.reads[i] for i in part.pages]
            p = part.parsed
            doc_no = (p.doc_no if p else "") or part.number
            doc_date = (p.doc_date if p else "") or part.check_date
            kind = "Docket" if part.kind == "Docket" else ((p.doc_type if p else "") or part.kind)
            supplier_folder = (part.rule or {}).get("folder") or "UNKNOWN SUPPLIER"
            tmp_out = tmp_in.with_name(tmp_in.stem + "_out.pdf")
            if part.status in ("PRICE OK", "PRICE ERROR", "NO PC"):
                marker.mark(str(tmp_in), str(tmp_out), reads, part.results, part.status, cfg["checker_name"], today)
                docket = self.find_docket(job, part, doc_no) if part.rule else None
                name = folders.invoice_name(part.status, doc_no, doc_date, bool(docket), kind)
                dest = folders.destination(cfg, job.store_dir, doc_date, supplier_folder, kind)
            elif part.status == "DOCKET":
                shutil.copyfile(tmp_in, tmp_out)
                inv = self.find_invoice_for_docket(job, part)
                name = folders.docket_name(doc_no, doc_date, bool(inv))
                dest = folders.destination(cfg, job.store_dir, doc_date, supplier_folder, "Docket")
                docket = None
            else:
                shutil.copyfile(tmp_in, tmp_out)
                stem = Path(job.path.name).stem
                name = folders.safe(stem + (f" part {n + 1}" if len(job.parts) > 1 else "")) + ".pdf"
                d = folders.parse_ddmmyyyy(doc_date) if doc_date else None
                dest = folders.to_check_dir(cfg, job.store_dir, d)
                docket = None
            target = folders.move(tmp_out, dest, name)
            tmp_in.unlink(missing_ok=True)
            written.append(target)
            doc_id = self.record(job, part, target, doc_no, doc_date, kind, docket, n)
            if part.status == "DOCKET" and inv:
                self.link_docket(inv, doc_id, doc_no, doc_date, target)
            key = {"PRICE OK": "ok", "PRICE ERROR": "errors", "NO PC": "no_pc", "DOCKET": "dockets"}.get(part.status,
                                                                                                          "pending")
            self.summary[key] += 1
            if doc_date and kind != "Docket":
                d = folders.parse_ddmmyyyy(doc_date)
                if d:
                    self.months.add(d.replace(day=1))
        src.close()
        # the original scan is replaced by the filed document(s); its backup stays for 30 days
        if not job.source and job.path.exists() and all(t.resolve() != job.path.resolve() for t in written):
            job.path.unlink()
        elif job.source and job.path.exists() and job.path not in written:
            job.path.unlink()
        for t in written:
            if cfg.get("free_space_after"):
                folders.free_space(t)
        secs = time.time() - job.t0
        self.logs.append(f"{job.site['Folder name']} / {job.path.name}: " +
                         ", ".join(p.status for p in job.parts) + f" ({secs:.1f}s)" +
                         (f" [{'; '.join(job.log)}]" if job.log else ""))

    def find_docket(self, job, part, inv_no):
        """A docket already filed for this store and supplier that mentions this invoice (or that the invoice names)."""
        if not inv_no:
            return None
        cands = db.query("SELECT * FROM documents WHERE doc_type='Docket' AND store_dir=? AND supplier=? "
                         "AND (docket_doc_id IS NULL OR docket_doc_id=0)",
                         (str(job.store_dir), part.rule.get("Name in account Excel") or ""))
        text = " ".join(page_text(job.reads[i]) for i in part.pages)
        for d in cands:
            if d["doc_no"] and (d["doc_no"] in text or inv_no in (d["reason"] or "")):
                return d
        return None

    def find_invoice_for_docket(self, job, part):
        if not part.rule or not part.number:
            return None
        text = " ".join(page_text(job.reads[i]) for i in part.pages)
        for d in db.query("SELECT * FROM documents WHERE doc_type!='Docket' AND store_dir=? AND supplier=? "
                          "AND status IN ('PRICE OK','PRICE ERROR','NO PC') AND (docket_no IS NULL OR docket_no='')",
                          (str(job.store_dir), part.rule.get("Name in account Excel") or "")):
            if d["doc_no"] and d["doc_no"] in text:
                return d
        return None

    def link_docket(self, inv, docket_id, docket_no, docket_date, docket_path):
        """Docket arrived after its invoice: add DM to the invoice's file name and record the docket."""
        p = Path(inv["current_path"] or "")
        if p.exists() and " DM " not in f" {p.name} ":
            new = p.with_name(p.name.replace("A ", "A DM ", 1))
            p.rename(new)
            db.execute("UPDATE documents SET current_path=? WHERE id=?", (str(new), inv["id"]))
        db.execute("UPDATE documents SET docket_no=?, docket_date=?, docket_doc_id=? WHERE id=?",
                   (docket_no, docket_date, docket_id, inv["id"]))
        db.execute("UPDATE documents SET docket_doc_id=? WHERE id=?", (inv["id"], docket_id))

    def record(self, job, part, target, doc_no, doc_date, kind, docket, n):
        rule, p, site = part.rule or {}, part.parsed, job.site
        notes = part.reasons + [r.note for r in part.results if r.result == "PENDING" and r.note]
        reason = "; ".join(dict.fromkeys(notes))          # each reason once
        rec = {"original_name": job.path.name + (f" (part {n + 1})" if len(job.parts) > 1 else ""),
               "store_folder": site["Folder name"], "store_dir": str(job.store_dir), "backup_path": job.backup,
               "site": site.get("Site name") or site["Folder name"], "company": site.get("Company") or "",
               "state": site.get("State") or "", "supplier": rule.get("Name in account Excel") or "",
               "doc_type": kind, "doc_no": doc_no, "doc_date": doc_date, "amount": p.amount if p else None,
               "status": part.status, "reason": reason, "current_path": str(target), "processed_at": db.now(),
               "check_date_value": part.check_date, "ocr_engine": ",".join(sorted({job.reads[i].engine
                                                                                  for i in part.pages})),
               "error_unit": str(rule.get("Error Excel unit") or ""),   # blank for The Distributors and IPL
               "ai_used": int(part.ai_used), "source_file": str(job.path), "pages": ",".join(map(str, part.pages)),
               "seconds": round(time.time() - job.t0, 2),
               "docket_no": (docket or {}).get("doc_no") or "", "docket_date": (docket or {}).get("doc_date") or ""}
        cols = list(rec)
        if job.recheck_doc_id and n == 0:
            doc_id = job.recheck_doc_id
            db.execute(f"UPDATE documents SET {','.join(c + '=?' for c in cols)} WHERE id=?",
                       [rec[c] for c in cols] + [doc_id])
            db.execute("DELETE FROM lines WHERE doc_id=?", (doc_id,))
            db.execute("UPDATE review SET status='replaced' WHERE doc_id=? AND status='open'", (doc_id,))
        else:
            doc_id = db.execute(f"INSERT INTO documents({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                                [rec[c] for c in cols])
        if docket:
            db.execute("UPDATE documents SET docket_doc_id=? WHERE id=?", (doc_id, docket["id"]))
            dp = Path(docket["current_path"] or "")
            if dp.exists() and not dp.name.startswith("A DM"):
                new = dp.with_name("A DM " + dp.name)
                dp.rename(new)
                db.execute("UPDATE documents SET current_path=? WHERE id=?", (str(new), docket["id"]))
        basis = "INCL.GST" if str(rule.get("GST basis", "")).lower().startswith("incl") else "EX.GST"
        for r in part.results:
            db.execute("INSERT INTO lines(doc_id,idx,code,description,qty,invoice_value,promo_value,diff,result,note,"
                       "promo_desc,promo_type,repaired,basis,ai_read) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (doc_id, r.idx, r.code, r.description, r.qty, r.invoice_value, r.promo_value, r.diff, r.result,
                        r.note, r.promo_desc, r.promo_type, "", basis, int(r.ai_read)))
            if r.result == "PENDING":
                kind_r = "new_product" if r.suggestions or "not linked" in r.note else "line"
                db.add_review(doc_id, r.idx, kind_r, r.note or "Check this line",
                              {"code": r.code, "description": r.description, "suggestions": r.suggestions,
                               "supplier": rule.get("Supplier", "")})
        for reason in part.reasons:
            db.add_review(doc_id, None, "document", reason, {})
        if not part.rule and part.status == "TO CHECK":
            first = page_text(job.reads[part.pages[0]])[:160]
            abn = re.search(r"\bABN[:\s]*((?:\d\s?){11})", first.upper()) or \
                re.search(r"\bABN[:\s]*((?:\d\s?){11})", page_text(job.reads[part.pages[0]]).upper())
            db.add_approval("supplier", f"New supplier in {site['Folder name']}: {first[:60]}",
                            {"top_text": first, "abn": abn.group(1).replace(" ", "") if abn else "",
                             "store": site["Folder name"]}, doc_id)
        return doc_id

    def _fail(self, job, e, counted=True):
        with job.lock:
            if job.failed:
                return
            job.failed = True
        self.summary["failed"] += 1
        self.logs.append(f"{job.path.name}: FAILED - {e}")
        traceback.print_exc()
        if counted:
            self._job_finished()

    # ----- run
    def start(self):
        import os
        n_read = config.read_workers(self.cfg)
        ocr.set_threads(max(1, (os.cpu_count() or 2) // n_read))
        specs = [(self.download_worker, 3), (self.read_worker, n_read), (self.ai_worker, 1),
                 (self.finish_worker, 1)]
        for fn, count in specs:
            for _ in range(count):
                t = threading.Thread(target=fn, daemon=True)
                t.start()
                self.threads.append((fn, t))

    def stop(self):
        for fn, t in self.threads:
            if fn == self.download_worker:
                self.download_q.put(STOP)
            elif fn == self.read_worker:
                self.read_q.put(STOP)
            elif fn == self.finish_worker:
                self.finish_q.put(STOP)
            else:
                with self.ai_cv:
                    heapq.heappush(self.ai_heap, (10 ** 9, next(_seq), STOP, 0, None))
                    self.ai_cv.notify()

    def submit(self, job):
        self._job_started()
        self.summary["found"] += 1
        self.download_q.put(job)


def collect(cfg, sites):
    jobs = []
    known = {r["current_path"] for r in db.query("SELECT current_path FROM documents")}
    for site, store_dir in folders.store_dirs(cfg, sites):
        for f in folders.candidate_files(cfg, store_dir):
            if str(f) in known:
                continue
            if folders.is_settled(f, cfg.get("stable_minutes", 2)):
                jobs.append(Job(site, store_dir, f))
    return jobs


def run_once(only_doc_ids=None):
    if not _run_lock.acquire(blocking=False):
        return {"message": "A run is already in progress"}
    cfg = config.load()
    started = db.now()
    line = None
    try:
        STATUS.update(running=True, done=0, total=0, message="", started=time.time(), pages=0)
        settings_files.upgrade_files()
        rules = settings_files.load_suppliers()
        sites = settings_files.load_sites()
        mapping = settings_files.load_mapping()
        line = Line(cfg, rules, sites, mapping)
        if only_doc_ids:
            by_folder = {s["Folder name"]: s for s in sites}
            jobs = []
            for d in db.query(f"SELECT * FROM documents WHERE id IN ({','.join('?' * len(only_doc_ids))})",
                              list(only_doc_ids)):
                site = by_folder.get(d["store_folder"]) or {"Folder name": d["store_folder"], "aliases": []}
                jobs.append(Job(site, Path(d["store_dir"] or Path(cfg["stores_root"]) / d["store_folder"]),
                                Path(d["current_path"]), recheck_doc_id=d["id"], source=Path(d["backup_path"])))
        else:
            jobs = collect(cfg, sites)
        STATUS["total"] = len(jobs)
        if jobs:
            line.start()
            for j in jobs:
                line.submit(j)
            line.all_done.wait()
            line.stop()
        for m in line.months or {datetime.now().replace(day=1)}:
            outputs.write_account_excel(cfg["reports_dir"], m)
            outputs.write_price_errors(cfg["reports_dir"], m, cfg["checker_name"])
        clean_backups(cfg)
    except Exception as e:
        if line:
            line.logs.append(f"Run stopped: {e}")
        STATUS["message"] = str(e)
        traceback.print_exc()
    finally:
        s = line.summary if line else {"found": 0, "ok": 0, "errors": 0, "no_pc": 0, "pending": 0, "failed": 0}
        logs = line.logs if line else []
        import json
        db.execute("INSERT INTO runs(started,finished,found,ok,errors,no_pc,pending,failed,log) VALUES (?,?,?,?,?,?,?,?,?)",
                   (started, db.now(), s["found"], s["ok"], s["errors"], s["no_pc"], s["pending"], s["failed"],
                    json.dumps(logs)))
        STATUS.update(running=False, current="", last_run=db.now())
        _run_lock.release()
    out = dict(line.summary) if line else {}
    out["log"] = line.logs if line else []
    return out


def start_in_background(only_doc_ids=None):
    if STATUS["running"]:
        return False
    threading.Thread(target=run_once, args=(only_doc_ids,), daemon=True).start()
    return True


def auto_loop():
    while True:
        cfg = config.load()
        if cfg.get("auto_run") and not STATUS["running"]:
            try:
                run_once()
            except Exception:
                traceback.print_exc()
        time.sleep(max(1, int(cfg.get("auto_run_minutes", 15))) * 60)
