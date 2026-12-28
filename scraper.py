import argparse
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
import requests
from curl_cffi import requests as cffi_requests
from bs4 import BeautifulSoup
import gspread
from google.oauth2.service_account import Credentials
from dotenv import load_dotenv

load_dotenv()

SHEET_ID = os.environ["SHEET_ID"]
CREDENTIALS_FILE = os.path.join(os.path.dirname(__file__), "service_account.json")
CACHE_FILE = os.path.join(os.path.dirname(__file__), "scrape_cache.json")
CACHE_TTL_HOURS = 12
SHEET_HEADER = ["Venue", "Artist", "Date", "Support", "Ticket Link", "Status", "Last Scraped"]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}


# ---------------------------------------------------------------------------
# Venue scrapers
# ---------------------------------------------------------------------------

def _scrape_squarespace(url):
    """Shared parser for Squarespace event sites (article.eventlist-event layout)."""
    soup = _fetch(url)
    events = []
    for article in soup.find_all("article", class_="eventlist-event"):
        title_el = article.select_one("h1.eventlist-title a.eventlist-title-link")
        artist = title_el.get_text(strip=True) if title_el else None

        date_el = article.select_one("time.event-date")
        date = date_el["datetime"] if date_el else None

        desc_el = article.select_one("div.eventlist-description .sqs-html-content")
        support = None
        if desc_el:
            h3 = desc_el.find("h3")
            if h3:
                support = h3.get_text(strip=True)

        ticket_el = article.find(
            "a",
            href=lambda h: h and h.startswith("http"),
            string=lambda s: s and "ticket" in s.lower(),
        )
        ticket_link = ticket_el["href"] if ticket_el else None

        if artist:
            events.append(_event(artist, date, support, ticket_link))
    return events


def scrape_assembly_kingston(url):
    return _scrape_squarespace(url)


def scrape_levon_helm(url):
    return _scrape_squarespace(url)


def scrape_bearsville_theater(url):
    """Divi/WordPress-based site. Events in <div class='bv-event-wrapper'>."""
    soup = _fetch(url)
    events = []
    for wrapper in soup.find_all("div", class_="bv-event-wrapper"):
        title_el = wrapper.select_one("div.bv-event-title h3 a")
        artist = title_el.get_text(strip=True) if title_el else None

        weekday_el = wrapper.select_one("span.bv-event-weekday")
        monthday_el = wrapper.select_one("span.bv-event-monthday")
        parts = [
            el.get_text(strip=True)
            for el in [weekday_el, monthday_el]
            if el and el.get_text(strip=True)
        ]
        date = " ".join(parts) if parts else None

        desc_el = wrapper.select_one("div.bv-event-description")
        subtitle_el = wrapper.select_one("div.bv-event-subtitle")
        desc = desc_el.get_text(strip=True) if desc_el else ""
        subtitle = subtitle_el.get_text(strip=True) if subtitle_el else ""
        if subtitle and desc and subtitle != desc:
            support = f"{subtitle} {desc}".strip()
        else:
            support = desc or subtitle or None

        ticket_el = wrapper.select_one("a.bv-cta-tickets")
        ticket_link = ticket_el["href"] if ticket_el else None

        if artist:
            events.append(_event(artist, date, support, ticket_link))
    return events


