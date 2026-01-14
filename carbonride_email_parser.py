# carbonride_email_parser.py
"""
CarbonRide Email Parser (stdlib-only)

Purpose
-------
Extract trip metrics from Uber receipt emails (HTML or plain text).

What it extracts
----------------
- trip_date (ISO 8601)
- distance_km (float)
- ride_type (string)
- fare_currency (e.g., KES)
- fare_amount (float)
- promo_amount (float, optional)
- subtotal_amount (float, optional)
- total_amount (float, optional)

Usage
-----
from carbonride_email_parser import parse_uber_email

record = parse_uber_email(email_html_or_text)
print(record)

Notes
-----
- This module focuses on parsing. A separate step should fetch email bodies
  from Gmail/Outlook. See the `fetching_gmail_notes()` function for guidance.
- No external libraries are required.
"""

from __future__ import annotations
import re
from typing import Dict, Any
from datetime import datetime
from html import unescape

# ---------------------------
# Regex patterns (comprehensive)
# ---------------------------

# Distance patterns
DISTANCE_RE = re.compile(r'(?i)\b(\d+(?:\.\d+)?)\s*(?:km|kilometre|kilometres?|kilometer|kilometers?)\b')
DISTANCE_ALT_RE = re.compile(r'(?i)distance[:\s]*(\d+(?:\.\d+)?)\s*km')

# Time patterns
TIME_RE = re.compile(r'\b(\d{1,2}):(\d{2})\s*(?:AM|PM|am|pm)?\b')
DURATION_RE = re.compile(r'(?i)\b(\d+)\s*(?:min|minute|minutes|hr|hour|hours?)\b')

# Location patterns (comprehensive)
LOCATION_RE = re.compile(r'(?i)(?:from|pickup|pick-up|pick up|starting)[:\s]*(.*?)(?:to|dropoff|drop-off|drop off|destination|ending)[:\s]*(.*?)(?:\n|$)', re.DOTALL)
LOCATION_ALT_RE = re.compile(r'(?i)(?:pickup|pick-up|from)[:\s]*(.*?)(?:\n|$)', re.DOTALL)
DROP_LOCATION_RE = re.compile(r'(?i)(?:dropoff|drop-off|to|destination)[:\s]*(.*?)(?:\s+(?:distance|fare|total|kes|subtotal|promotion|payment)|\n|$)', re.DOTALL)

# Additional location patterns for various formats
# Additional location patterns for various formats
LOCATION_AFTER_TIME_RE = re.compile(r'(\d{1,2}:\d{2})\s*([^0-9\n]*?)(?:\s+(?:at\s+\d{1,2}:\d{2}|distance|fare|total|kes|subtotal|promotion|payment)|\n|$)', re.DOTALL)
LOCATION_GENERIC_RE = re.compile(r'(?i)(?:journey|trip|route)[:\s]*(.*?)(?:\n|$)', re.DOTALL)
LOCATION_STREET_RE = re.compile(r'(?i)\b(?:street|road|avenue|drive|place|lane|boulevard|way|close|crescent|gardens|estate|mall|centre|center|hotel|airport|station)\b.*?(\w+.*?)(?:\n|$)', re.DOTALL)

# Generic HTML table pattern for time + location pairs in Uber emails
# Matches: <td>HH:MM</td>...<td>Location text</td>
LOCATION_HTML_TIME_CELL_RE = re.compile(
    r'<td[^>]*>\s*(\d{1,2}:\d{2})\s*</td>\s*</tr>\s*<tr[^>]*>\s*<td[^>]*>\s*([^<]+?(?:,\s*[^<]+?)?)(?:\s*</td>)',
    re.DOTALL | re.IGNORECASE
)

# Pattern for cleaned text: "HH:MM Location, City, Country HH:MM Location, City, Country"
# This handles the common Uber format where time precedes location
LOCATION_TIME_PLACE_RE = re.compile(
    r'(\d{1,2}:\d{2})\s+([A-Za-z0-9][^0-9]*?(?:,\s*[A-Za-z][^0-9]*?){0,3}?)(?=\s+\d{1,2}:\d{2}|\s+Report lost item|\s*$)',
    re.DOTALL
)

