import argparse
import html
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
SHEET_HEADER = ["Venue", "Artist", "Date", "Support", "Ticket Link", "Category", "Highlight", "Last Scraped"]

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

        ticket_el = next(
            (a for a in article.find_all("a", href=lambda h: h and h.startswith("http"))
             if "ticket" in a.get_text(strip=True).lower()),
            None,
        )
        ticket_link = ticket_el["href"] if ticket_el else None

        if artist:
            events.append(_event(artist, date, support, ticket_link))
    return events


def scrape_assembly_kingston(url):
    return _scrape_squarespace(url)


def scrape_tubbys(url):
    # Use Dice/external ticket link when present, otherwise fall back to event page.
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
        ticket_el = next(
            (a for a in article.find_all("a", href=lambda h: h and h.startswith("http"))
             if "ticket" in a.get_text(strip=True).lower()),
            None,
        )
        if ticket_el:
            ticket_link = ticket_el["href"]
        else:
            href = title_el.get("href", "") if title_el else ""
            ticket_link = ("https://www.tubbyskingston.com" + href) if href.startswith("/") else href or None
        if artist:
            events.append(_event(artist, date, support, ticket_link))
    return events


def scrape_lucky_dog(url):
    # No external ticket links — link to event page directly.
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
        href = title_el.get("href", "") if title_el else ""
        event_link = ("https://www.luckydogbeacon.com" + href) if href.startswith("/") else href or None
        if artist:
            events.append(_event(artist, date, support, event_link))
    return events


def scrape_hilltop_hanover(url):
    """Hilltop Hanover Farm (Yorktown) — Westchester Parks Tribe Events Calendar.
    Requires Chrome TLS fingerprint; no external ticket links, links to event page."""
    r = cffi_requests.get(url, impersonate="chrome", timeout=15)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    events = []
    for article in soup.find_all("article", class_="tribe-events-calendar-list__event"):
        title_el = article.select_one("h4.tribe-events-calendar-list__event-title a")
        if not title_el:
            continue
        artist = title_el.get_text(strip=True)
        date_el = article.select_one("time[datetime]")
        date_str = date_el["datetime"] if date_el else None
        event_link = title_el.get("href") or None
        events.append(_event(artist, date_str, None, event_link))
    return events


def scrape_the_ellis(url):
    """The Ellis (Newburgh, NY) — Squarespace eventlist; requires Chrome TLS fingerprint."""
    r = cffi_requests.get(url, impersonate="chrome", timeout=15)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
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
        ticket_el = next(
            (a for a in article.find_all("a", href=lambda h: h and h.startswith("http"))
             if "ticket" in a.get_text(strip=True).lower()),
            None,
        )
        ticket_link = ticket_el["href"] if ticket_el else None
        if artist:
            events.append(_event(artist, date, support, ticket_link))
    return events


def scrape_the_falcon(url):
    """The Falcon (Marlboro, NY) — Webflow CMS site. Homepage w-dyn-list contains all
    upcoming shows. select-show divs carry the year; show-wrapper divs carry the link.
    """
    r = cffi_requests.get(url, impersonate="chrome", timeout=15)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")

    # Build artist -> date string (with year) from dropdown items
    date_by_artist = {}
    for s in soup.find_all("div", class_="select-show"):
        text = s.get_text(strip=True)
        if " - " in text:
            artist, date_part = text.rsplit(" - ", 1)
            date_by_artist[artist.strip()] = date_part.strip()

    events = []
    for item in soup.find_all("div", class_="show-wrapper"):
        h3 = item.find("h3")
        if not h3:
            continue
        artist = h3.get_text(strip=True)
        date_str = date_by_artist.get(artist, "")
        link_el = item.find("a", href=re.compile(r"^/shows/"))
        event_link = ("https://www.liveatthefalcon.com" + link_el["href"]) if link_el else None
        events.append(_event(artist, date_str, None, event_link))
    return events


def scrape_industrial_arts(url):
    """Industrial Arts Brewing (Beacon) — Mahina Event Calendar Shopify app.
    Public API: https://mahina.app/app/hybridtonic.myshopify.com
    Dates are UTC ISO strings; convert to America/New_York.
    """
    from zoneinfo import ZoneInfo
    tz_et = ZoneInfo("America/New_York")
    r = requests.get("https://mahina.app/app/hybridtonic.myshopify.com", headers=HEADERS, timeout=15)
    r.raise_for_status()
    events = []
    for e in r.json().get("events", []):
        if e.get("isRecurring"):
            continue
        artist = e.get("title", "").strip()
        if not artist:
            continue
        start_utc = e.get("startDate", "")
        if start_utc:
            dt_utc = datetime.fromisoformat(start_utc.replace("Z", "+00:00"))
            date_str = dt_utc.astimezone(tz_et).strftime("%Y-%m-%d")
        else:
            date_str = ""
        links = e.get("tickets", {}).get("links", [])
        ticket_link = next((l["link"] for l in links if l.get("link")), None)
        if not ticket_link and e.get("id"):
            ticket_link = f"https://www.industrialartsbrewing.com/pages/visit-us#?event-id={e['id']}"
        events.append(_event(artist, date_str, None, ticket_link))
    return events


def scrape_magazzino(url):
    """Magazzino Italian Art (Cold Spring) — Next.js / Contentful. Events are in
    __NEXT_DATA__ pageProps.items; filter to type=Event and future dates only."""
    r = cffi_requests.get(url, impersonate="chrome", timeout=15)
    r.raise_for_status()
    nd = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.DOTALL)
    if not nd:
        return []
    items = json.loads(nd.group(1)).get("props", {}).get("pageProps", {}).get("items", [])
    today_str = date.today().isoformat()
    events = []
    for item in items:
        if item.get("type") != "Event" or item.get("ongoing"):
            continue
        title = (item.get("title") or "").strip()
        if not title:
            continue
        date_str = (item.get("date") or "")[:10]
        if date_str and date_str < today_str:
            continue
        slug = item.get("slug", "")
        ticket_link = f"https://www.magazzino.art/visit/events/{slug}" if slug else None
        events.append(_event(title, date_str, None, ticket_link, category=_categorize(title, default="arts")))
    return events