def scrape_capitol_theatre(url):
    """Custom WordPress site. Events in <div class='eventItem entry'>."""
    r = requests.get(
        url,
        headers={**HEADERS, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"},
        timeout=15,
    )
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    events = []
    for item in soup.select("div.eventItem.entry"):
        title_el = item.select_one("h3.title a")
        artist = title_el.get_text(strip=True) if title_el else None

        date_el = item.select_one("div.info div.date")
        date = " ".join((date_el.get("aria-label") or "").split()) if date_el else None

        tagline_el = item.select_one("h4.tagline")
        support = tagline_el.get_text(strip=True) if tagline_el else None

        ticket_el = item.select_one("a.tickets.onsalenow:not(.alt)")
        if not ticket_el:
            ticket_el = item.select_one("a.tickets.onsalenow")
        ticket_link = ticket_el["href"] if ticket_el else None

        if artist:
            events.append(_event(artist, date, support, ticket_link))
    return events


def scrape_tarrytown(url):
    """Shaw Web Works ticketing API. Fetches JSON from the performancelist endpoint."""
    session = requests.Session()
    session.headers.update(HEADERS)
    session.get(url, timeout=15)  # seed session cookies

    base = "https://tickets.tarrytownmusichall.org"
    r = session.get(
        f"{base}/include/widgets/events/performancelist.asp",
        params={"action": "perf", "fromDate": "", "toDate": "", "page": 1,
                "listPageSize": 500, "listMaxSize": 0},
        headers={"Referer": url},
        timeout=15,
    )
    r.raise_for_status()
    performances = r.json().get("performance", [])

    events = []
    for p in performances:
        if p.get("isPackage"):
            continue
        name = p.get("PerformanceName") or p.get("Event") or ""
        if "parking" in name.lower():
            continue

        artist = name
        raw_dt = p.get("PerformanceDateTime", "")
        date = re.sub(r'\s+\d+:\d+:\d+.*$', '', raw_dt).strip()

        ticket_link = f"{base}/checkout.asp?performanceid={p['PerformanceID']}"
        events.append(_event(artist, date, None, ticket_link))
    return events


def scrape_colony(url):
    """Colony Woodstock — events served via Eventbrite broker JSON API embedded in Wix widget."""
    import time as _time
    r = requests.get(
        "https://broker.eventscalendar.co/api/eventbrite/next",
        params={
            "count": 100,
            "from": int(_time.time() * 1000),
            "user": os.environ["COLONY_API_USER"],
            "project": os.environ["COLONY_API_PROJECT"],
            "calendar": os.environ["COLONY_CALENDAR_ID"],
            "options": "undefined",
        },
        headers=HEADERS,
        timeout=15,
    )
    r.raise_for_status()
    events = []
    for e in r.json().get("events", []):
        artist = e.get("title", "")
        date = (e.get("start_time") or "")[:10]
        ticket_link = e.get("tickets_link") or e.get("event_link") or None
        if artist:
            events.append(_event(artist, date, None, ticket_link))
    return events


def scrape_peekskill(url):
    """Paramount Hudson Valley — WordPress Events Manager AJAX listing."""
    r = requests.post(
        "https://paramounthudsonvalley.com/wp-admin/admin-ajax.php",
        data={"action": "search_events", "view": "list-grouped", "view_id": "1"},
        headers={**HEADERS, "X-Requested-With": "XMLHttpRequest"},
        timeout=15,
    )
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    events = []
    for event in soup.select("div.em-event"):
        title_el = event.select_one("h3.em-item-title a")
        artist = title_el.get_text(strip=True) if title_el else None

        date_el = event.select_one("div.em-event-date")
        date = date_el.get_text(strip=True) if date_el else None

        if artist:
            events.append(_event(artist, date, None, None))
    return events


def scrape_basilica(url):
    """Basilica Hudson — requires Chrome TLS fingerprint via curl_cffi."""
    r = cffi_requests.get(url, impersonate="chrome", timeout=15)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    events = []
    for article in soup.find_all("article"):
        title_el = article.select_one("h3 a") or article.select_one("h2 a")
        artist = title_el.get_text(strip=True) if title_el else None

        date_el = article.select_one("div.date-style") or article.select_one("time")
        if date_el:
            date = date_el.get("datetime") or date_el.get_text(strip=True)
        else:
            date = None

        if artist:
            events.append(_event(artist, date, None, None))
    return events


def scrape_daryls(url):
    """Daryl's House Club — HTMX endpoint; requires Chrome TLS fingerprint via curl_cffi."""
    r = cffi_requests.get(
        "https://darylshouseclub.com/htmx/shows/",
        params={"shows_stage": ""},
        headers={"HX-Request": "true"},
        impersonate="chrome",
        timeout=15,
    )
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    events = []
    for item in soup.select("div.show-grid-item"):
        artist_el = item.select_one("span.fw-bold")
        artist = artist_el.get_text(strip=True) if artist_el else None

        date_el = item.select_one("span.fw-light")
        date = date_el.get_text(strip=True) if date_el else None

        ticket_el = item.select_one("a.grid-ticket-button")
        ticket_link = ticket_el["href"] if ticket_el else None

        if artist:
            events.append(_event(artist, date, None, ticket_link))
    return events


def _scrape_mercury_east(url):
    """Shared parser for Mercury East Presents sites (Bowery Ballroom, Mercury Lounge)."""
    soup = _fetch(url)
    events = []
    for section in soup.select("div.tw-section"):
        name_el = section.select_one("div.tw-name a")
        if not name_el:
            continue
        artist = re.sub(r'^\*?SOLD\s+OUT\*?\s*', '', name_el.get_text(strip=True), flags=re.IGNORECASE).strip()

        date_el = section.select_one("span.tw-event-date")
        date = date_el.get_text(strip=True) if date_el else None

        support_el = section.select_one("div.tw-attractions span")
        support = support_el.get_text(strip=True) if support_el else None

        ticket_el = section.select_one("div.ticket-link a")
        ticket_link = ticket_el["href"] if ticket_el else None

        events.append(_event(artist, date, support, ticket_link))
    return events


def scrape_boweryballroom(url):
    return _scrape_mercury_east(url)


def scrape_mercurylounge(url):
    return _scrape_mercury_east(url)


def _scrape_bowery_presents(api_base, venue_slug):
    """Shared parser for Bowery Presents sites. Uses the /info/events/get API to get all shows."""
    r = requests.get(
        f"{api_base}/info/events/get",
        params={"scope": "announced", "page": 1, "rows": 500, "venues": venue_slug},
        headers=HEADERS,
        timeout=15,
    )
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    events = []
    seen = set()
    for item in soup.select("div.show-item"):
        name_el = item.select_one("h3 a span[itemprop='name']")
        artist = name_el.get_text(strip=True) if name_el else None

        date_meta = item.select_one("meta[itemprop='startDate']")
        date = date_meta["content"][:10] if date_meta and date_meta.get("content") else None

        support_els = item.select("div.supporting-acts span[itemprop='performer']")
        support = ", ".join(el.get_text(strip=True) for el in support_els) or None

        ticket_el = item.select_one("a.button.event.ticket")
        ticket_link = ticket_el["href"] if ticket_el else None

        key = (artist, date)
        if artist and key not in seen:
            seen.add(key)
            events.append(_event(artist, date, support, ticket_link))
    return events


def scrape_brooklyn_steel(url):
    return _scrape_bowery_presents("https://www.bowerypresents.com", "brooklyn-steel")


def scrape_musichallofwilliamsburg(url):
    return _scrape_bowery_presents("https://www.musichallofwilliamsburg.com", "music-hall-of-williamsburg")


def scrape_lpr(url):
    """Le Poisson Rouge — custom WordPress theme."""
    soup = _fetch(url)
    events = []
    for div in soup.select("div.event"):
        artist_el = div.select_one("div.entry-title span.black_hidden")
        if not artist_el:
            artist_el = div.select_one("div.entry-title")
        artist = artist_el.get_text(strip=True) if artist_el else None

        raw_date = div.get("dateofevent", "")
        if len(raw_date) == 8:
            date = f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:]}"
        else:
            date = raw_date or None

        opener_el = div.select_one("div.openers h4")
        if opener_el:
            support = re.sub(r'^with\s+', '', opener_el.get_text(strip=True), flags=re.IGNORECASE)
        else:
            support = None

        ticket_el = div.select_one("div.buy_now_link a")
        ticket_link = ticket_el["href"] if ticket_el else None

        if artist:
            events.append(_event(artist, date, support, ticket_link))
    return events