# Fallback pattern for "kilometres | min(s) TIME Location TIME Location" format
LOCATION_AFTER_METRICS_RE = re.compile(
    r'kilometres?\s*\|\s*\d+\s*min\(?s?\)?\s*(\d{1,2}:\d{2})\s+(.+?)\s+(\d{1,2}:\d{2})\s+(.+?)(?:\s+Report lost item|\s*$)',
    re.DOTALL | re.IGNORECASE
)

# Date patterns (expanded)
DATE_DMY_RE = re.compile(r'\b(\d{1,2})/(\d{1,2})/(\d{4})\s*(\d{1,2}):(\d{2})\b')  # 01/07/2024 09:31
DATE_LONG_RE = re.compile(r'\b(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})\b')              # 1 July 2024
DATE_ISO_RE = re.compile(r'\b(\d{4})-(\d{2})-(\d{2})\b')                        # 2024-07-01

# Ride type patterns (expanded)
RIDE_TYPE_RE = re.compile(r'\b(Chapchap|Uber\s?X|Uber\s?XL|Uber\s?Comfort|Uber\s?Select|Green|Boda|Uber\s?Reserve|Uber\s?Black|Uber\s?SUV|Uber\s?Premium)\b', re.IGNORECASE)

# Vehicle and driver patterns
VEHICLE_PLATE_RE = re.compile(r'(?i)License Plate:\s*([A-Z]{3}\s*\d{3}[A-Z]?)')
DRIVER_NAME_RE = re.compile(r'(?i)(?:you\s*rode\s*with|driver|captain)[:\s]*([A-Za-z\s]+(?:[A-Z][a-z]+))')
DRIVER_RATING_RE = re.compile(r'(\d+(?:\.\d+)?)\s*(?:Rating|rating|stars?|Stars?)')

# Monetary patterns (expanded)
MONEY_RE = re.compile(r'(?i)\b(?:Total|Trip\s*fare|Subtotal|Promotion|Payment|Amount|Fare|Charge|Paid)\s*([A-Z]{3})\s*([\d,]+(?:\.\d+)?)')
LABELLED_MONEY_RE = re.compile(r'(?i)\b(Promotion|Subtotal|Trip\s*fare|Total|Payment|Amount|Fare|Charge|Paid|Discount)\b[^\w\-+]*([\-+]?[A-Z]{3})\s*([\d,]+(?:\.\d+)?)')

# Payment method patterns
PAYMENT_METHOD_RE = re.compile(r'(?i)(?:payment\s*method|paid\s*by|payments?\s+)([A-Za-z][A-Za-z\s]+)(?:\s+\d|\s*$)')

MONTHS = {m.lower(): i for i, m in enumerate(
    ["January","February","March","April","May","June","July","August","September","October","November","December"], 1
)}

def _to_float(num: str) -> float:
    return float(num.replace(',', ''))

def _clean_text(text: str) -> str:
    """
    Clean HTML/text content by removing tags, CSS, scripts, and normalizing whitespace.
    """
    if not text:
        return ""

    # Unescape HTML entities first
    text = unescape(text)

    # Remove script and style blocks entirely
    text = re.sub(r'<script[^>]*>.*?</script>', '', text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r'<style[^>]*>.*?</style>', '', text, flags=re.IGNORECASE | re.DOTALL)

    # Remove CSS @media and other CSS rules that might be embedded
    text = re.sub(r'@media[^{]*\{[^}]*\}', '', text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r'[^{]*\{[^}]*\}', '', text)  # Remove other CSS rules

    # Remove HTML comments
    text = re.sub(r'<!--.*?-->', '', text, flags=re.DOTALL)

    # Remove all HTML tags
    text = re.sub(r'<[^>]+>', ' ', text)

    # Clean up whitespace
    text = re.sub(r'\s+', ' ', text)  # Multiple whitespace to single space
    text = re.sub(r'\n\s*\n', '\n', text)  # Multiple newlines to single
    text = text.strip()

    return text

def _is_valid_location(text: str) -> bool:
    """Check if extracted text looks like a valid location (not garbage)."""
    if not text or len(text) < 3:
        return False
    # Reject if it starts with common non-location patterns
    invalid_starts = ['kes ', 'ksh ', 'total', 'visit', 'this is', 'download', 'payment', 'cash ', 'trip ']
    text_lower = text.lower().strip()
    for pattern in invalid_starts:
        if text_lower.startswith(pattern):
            return False
    # Reject if it's mostly numbers or currency
    if re.match(r'^[\d,.\s]+$', text):
        return False
    # Should contain at least some letters
    if not re.search(r'[A-Za-z]{2,}', text):
        return False
    return True