def _scrape_filmbot(base_url, months=3):
    """Fetch a Filmbot calendar across multiple months. base_url is the calendar root
    (no trailing slash). Returns deduplicated events keyed by title, earliest date."""
    from datetime import date as _date
    today = _date.today()
    seen = {}
    for i in range(months):
        yr = today.year + (today.month + i - 1) // 12
        mo = (today.month + i - 1) % 12 + 1
        url = base_url if i == 0 else f"{base_url}/{yr}-{mo:02d}"
        try:
            soup = _fetch(url)
        except Exception:
            continue
        for day in soup.select("div.calendar-day[data-date]"):
            date_str = day["data-date"]
            for item in day.select("li.calendar-show-item[data-show-card]"):
                card_html = html.unescape(item["data-show-card"])
                card = BeautifulSoup(card_html, "html.parser")
                title_el = card.find("h2")
                link_el = card.find("a", href=re.compile(r"/movies/"))
                title = title_el.get_text(strip=True) if title_el else None
                link = link_el["href"] if link_el else None
                if title and title not in seen:
                    seen[title] = (date_str, link)
    return seen


def scrape_rosendale_theater(url):
    seen = _scrape_filmbot("https://rosendaletheatre.org/calendar")
    return [_event(t, d, None, l, category="movie") for t, (d, l) in seen.items()]


def scrape_skate_time(url):
    """Skate Time (Accord) — custom schedule API at /api/schedule.php.
    Special events are in the 'specials' array."""
    from urllib.parse import quote
    r = cffi_requests.get("https://skatetimeny.com/api/schedule.php", impersonate="chrome", timeout=15)
    r.raise_for_status()
    events = []
    for e in r.json().get("specials", []):
        if e.get("canceled") or e.get("closed"):
            continue
        title = e.get("title", "").strip()
        if not title:
            continue
        date_str = e.get("date", "")[:10]
        event_id = e.get("id", "")
        tickets = e.get("tickets") or ""
        if tickets:
            ticket_link = tickets
        elif event_id:
            ticket_link = f"https://skatetimeny.com/tickets/?e={quote(event_id)}"
        else:
            ticket_link = None
        events.append(_event(title, date_str, None, ticket_link))
    return events


def scrape_jazz_forum(url):
    """Jazz Forum Arts (Tarrytown) — Spektrix API. Free events link to /visit/, paid to /event/."""
    r = requests.get(
        "https://events.jazzforumarts.org/jazzforumarts/api/v3/events",
        headers=HEADERS, timeout=15,
    )
    r.raise_for_status()
    events = []
    for e in r.json():
        if e.get("attribute_HideEvent"):
            continue
        artist = e.get("name", "").strip()
        if not artist or _is_cancelled(artist):
            continue
        urgent = e.get("attribute_UrgentInfo", "") or ""
        if "cancelled" in urgent.lower():
            continue
        date_str = (e.get("firstInstanceDateTime") or "")[:10]
        event_id = e.get("id", "")
        slug = event_id[:5].lower() if event_id else ""
        if slug:
            path = "visit" if e.get("attribute_FreeEvent") else "event"
            ticket_link = f"https://jazzforumarts.org/{path}/{slug}"
        else:
            ticket_link = None
        events.append(_event(artist, date_str, None, ticket_link))
    return events


def scrape_chapel_restoration(url):
    """Chapel Restoration (Cold Spring) — WP Full Calendar / Events Manager AJAX.
    Fetches 3 months; month param is 0-indexed. Filters weddings and rehearsals."""
    from datetime import date as _date
    today = _date.today()
    _SKIP = re.compile(r'\b(wedding|rehearsal|bridal|private\s+event|private\s+rental)\b', re.IGNORECASE)
    seen = set()
    events = []
    for i in range(3):
        yr = today.year + (today.month - 1 + i) // 12
        mo_zero = (today.month - 1 + i) % 12  # WP Full Calendar uses 0-indexed months
        try:
            r = requests.post(
                "https://chapelrestoration.org/wp-admin/admin-ajax.php",
                data={"action": "WP_FullCalendar", "type": "event",
                      "month": mo_zero, "year": yr},
                headers={**HEADERS, "X-Requested-With": "XMLHttpRequest"},
                timeout=15,
            )
            r.raise_for_status()
        except Exception:
            continue
        for e in r.json():
            title = e.get("title", "").strip()
            if not title or _SKIP.search(title):
                continue
            date_str = (e.get("start") or "")[:10]
            key = (title, date_str)
            if key in seen:
                continue
            seen.add(key)
            events.append(_event(title, date_str, None, e.get("url") or None, category=_categorize(title, default="event")))
    return events


def scrape_beacon_movie_theater(url):
    seen = _scrape_filmbot("https://beaconmovietheater.com/calendar")
    return [_event(t, d, None, l, category="movie") for t, (d, l) in seen.items()]


def scrape_alamo_drafthouse(url):
    """Alamo Drafthouse Yonkers — Algolia search API. Credentials fetched fresh
    from /s/mother/v1/app/server-info; films filtered by marketSlug:yonkers."""
    info = requests.get(
        "https://drafthouse.com/s/mother/v1/app/server-info",
        headers=HEADERS, timeout=15,
    ).json()["data"]["serverInfo"]
    app_id = info["algoliaApplicationId"]
    api_key = info["algoliaSearchOnlyApiKey"]

    r = requests.post(
        f"https://{app_id}-dsn.algolia.net/1/indexes/prod_presentations_by_showtime_asc/query",
        headers={
            "X-Algolia-Application-Id": app_id,
            "X-Algolia-API-Key": api_key,
            "Content-Type": "application/json",
        },
        json={
            "query": "",
            "filters": "marketSlug:yonkers",
            "hitsPerPage": 500,
            "attributesToRetrieve": ["title", "slug", "playingDates", "nextShowtimeUtc"],
        },
        timeout=15,
    )
    r.raise_for_status()
    events = []
    for hit in r.json().get("hits", []):
        title = hit.get("title", "").strip()
        if not title:
            continue
        dates = sorted(hit.get("playingDates", []))
        date_str = dates[0] if dates else ""
        slug = hit.get("slug", "")
        ticket_link = f"https://drafthouse.com/yonkers/show/{slug}" if slug else None
        is_event = re.search(r'\b(interactive|sing.?along|live show|live event|drag|q&a)\b', title, re.IGNORECASE)
        cat = "event" if is_event else "movie"
        events.append(_event(title, date_str, None, ticket_link, category=cat))
    return events


