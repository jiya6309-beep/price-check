"""Counts Azure pages (paid, capped in rupees) and local AI crops (free, capped per day for speed)."""
from datetime import datetime

from . import db


def _cost(cfg, service, pages=0):
    if service == "azure":
        return pages * float(cfg["azure"]["price_usd_per_1000_pages"]) / 1000.0
    return 0.0


def log(cfg, service, purpose, pages=0, tokens_in=0, tokens_out=0, provider=None):
    cost = _cost(cfg, service, pages)
    db.execute("INSERT INTO usage(ts,service,purpose,pages,tokens_in,tokens_out,cost_usd) VALUES (?,?,?,?,?,?,?)",
               (db.now(), service, purpose, pages, tokens_in, tokens_out, cost))
    return cost


def month_key(dt=None):
    return (dt or datetime.now()).strftime("%Y-%m")


def _sum(where, args):
    r = db.query(f"SELECT COUNT(*) calls, SUM(pages) pages, SUM(cost_usd) usd FROM usage WHERE {where}", args)[0]
    return {"calls": r["calls"] or 0, "pages": r["pages"] or 0, "usd": r["usd"] or 0.0}


def month_totals(month=None):
    m = month or month_key()
    return {s: _sum("service=? AND substr(ts,1,7)=?", (s, m)) for s in ("azure", "ai")}


def today_totals():
    d = datetime.now().strftime("%Y-%m-%d")
    return {s: _sum("service=? AND substr(ts,1,10)=?", (s, d)) for s in ("azure", "ai")}


def month_inr(cfg, service="azure", month=None):
    return month_totals(month)[service]["usd"] * float(cfg["azure"]["usd_to_inr"])


def over_budget(cfg, service="azure"):
    """Azure: monthly cap in rupees and an even daily share of it, so it cannot all go in the first week."""
    if service != "azure":
        return False
    cap = float(cfg["azure"].get("monthly_cap_inr") or 0)
    if cap <= 0:
        return True
    rate = float(cfg["azure"]["usd_to_inr"])
    if month_inr(cfg) >= cap:
        return True
    return today_totals()["azure"]["usd"] * rate >= cap / 30.0


def ai_crops_left(cfg):
    limit = int(cfg["local_ai"].get("daily_limit") or 0)
    return max(0, limit - today_totals()["ai"]["calls"])