def scrape_sonyhall(url):
    """Sony Hall — li.show-group listing."""
    soup = _fetch(url)
    events = []
    for li in soup.select("li.show-group"):
        artist_el = li.select_one("h2 a") or li.select_one("h3 a")
        artist = artist_el.get_text(strip=True) if artist_el else None

        date_el = li.select_one("time[datetime]")
        date = date_el["datetime"] if date_el else None

        ticket_el = li.select_one("a.buy-tickets")
        ticket_link = ticket_el["href"] if ticket_el else None

        if artist:
            events.append(_event(artist, date, None, ticket_link))
    return events


def scrape_tveyenyc(url):
    """TV Eye — SeeTickets WordPress plugin with paginated AJAX."""
    soup = _fetch(url)

    nonce = None
    for script in soup.find_all("script", src=False):
        m = re.search(r'"nonce"\s*:\s*"([^"]+)"', script.string or "")
        if m:
            nonce = m.group(1)
            break

    pag = soup.select_one("ul.seetickets-list-view-pagination")
    pages = [1]
    list_type = "grid"
    nth_list = "1"
    if pag:
        list_type = pag.get("data-list-type", "grid")
        nth_list = pag.get("data-nth-list-element", "1")
        for li in pag.select("li[data-see-ajax-page]"):
            try:
                pages.append(int(li["data-see-ajax-page"]))
            except (ValueError, KeyError):
                pass

    def _parse_containers(s):
        evts = []
        for container in s.select("div.seetickets-list-event-container"):
            artist_el = container.select_one("p.title a")
            artist = artist_el.get_text(strip=True) if artist_el else None
            date_el = container.select_one("p.date")
            date = date_el.get_text(strip=True) if date_el else None
            support_el = container.select_one("p.supporting-talent")
            support = support_el.get_text(strip=True) if support_el else None
            ticket_el = container.select_one("a[href*='seetickets']")
            ticket_link = ticket_el["href"] if ticket_el else None
            if artist:
                evts.append(_event(artist, date, support, ticket_link))
        return evts

    events = _parse_containers(soup)

    from urllib.parse import urlparse as _urlparse
    parsed = _urlparse(url)
    ajax_url = f"{parsed.scheme}://{parsed.netloc}/wp-admin/admin-ajax.php"

    for page_num in pages[1:]:
        if not nonce:
            break
        r = requests.get(
            ajax_url,
            params={
                "action": "get_seetickets_events",
                "nonce": nonce,
                "listType": list_type,
                "seeAjaxPage": page_num,
                "currentList": nth_list,
            },
            headers=HEADERS,
            timeout=15,
        )
        if r.status_code != 200:
            break
        events.extend(_parse_containers(BeautifulSoup(r.text, "html.parser")))

    return events


