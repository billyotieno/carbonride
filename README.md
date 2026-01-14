# CarbonRide

A data extraction system for fetching and parsing ride-sharing receipt emails (Uber and Bolt) from Gmail. Extract structured trip data for carbon footprint analysis, expense tracking, and trip history.

## Features

- **Multi-service support**: Parse receipts from both Uber and Bolt
- **Gmail API integration**: Secure OAuth2 authentication with automatic token refresh
- **Comprehensive data extraction**: 18+ fields including distance, locations, fares, driver info
- **Deduplication**: Audit files prevent reprocessing the same emails
- **Multiple output formats**: CSV and JSON/JSONL for downstream analysis
- **Email type detection**: Automatically identifies receipts vs. cancellations vs. promotional emails

## Prerequisites

- Python 3.9+
- A Google Cloud project with Gmail API enabled
- OAuth 2.0 credentials (Desktop app type)

## Installation

1. **Clone the repository**
   ```bash
   git clone <repository-url>
   cd carbonride
   ```

2. **Create and activate a virtual environment** (recommended)
   ```bash
   python -m venv .venv
   source .venv/bin/activate  # On Windows: .venv\Scripts\activate
   ```

3. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

4. **Set up Google Cloud OAuth credentials**

   a. Go to [Google Cloud Console](https://console.cloud.google.com/)

   b. Create a new project or select an existing one

   c. Enable the **Gmail API**:
      - Navigate to "APIs & Services" > "Library"
      - Search for "Gmail API" and enable it

   d. Create OAuth 2.0 credentials:
      - Go to "APIs & Services" > "Credentials"
      - Click "Create Credentials" > "OAuth client ID"
      - Select "Desktop app" as the application type
      - Download the credentials JSON file

   e. Rename and place the credentials file:
      ```bash
      mv ~/Downloads/client_secret_*.json ./credentials.json
      ```

## Usage

### Fetching Uber Receipts

```bash
python gmail_uber_poller.py
```

**Options:**
- `--query`: Custom Gmail search query (default: `from:(uber.com) subject:(receipt OR trip)`)
- `--reprocess`: Ignore audit file and re-parse all matching messages

**Output files:**
- `data/uber_receipts.parsed.csv` - Structured trip data
- `data/uber_receipts.parsed.jsonl` - JSON Lines format
- `data/uber_receipts.audit.csv` - Processed message IDs (for deduplication)

### Fetching Bolt Receipts

```bash
python bolt_gmail_export.py
```

**Options:**
- `--query`: Custom Gmail search query
- `--limit N`: Limit to N messages
- `--outdir DIR`: Output directory (default: `bolt_out/`)
- `--download-pdfs`: Save PDF attachments and download invoice links

**Output files:**
- `bolt_out/bolt_receipts.csv` - Structured trip data
- `bolt_out/bolt_receipts.json` - JSON format
- `bolt_out/pdfs/` - Downloaded PDF invoices (if `--download-pdfs` is used)

### First Run

On the first run, a browser window will open asking you to authorize the application to access your Gmail (read-only). After authorization:
- A `token.json` file is created to store your credentials
- Subsequent runs will use this token automatically
- The token refreshes automatically when expired

## Extracted Data Fields

### Uber Receipts

| Field | Description |
|-------|-------------|
| `trip_date` | Trip date/time (ISO 8601) |
| `pickup_time` | Pickup time (HH:MM) |
| `dropoff_time` | Dropoff time (HH:MM) |
| `trip_duration` | Duration (e.g., "53 min") |
| `pickup_location` | Pickup address |
| `dropoff_location` | Dropoff address |
| `route_distance_km` | Distance in kilometers |
| `ride_type` | Service type (Chapchap, UberX, etc.) |
| `vehicle_license_plate` | Vehicle registration |
| `driver_name` | Driver's name |
| `driver_rating` | Driver's rating |
| `trip_fare` | Base fare amount |
| `subtotal_amount` | Subtotal before discounts |
| `promotions_discounts` | Discount amount (negative) |
| `total_paid` | Final amount paid |
| `fare_currency` | Currency code (KES, USD, etc.) |
| `payment_method` | Cash/Card/M-Pesa |
| `email_type` | receipt/cancellation/promotional |

### Bolt Receipts

| Field | Description |
|-------|-------------|
| `total` | Total amount paid |
| `currency` | Currency (Ksh/KES) |
| `date` | Trip date (ISO 8601) |
| `pickup` | Pickup location |
| `dropoff` | Dropoff location |
| `pickup_time` | Pickup time |
| `dropoff_time` | Dropoff time |
| `driver` | Driver's name |
| `duration` | Trip duration |
| `distance` | Distance traveled |
| `payment_method` | Cash/Card |
| `invoice_url` | Link to invoice PDF |

## Project Structure

```
carbonride/
├── gmail_uber_poller.py      # Uber receipt fetcher
├── carbonride_email_parser.py # Uber email parser (regex-based)
├── bolt_gmail_export.py       # Bolt receipt fetcher & parser
├── requirements.txt           # Python dependencies
├── credentials.json           # Google OAuth credentials (you create this)
├── token.json                 # OAuth token (auto-generated)
├── data/                      # Uber output directory
│   ├── uber_receipts.parsed.csv
│   ├── uber_receipts.parsed.jsonl
│   └── uber_receipts.audit.csv
└── bolt_out/                  # Bolt output directory
    ├── bolt_receipts.csv
    ├── bolt_receipts.json
    └── pdfs/                  # Downloaded invoices
```

## Use Cases

- **Carbon Footprint Tracking**: Calculate CO2 emissions from ride-sharing trips using distance data
- **Expense Analysis**: Track spending patterns across ride types and time periods
- **Trip History**: Generate comprehensive historical trip data from email archives
- **Data Pipeline Input**: Use structured output for dashboards, reports, or further analysis

## Security Notes

- The application requests **read-only** access to Gmail
- Credentials are stored locally in `token.json`
- Never commit `credentials.json` or `token.json` to version control
- Add these files to your `.gitignore`:
  ```
  credentials.json
  token.json
  ```

## Troubleshooting

### "Token has been expired or revoked"
Delete `token.json` and run the script again to re-authenticate.

### "Missing credentials.json"
Ensure you've downloaded the OAuth credentials from Google Cloud Console and placed them in the project root as `credentials.json`.

### No emails found
- Check your Gmail search query matches your receipt emails
- Uber receipts typically come from `@uber.com` with "receipt" or "trip" in the subject
- Bolt receipts come from `receipts@bolt.eu` or `receipts-kenya@bolt.eu`

### Parsing issues
- The parser handles standard Uber/Bolt email templates
- Non-receipt emails (promotions, updates) are detected and marked with `email_type`
- Cancelled trips are identified and can be filtered from analysis

## License

MIT License
