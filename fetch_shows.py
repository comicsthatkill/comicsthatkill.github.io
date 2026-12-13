"""Fetch upcoming Houston comedy shows from the Ticketmaster Discovery API
and save them to shows.json. The API key is read from the environment
(set as a GitHub secret), never written in this file."""
import json, os, sys, time, urllib.parse, urllib.request

import re

VENUE_NAMES = {
    "Improv Comedy Club- Houston": "Houston Improv",
    "Toyota Center - TX": "Toyota Center",
}

def fix_text(s):
    """Repair garbled accents and quotes that Ticketmaster sometimes sends."""
    def rep(m):
        run = m.group(0)
        for cand in (run, run.replace("\u00e3", "\u00c3").replace("\u00e2", "\u00c2")):
            try:
                return cand.encode("latin-1").decode("utf-8")
            except Exception:
                pass
        return run
    s = re.sub(r"[\u0080-\u00ff]+", rep, s)
    s = re.sub(r"[\u0080-\u009f\u00c2]", "", s)
    return s.replace("\u00a0", " ").strip()

KEY = os.environ.get("TICKETMASTER_API_KEY")
if not KEY:
    sys.exit("Missing TICKETMASTER_API_KEY")

BASE = "https://app.ticketmaster.com/discovery/v2/events.json"
shows, page, total_pages = [], 0, 1

while page < total_pages and page < 5:  # up to ~1000 events
    q = urllib.parse.urlencode({
        "apikey": KEY, "city": "Houston", "stateCode": "TX",
        "classificationName": "comedy", "size": 200, "page": page,
        "sort": "date,asc",
    })
    with urllib.request.urlopen(f"{BASE}?{q}", timeout=30) as r:
        data = json.load(r)
    total_pages = data.get("page", {}).get("totalPages", 1)
    for e in data.get("_embedded", {}).get("events", []):
        start = e.get("dates", {}).get("start", {})
        if not start.get("localDate"):
            continue
        time_part = start.get("localTime", "19:00:00")
        venues = e.get("_embedded", {}).get("venues", [{}])
        imgs = sorted(e.get("images", []), key=lambda i: i.get("width", 0), reverse=True)
        img = next((i["url"] for i in imgs if i.get("ratio") == "16_9" and i.get("width", 0) <= 1100), None)
        prices = e.get("priceRanges", [])
        shows.append({
            "title": fix_text(e.get("name", "Comedy show")),
            "venue": VENUE_NAMES.get(fix_text(venues[0].get("name", "Houston")), fix_text(venues[0].get("name", "Houston"))),
            "start": f"{start['localDate']}T{time_part}",
            "price": prices[0].get("min") if prices else None,
            "url": e.get("url"),
            "img": img,
        })
    page += 1
    time.sleep(0.3)

# ----- Eventbrite: pull upcoming shows from the organizers listed in organizers.txt -----
# The token is read from the environment (GitHub secret EVENTBRITE_TOKEN). If it is missing,
# or Eventbrite refuses a request, we print a note and carry on: Ticketmaster shows still update.
EB_TOKEN = os.environ.get("EVENTBRITE_TOKEN")
def eb_get(path, params=None):
    q = ("?" + urllib.parse.urlencode(params)) if params else ""
    req = urllib.request.Request("https://www.eventbriteapi.com/v3" + path + q,
                                 headers={"Authorization": "Bearer " + EB_TOKEN})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)

if EB_TOKEN and os.path.exists("organizers.txt"):
    for line in open("organizers.txt", encoding="utf-8"):
        line = line.split("#")[0].strip()
        m = re.search(r"(\d{6,})\s*$", line.split("|")[0].strip().rstrip("/"))
        if not m:
            continue
        oid, added = m.group(1), 0
        try:
            cont = None
            for _ in range(5):
                params = {"status": "live", "order_by": "start_asc", "expand": "venue"}
                if cont:
                    params["continuation"] = cont
                data = eb_get(f"/organizers/{oid}/events/", params)
                for e in data.get("events", []):
                    if e.get("online_event") or not e.get("url"):
                        continue
                    st = (e.get("start") or {}).get("local")
                    if not st:
                        continue
                    v = e.get("venue") or {}
                    logo = e.get("logo") or {}
                    shows.append({
                        "title": fix_text((e.get("name") or {}).get("text") or "Comedy show"),
                        "venue": fix_text(v.get("name") or "Houston"),
                        "start": st[:19],
                        "price": None,
                        "url": e["url"].split("?")[0],
                        "img": logo.get("url"),
                        "extra": True,  # organizers you list are trusted, so these show automatically
                    })
                    added += 1
                pg = data.get("pagination", {})
                cont = pg.get("continuation")
                if not pg.get("has_more_items") or not cont:
                    break
            print(f"Eventbrite organizer {oid}: {added} shows")
        except Exception as ex:
            print(f"Eventbrite organizer {oid}: skipped ({ex})")
elif not EB_TOKEN:
    print("Eventbrite: no EVENTBRITE_TOKEN set, skipping")

# ----- SimpleTix: Mit's own shows, from the standing event pages listed in simpletix.txt -----
# Each SimpleTix page carries JSON-LD with the event's current date, so when a show is
# re-dated on SimpleTix the calendar updates itself on the next run. No API key needed.
# These are marked "mine": the calendar always features them, and they trump other picks that day.
from datetime import datetime, timezone
try:
    from zoneinfo import ZoneInfo
    CT = ZoneInfo("America/Chicago")
