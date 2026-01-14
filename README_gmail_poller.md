# Gmail Uber Receipts Poller

This script fetches **all historical Uber receipt emails** from Gmail and parses key trip data (distance, fare, ride type, date) using the `carbonride_email_parser.py` module.

## Setup

1) **Create OAuth Client (Desktop)** in Google Cloud Console and download `credentials.json`.  
   - Scopes required: `https://www.googleapis.com/auth/gmail.readonly`

2) **Install dependencies**

```bash
pip install -r requirements.txt
```

3) **Place files**

```
credentials.json
token.json                 # auto-created on first run
carbonride_email_parser.py
gmail_uber_poller.py
```

4) **Run**

```bash
python gmail_uber_poller.py
```

On first run a browser window opens for consent. Results are saved under `./data/`:
- `uber_receipts.parsed.csv`
- `uber_receipts.parsed.jsonl`
- `uber_receipts.audit.csv` (message IDs processed)

## Customizing the Gmail query
Default query:
```
from:(uber.com) subject:(receipt OR trip)
```
Examples:
- Only unread: `from:(uber.com) subject:(receipt) is:unread`
- Nairobi receipts with attachments: `from:(uber.com) subject:(receipt) has:attachment`

## Reprocessing
To ignore `audit` and re-parse everything:
```bash
python gmail_uber_poller.py --reprocess
```

## Next steps
- Compute CO₂ from the parsed `distance_km` inside your pipeline and store in DB.
- Schedule runs (cron / OCI Functions) and label processed emails via the Gmail `modify` scope if desired.