def scrape_jacob_burns(url):
    """Jacob Burns Film Center — Tessitura AJAX API. Returns one entry per film
    using the earliest scheduled date; deduplicates across the full schedule."""
    r = requests.get(
        "https://burnsfilmcenter.org/wp-admin/admin-ajax.php",
        params={"action": "get_tessitura_schedule_by_date"},
        headers={**HEADERS, "X-Requested-With": "XMLHttpRequest"},
        timeout=15,
    )
    r.raise_for_status()
    schedule = r.json().get("schedule", {})
    # Collect earliest date per film (keyed by post ID)
    seen = {}  # post_id -> {title, date_str, permalink}
    for date_key in sorted(schedule.keys()):
        date_str = f"{date_key[:4]}-{date_key[4:6]}-{date_key[6:]}"
        for post_id, post in schedule[date_key].get("Posts", {}).items():
            if post_id not in seen:
                seen[post_id] = {
                    "title": post.get("post_title", "").strip(),
                    "date": date_str,
                    "permalink": post.get("permalink", ""),
                }
    events = []
    for item in seen.values():
        if item["title"]:
            events.append(_event(item["title"], item["date"], None, item["permalink"] or None, category="movie"))
    return events


def scrape_full_circle(url):
    # Squarespace — link to event page directly (no external ticket links).
    soup = _fetch(url)
    events = []
    for article in soup.find_all("article", class_="eventlist-event"):
        title_el = article.select_one(".eventlist-title a")
        artist = title_el.get_text(strip=True) if title_el else None
        date_el = article.select_one("time.event-date") or article.select_one("time[datetime]")
        date = date_el["datetime"] if date_el else None
        href = title_el.get("href", "") if title_el else ""
        event_link = ("https://www.fcgardiner.com" + href) if href.startswith("/") else href or None
        if artist:
            events.append(_event(artist, date, None, event_link, category=_categorize(artist)))
    return events


def scrape_the_grand(url):
    # Events are on /happening, not /calendar. No external ticket links — link to event page.
    soup = _fetch("https://thegrandcroton.com/happening")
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
        href = title_el.get("href", "") if title_el else ""
        event_link = ("https://thegrandcroton.com" + href) if href.startswith("/") else href or None
        if artist:
            events.append(_event(artist, date, support, event_link, category=_categorize(artist, default="music")))
    return events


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


def scrape_westchester_bluegrass(url):
    """Wix site — schedule page lists event-detail links; each detail page has JSON-LD."""
    r = cffi_requests.get(url, impersonate="chrome", timeout=15)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    seen = set()
    detail_urls = []
    for a in soup.find_all("a", href=re.compile(r"/event-details/")):
        href = a["href"]
        if href not in seen:
            seen.add(href)
            detail_urls.append(href)

    events = []
    for detail_url in detail_urls:
        dr = cffi_requests.get(detail_url, impersonate="chrome", timeout=15)
        dr.raise_for_status()
        dsoup = BeautifulSoup(dr.text, "html.parser")
        ld = None
        for tag in dsoup.find_all("script", type="application/ld+json"):
            try:
                d = json.loads(tag.string)
                if d.get("@type") == "Event":
                    ld = d
                    break
            except Exception:
                continue
        if not ld:
            continue
        artist = ld.get("name", "").strip()
        if not artist:
            continue
        date_str = (ld.get("startDate") or "")[:10]
        events.append(_event(artist, date_str, None, detail_url))
    return events


def scrape_capitol_theatre(url):
    """Capitol Theatre — Ticketmaster venue page. Event data in __NEXT_DATA__ Redux state.
    Fetches pages until all events are collected (20 per page).
    """
    venue_id = "237773"
    base_url = "https://www.ticketmaster.com/the-capitol-theatre-tickets-port-chester/venue/237773"
    all_events = []
    page = 0
    while True:
        fetch_url = base_url if page == 0 else f"{base_url}?page={page}"
        r = cffi_requests.get(fetch_url, impersonate="chrome", timeout=15)
        r.raise_for_status()
        next_m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.DOTALL)
        if not next_m:
            break
        data = json.loads(next_m.group(1))
        queries = data["props"]["pageProps"]["initialReduxState"]["api"]["queries"]
        key = next((k for k in queries if f'"page":{page}' in k and f'"venueId":"{venue_id}"' in k and '"addOnType":"EVENT"' in k and '"endDate"' not in k), None)
        if not key:
            break
        venue_data = queries[key].get("data", {})
        events_page = venue_data.get("events", [])
        total = venue_data.get("total", 0)
        all_events.extend(events_page)
        if len(all_events) >= total or not events_page:
            break
        page += 1

    events = []
    for e in all_events:
        artist = e.get("title", "").strip()
        if not artist:
            continue
        date_str = (e.get("dates", {}).get("startDate") or "")[:10]
        ticket_link = e.get("url") or None
        events.append(_event(artist, date_str, None, ticket_link))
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
    """Paramount Hudson Valley — WordPress Events Manager AJAX listing, paginated via pno."""
    ajax_url = "https://paramounthudsonvalley.com/wp-admin/admin-ajax.php"
    post_data = {"action": "search_events", "view": "list-grouped", "view_id": "1"}
    hdrs = {**HEADERS, "X-Requested-With": "XMLHttpRequest"}

    all_events = []
    page = 1
    max_page = 1
    seen = set()

    while page <= max_page:
        r = requests.post(ajax_url, data={**post_data, "pno": page}, headers=hdrs, timeout=15)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")

        if page == 1:
            page_els = soup.select("a.page-numbers")
            nums = []
            for a in page_els:
                try:
                    nums.append(int(a.get_text(strip=True)))
                except ValueError:
                    pass
            if nums:
                max_page = max(nums)

        for event in soup.select("div.em-event"):
            title_el = event.select_one("h3.em-item-title a")
            artist = title_el.get_text(strip=True) if title_el else None
            date_el = event.select_one("div.em-event-date")
            date = date_el.get_text(strip=True) if date_el else None
            read_more = event.select_one("a.em-item-read-more")
            ticket_link = read_more["href"] if read_more else None
            key = (artist, date)
            if artist and key not in seen:
                seen.add(key)
                all_events.append(_event(artist, date, None, ticket_link))

        page += 1

    return all_events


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


