# bolt_gmail_export.py
"""
Fetch & parse Bolt ride receipts from Gmail.
Outputs bolt_receipts.csv and bolt_receipts.json (and optionally PDFs).

Quick start:
  1) pip install -U google-auth-oauthlib google-api-python-client beautifulsoup4 html5lib pandas python-dateutil requests
  2) Put Google OAuth "credentials.json" in this folder (Desktop app).
  3) python bolt_gmail_export.py
     # Optional flags:
     #   --query 'from:(receipts@bolt.eu) subject:(Your Bolt ride)'
     #   --limit 100
     #   --download-pdfs
     #   --outdir data/

Notes:
- Uses Gmail API (safer than IMAP).
- Parses the Bolt HTML template like the raw sample you shared.
"""

import os
import re
import csv
import json
import base64
import argparse
from pathlib import Path
from typing import List, Dict, Optional
from datetime import datetime
from html import unescape

import pandas as pd
from bs4 import BeautifulSoup
from dateutil import parser as dateparser

# Gmail API
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

# Optional: for downloading invoice links
try:
    import requests
except Exception:
    requests = None

# ----------------------------
# Config (adjust defaults here)
# ----------------------------
SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
CREDENTIALS_FILE = "credentials.json"
TOKEN_FILE = "token.json"

DEFAULT_QUERY = (
    'from:(receipts-kenya@bolt.eu OR receipts@bolt.eu OR "Bolt Kenya") '
    'subject:("Your Bolt ride" OR "Your Bolt receipt" OR "Thanks for riding with us")'
)

DEFAULT_OUTDIR = "bolt_out"
OUTPUT_CSV = "bolt_receipts.csv"
OUTPUT_JSON = "bolt_receipts.json"
PDF_DIR = "pdfs"

# ----------------------------
# Regex helpers
# ----------------------------
AMOUNT_RE = re.compile(r'(Ksh|KES|KSh|KES\.)\s*([\d\.,]+)', re.IGNORECASE)
TIME_RE = re.compile(r'\b([01]?\d|2[0-3]):[0-5]\d\b')
DIST_RE = re.compile(r'(\d+(?:\.\d+)?\s*km)', re.IGNORECASE)
DURATION_RE = re.compile(r'(\d{1,2}:\d{2}:\d{2})')   # 00:19:26

# ----------------------------
# Gmail helpers
# ----------------------------
def gmail_auth() -> Credentials:
    """Authenticate to Gmail API with token refresh support."""
    if not Path(CREDENTIALS_FILE).exists():
        raise FileNotFoundError(
            f"Missing {CREDENTIALS_FILE}. Create an OAuth 2.0 Client ID (Desktop app) "
            "in Google Cloud Console, enable Gmail API, and download it here."
        )
    creds = None
    if os.path.exists(TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)

    # Handle token refresh or re-authentication
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            # Token expired but we have a refresh token - refresh it
            from google.auth.transport.requests import Request
            creds.refresh(Request())
        else:
            # No valid credentials - need to authenticate
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)  # opens browser to sign in

        # Save the credentials for the next run
        with open(TOKEN_FILE, "w") as f:
            f.write(creds.to_json())
    return creds

def gmail_list_message_ids(service, query: str, limit: Optional[int] = None) -> List[str]:
    ids: List[str] = []
    req = service.users().messages().list(userId="me", q=query, maxResults=500)
    while req is not None:
        resp = req.execute()
        if "messages" in resp:
            for m in resp["messages"]:
                ids.append(m["id"])
                if limit and len(ids) >= limit:
                    return ids
        req = service.users().messages().list_next(req, resp)
    return ids

def gmail_get_raw_bytes(service, msg_id: str) -> bytes:
    msg = service.users().messages().get(userId="me", id=msg_id, format="raw").execute()
    raw_b64 = msg["raw"]
    return base64.urlsafe_b64decode(raw_b64 + "===")

def gmail_get_full(service, msg_id: str) -> dict:
    return service.users().messages().get(userId="me", id=msg_id, format="full").execute()