def scrape_knockdown_center(url):
    """Knockdown Center — Directus GraphQL API (public, no auth required)."""
    query = """
    query($limit: Int!, $filter: events_filter) {
      events(limit: $limit, sort: "date_start", filter: $filter) {
        title_b
        title
        date_start
        date_end
        artists
        ticket_url
      }
    }
    """
    today = date.today().isoformat()
    variables = {
        "limit": 200,
        "filter": {
            "status": {"_eq": "published"},
            "_or": [
                {"date_end": {"_gte": today}},
                {"date_end": {"_null": True}, "date_start": {"_gte": today}},
            ],
        },
    }
    r = requests.post(
        "https://knockdown-center.directus.app/graphql",
        json={"query": query, "variables": variables},
        headers={**HEADERS, "Content-Type": "application/json"},
        timeout=15,
    )
    r.raise_for_status()
    events = []
    for e in r.json().get("data", {}).get("events", []):
        artist = e.get("title_b") or e.get("title") or ""
        date_str = e.get("date_start") or ""

        artists_html = e.get("artists") or ""
        if artists_html:
            asoup = BeautifulSoup(artists_html, "html.parser")
            names = [p.get_text(strip=True) for p in asoup.find_all("p") if p.get_text(strip=True)]
            support = ", ".join(names) if names else None
        else:
            support = None

        ticket_link = e.get("ticket_url") or None
        if artist:
            events.append(_event(artist, date_str, support, ticket_link))
    return events


# ---------------------------------------------------------------------------
# Venue registry — add new venues here
# ---------------------------------------------------------------------------