def scrape_bethel_woods(url):
    """Bethel Woods Center for the Arts — Carbonhouse/Vue.js platform.
    Event data is loaded client-side from /events/calendar/YEAR/MONTH?v=2 as a
    JSON object keyed by date with HTML snippets as values. Only entries that
    have a third-party ticket link (Ticketmaster, etc.) and are not pre-show
    dinners or exhibit dining experiences are returned.
    """
    from datetime import date as _date, timedelta
    hdrs = {
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": url,
    }
    today = _date.today()
    # Fetch current month + 7 months ahead
    months = [(today.year + (today.month - 1 + i) // 12,
               (today.month - 1 + i) % 12 + 1) for i in range(8)]

    seen_artists = set()
    events = []
    for year, month in months:
        api_url = f"https://www.bethelwoodscenter.org/events/calendar/{year}/{month}?v=2"
        r = cffi_requests.get(api_url, headers=hdrs, impersonate="chrome", timeout=15)
        r.raise_for_status()
        try:
            data = json.loads(r.text)
        except Exception:
            continue

        for date_key in sorted(data):
            html_str = data[date_key]
            soup = BeautifulSoup(html_str, "html.parser")
            for item in soup.select(".entry"):
                h3 = item.select_one("h3 a")
                if not h3:
                    continue
                artist = h3.get_text(strip=True)
                if artist in seen_artists:
                    continue

                # Only keep events with a third-party ticket link
                ticket_link = ""
                for a in item.select("a.tickets"):
                    href = a.get("href", "")
                    if "bethelwoodscenter.org" not in href:
                        ticket_link = href
                        break
                if not ticket_link:
                    continue

                # Skip pre-show dinners and exhibit dining events
                if re.search(r'\b(pre-?show\s+dinner|dinner\s+in\s+the)\b', artist, re.IGNORECASE):
                    continue

                seen_artists.add(artist)
                detail_url = h3.get("href", "")
                dt = item.select_one(".dt")
                date_str = dt.get_text(strip=True) if dt else date_key
                h4 = item.select_one("h4")
                support = h4.get_text(strip=True) if h4 else None

                events.append(_event(artist, date_str, support, ticket_link))
    return events


def scrape_caramoor(url):
    """Caramoor (Katonah, NY) — custom Next.js site. Events in article.flex cards.
    The page renders a hidden duplicate set of cards for the Load More button;
    deduplicate by (title, date) to avoid double-counting.
    """
    soup = _fetch(url)
    seen = set()
    events = []
    for card in soup.find_all("article", class_="flex"):
        title_el = card.select_one("h3") or card.select_one("h2")
        if not title_el:
            continue
        artist = title_el.get_text(strip=True)

        date_el = card.select_one(".text-event-date")
        date = date_el.get_text(strip=True) if date_el else None

        key = (artist, date)
        if key in seen:
            continue
        seen.add(key)

        ticket_a = card.find("a", href=re.compile(r"^/book/"))
        ticket_link = ("https://caramoor.org" + ticket_a["href"]) if ticket_a else None

        events.append(_event(artist, date, None, ticket_link))
    return events


def scrape_green_growler(url):
    """Green Growler (Croton-on-Hudson) — public Google Calendar iCal feed.
    Calendar ID: evancohenediting@gmail.com (embedded on their website).
    Returns future non-recurring shows only.
    """
    from datetime import date as _date
    ical_url = "https://calendar.google.com/calendar/ical/evancohenediting%40gmail.com/public/basic.ics"
    r = requests.get(ical_url, headers=HEADERS, timeout=15)
    r.raise_for_status()

    today = _date.today().strftime("%Y%m%d")
    events = []
    for block in re.split(r"BEGIN:VEVENT", r.text)[1:]:
        block = block.split("END:VEVENT")[0]

        # Skip recurring events entirely
        if re.search(r"^RRULE:", block, re.MULTILINE):
            continue

        def _field(name):
            m = re.search(rf"^{name}[;:][^\r\n]*(?:\r?\n[ \t][^\r\n]*)*", block, re.MULTILINE)
            if not m:
                return ""
            raw = m.group(0)
            raw = re.sub(rf"^{name}[^:]*:", "", raw)
            raw = re.sub(r"\r?\n[ \t]", "", raw)  # unfold continuation lines
            return raw.strip().replace("\\,", ",").replace("\\n", " ").replace("\\;", ";")

        summary = _field("SUMMARY")
        if not summary:
            continue

        dtstart_raw = _field("DTSTART")
        dtstart_val = dtstart_raw.split(":")[-1] if ":" in dtstart_raw else dtstart_raw
        date_only = dtstart_val[:8]
        if date_only < today:
            continue

        # Format date as YYYY-MM-DD for _normalize_date
        date_str = f"{date_only[:4]}-{date_only[4:6]}-{date_only[6:8]}"
        ticket_link = _field("URL") or None

        events.append(_event(summary, date_str, None, ticket_link))
    return events