def gmail_get_attachment_bytes(service, msg_id: str, att_id: str) -> bytes:
    att = service.users().messages().attachments().get(userId="me", messageId=msg_id, id=att_id).execute()
    data = att.get("data", "")
    return base64.urlsafe_b64decode(data)

# ----------------------------
# Email parsing
# ----------------------------
from email import policy
from email.parser import BytesParser

def bytes_to_email_message(b: bytes):
    return BytesParser(policy=policy.default).parsebytes(b)

def extract_html_from_email_message(msg):
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                return part.get_content()
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                return "<pre>" + part.get_content() + "</pre>"
        return None
    else:
        ctype = msg.get_content_type()
        if ctype == "text/html":
            return msg.get_content()
        elif ctype == "text/plain":
            return "<pre>" + msg.get_content() + "</pre>"
        return None

def _clean_snippet(text: str) -> str:
    """Clean up extracted text to remove CSS/HTML artifacts."""
    # Remove CSS-like patterns
    text = re.sub(r'\{[^}]*\}', '', text)  # Remove {css rules}
    text = re.sub(r'@media[^{]*\{[^}]*\}', '', text, flags=re.IGNORECASE)
    text = re.sub(r'#\w+\s*\{[^}]*\}', '', text)  # Remove #id {rules}
    text = re.sub(r'\.\w+\s*\{[^}]*\}', '', text)  # Remove .class {rules}
    # Remove common CSS properties that might leak through
    text = re.sub(r'\b(margin|padding|border|width|height|font|color|background)[^;]*;', '', text, flags=re.IGNORECASE)
    # Clean up whitespace
    text = re.sub(r'\s+', ' ', text).strip()
    return text


