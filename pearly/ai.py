"""Local AI helper (free plan). Runs on the office PC through Ollama: nothing is sent online.

Two small jobs only, always on small crops:
1. read a hard-to-read row or number (faint print, handwriting) - vision model (Qwen2.5-VL 3B)
2. suggest which promotion item an unfamiliar invoice description is - text model (Qwen2.5 1.5B)

AI never decides anything. A reading is kept only if the invoice maths passes AND a second read agrees
(see accept_row). PEARLY never stamps PRICE ERROR from an AI reading alone.
"""
import base64
import json
import re
import time

from . import usage

_ping = {"t": 0, "ok": False, "models": []}


class AIError(Exception):
    pass


def available(cfg, force=False):
    """Is the local AI switched on and Ollama answering? Cached for a minute."""
    la = cfg["local_ai"]
    if not la.get("enabled"):
        return False
    if not force and time.time() - _ping["t"] < 60:
        return _ping["ok"]
    try:
        import httpx
        r = httpx.get(la["ollama_url"].rstrip("/") + "/api/tags", timeout=3)
        _ping.update(ok=r.status_code == 200, models=[m["name"] for m in r.json().get("models", [])])
    except Exception:
        _ping.update(ok=False, models=[])
    _ping["t"] = time.time()
    return _ping["ok"]


def _call(cfg, model, prompt, image_png=None):
    la = cfg["local_ai"]
    if not available(cfg):
        raise AIError("Local AI is off or not running")
    if usage.ai_crops_left(cfg) <= 0:
        raise AIError("Daily local AI limit reached")
    import httpx
    body = {"model": model, "prompt": prompt, "stream": False, "options": {"temperature": 0}}
    if image_png:
        body["images"] = [base64.b64encode(image_png).decode()]
    t = time.time()
    r = httpx.post(la["ollama_url"].rstrip("/") + "/api/generate", json=body, timeout=float(la["timeout_s"]))
    r.raise_for_status()
    j = r.json()
    usage.log(cfg, "ai", f"{model} {time.time() - t:.1f}s", tokens_in=j.get("prompt_eval_count", 0),
              tokens_out=j.get("eval_count", 0))
    return j.get("response", "")


def read_json(cfg, image_png, instruction):
    txt = _call(cfg, cfg["local_ai"]["vision_model"], instruction + " Reply with JSON only.", image_png)
    m = re.search(r"\{.*\}", txt or "", re.S)
    if not m:
        return None
    try:
        return json.loads(m.group())
    except Exception:
        return None


def read_number(cfg, image_png):
    txt = _call(cfg, cfg["local_ai"]["vision_model"],
                "This image is one number from an invoice, maybe handwritten. Reply with the number only.", image_png)
    m = re.search(r"-?\d+(?:\.\d+)?", (txt or "").replace(",", ""))
    return float(m.group()) if m else None


def suggest_product(cfg, invoice_desc, candidates):
    """candidates: [(apn, description, size)]. Returns (apn, reason) or (None, reason)."""
    lines = "\n".join(f"{i + 1}. {d} {s}".strip() for i, (_, d, s) in enumerate(candidates))
    txt = _call(cfg, cfg["local_ai"]["text_model"],
                f"Invoice line: \"{invoice_desc}\"\nPromotion products:\n{lines}\n"
                "Which number is the same product (same brand, flavour and size)? Reply with the number only, "
                "or 0 if none.")
    m = re.search(r"\d+", txt or "")
    if not m:
        return None, "no answer"
    n = int(m.group())
    if 1 <= n <= len(candidates):
        return candidates[n - 1][0], f"local AI picked {n}"
    return None, "AI: none match"


def accept_row(ocr_values, ai_values, maths_ok, second_read):
    """The safety rule for an AI reading of one row.
    ocr_values / ai_values: {column: number}. second_read(column) -> number or None (an independent re-read).
    Accept only if the maths passes, and every value the AI changed is confirmed by a second read -
    except a single changed value, which the row maths pins down on its own."""
    if not maths_ok:
        return False, "maths does not pass"
    changed = [k for k, v in ai_values.items() if v is not None and
               (ocr_values.get(k) is None or abs(float(ocr_values[k]) - float(v)) > 0.005)]
    if len(changed) <= 1:
        return True, "maths confirms the one changed value" if changed else "same as OCR"
    for k in changed:
        s = second_read(k)
        if s is None or abs(s - float(ai_values[k])) > 0.005:
            return False, f"second read does not agree on {k}"
    return True, "second read agrees"


def test(cfg):
    if not cfg["local_ai"].get("enabled"):
        return False, "Local AI is switched off in Settings."
    if not available(cfg, force=True):
        return False, ("Ollama is not answering at " + cfg["local_ai"]["ollama_url"] +
                       ". Install Ollama and start it, then try again.")
    need = [cfg["local_ai"]["vision_model"], cfg["local_ai"]["text_model"]]
    missing = [m for m in need if not any(x == m or x.startswith(m + ":") or x.split(":")[0] == m.split(":")[0]
                                          and m in x for x in _ping["models"])]
    if missing:
        return False, "Ollama is running but these models are not downloaded yet: " + ", ".join(missing) + \
               ". Run: ollama pull " + " && ollama pull ".join(missing)
    t = time.time()
    try:
        ans = _call(cfg, cfg["local_ai"]["text_model"], "Reply with the word OK.")
    except Exception as e:
        return False, f"Error: {e}"
    return True, f"Local AI answered '{ans.strip()[:20]}' in {time.time() - t:.1f} s."