VENUES = [
    # --- Upstate / Hudson Valley (slow to update, 24h TTL) ---
    {
        "name": "Assembly Kingston",
        "url": "https://www.assemblykingston.com",
        "scraper": scrape_assembly_kingston,
        "cache_ttl_hours": 24,
    },
    {
        "name": "Bearsville Theater",
        "url": "https://bearsvilletheater.com/",
        "scraper": scrape_bearsville_theater,
        "cache_ttl_hours": 24,
    },
    {
        "name": "Levon Helm Studios",
        "url": "https://levonhelm.com/shows",
        "scraper": scrape_levon_helm,
        "cache_ttl_hours": 24,
    },
    {
        "name": "Colony Woodstock",
        "url": "https://www.colonywoodstock.com/shows",
        "scraper": scrape_colony,
        "cache_ttl_hours": 24,
    },
    {
        "name": "Tarrytown Music Hall",
        "url": "https://tickets.tarrytownmusichall.org/default.asp",
        "scraper": scrape_tarrytown,
        "cache_ttl_hours": 24,
    },
    {
        "name": "Paramount Hudson Valley",
        "url": "https://paramounthudsonvalley.com/events/",
        "scraper": scrape_peekskill,
        "cache_ttl_hours": 24,
    },
    {
        "name": "Daryl's House",
        "url": "https://darylshouseclub.com/shows/",
        "scraper": scrape_daryls,
        "cache_ttl_hours": 24,
        "retries": 3,
    },
    # --- NYC venues (update frequently, 6h TTL) ---
    {
        "name": "Bowery Ballroom",
        "url": "https://mercuryeastpresents.com/boweryballroom/",
        "scraper": scrape_boweryballroom,
        "cache_ttl_hours": 6,
    },
    {
        "name": "Mercury Lounge",
        "url": "https://mercuryeastpresents.com/mercurylounge/",
        "scraper": scrape_mercurylounge,
        "cache_ttl_hours": 6,
    },
    {
        "name": "Le Poisson Rouge",
        "url": "https://lpr.com/",
        "scraper": scrape_lpr,
        "cache_ttl_hours": 6,
    },
    {
        "name": "Sony Hall",
        "url": "https://sonyhall.com/shows/",
        "scraper": scrape_sonyhall,
        "cache_ttl_hours": 6,
    },
    {
        "name": "Knockdown Center",
        "url": "https://www.knockdown.center/",
        "scraper": scrape_knockdown_center,
        "cache_ttl_hours": 6,
    },
]

# Venues blocked by bot protection — not scraped, documented for the Venue Status sheet
BLOCKED_VENUES = [
    {
        "name": "Capitol Theatre",
        "url": "https://www.thecapitoltheatre.com/",
        "reason": "Vercel security checkpoint blocks automated requests",
    },
    {
        "name": "Brooklyn Steel",
        "url": "https://brooklynsteel.com/",
        "reason": "JS-rendered site, TLS fingerprint rejected",
    },
    {
        "name": "TV Eye",
        "url": "https://tveyenyc.com/calendar/",
        "reason": "Cloudflare bot protection",
    },
    {
        "name": "Music Hall of Williamsburg",
        "url": "https://www.musichallofwilliamsburg.com/",
        "reason": "Closed permanently",
    },
    {
        "name": "Basilica Hudson",
        "url": "https://basilicahudson.org/events/",
        "reason": "Site returning events without dates — revisit when back up",
    },
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fetch(url):
    response = requests.get(url, headers=HEADERS, timeout=15)
    response.raise_for_status()
    return BeautifulSoup(response.text, "html.parser")


def _event(artist, date, support, ticket_link):
    return {
        "artist": artist,
        "date": date,
        "support": support,
        "ticket_link": ticket_link,
    }


def _load_cache():
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE) as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def _save_cache(cache):
    with open(CACHE_FILE, "w") as f:
        json.dump(cache, f, indent=2)


_CANCELLED_RE = re.compile(
    r'\b(CANCEL+ED|SOLD[\s\-]?OUT|PRIVATE[\s\-]?EVENT)\b', re.IGNORECASE
)

def _is_cancelled(artist):
    """Return True if the event name signals cancellation, sold-out, or private."""
    return bool(_CANCELLED_RE.search(artist))


_RECURRING_RE = re.compile(
    r'\b(open\s+mic|pro\s+jam|jam\s+session|trivia(\s+night)?|run\s+club|'
    r'yoga|open\s+stage|blues\s+jam|jazz\s+jam|comedy\s+open\s+mic|'
    r'bingo|karaoke|happy\s+hour)\b',
    re.IGNORECASE,
)

def _is_recurring(artist):
    """Return True if the event name looks like a recurring weekly/monthly event."""
    return bool(_RECURRING_RE.search(artist))