def scrape_crossroads(url):
    """Crossroads (Garwood, NJ) — events from their Eventbrite organizer page.
    Event data is embedded in the page's __NEXT_DATA__ JSON block.
    """
    r = cffi_requests.get(url, impersonate="chrome", timeout=15)
    r.raise_for_status()
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.DOTALL)
    if not m:
        return []
    data = json.loads(m.group(1))
    raw_events = data["props"]["pageProps"].get("upcomingEvents", [])
    events = []
    for e in raw_events:
        if e.get("is_cancelled"):
            continue
        full_name = e.get("name", "").strip()
        if not full_name:
            continue
        # Split "Main Act w/ Support Act" into headliner + support
        if " w/ " in full_name:
            artist, support = full_name.split(" w/ ", 1)
            artist = artist.strip()
            support = support.strip()
        else:
            artist = full_name
            support = None
        date_str = e.get("start_date", "")
        ticket_link = e.get("url", "") or None
        events.append(_event(artist, date_str, support, ticket_link))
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
        "city": "Kingston", "county": "Ulster", "scraper_type": "Squarespace",
    },
    {
        "name": "Bearsville Theater",
        "url": "https://bearsvilletheater.com/",
        "scraper": scrape_bearsville_theater,
        "cache_ttl_hours": 24,
        "city": "Woodstock", "county": "Ulster", "scraper_type": "WordPress",
    },
    {
        "name": "Levon Helm Studios",
        "url": "https://levonhelm.com/shows",
        "scraper": scrape_levon_helm,
        "cache_ttl_hours": 24,
        "city": "Woodstock", "county": "Ulster", "scraper_type": "Squarespace",
    },
    {
        "name": "Colony Woodstock",
        "url": "https://www.colonywoodstock.com/shows",
        "scraper": scrape_colony,
        "cache_ttl_hours": 24,
        "city": "Woodstock", "county": "Ulster", "scraper_type": "Eventbrite API",
    },
    {
        "name": "Tarrytown Music Hall",
        "url": "https://tickets.tarrytownmusichall.org/default.asp",
        "scraper": scrape_tarrytown,
        "cache_ttl_hours": 24,
        "city": "Tarrytown", "county": "Westchester", "scraper_type": "Custom Ticketing API",
    },
    {
        "name": "Paramount Hudson Valley",
        "url": "https://paramounthudsonvalley.com/events/",
        "scraper": scrape_peekskill,
        "cache_ttl_hours": 24,
        "city": "Peekskill", "county": "Westchester", "scraper_type": "WordPress",
    },
    {
        "name": "Daryl's House",
        "url": "https://darylshouseclub.com/shows/",
        "scraper": scrape_daryls,
        "cache_ttl_hours": 24,
        "retries": 3,
        "city": "Pawling", "county": "Dutchess", "scraper_type": "Custom HTML",
    },
    {
        "name": "Bethel Woods",
        "url": "https://www.bethelwoodscenter.org/events",
        "scraper": scrape_bethel_woods,
        "cache_ttl_hours": 24,
        "city": "Bethel", "county": "Sullivan", "scraper_type": "Custom JSON API",
    },
    {
        "name": "Caramoor",
        "url": "https://caramoor.org/events/concerts",
        "scraper": scrape_caramoor,
        "cache_ttl_hours": 24,
        "city": "Katonah", "county": "Westchester", "scraper_type": "Custom HTML",
    },
    {
        "name": "The Grand",
        "url": "https://thegrandcroton.com/calendar",
        "scraper": scrape_the_grand,
        "cache_ttl_hours": 24,
        "city": "Croton-on-Hudson", "county": "Westchester", "scraper_type": "Squarespace",
    },
    {
        "name": "Hilltop Hanover Farm",
        "url": "https://parksevents.westchestergov.com/events/list/?tribe_venues%5B0%5D=95&hide_subsequent_recurrences=1",
        "scraper": scrape_hilltop_hanover,
        "cache_ttl_hours": 24,
        "city": "Yorktown", "county": "Westchester", "scraper_type": "Tribe Events Calendar",
    },
    {
        "name": "The Ellis",
        "url": "https://theellisnewburgh.com/calendar",
        "scraper": scrape_the_ellis,
        "cache_ttl_hours": 24,
        "city": "Newburgh", "county": "Orange", "scraper_type": "Squarespace",
    },
    {
        "name": "The Falcon",
        "url": "https://www.liveatthefalcon.com/",
        "scraper": scrape_the_falcon,
        "cache_ttl_hours": 24,
        "city": "Marlboro", "county": "Ulster", "scraper_type": "Webflow CMS",
    },
    {
        "name": "Industrial Arts Brewing",
        "url": "https://www.industrialartsbrewing.com/pages/visit-us#mahina-app",
        "scraper": scrape_industrial_arts,
        "cache_ttl_hours": 24,
        "city": "Beacon", "county": "Dutchess", "scraper_type": "Mahina / Shopify",
    },
    {
        "name": "Magazzino Italian Art",
        "url": "https://www.magazzino.art/visit/events",
        "scraper": scrape_magazzino,
        "cache_ttl_hours": 24,
        "city": "Cold Spring", "county": "Putnam", "scraper_type": "Contentful / Next.js",
    },
    {
        "name": "Rosendale Theatre",
        "url": "https://rosendaletheatre.org/calendar/",
        "scraper": scrape_rosendale_theater,
        "cache_ttl_hours": 24,
        "city": "Rosendale", "county": "Ulster", "scraper_type": "Filmbot / WordPress",
    },
    {
        "name": "Skate Time",
        "url": "https://skatetimeny.com/calendar/",
        "scraper": scrape_skate_time,
        "cache_ttl_hours": 24,
        "city": "Accord", "county": "Ulster", "scraper_type": "Custom JSON API",
    },
    {
        "name": "Jazz Forum",
        "url": "https://jazzforumarts.org/events/",
        "scraper": scrape_jazz_forum,
        "cache_ttl_hours": 24,
        "city": "Tarrytown", "county": "Westchester", "scraper_type": "Spektrix API",
    },
    {
        "name": "Chapel Restoration",
        "url": "https://chapelrestoration.org/calendar/",
        "scraper": scrape_chapel_restoration,
        "cache_ttl_hours": 24,
        "city": "Cold Spring", "county": "Putnam", "scraper_type": "WP Full Calendar",
    },
    {
        "name": "Beacon Movie Theater",
        "url": "https://beaconmovietheater.com/calendar/",
        "scraper": scrape_beacon_movie_theater,
        "cache_ttl_hours": 24,
        "city": "Beacon", "county": "Dutchess", "scraper_type": "Filmbot / WordPress",
    },
    {
        "name": "Alamo Drafthouse Yonkers",
        "url": "https://drafthouse.com/yonkers?showCalendar=true#now-playing",
        "scraper": scrape_alamo_drafthouse,
        "cache_ttl_hours": 24,
        "city": "Yonkers", "county": "Westchester", "scraper_type": "Algolia API",
    },
    {
        "name": "Jacob Burns Film Center",
        "url": "https://burnsfilmcenter.org/film/calendar/",
        "scraper": scrape_jacob_burns,
        "cache_ttl_hours": 24,
        "city": "Pleasantville", "county": "Westchester", "scraper_type": "Tessitura API",
    },
    {
        "name": "Full Circle",
        "url": "https://www.fcgardiner.com/events",
        "scraper": scrape_full_circle,
        "cache_ttl_hours": 24,
        "city": "Gardiner", "county": "Ulster", "scraper_type": "Squarespace",
    },
    {
        "name": "Lucky Dog",
        "url": "https://www.luckydogbeacon.com/events",
        "scraper": scrape_lucky_dog,
        "cache_ttl_hours": 24,
        "city": "Beacon", "county": "Dutchess", "scraper_type": "Squarespace",
    },
    {
        "name": "Tubby's",
        "url": "https://www.tubbyskingston.com/calendar",
        "scraper": scrape_tubbys,
        "cache_ttl_hours": 24,
        "city": "Kingston", "county": "Ulster", "scraper_type": "Squarespace",
    },
    {
        "name": "Green Growler",
        "url": "https://www.thegreengrowler.com/calendar",
        "scraper": scrape_green_growler,
        "cache_ttl_hours": 24,
        "city": "Kingston", "county": "Ulster", "scraper_type": "Google Calendar",
    },
    {
        "name": "Crossroads",
        "url": "https://www.eventbrite.com/o/crossroads-18337279677",
        "scraper": scrape_crossroads,
        "cache_ttl_hours": 24,
        "city": "Garwood", "county": "Union (NJ)", "scraper_type": "Eventbrite",
    },
    {
        "name": "Capitol Theatre",
        "url": "https://www.ticketmaster.com/the-capitol-theatre-tickets-port-chester/venue/237773",
        "scraper": scrape_capitol_theatre,
        "cache_ttl_hours": 24,
        "city": "Port Chester", "county": "Westchester", "scraper_type": "Ticketmaster",
    },
    {
        "name": "Westchester Bluegrass Club",
        "url": "https://www.westchesterbluegrassclub.com/schedule",
        "scraper": scrape_westchester_bluegrass,
        "cache_ttl_hours": 24,
        "city": "Purdys", "county": "Westchester", "scraper_type": "Wix",
    },
    # --- NYC venues (update frequently, 6h TTL) ---
    {
        "name": "Bowery Ballroom",
        "url": "https://mercuryeastpresents.com/boweryballroom/",
        "scraper": scrape_boweryballroom,
        "cache_ttl_hours": 6,
        "city": "New York", "county": "New York", "scraper_type": "Bowery Presents API",
    },
    {
        "name": "Mercury Lounge",
        "url": "https://mercuryeastpresents.com/mercurylounge/",
        "scraper": scrape_mercurylounge,
        "cache_ttl_hours": 6,
        "city": "New York", "county": "New York", "scraper_type": "Bowery Presents API",
    },
    {
        "name": "Le Poisson Rouge",
        "url": "https://lpr.com/",
        "scraper": scrape_lpr,
        "cache_ttl_hours": 6,
        "city": "New York", "county": "New York", "scraper_type": "WordPress",
    },
    {
        "name": "Sony Hall",
        "url": "https://sonyhall.com/shows/",
        "scraper": scrape_sonyhall,
        "cache_ttl_hours": 6,
        "city": "New York", "county": "New York", "scraper_type": "Custom HTML",
    },
    {
        "name": "Knockdown Center",
        "url": "https://www.knockdown.center/",
        "scraper": scrape_knockdown_center,
        "cache_ttl_hours": 6,
        "city": "Queens", "county": "Queens", "scraper_type": "GraphQL API",
    },
]