def parse_bolt_html(html: str) -> Dict:
    if not html:
        return {}
    html = unescape(html)
    soup = BeautifulSoup(html, "html5lib")
    text = soup.get_text("\n", strip=True)

    # Clean the snippet to remove CSS artifacts
    clean_text = _clean_snippet(text)

    result = {
        "total": None, "currency": None, "date": None, "date_raw": None,
        "pickup": None, "dropoff": None, "pickup_time": None, "dropoff_time": None,
        "driver": None, "duration": None, "distance": None,
        "payment_method": None, "invoice_url": None, "invoice_issuer": None,
        "snippet": clean_text[:500],  # Use cleaned snippet
    }

    # Amount / currency
    m_amt = AMOUNT_RE.search(text)
    if m_amt:
        result["currency"] = m_amt.group(1).strip()
        try:
            result["total"] = float(m_amt.group(2).replace(",", ""))
        except Exception:
            result["total"] = m_amt.group(2)

    # Date (e.g., "Monday, 22 September 2025")
    for line in text.splitlines():
        if not line.strip():
            continue
        if re.search(r'(January|February|March|April|May|June|July|August|September|October|November|December)', line, re.I) \
           and re.search(r'\b20\d{2}\b', line):
            try:
                dt = dateparser.parse(line, fuzzy=True)
                result["date"] = dt.isoformat()
                result["date_raw"] = line.strip()
                break
            except Exception:
                pass
    if not result["date"]:
        try:
            dt = dateparser.parse(text, fuzzy=True)
            result["date"] = dt.isoformat()
        except Exception:
            pass

    # Pickup / dropoff
    m = re.search(r'Pickup[:\s]*([^\n\r]+)', text, re.IGNORECASE)
    if m:
        result["pickup"] = m.group(1).strip()
    m = re.search(r'Dropoff[:\s]*([^\n\r]+)', text, re.IGNORECASE)
    if m:
        result["dropoff"] = m.group(1).strip()

    # Times
    if result["pickup"]:
        m = re.search(r'Pickup[:\s]*[^\n\r]*\n?[^\n\r]*([01]?\d:[0-5]\d)', text, re.I)
        if m: result["pickup_time"] = m.group(1)
    if result["dropoff"]:
        m = re.search(r'Dropoff[:\s]*[^\n\r]*\n?[^\n\r]*([01]?\d:[0-5]\d)', text, re.I)
        if m: result["dropoff_time"] = m.group(1)
    # Fallback: pick first & last time tokens
    times = TIME_RE.findall(text)
    if not result["pickup_time"] and times: result["pickup_time"] = times[0]
    if not result["dropoff_time"] and len(times) >= 2: result["dropoff_time"] = times[-1]

    # Driver
    m = re.search(r'Your driver[:\s]*([A-Za-z \-]+)', text, re.IGNORECASE)
    if m:
        result["driver"] = m.group(1).strip()
    else:
        m = re.search(r'Your driver[\s\S]{0,80}?([A-Z][a-z]+(?:\s[A-Z][a-z]+)?)', text)
        if m: result["driver"] = m.group(1).strip()

    # Duration & distance
    m = DURATION_RE.search(text)
    if m: result["duration"] = m.group(1)
    m = DIST_RE.search(text)
    if m: result["distance"] = m.group(1).replace(" ", "")

    # Payment method
    if re.search(r'\bCash\b', text, re.I):
        result["payment_method"] = "Cash"
    elif re.search(r'\bCard\b|\bVISA\b|\bMastercard\b|\b****\b', text, re.I):
        result["payment_method"] = "Card"

    # Invoice link
    a_pdf = soup.find("a", string=re.compile(r'Download PDF|invoice', re.I))
    if a_pdf and a_pdf.has_attr("href"):
        result["invoice_url"] = a_pdf["href"]
    else:
        a_pdf2 = soup.find("a", href=re.compile(r'invoice\.bolt', re.I))
        if a_pdf2 and a_pdf2.has_attr("href"):
            result["invoice_url"] = a_pdf2["href"]

    # Invoice issuer
    foot = soup.find(string=re.compile(r'Invoice issuer', re.I))
    if foot:
        txt = foot.parent.get_text(" ", strip=True)
        result["invoice_issuer"] = re.sub(r'Invoice issuer[:\s]*', '', txt, flags=re.I).strip()
    else:
        m = re.search(r'Invoice issuer[:\s]*([A-Za-z \-]+)', text, re.I)
        if m: result["invoice_issuer"] = m.group(1).strip()

    # Fallback to find amount near "Total"
    if result["total"] is None:
        m = re.search(r'Total(?:\s+charged)?[:\s]*((?:Ksh|KES|KSh)?\s*[\d\.,]+)', text, re.I)
        if m:
            am2 = AMOUNT_RE.search(m.group(1))
            if am2:
                result["currency"] = am2.group(1).strip()
                try:
                    result["total"] = float(am2.group(2).replace(",", ""))
                except Exception:
                    result["total"] = am2.group(2)

    return result

def parse_from_raw_bytes(raw_bytes: bytes) -> Dict:
    msg = BytesParser(policy=policy.default).parsebytes(raw_bytes)
    html = extract_html_from_email_message(msg)
    data = parse_bolt_html(html)
    data["subject"] = msg["subject"]
    data["from"] = msg["from"]
    data["to"] = msg["to"]
    return data

# ----------------------------
# PDF download helpers (optional)
# ----------------------------
def save_attachment_pdfs_if_any(service, msg_full: dict, outdir: Path) -> List[Path]:
    """Download any PDF attachments in the message."""
    saved = []
    payload = msg_full.get("payload", {})
    parts = _walk_parts(payload)
    for part in parts:
        filename = part.get("filename")
        body = part.get("body", {})
        att_id = body.get("attachmentId")
        mime = part.get("mimeType", "")
        if att_id and filename and filename.lower().endswith(".pdf"):
            try:
                content = gmail_get_attachment_bytes(service, msg_full["id"], att_id)
                out_path = outdir / filename
                out_path.write_bytes(content)
                saved.append(out_path)
            except HttpError as e:
                print(f"  ! PDF attachment download failed: {e}")
    return saved

def _walk_parts(part: dict) -> List[dict]:
    """Flatten all parts of a Gmail message payload."""
    acc = []
    if not part:
        return acc
    parts = part.get("parts", [])
    if parts:
        for p in parts:
            acc.extend(_walk_parts(p))
    else:
        acc.append(part)
    return acc

