"""Splitting one scanned PDF into separate documents.

Managers often scan an invoice and its docket together, or two invoices in one file.
Each page is labelled (invoice, credit note, docket, or continuation) and given its document number;
a new document starts when the kind or the number changes.
"""
import re
from dataclasses import dataclass, field

KINDS = [
    ("Credit Note", re.compile(r"credit\s*note|adjustment\s*note|credit\s*adjustment", re.I)),
    ("Tax Invoice", re.compile(r"tax\s*invoice|priced\s*delivery\s*note|invoice\s*(no|number|#)", re.I)),
    ("Docket", re.compile(r"delivery\s*docket|proof\s*of\s*delivery|delivery\s*note|\bdocket\b|\bpod\b|"
                          r"picking\s*slip|pick\s*slip|delivery\s*receipt", re.I)),
]
NUMBER = re.compile(r"(?:invoice|inv|docket|doc|delivery|order|credit\s*note|document)\s*(?:no\.?|number|#|:)"
                    r"\s*[:#]?\s*([A-Z]{0,4}[-/]?\d{4,12})", re.I)
PAGE_OF = re.compile(r"page\s*(\d+)\s*(?:of|/)\s*(\d+)", re.I)


@dataclass
class Part:
    kind: str
    number: str = ""
    pages: list = field(default_factory=list)


def page_kind(text):
    for kind, rx in KINDS:
        if rx.search(text):
            return kind
    return ""


def page_number(text):
    m = NUMBER.search(text)
    return m.group(1).upper() if m else ""


def continues(text):
    m = PAGE_OF.search(text)
    return bool(m) and int(m.group(1)) > 1


def split(page_texts):
    """page_texts: list of text per page. Returns [Part]. Pages with no kind join the previous part."""
    parts = []
    for i, t in enumerate(page_texts):
        kind, num = page_kind(t), page_number(t)
        if parts and (not kind or continues(t)):
            parts[-1].pages.append(i)
            if not parts[-1].number and num:
                parts[-1].number = num
            continue
        if parts and kind == parts[-1].kind and (not num or not parts[-1].number or num == parts[-1].number):
            parts[-1].pages.append(i)
            parts[-1].number = parts[-1].number or num
            continue
        parts.append(Part(kind or "Unknown", num, [i]))
    return parts
