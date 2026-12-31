# Hudson Valley Underground

Concert and event listings for the Hudson Valley, Westchester, and NYC area. Scrapes 31 venues, writes to Google Sheets, and publishes a static site to GitHub Pages every three days.

**Live site:** https://poohlaga.github.io/hudson-valley-underground/

---

## How it works

1. `scraper.py` fetches upcoming events from each venue and writes them to a Google Sheet
2. `build.py` reads `events.json` and generates `site/index.html` (by date) and `site/by-venue.html` (by venue)
3. GitHub Actions runs both scripts on a schedule and deploys `site/` to GitHub Pages

---

## Local setup

### Prerequisites

- Python 3.11+
- A Google Cloud service account with Sheets + Drive access
- The target Google Sheet shared with your service account

### Install dependencies

```bash
pip install -r requirements.txt
```

### Credentials

Create a `.env` file in the project root:

```
SHEET_ID=your_google_sheet_id
COLONY_API_USER=your_colony_api_user
COLONY_API_PROJECT=your_colony_api_project
COLONY_CALENDAR_ID=your_colony_calendar_id
```

Place your service account key at `service_account.json` in the project root.

Both files are gitignored and should never be committed.

### Run

```bash
python3 scraper.py        # scrape all venues, write to sheet + events.json
python3 build.py          # build site/ from events.json
```

To force a fresh scrape (ignore cache):

```bash
python3 scraper.py --force
```

To scrape specific venues only:

```bash
python3 scraper.py --venue "Jazz Forum" "The Ellis"
```

---

## Adding a venue

1. Write a `scrape_<venue>` function in `scraper.py`
2. Add an entry to the `VENUES` list
3. Add a default category to `VENUE_DEFAULT_CATEGORIES`

If a venue can't be scraped (bot protection, no structured data, etc.), add it to `BLOCKED_VENUES` with a reason — it'll appear in the Venues tab of the sheet.

---

## Categories

Events are automatically categorized by keyword matching, with a per-venue default as fallback:

| Category | Examples |
|---|---|
| `music` | concerts, live music, most venue defaults |
| `movie` | film, screening, documentary |
| `event` | comedy, improv, paint & sip, art club, theater |
| `fitness` | yoga, pilates, barre, skate events |

---

## GitHub Actions

The workflow (`.github/workflows/scrape-and-deploy.yml`) runs every three days at 7am ET and can also be triggered manually from the Actions tab. It requires these repository secrets:

- `SERVICE_ACCOUNT_JSON`
- `SHEET_ID`
- `COLONY_API_USER`
- `COLONY_API_PROJECT`
- `COLONY_CALENDAR_ID`