def try_download_invoice_link(url: str, outdir: Path, hint: str) -> Optional[Path]:
    """Try to download an invoice PDF via the 'Download PDF invoice' URL."""
    if not url or requests is None:
        return None
    try:
        r = requests.get(url, timeout=30)
        r.raise_for_status()
        # Sometimes it's a redirector; content-type check
        ctype = r.headers.get("Content-Type", "").lower()
        ext = ".pdf" if "pdf" in ctype or url.lower().endswith(".pdf") else ".bin"
        safe = re.sub(r'[^A-Za-z0-9_.-]+', "_", hint)[:60]
        fname = f"invoice_{safe}{ext}"
        path = outdir / fname
        path.write_bytes(r.content)
        return path
    except Exception as e:
        print(f"  ! Could not fetch invoice link: {e}")
        return None

# ----------------------------
# Main
# ----------------------------
def run(query: str, limit: Optional[int], outdir: Path, download_pdfs: bool):
    outdir.mkdir(parents=True, exist_ok=True)
    pdf_dir = outdir / PDF_DIR
    if download_pdfs:
        pdf_dir.mkdir(parents=True, exist_ok=True)

    creds = gmail_auth()
    service = build("gmail", "v1", credentials=creds, cache_discovery=False)

    print(f"Searching Gmail with query:\n  {query}")
    msg_ids = gmail_list_message_ids(service, query, limit=limit)
    print(f"Found {len(msg_ids)} messages.")

    rows = []
    for i, mid in enumerate(msg_ids, 1):
        try:
            raw_bytes = gmail_get_raw_bytes(service, mid)
            parsed = parse_from_raw_bytes(raw_bytes)
            parsed["gmail_id"] = mid

            # Optional: fetch 'full' for attachments
            if download_pdfs:
                full = gmail_get_full(service, mid)
                a_paths = save_attachment_pdfs_if_any(service, full, pdf_dir)
                parsed["pdf_attachments_saved"] = [str(p) for p in a_paths]

                # Also try invoice link
                inv_url = parsed.get("invoice_url")
                if inv_url:
                    hint = f'{parsed.get("date_raw") or parsed.get("date") or ""}_{parsed.get("total") or ""}'
                    link_path = try_download_invoice_link(inv_url, pdf_dir, hint)
                    parsed["invoice_file_from_link"] = str(link_path) if link_path else None

            rows.append(parsed)
            print(f"[{i}/{len(msg_ids)}] {parsed.get('date_raw') or parsed.get('date')}  "
                  f"Total={parsed.get('currency') or ''} {parsed.get('total')}  "
                  f"{parsed.get('pickup')} -> {parsed.get('dropoff')}")
        except Exception as e:
            print(f"[{i}/{len(msg_ids)}] ERROR parsing {mid}: {e}")

    # Write outputs
    if rows:
        df = pd.DataFrame(rows)
        df.to_csv(outdir / OUTPUT_CSV, index=False)
        df.to_json(outdir / OUTPUT_JSON, orient="records", force_ascii=False, indent=2)
        print(f"\nSaved {len(rows)} records:")
        print(f"  CSV : {outdir / OUTPUT_CSV}")
        print(f"  JSON: {outdir / OUTPUT_JSON}")
        if download_pdfs:
            print(f"  PDFs: {pdf_dir} (if any)")
    else:
        print("No records extracted.")

def main():
    ap = argparse.ArgumentParser(description="Export Bolt receipts from Gmail.")
    ap.add_argument("--query", default=DEFAULT_QUERY, help="Gmail search query.")
    ap.add_argument("--limit", type=int, default=None, help="Max messages to fetch.")
    ap.add_argument("--outdir", default=DEFAULT_OUTDIR, help="Output directory.")
    ap.add_argument("--download-pdfs", action="store_true", help="Save PDF attachments and invoice link downloads.")
    args = ap.parse_args()

    run(args.query, args.limit, Path(args.outdir), args.download_pdfs)

if __name__ == "__main__":
    main()