def _extract_locations_from_text(text: str) -> tuple:
    """
    Extract pickup and dropoff locations from cleaned text.
    Returns (pickup_time, pickup_location, dropoff_time, dropoff_location)
    """
    pickup_time = None
    pickup_location = None
    dropoff_time = None
    dropoff_location = None

    # Pattern 1: Look for "XX.XX kilometres | YY min(s) TIME Location TIME Location"
    # This is the most reliable pattern in Uber receipts
    metrics_match = LOCATION_AFTER_METRICS_RE.search(text)
    if metrics_match:
        pickup_time = metrics_match.group(1).strip()
        pickup_loc = metrics_match.group(2).strip()
        dropoff_time = metrics_match.group(3).strip()
        dropoff_loc = metrics_match.group(4).strip()

        if _is_valid_location(pickup_loc):
            pickup_location = pickup_loc
        if _is_valid_location(dropoff_loc):
            dropoff_location = dropoff_loc

    # Pattern 2: Find all "TIME Location" pairs and take the last two before "Report lost item"
    if not pickup_location or not dropoff_location:
        # Find the section with trip details (after km/min, before Report lost item)
        trip_section_match = re.search(
            r'kilometres?\s*\|\s*\d+\s*min\(?s?\)?\s*(.+?)(?:Report lost item|Contact support|$)',
            text, re.DOTALL | re.IGNORECASE
        )
        if trip_section_match:
            trip_section = trip_section_match.group(1)
            # Find all time + location pairs
            time_loc_pairs = LOCATION_TIME_PLACE_RE.findall(trip_section)
            if len(time_loc_pairs) >= 2:
                # First pair is pickup, second is dropoff
                if not pickup_time:
                    pickup_time = time_loc_pairs[0][0].strip()
                if not pickup_location and _is_valid_location(time_loc_pairs[0][1]):
                    pickup_location = time_loc_pairs[0][1].strip()
                if not dropoff_time:
                    dropoff_time = time_loc_pairs[1][0].strip()
                if not dropoff_location and _is_valid_location(time_loc_pairs[1][1]):
                    dropoff_location = time_loc_pairs[1][1].strip()

    return pickup_time, pickup_location, dropoff_time, dropoff_location


def _detect_email_type(text: str) -> str:
    """Detect if this is a receipt, cancellation, or other email type."""
    text_lower = text.lower()
    if 'cancellation fee' in text_lower or 'canceled trip' in text_lower or 'cancelled trip' in text_lower:
        return 'cancellation'
    if "we'll connect another time" in text_lower or 'request cancelled' in text_lower:
        return 'cancellation'
    if 'thanks for riding' in text_lower or 'you rode with' in text_lower:
        return 'receipt'
    if 'trip fare' in text_lower and 'total' in text_lower:
        return 'receipt'
    # Check for promotional/informational emails
    if 'unsubscribe' in text_lower and 'trip fare' not in text_lower:
        return 'promotional'
    return 'unknown'


