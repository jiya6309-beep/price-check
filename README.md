# PEARLY v0.2: price check bot

PEARLY does the price check department's routine work (SOP 2025): it picks up scanned invoices and dockets from each store's SharePoint folder, reads them on the office PC, checks prices against the staff promotion Excel, stamps the PDF (**Name: PEARLY / result / date**), renames it (`A PC INV 814560240 21102026`), files it in `INVOICES\(month)\SUPPLIER\INV`, matches dockets, and fills the monthly account Excel and Price Error Excel. Anything it cannot prove goes to **PEARLY TO CHECK** for staff.

**Free plan:** everything runs on the office PC. Nothing is sent online. Cost ₹0 a month.

## How it works

| Station (all run at the same time) | What it does |
|---|---|
| 1. Download | Waits until a scan has finished uploading, pulls it from OneDrive, keeps a 30-day backup |
| 2. Read | Each page on its own: PDF text layer first (instant), else local OCR (RapidOCR), several workers |
| 3. AI | Only small crops of rows that failed the maths; local AI via Ollama; priority queue |
| 4. Finish | Price check, stamp, rename, file, docket match, database, Excels |

**Safety rules:** every line must pass the invoice's own maths. An AI reading is kept only if the maths passes and a second read agrees. PEARLY never stamps PRICE ERROR from an AI reading alone.

## For the developer

| Task | How |
|---|---|
| Run from source | `Dev - Install.bat`, then `Dev - Start.bat` (or `python -m pearly`) |
| Tests | `python -m pytest tests` |
| Make update keys (once) | `python tools/make_keys.py` - keep `keys/` private, never commit it |
| Build the installer | `installer\build_windows.bat` (needs Inno Setup 6) → `dist\PEARLY Setup <ver>.exe` |
| Make an update | `python tools/make_update.py 0.3.0 "what changed"` → copy both files from `dist\` into the updates folder |

### Installed layout (office PC)

```
C:\ProgramData\PEARLY\python\        private Python with the libraries
C:\ProgramData\PEARLY\app\0.2.0\     program (one folder per version), current.txt / previous.txt
C:\ProgramData\PEARLY\data\          settings Excels, database, backups, logs - never touched by updates
C:\ProgramData\PEARLY\launcher.py    starts PEARLY, restarts it after an update, goes back if a new version keeps crashing
```

### Local AI (optional, free)

1. Install Ollama from ollama.com on the PEARLY PC.
2. In a command window: `ollama pull qwen2.5vl:3b` and `ollama pull qwen2.5:1.5b`
3. PEARLY → Settings → tick **Local AI for hard rows** → Save → **Test local AI**.

## Company data

Real scans, promotion Excels, reports, the settings Excels and `MASTER.xlsx` stay on the office PC. They are blocked in `.gitignore` and never go to GitHub.

## Not built yet

Readers for suppliers other than Asahi (need sample invoices), TrOCR handwriting model, claims preparation, the Bega Claim / Melitta Excels (not wanted).