def print_events(venue_name, events):
    print(f"\n{'=' * 110}")
    print(f"  {venue_name}  —  {len(events)} event(s)")
    print(f"{'=' * 110}")

    if not events:
        print("  No events found.")
        return

    col = [35, 14, 35]
    print(
        f"  {'ARTIST':<{col[0]}} {'DATE':<{col[1]}} {'SUPPORT':<{col[2]}} TICKET LINK"
    )
    print(f"  {'-' * 104}")
    for e in events:
        artist = (e["artist"] or "")[:col[0]]
        date = (e["date"] or "")[:col[1]]
        support = (e["support"] or "")[:col[2]]
        ticket = e["ticket_link"] or ""
        print(f"  {artist:<{col[0]}} {date:<{col[1]}} {support:<{col[2]}} {ticket}")


# ---------------------------------------------------------------------------
# Google Sheets writer
# ---------------------------------------------------------------------------

def write_to_sheet(all_venue_events, scraped_at_map):
    """Write all events to Google Sheet. Normalizes dates, deduplicates, filters
    cancelled/sold-out events, separates recurring events, and updates Venue Status."""
    creds = Credentials.from_service_account_file(
        CREDENTIALS_FILE,
        scopes=[
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive",
        ],
    )
    client = gspread.authorize(creds)
    spreadsheet = client.open_by_key(SHEET_ID)
    sheet = spreadsheet.sheet1

    # Preserve Status values before clearing; normalize old date strings for key matching
    status_map = {}
    existing = sheet.get_all_values()
    if len(existing) > 1:
        header = existing[0]
        try:
            status_col = header.index("Status")
            for row in existing[1:]:
                if len(row) > status_col and row[status_col] in ("Going", "Interested"):
                    norm_date = _normalize_date(row[2])
                    status_map[(row[0], row[1], norm_date)] = row[status_col]
        except ValueError:
            pass

    main_rows = []
    recurring_rows = []
    seen = set()
    no_date_counts = {}  # venue -> count of events skipped for missing date

    for venue_name, events in all_venue_events:
        scraped_at = scraped_at_map.get(venue_name, "")
        for e in events:
            artist = e["artist"] or ""
            norm_date = _normalize_date(e["date"] or "")

            if _is_cancelled(artist):
                continue

            # Track and skip events with no parseable date
            if not _parse_date(norm_date):
                no_date_counts[venue_name] = no_date_counts.get(venue_name, 0) + 1
                continue

            key = (venue_name, artist, norm_date)
            if key in seen:
                continue
            seen.add(key)

            row = [
                venue_name, artist, norm_date,
                e["support"] or "", e["ticket_link"] or "",
                status_map.get(key, ""), scraped_at,
            ]
            if _is_recurring(artist):
                recurring_rows.append(row)
            else:
                main_rows.append(row)

    main_rows.sort(key=lambda r: (_parse_date(r[2]) or date.max))
    recurring_rows.sort(key=lambda r: (_parse_date(r[2]) or date.max))

    # --- Main sheet ---
    rows = [SHEET_HEADER] + main_rows
    sheet.clear()
    sheet.update(rows, "A1")

    spreadsheet.batch_update({"requests": [{
        "setDataValidation": {
            "range": {
                "sheetId": sheet.id,
                "startRowIndex": 1,
                "endRowIndex": len(rows),
                "startColumnIndex": 5,
                "endColumnIndex": 6,
            },
            "rule": {
                "condition": {
                    "type": "ONE_OF_LIST",
                    "values": [
                        {"userEnteredValue": "Going"},
                        {"userEnteredValue": "Interested"},
                    ],
                },
                "strict": False,
                "showCustomUi": True,
            },
        }
    }]})

    # --- My Shows ---
    try:
        my_shows = spreadsheet.worksheet("My Shows")
    except gspread.WorksheetNotFound:
        my_shows = spreadsheet.add_worksheet(title="My Shows", rows=500, cols=7)
    my_shows.clear()
    my_shows.update([SHEET_HEADER], "A1")
    my_shows.update(
        [['=IFERROR(FILTER(Sheet1!A2:G,(Sheet1!F2:F="Going")+(Sheet1!F2:F="Interested")),"")']],
        "A2",
        value_input_option="USER_ENTERED",
    )

    # --- Recurring Events ---
    try:
        rec_sheet = spreadsheet.worksheet("Recurring Events")
    except gspread.WorksheetNotFound:
        rec_sheet = spreadsheet.add_worksheet(title="Recurring Events", rows=500, cols=7)
    rec_sheet.clear()
    rec_sheet.update([SHEET_HEADER] + recurring_rows, "A1")

    # --- Venue Status ---
    try:
        status_sheet = spreadsheet.worksheet("Venue Status")
    except gspread.WorksheetNotFound:
        status_sheet = spreadsheet.add_worksheet(title="Venue Status", rows=50, cols=4)
    active_counts = {name: len(evts) for name, evts in all_venue_events}
    status_rows = []
    for v in VENUES:
        n = v["name"]
        missing = no_date_counts.get(n, 0)
        note = f"{missing} event(s) returned with no date — check site" if missing else ""
        status_rows.append([n, "Active", str(active_counts.get(n, 0)), note])
    for b in BLOCKED_VENUES:
        status_rows.append([b["name"], "Blocked", "—", b["reason"]])
    status_sheet.clear()
    status_sheet.update(
        [["Venue", "Status", "Events (last run)", "Notes"]] + status_rows, "A1"
    )

    # Write events.json for the static site generator
    events_path = os.path.join(os.path.dirname(__file__), "events.json")
    with open(events_path, "w") as f:
        json.dump({
            "generated": datetime.now().isoformat(),
            "events": [
                {"venue": r[0], "artist": r[1], "date": r[2],
                 "support": r[3], "ticket_link": r[4], "status": r[5]}
                for r in main_rows
            ],
            "recurring": [
                {"venue": r[0], "artist": r[1], "date": r[2],
                 "support": r[3], "ticket_link": r[4], "status": r[5]}
                for r in recurring_rows
            ],
            "blocked_venues": BLOCKED_VENUES,
        }, f, indent=2)

    print(f"\nWrote {len(main_rows)} events + {len(recurring_rows)} recurring to Google Sheet.")


