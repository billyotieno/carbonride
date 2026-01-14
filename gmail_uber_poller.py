# gmail_uber_poller.py
"""
Gmail Uber Receipts Poller
--------------------------

Fetch ALL historical Uber receipts from your Gmail and parse trip data.

What it does
============
- Authenticates to Gmail via OAuth (stores/refreshes token in token.json)
- Queries for Uber receipts (configurable Gmail search query)
- Iterates ALL pages (so you get historical messages)
- Extracts the best available body (HTML > Plain Text)
- Parses each receipt with `carbonride_email_parser.parse_uber_email`
- Writes structured rows to CSV and JSONL
- Saves a lightweight audit CSV of message ids processed (for dedupe)

Quick start
===========
1) Create a Google Cloud OAuth Client (Desktop app) and download `credentials.json`
   (Place it next to this script).
2) `pip install -r requirements.txt`
3) Run: `python gmail_uber_poller.py`
4) On first run, a browser window opens to grant permission. After that, the
   `token.json` will be reused automatically.

Outputs
=======
- data/uber_receipts.parsed.csv
- data/uber_receipts.parsed.jsonl
- data/uber_receipts.audit.csv   (message id, thread id, internal date)

Notes
=====
- Adjust the GMAIL_QUERY to refine which messages are fetched.
- Safe to re-run: we skip messageIds already present in the audit file unless
  you pass --reprocess to force re-parse.
"""

from __future__ import annotations
import argparse
import base64
import csv
import json
import sys
from pathlib import Path
from typing import Dict, Any, Optional, List
from datetime import datetime, timezone

# Third-party (install via requirements.txt)
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request

# Local
from carbonride_email_parser import parse_uber_email

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
GMAIL_QUERY = 'from:(uber.com) subject:(receipt OR trip)'
OUT_DIR = Path("data")
OUT_DIR.mkdir(parents=True, exist_ok=True)

CSV_PATH = OUT_DIR / "uber_receipts.parsed.csv"
JSONL_PATH = OUT_DIR / "uber_receipts.parsed.jsonl"
AUDIT_PATH = OUT_DIR / "uber_receipts.audit.csv"


def get_service() -> Any:
    creds: Optional[Credentials] = None
    if Path("token.json").exists():
        creds = Credentials.from_authorized_user_file("token.json", SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file("credentials.json", SCOPES)
            creds = flow.run_local_server(port=0)
        # Save the credentials for the next run
        with open("token.json", "w") as token:
            token.write(creds.to_json())
    return build("gmail", "v1", credentials=creds)


def _best_body_from_payload(payload: Dict[str, Any]) -> str:
    """
    Try to return the best available textual body from a Gmail message payload.
    Prefer "text/html" over "text/plain".
    """
    if not payload:
        return ""

    def decode_body(part):
        body = part.get("body", {})
        data = body.get("data")
        if data:
            return base64.urlsafe_b64decode(data).decode("utf-8", errors="ignore")
        return ""

    mimeType = payload.get("mimeType", "")
    if mimeType in ("text/html", "text/plain"):
        return decode_body(payload)

    parts = payload.get("parts", [])
    html_text = ""
    plain_text = ""
    for p in parts:
        mt = p.get("mimeType", "")
        if mt == "text/html":
            html_text += decode_body(p)
        elif mt == "text/plain":
            plain_text += decode_body(p)
        elif mt.startswith("multipart/"):
            # recurse
            inner = _best_body_from_payload(p)
            if inner:
                # naive heuristic: prefer html
                if "<html" in inner.lower() or "</p>" in inner.lower():
                    html_text += inner
                else:
                    plain_text += inner

    return html_text or plain_text or ""


def _load_audit_ids() -> set[str]:
    seen = set()
    if AUDIT_PATH.exists():
        with open(AUDIT_PATH, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip() and not line.startswith("message_id,"):
                    seen.add(line.split(",")[0])
    return seen


def _append_audit_row(message_id: str, thread_id: str, internal_ts: int):
    new = f"{message_id},{thread_id},{internal_ts}\n"
    header_needed = not AUDIT_PATH.exists()
    with open(AUDIT_PATH, "a", encoding="utf-8") as f:
        if header_needed:
            f.write("message_id,thread_id,internal_date_epoch_ms\n")
        f.write(new)


def _append_outputs(record: Dict[str, Any]):
    # JSONL
    with open(JSONL_PATH, "a", encoding="utf-8") as jf:
        jf.write(json.dumps(record, ensure_ascii=False) + "\n")

    # CSV - use csv module for proper escaping (handles commas, quotes, newlines)
    write_header = not CSV_PATH.exists()
    with open(CSV_PATH, "a", encoding="utf-8", newline="") as cf:
        writer = csv.DictWriter(cf, fieldnames=record.keys(), quoting=csv.QUOTE_MINIMAL)
        if write_header:
            writer.writeheader()
        writer.writerow(record)


def fetch_all_messages(service, query: str) -> List[Dict[str, Any]]:
    messages = []
    page_token = None
    while True:
        kwargs = {"userId": "me", "q": query, "maxResults": 500}
        if page_token:
            kwargs["pageToken"] = page_token
        resp = service.users().messages().list(**kwargs).execute()
        messages.extend(resp.get("messages", []))
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return messages


def main():
    parser = argparse.ArgumentParser(description="Fetch and parse all historical Uber receipts from Gmail")
    parser.add_argument("--query", default=GMAIL_QUERY, help="Gmail search query to use")
    parser.add_argument("--reprocess", action="store_true", help="Ignore audit file and re-parse all messages returned")
    args = parser.parse_args()

    try:
        service = get_service()
        msgs = fetch_all_messages(service, args.query)
        print(f"Found {len(msgs)} messages for query: {args.query}")

        seen_ids = set()
        if not args.reprocess:
            seen_ids = _load_audit_ids()
            print(f"Skipping {len(seen_ids)} already-processed messages (from audit file)")

        processed = 0
        for m in msgs:
            mid = m["id"]
            if (not args.reprocess) and (mid in seen_ids):
                continue

            full = service.users().messages().get(userId="me", id=mid, format="full").execute()
            payload = full.get("payload", {})
            body = _best_body_from_payload(payload)
            record = parse_uber_email(body)

            # Add Gmail metadata & message id to the record
            record["gmail_message_id"] = mid
            record["gmail_thread_id"] = full.get("threadId")
            # internalDate is in ms - use timezone-aware datetime (Python 3.12+ compatible)
            internal_ms = int(full.get("internalDate", "0"))
            record["gmail_internal_date"] = datetime.fromtimestamp(internal_ms / 1000.0, tz=timezone.utc).isoformat()

            _append_outputs(record)
            _append_audit_row(mid, full.get("threadId", ""), internal_ms)

            processed += 1
            if processed % 50 == 0:
                print(f"Processed {processed} messages...")

        print(f"Done. Parsed {processed} message(s).")
        print(f"CSV:   {CSV_PATH.resolve()}")
        print(f"JSONL: {JSONL_PATH.resolve()}")
        print(f"AUDIT: {AUDIT_PATH.resolve()}")

    except HttpError as e:
        print(f"HTTP error: {e}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