except Exception:
    CT = None

def _event_nodes(node):
    """Yield every dict in a JSON-LD value (lists and @graph included)."""
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _event_nodes(v)
    elif isinstance(node, list):
        for v in node:
            yield from _event_nodes(v)

def _find_simpletix_event(html):
    # A SimpleTix page can carry several JSON-LD blocks (for example a
    # VideoObject once an event video is added, plus the Event itself).
    # Read them all and pick the Event with a startDate -- never assume the
    # first block is the event. (The Dec 18, 2026 show disappeared from
    # shows.json in the first run after its sizzle video was added.)
    blocks = re.findall(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.S | re.I)
    candidates = []
    for block in blocks:
        try:
            data = json.loads(block.strip())
        except Exception:
            continue
        for node in _event_nodes(data):
            if node.get("startDate"):
                typ = node.get("@type") or ""
                types = typ if isinstance(typ, list) else [typ]
                candidates.append((0 if any("Event" in str(t) for t in types) else 1, node))
    candidates.sort(key=lambda c: c[0])
    return candidates[0][1] if candidates else None

# Last good "mine" entries, so a transient SimpleTix fetch/parse failure can
# never silently delete one of Mit's future shows from the site.
_previous_mine = {}
try:
    with open("shows.json", encoding="utf-8") as _f:
        for _s in json.load(_f).get("shows", []):
            if _s.get("mine") and _s.get("url"):
                _previous_mine[_s["url"]] = _s
except Exception:
    pass

if os.path.exists("simpletix.txt"):
    for line in open("simpletix.txt", encoding="utf-8"):
        url = line.split("#")[0].strip()
        if not url.startswith("https://"):
            continue
        try:
            html = None
            for attempt in range(3):
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=30) as r:
                        html = r.read().decode("utf-8", "ignore")
                    break
                except Exception:
                    if attempt == 2:
                        raise
                    time.sleep(2)
            d = _find_simpletix_event(html or "")
            if not d:
                raise ValueError("no Event JSON-LD with startDate found")
            start_utc = datetime.fromisoformat(str(d["startDate"]).replace("Z", "+00:00"))
            if start_utc.tzinfo is None:
                start_utc = start_utc.replace(tzinfo=timezone.utc)
            if start_utc < datetime.now(timezone.utc):
                print(f"SimpleTix {url}: last date has passed, skipping")
                continue
            local = start_utc.astimezone(CT) if CT else start_utc
            loc = d.get("location") or {}
            if isinstance(loc, list):
                loc = loc[0] if loc else {}
            offers = d.get("offers") or {}
            if isinstance(offers, list):
                offers = next((o for o in offers if isinstance(o, dict)), {})
            img = d.get("image")
            if isinstance(img, list):
                img = img[0] if img else None
            if isinstance(img, dict):
                img = img.get("url")
            shows.append({
                "title": fix_text(d.get("name") or "Comics That Kill show"),
                "venue": fix_text(loc.get("name") or "Houston"),
                "start": local.strftime("%Y-%m-%dT%H:%M:%S"),
                "price": offers.get("lowPrice"),
                "url": d.get("url") or url,
                "img": img,
                "mine": True,
            })
            print(f"SimpleTix {url}: added '{d.get('name')}' at {local}")
        except Exception as ex:
            prev = _previous_mine.get(url)
            if prev and prev.get("start", "") >= datetime.now(CT).strftime("%Y-%m-%dT%H:%M:%S"):
                shows.append(prev)
                print(f"SimpleTix {url}: fetch/parse failed ({ex}); kept last good future entry")
            else:
                print(f"SimpleTix {url}: skipped ({ex})")

# Remove duplicates: same venue and start time, with matching or overlapping titles.
# Keep the most reliable link: real Ticketmaster pages first, then TicketWeb, then the venue's own page.
# Short ticketmaster.com/event/Z7r... cross-listings go last because some lead to "page not found".
def norm(t):
    return re.sub(r"\W+", "", t.lower())

def rank(u):
    u = u or ""
    if "ticketmaster.com" in u:
        return 0 if "/event/3A" in u else 3
    if "ticketweb.com" in u:
        return 1
    return 2

unique = []
for sh in shows:
    n = norm(sh["title"])
    dup = None
    for u in unique:
        if u["start"] == sh["start"] and u["venue"] == sh["venue"]:
            un = norm(u["title"])
            if n == un or n in un or un in n:
                dup = u
                break
    if dup is None:
        unique.append(sh)
    elif rank(sh["url"]) < rank(dup["url"]):
        unique[unique.index(dup)] = sh
shows = unique

shows.sort(key=lambda s: s["start"])
with open("shows.json", "w") as f:
    json.dump({"updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "shows": shows}, f, indent=1)
# Build a browsable list of every act (soonest first) to help with picking.
import datetime
seen = {}
for sh in shows:
    seen.setdefault(sh["title"].lower(), sh)
lines = ["# ALL UPCOMING ACTS - rebuilt automatically twice a day. Do not edit this file.",
         "# To pick one, copy its line into picks.txt. Soonest shows come first."]
month = None
for sh in seen.values():
    m = datetime.datetime.strptime(sh["start"][:7], "%Y-%m").strftime("%B %Y")
    if m != month:
        lines += ["", f"# ----- {m} -----"]
        month = m
    lines.append(sh["title"])
with open("comedians.txt", "w", encoding="utf-8") as f:
    f.write("\n".join(lines) + "\n")

print(f"Saved {len(shows)} shows")