# ---------------------------------------------------------------------------
# Date parsing + filtering
# ---------------------------------------------------------------------------

def _parse_date(date_str):
    """Return a datetime.date for the event, or None if unparseable."""
    if not date_str:
        return None
    s = date_str.strip()
    today = date.today()
    yr = today.year

    # ISO: "2026-05-09" or "2026-05-09T..."
    m = re.match(r'^(\d{4})-(\d{2})-(\d{2})', s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None

    # Daryl's House: "Friday 5.9 @ 8:00PM"
    m = re.search(r'(\d{1,2})\.(\d{1,2})\s*@', s)
    if m:
        try:
            d = date(yr, int(m.group(1)), int(m.group(2)))
            return d if d >= today else date(yr + 1, int(m.group(1)), int(m.group(2)))
        except ValueError:
            return None

    # Strip leading weekday ("Friday, " / "Fri " / "Saturday ")
    s = re.sub(r'^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\w*[,\s]+', '', s, flags=re.IGNORECASE)
    s = s.strip().rstrip(',')

    # Formats that include a year
    for fmt in ("%B %d, %Y", "%B %d %Y", "%b %d, %Y", "%b %d %Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass

    # No-year formats: "May 9", "Aug 20", "Dec 9"
    # Roll forward to next year if the date has already passed — venue calendars
    # only list upcoming shows, so "Jan 14" in December means next January.
    for fmt in ("%B %d", "%b %d"):
        try:
            p = datetime.strptime(s, fmt)
            d = date(yr, p.month, p.day)
            if d < today:
                d = date(yr + 1, p.month, p.day)
            return d
        except ValueError:
            pass

    return None


def _normalize_date(date_str):
    """Reformat any supported date string to 'Saturday, December 7, 2026'.
    Returns the original string unchanged if it cannot be parsed."""
    d = _parse_date(date_str)
    if d is None:
        return date_str
    return d.strftime(f"%A, %B {d.day}, %Y")


def _filter_future(all_venue_events):
    """Drop events whose date is confirmed to be before today."""
    today = date.today()
    result = []
    for venue_name, events in all_venue_events:
        kept = [e for e in events if (_parse_date(e["date"]) or today) >= today]
        result.append((venue_name, kept))
    return result


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Concert venue scraper")
    parser.add_argument(
        "--force", action="store_true",
        help="Re-scrape all venues, ignoring cache",
    )
    parser.add_argument(
        "--venue", nargs="+", metavar="NAME",
        help="Force fresh scrape for specific venue(s) — case-insensitive substring match; others use cache normally",
    )
    parser.add_argument(
        "--list-venues", action="store_true",
        help="Print all venue names (useful for --venue) and exit",
    )
    args = parser.parse_args()

    if args.list_venues:
        print("\nAvailable venues:\n")
        for v in VENUES:
            ttl = v.get("cache_ttl_hours", CACHE_TTL_HOURS)
            retries = v.get("retries", 1)
            flags = f"cache TTL: {ttl}h" + (f"  retries: {retries}" if retries > 1 else "")
            print(f"  {v['name']:<35} {flags}")
        print()
        sys.exit(0)

    # Resolve --venue patterns to actual names (case-insensitive substring)
    forced_venues = set()
    if args.venue:
        for pattern in args.venue:
            matches = [v["name"] for v in VENUES if pattern.lower() in v["name"].lower()]
            if not matches:
                print(f"  Warning: no venue matches '{pattern}'")
            else:
                forced_venues.update(matches)
                print(f"  Forcing fresh scrape: {', '.join(matches)}")

    cache = _load_cache()
    now = datetime.now()

    # Split venues: use cache if fresh enough, otherwise scrape
    cached_results = {}  # name -> (events, timestamp_str)
    to_scrape = []

    for venue in VENUES:
        name = venue["name"]
        force_this = args.force or name in forced_venues
        if not force_this and name in cache:
            ttl = venue.get("cache_ttl_hours", CACHE_TTL_HOURS)
            age = now - datetime.fromisoformat(cache[name]["scraped_at"])
            if age.total_seconds() < ttl * 3600:
                ts = datetime.fromisoformat(cache[name]["scraped_at"]).strftime("%Y-%m-%d %H:%M")
                age_h = int(age.total_seconds() // 3600)
                age_m = int((age.total_seconds() % 3600) // 60)
                print(f"  {name}: using cache ({age_h}h {age_m}m old, scraped {ts})")
                cached_results[name] = (cache[name]["events"], ts)
                continue
        to_scrape.append(venue)

    # Scrape remaining venues in parallel, with per-venue retry logic
    fresh_results = {}  # name -> ts_iso

    def _scrape_one(venue):
        attempts = venue.get("retries", 1)
        last_exc = None
        for i in range(attempts):
            try:
                return venue["name"], venue["scraper"](venue["url"]), datetime.now().isoformat()
            except Exception as exc:
                last_exc = exc
                if i < attempts - 1:
                    time.sleep(2 ** i)  # 1s, 2s backoff between retries
        raise last_exc

    if to_scrape:
        print(f"\nScraping {len(to_scrape)} venue(s) in parallel...\n")
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = {pool.submit(_scrape_one, v): v for v in to_scrape}
            for future in as_completed(futures):
                venue = futures[future]
                name = venue["name"]
                try:
                    _, events, ts_iso = future.result()
                    cache[name] = {"scraped_at": ts_iso, "events": events}
                    fresh_results[name] = ts_iso
                    print_events(name, events)
                except Exception as exc:
                    print(f"\n  {name}: ERROR — {exc}")

        _save_cache(cache)

    # Assemble results in VENUES order
    all_venue_events = []
    scraped_at_map = {}

    for venue in VENUES:
        name = venue["name"]
        if name in cached_results:
            events, ts = cached_results[name]
        elif name in fresh_results:
            ts_iso = fresh_results[name]
            events = cache[name]["events"]
            ts = datetime.fromisoformat(ts_iso).strftime("%Y-%m-%d %H:%M")
        else:
            continue  # failed scrape, skip
        all_venue_events.append((name, events))
        scraped_at_map[name] = ts

    all_venue_events = _filter_future(all_venue_events)
    write_to_sheet(all_venue_events, scraped_at_map)