def parse_uber_email(body_html_or_text: str) -> Dict[str, Any]:
    """
    Parse an Uber receipt email body (HTML or text) and return comprehensive trip data.
    """
    # Clean the text first
    text = _clean_text(body_html_or_text)

    # Detect email type
    email_type = _detect_email_type(text)

    # Extract locations using generic patterns
    pickup_time, pickup_location, dropoff_time, dropoff_location = _extract_locations_from_text(text)

    # Initialize result dictionary
    result = {
        "trip_date": None,
        "pickup_time": pickup_time,
        "dropoff_time": dropoff_time,
        "trip_duration": None,
        "pickup_location": pickup_location,
        "dropoff_location": dropoff_location,
        "route_distance_km": None,
        "ride_type": None,
        "vehicle_license_plate": None,
        "driver_name": None,
        "driver_rating": None,
        "trip_fare": None,
        "subtotal_amount": None,
        "promotions_discounts": None,
        "total_paid": None,
        "payment_method": None,
        "fare_currency": None,
        "email_type": email_type,  # Track email type for filtering
    }

    # Extract distance
    distance = None
    m = DISTANCE_RE.search(text)
    if m:
        distance = float(m.group(1))
    else:
        m = DISTANCE_ALT_RE.search(text)
        if m:
            distance = float(m.group(1))
    result["route_distance_km"] = distance

    # Extract ride type
    ride_match = RIDE_TYPE_RE.search(text)
    if ride_match:
        ride_type = ride_match.group(1).replace(' ', '')  # normalize
        result["ride_type"] = ride_type[0].upper() + ride_type[1:]

    # Extract vehicle and driver info
    plate_match = VEHICLE_PLATE_RE.search(text)
    if plate_match:
        result["vehicle_license_plate"] = plate_match.group(1).strip()

    driver_match = DRIVER_NAME_RE.search(text)
    if driver_match:
        result["driver_name"] = driver_match.group(1).strip()

    rating_match = DRIVER_RATING_RE.search(text)
    if rating_match:
        result["driver_rating"] = float(rating_match.group(1))

    # Extract payment method
    payment_match = PAYMENT_METHOD_RE.search(text)
    if payment_match:
        result["payment_method"] = payment_match.group(1).strip()

    # Extract duration
    duration_match = DURATION_RE.search(text)
    if duration_match:
        result["trip_duration"] = f"{duration_match.group(1)} min"

    # Extract monetary amounts
    amounts = {}
    for label, curr, amt in LABELLED_MONEY_RE.findall(text):
        key = label.lower().replace(' ', '_')
        amounts[key] = _to_float(amt) * (-1 if curr.startswith('-') else 1)
        if not result["fare_currency"]:
            result["fare_currency"] = curr.replace('-', '').upper()

    # Also scan generic MONEY_RE as fallback
    if not amounts:
        for match in MONEY_RE.findall(text):
            if len(match) >= 3:
                label, curr, amt = match[0], match[1], match[2]
            else:
                continue
            key = label.lower().replace(' ', '_')
            amounts[key] = _to_float(amt)
            if not result["fare_currency"]:
                result["fare_currency"] = curr.upper()

    # Map amounts to result fields
    result["trip_fare"] = amounts.get('trip_fare') or amounts.get('fare')
    result["subtotal_amount"] = amounts.get('subtotal')
    result["promotions_discounts"] = amounts.get('promotion') or amounts.get('discount')
    result["total_paid"] = amounts.get('total') or amounts.get('paid') or amounts.get('payment')

    # Extract date (try multiple formats)
    iso_date = None

    # Try DD/MM/YYYY HH:MM
    m = DATE_DMY_RE.search(text)
    if m:
        d, mo, y, hh, mm = map(int, m.groups())
        try:
            iso_date = datetime(y, mo, d, hh, mm).isoformat()
        except ValueError:
            pass

    # Try "1 July 2024"
    if not iso_date:
        m = DATE_LONG_RE.search(text)
        if m:
            d, mon_name, y = m.groups()
            mon = MONTHS.get(mon_name.lower())
            if mon:
                try:
                    iso_date = datetime(int(y), int(mon), int(d)).isoformat()
                except ValueError:
                    pass

    # Try ISO format
    if not iso_date:
        m = DATE_ISO_RE.search(text)
        if m:
            y, mo, d = map(int, m.groups())
            try:
                iso_date = datetime(y, mo, d).isoformat()
            except ValueError:
                pass

    result["trip_date"] = iso_date

    return result


def fetching_gmail_notes():
    """
    Guidance for fetching Gmail messages (not executed here):

    1) Create a Google Cloud project and OAuth 2.0 client.
    2) Request scopes: 'https://www.googleapis.com/auth/gmail.readonly'
    3) Use google-api-python-client to list messages:
       service.users().messages().list(userId='me', q='from:(uber.com) subject:(receipt OR trip) has:attachment').execute()
    4) For each message id:
       - call users().messages().get(userId='me', id=mid, format='full')
       - consolidate parts: if 'text/html' exists, use it; else fallback to 'text/plain'
       - decode base64url payload to string
       - pass the HTML/text into parse_uber_email(...)
    5) Use the Gmail message 'id' as your dedupe key when storing parsed trips.
    """
    pass