# Venues blocked by bot protection — not scraped, documented for the Venue Status sheet
BLOCKED_VENUES = [
    {
        "name": "Brooklyn Steel",
        "url": "https://brooklynsteel.com/",
        "reason": "JS-rendered site, TLS fingerprint rejected",
        "city": "Brooklyn", "county": "Kings", "scraper_type": "Bowery Presents API",
    },
    {
        "name": "TV Eye",
        "url": "https://tveyenyc.com/calendar/",
        "reason": "Cloudflare bot protection",
        "city": "Ridgewood", "county": "Queens", "scraper_type": "SeeTickets / WordPress",
    },
    {
        "name": "Music Hall of Williamsburg",
        "url": "https://www.musichallofwilliamsburg.com/",
        "reason": "Closed permanently",
        "city": "Brooklyn", "county": "Kings", "scraper_type": "Bowery Presents API",
    },
    {
        "name": "Quinn's",
        "url": "https://www.quinnsinbeacon.com/live-music",
        "reason": "No events currently listed; calendar is a Wix Events TPA iframe (fully JS-rendered, no accessible API) — revisit when events are posted",
        "city": "Beacon", "county": "Dutchess", "scraper_type": "Wix Events (TPA iframe)",
    },
    {
        "name": "Kinosaito",
        "url": "https://www.kinosaito.org/events",
        "reason": "Closed for winter break Dec 21 2026 – Apr 2 2027 — revisit in April",
        "city": "Verplanck", "county": "Westchester", "scraper_type": "Squarespace",
    },
    {
        "name": "Four Brothers Drive-In",
        "url": "https://playeatdrink.com/play/schedule-tickets/",
        "reason": "Schedule currently empty — revisit when updated",
        "city": "Amenia", "county": "Dutchess", "scraper_type": "Unknown",
    },
    {
        "name": "Opus 40",
        "url": "https://opus40.org/visiting/calendar/",
        "reason": "Site appears broken — revisit when back up",
        "city": "Saugerties", "county": "Ulster", "scraper_type": "Unknown",
    },
    {
        "name": "Plan Bee Brewery",
        "url": "https://www.planbeefarmbrewery.com/calendar",
        "reason": "Opens March 2027 — no events listed yet; revisit then",
        "city": "Poughkeepsie", "county": "Dutchess", "scraper_type": "Unknown",
    },
    {
        "name": "Arrowood Brewery",
        "url": "https://www.arrowoodfarms.com/",
        "reason": "No events currently listed — revisit when updated",
        "city": "Accord", "county": "Ulster", "scraper_type": "Unknown",
    },
    {
        "name": "Happy Valley",
        "url": "https://happyvalleybeacon.com/events",
        "reason": "Events page showing outdated November flyers (image-only, no structured data); site points to Instagram for current listings — revisit when updated",
        "city": "Beacon", "county": "Dutchess", "scraper_type": "Image flyers (unscrapeable)",
    },
    {
        "name": "Basilica Hudson",
        "url": "https://basilicahudson.org/events/",
        "reason": "Site returning events without dates — revisit when back up",
        "city": "Hudson", "county": "Columbia", "scraper_type": "Custom HTML",
    },
]


# Default category per venue — used when a scraper doesn't set per-event category.
# Per-event category (e.g. Alamo "event" vs "movie") always takes precedence.
VENUE_DEFAULT_CATEGORIES = {
    "Assembly Kingston":        "music",
    "Bearsville Theater":       "music",
    "Levon Helm Studios":       "music",
    "Colony Woodstock":         "music",
    "Tarrytown Music Hall":     "music",
    "Paramount Hudson Valley":  "music",
    "Daryl's House":            "music",
    "Bethel Woods":             "music",
    "Caramoor":                 "music",
    "The Grand":                "music",
    "Hilltop Hanover Farm":     "event",
    "The Ellis":                "music",
    "The Falcon":               "music",
    "Industrial Arts Brewing":  "music",
    "Lucky Dog":                "music",
    "Tubby's":                  "music",
    "Green Growler":            "music",
    "Crossroads":               "music",
    "Capitol Theatre":          "music",
    "Westchester Bluegrass Club": "music",
    "Bowery Ballroom":          "music",
    "Mercury Lounge":           "music",
    "Le Poisson Rouge":         "music",
    "Sony Hall":                "music",
    "Knockdown Center":         "music",
    "Jazz Forum":               "music",
    "Full Circle":              "music",   # per-event fitness override via _categorize()
    "Magazzino Italian Art":    "event",
    "Skate Time":               "fitness",
    "Chapel Restoration":       "event",
    "Jacob Burns Film Center":  "movie",
    "Beacon Movie Theater":     "movie",
    "Alamo Drafthouse Yonkers": "movie",
    "Rosendale Theatre":        "movie",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fetch(url):
    response = requests.get(url, headers=HEADERS, timeout=15)
    response.raise_for_status()
    return BeautifulSoup(response.text, "html.parser")


_FITNESS_KEYWORDS = re.compile(
    r'\b(yoga|pilates|barre|flow|sculpt|tone|stretch|meditation|hatha|vinyasa|'
    r'spin|zumba|cardio|hiit|bootcamp|boot camp|core|mat class|fitness|movement|'
    r'breathwork|sound bath|qi gong|qigong|tai chi|aerial|dance class)\b',
    re.IGNORECASE,
)
_MOVIE_KEYWORDS = re.compile(
    r'\b(film|movie|cinema|screening|documentary)\b',
    re.IGNORECASE,
)
_MUSIC_KEYWORDS = re.compile(
    r'\b(concert|live\s+music|recital|orchestra|quartet|trio|jazz|blues|folk|'
    r'classical|opera|choir|band|sing.?along)\b',
    re.IGNORECASE,
)
_ARTS_KEYWORDS = re.compile(
    r'\b(exhibition|gallery|opening\s+reception|art\s+show|workshop|craft|'
    r'painting|drawing|sculpture|ceramics|pottery|artist\s+talk|art\s+talk)\b',
    re.IGNORECASE,
)
_CLASS_KEYWORDS = re.compile(
    r'\b(lesson|lessons|class|classes|workshop|workshops|course|courses|instruction|tutorial)\b',
    re.IGNORECASE,
)
_EVENT_KEYWORDS = re.compile(
    r'\b(comedy|improv|stand.?up|paint\s*[&]\s*sip|paint\s+and\s+sip|art\s+club|artist\s+lab)\b',
    re.IGNORECASE,
)
_THEATER_KEYWORDS = re.compile(
    r'\b(theater|theatre|play|musical|puppet|storytelling|spoken\s+word)\b',
    re.IGNORECASE,
)
def _categorize(title, default=""):
    """Return a category string inferred from the event title, or `default` if no match."""
    t = title or ""
    if _FITNESS_KEYWORDS.search(t):
        return "fitness"
    if _CLASS_KEYWORDS.search(t):
        return "event"
    if _EVENT_KEYWORDS.search(t):
        return "event"
    if _MOVIE_KEYWORDS.search(t):
        return "movie"
    if _THEATER_KEYWORDS.search(t):
        return "event"
    if _MUSIC_KEYWORDS.search(t):
        return "music"
    if _ARTS_KEYWORDS.search(t):
        return "event"
    return default


def _event(artist, date, support, ticket_link, category=None):
    return {
        "artist": artist,
        "date": date,
        "support": support,
        "ticket_link": ticket_link,
        "category": category or "",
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
    r'\b(CANCEL+ED|SOLD[\s\-]?OUT|PRIVATE[\s\-]?EVENT|CLOSED)\b', re.IGNORECASE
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

    # Rename sheet1 to "Events" if needed
    if sheet.title != "Events":
        sheet.update_title("Events")

    # Preserve Highlight values before clearing; normalize old date strings for key matching
    status_map = {}
    existing = sheet.get_all_values()
    if len(existing) > 1:
        header = existing[0]
        col_name = next((h for h in ("Highlight", "Status") if h in header), None)
        if col_name:
            status_col = header.index(col_name)
            for row in existing[1:]:
                if len(row) > status_col and row[status_col] in ("Going", "Interested"):
                    norm_date = _normalize_date(row[2])
                    status_map[(row[0], row[1], norm_date)] = row[status_col]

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

            keyword_cat = _categorize(artist)
            category = keyword_cat or e.get("category") or VENUE_DEFAULT_CATEGORIES.get(venue_name, "")
            row = [
                venue_name, artist, norm_date,
                e["support"] or "", e["ticket_link"] or "",
                category,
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
                "startColumnIndex": 6,
                "endColumnIndex": 7,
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

    # --- Highlighted ---
    highlighted = None
    for tab_name in ("Highlighted", "My Shows"):
        try:
            highlighted = spreadsheet.worksheet(tab_name)
            break
        except gspread.WorksheetNotFound:
            pass
    if highlighted is None:
        highlighted = spreadsheet.add_worksheet(title="Highlighted", rows=500, cols=7)
    if highlighted.title != "Highlighted":
        highlighted.update_title("Highlighted")
    highlighted.clear()
    highlighted.update([SHEET_HEADER], "A1")
    highlighted.update(
        [['=IFERROR(SORT(FILTER(Events!A2:H,(Events!G2:G="Going")+(Events!G2:G="Interested")),7,TRUE),"")']],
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

    # --- Venues tab (formerly "Venue Status") ---
    status_sheet = None
    for tab_name in ("Venues", "Venue Status"):
        try:
            status_sheet = spreadsheet.worksheet(tab_name)
            break
        except gspread.WorksheetNotFound:
            pass
    if status_sheet is None:
        status_sheet = spreadsheet.add_worksheet(title="Venues", rows=50, cols=8)
    if status_sheet.title != "Venues":
        status_sheet.update_title("Venues")
    active_counts = {name: len(evts) for name, evts in all_venue_events}
    status_rows = []
    for v in VENUES:
        n = v["name"]
        missing = no_date_counts.get(n, 0)
        note = f"{missing} event(s) returned with no date — check site" if missing else ""
        status_rows.append([
            n,
            v.get("city", ""),
            v.get("county", ""),
            "Active",
            str(active_counts.get(n, 0)),
            v.get("scraper_type", ""),
            v.get("url", ""),
            note,
        ])
    for b in BLOCKED_VENUES:
        status_rows.append([
            b["name"],
            b.get("city", ""),
            b.get("county", ""),
            "Blocked",
            "—",
            b.get("scraper_type", ""),
            b.get("url", ""),
            b["reason"],
        ])
    status_rows.sort(key=lambda r: r[0].lower())
    status_sheet.clear()
    status_sheet.update(
        [["Venue", "City", "County", "Status", "Events (last run)", "Scraper Type", "URL", "Notes"]] + status_rows,
        "A1",
    )

    # Write events.json for the static site generator
    events_path = os.path.join(os.path.dirname(__file__), "events.json")
    with open(events_path, "w") as f:
        json.dump({
            "generated": datetime.now().isoformat(),
            "events": [
                {"venue": r[0], "artist": r[1], "date": r[2],
                 "support": r[3], "ticket_link": r[4], "category": r[5], "highlight": r[6]}
                for r in main_rows
            ],
            "recurring": [
                {"venue": r[0], "artist": r[1], "date": r[2],
                 "support": r[3], "ticket_link": r[4], "category": r[5], "highlight": r[6]}
                for r in recurring_rows
            ],
            "blocked_venues": BLOCKED_VENUES,
        }, f, indent=2)

    print(f"\nWrote {len(main_rows)} events + {len(recurring_rows)} recurring to Google Sheet.")

    _run_qa(spreadsheet)


def _run_qa(spreadsheet):
    """Read the Events sheet and write a QA report tab flagging missing/malformed data."""
    DATE_RE = re.compile(r'^\w+, \w+ \d+, \d{4}$')  # e.g. "Sunday, December 28, 2026"

    events_sheet = spreadsheet.worksheet("Events")
    rows = events_sheet.get_all_values()

    issues = []
    if len(rows) > 1:
        for row in rows[1:]:
            event_issues = []
            venue       = row[0] if len(row) > 0 else ""
            artist      = row[1] if len(row) > 1 else ""
            date_val    = row[2] if len(row) > 2 else ""
            ticket_link = row[4] if len(row) > 4 else ""

            if not date_val:
                event_issues.append("Missing date")
            elif not DATE_RE.match(date_val):
                event_issues.append(f"Badly formatted date: {date_val!r}")

            if not ticket_link:
                event_issues.append("No ticket link")

            if event_issues:
                issues.append([venue, artist, date_val, ticket_link, "; ".join(event_issues)])

    n_date = sum(1 for i in issues if "date" in i[4].lower())
    n_link = sum(1 for i in issues if "link" in i[4].lower())
    generated = datetime.now().strftime("%B %-d, %Y %-I:%M %p")

    try:
        qa_sheet = spreadsheet.worksheet("QA")
    except gspread.WorksheetNotFound:
        qa_sheet = spreadsheet.add_worksheet(title="QA", rows=500, cols=5)

    qa_sheet.clear()
    qa_sheet.update(
        [[f"QA report — {generated} — {len(issues)} issue(s): {n_date} date problem(s), {n_link} missing link(s)"],
         ["Venue", "Artist", "Date", "Ticket Link", "Issue"]]
        + issues,
        "A1",
    )

    print(f"QA: {len(issues)} issue(s) — {n_date} date problem(s), {n_link} missing link(s)")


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
    # Strip trailing time ("3:00PM", "7:30PM", "@8pm", ...)
    s = re.sub(r',?\s+@?\s*\d{1,2}:\d{2}\s*[AP]M\b.*$', '', s, flags=re.IGNORECASE).strip()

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
    return d.strftime(f"%A, %b {d.day}, %Y")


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
