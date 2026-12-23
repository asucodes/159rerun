# /// script
# requires-python = ">=3.11"
# dependencies = ["requests>=2.31", "beautifulsoup4>=4.12"]
# ///
"""
Polite, resumable crawler for onefivenine.com's 2011-census village pages,
stored as a relational SQLite database.

How we get to every census village page:
    /india/villages/                              index of states
    /india/villag/state/<State>                   districts of a state
    /india/villag/<District>                      links to the census district
    /india/census/district/<District>             census sub-districts (tehsils)
    /india/census/subdistrict/<D>/<SubDistrict>   census villages (no pagination)
    /india/census/village/<D>/<SD>/<Village>      the page we want

Optional (--with-lgd): also walk the site's own block/village pages to get
LGD village codes, which the census pages don't show.
    /india/villag/<D>/<Block> -> /india/villages/<D>/<Block>/<Village>

Two phases, kept apart on purpose:
    crawl  -> fetch pages, store gzipped HTML, enqueue child links
    parse  -> read stored HTML, rebuild every clean table (offline, re-runnable)

Usage:
    uv run crawl.py crawl --state Uttarakhand --district Almora
    uv run crawl.py parse
    uv run crawl.py stats
    uv run crawl.py export out/
"""
from __future__ import annotations

import argparse
import csv
import gzip
import random
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup, Tag

BASE = "https://www.onefivenine.com"
ROOT = "/india/villages/"
USER_AGENT = "village-directory-crawler/0.2 (personal research; slow, single connection)"
DEFAULT_DB = Path(__file__).parent / "data" / "onefivenine.sqlite"

# kind -> depth. Shallower pages are always fetched first, so discovery of a
# whole scope finishes before the long tail of village pages starts.
KINDS = {
    "index": 0,
    "state": 1,
    "district": 2,
    "census_district": 3,
    "census_subdistrict": 4,
    "census_village": 5,
    # optional LGD-code path
    "block": 3,
    "village": 4,
}

# Pages that must contain this marker, or we treat them as the site's soft 404
# (it answers unknown URLs with 200 and a generic page).
MUST_CONTAIN = {
    "census_village": "Census Parameter",
    "village": ("Village Name", "Town Name"),
}


# --------------------------------------------------------------------------
# robots.txt
#
# urllib.robotparser is not good enough here: this site has TWO
# "User-agent: *" groups (Cloudflare's managed one with "Allow: /", then the
# site's own with the real Disallows) and robotparser only keeps the first,
# so it would happily say /india/village/ is allowed. It also doesn't do
# "*" wildcards. So: a small checker that merges every "*" group and uses
# Google's longest-match rule.
# --------------------------------------------------------------------------


class Robots:
    def __init__(self, text: str):
        self.rules: list[tuple[int, bool, re.Pattern]] = []
        agents: list[str] = []
        in_rules = False
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, val = (s.strip() for s in line.split(":", 1))
            key = key.lower()
            if key == "user-agent":
                if in_rules:  # a new group starts
                    agents, in_rules = [], False
                agents.append(val)
            elif key in ("allow", "disallow"):
                in_rules = True
                if "*" in agents and val:
                    self.rules.append((len(val), key == "allow", self._compile(val)))

    @staticmethod
    def _compile(pattern: str) -> re.Pattern:
        anchored = pattern.endswith("$")
        body = re.escape(pattern.rstrip("$")).replace(r"\*", ".*")
        return re.compile(body + ("$" if anchored else ""))

    def allowed(self, path: str) -> bool:
        best: tuple[int, bool] | None = None
        for length, allow, rx in self.rules:
            if rx.match(path):
                # longest rule wins; on a tie, Allow wins
                if best is None or length > best[0] or (length == best[0] and allow):
                    best = (length, allow)
        return True if best is None else best[1]


# --------------------------------------------------------------------------
# storage
# --------------------------------------------------------------------------

SCHEMA = """
-- ===== crawl state: one row per URL we know about =====
CREATE TABLE IF NOT EXISTS pages (
    url          TEXT PRIMARY KEY,         -- path, e.g. /india/census/district/Almora
    kind         TEXT NOT NULL,
    depth        INTEGER NOT NULL,
    parent_url   TEXT,                     -- page we found the link on
    label        TEXT,                     -- link text (display name)
    status       TEXT NOT NULL DEFAULT 'pending',  -- pending|done|failed|blocked|empty
    http_status  INTEGER,
    attempts     INTEGER NOT NULL DEFAULT 0,
    fetched_at   TEXT,
    error        TEXT,
    html_gz      BLOB                      -- gzip of HTML minus scripts/styles
);
CREATE INDEX IF NOT EXISTS pages_queue ON pages(status, depth);
CREATE INDEX IF NOT EXISTS pages_parent ON pages(parent_url);

-- ===== clean data: everything below is rebuilt by `parse` =====
CREATE TABLE IF NOT EXISTS states (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    url  TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS districts (
    id         INTEGER PRIMARY KEY,
    state_id   INTEGER NOT NULL REFERENCES states(id),
    name       TEXT NOT NULL,
    url        TEXT NOT NULL UNIQUE,      -- /india/villag/<D>
    census_url TEXT UNIQUE                -- /india/census/district/<D>
);
CREATE TABLE IF NOT EXISTS subdistricts (
    id          INTEGER PRIMARY KEY,
    district_id INTEGER NOT NULL REFERENCES districts(id),
    name        TEXT NOT NULL,
    type        TEXT,                     -- Tehsil / Taluk / Mandal ... (from village pages)
    url         TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS villages (
    id                 INTEGER PRIMARY KEY,
    subdistrict_id     INTEGER NOT NULL REFERENCES subdistricts(id),
    name               TEXT NOT NULL,
    url                TEXT NOT NULL UNIQUE,
    lgd_code           INTEGER,           -- only with --with-lgd
    pincode            TEXT,
    gram_panchayat     TEXT,
    subdistrict_hq_km  REAL,
    district_hq_km     REAL,
    nearest_town       TEXT,              -- nearest statutory town
    nearest_town_km    REAL,
    -- 2011 census population, stored as counts. The site's "%" figures are
    -- not all over the same base (female literacy % is of the *total*
    -- population, not of females), so recompute rates from counts.
    population         INTEGER,
    households         INTEGER,
    females            INTEGER,
    literates          INTEGER,
    female_literates   INTEGER,
    st_population      INTEGER,
    sc_population      INTEGER,
    working_pct        REAL,              -- the site gives no count for this one
    children_0_6       INTEGER,
    girls_0_6          INTEGER,
    -- 0 when the census has no population for it. The page still renders the
    -- template's default sentences ("School available", tap water) for these,
    -- so we keep their land use and raw text but write no facility facts.
    inhabited          INTEGER NOT NULL DEFAULT 1,
    -- power supply, hours per day
    power_domestic_summer_h    REAL,
    power_domestic_winter_h    REAL,
    power_agri_summer_h        REAL,
    power_agri_winter_h        REAL
);
CREATE INDEX IF NOT EXISTS villages_lgd ON villages(lgd_code);
CREATE INDEX IF NOT EXISTS villages_sd ON villages(subdistrict_id);

-- Facility dimension: one row per distinct (category, name) seen anywhere.
CREATE TABLE IF NOT EXISTS facilities (
    id       INTEGER PRIMARY KEY,
    category TEXT NOT NULL,               -- section heading: Education, Health ...
    name     TEXT NOT NULL,
    UNIQUE (category, name)
);
-- The fact table. One row per village per facility mentioned on its page.
-- status mirrors the Census Village Directory distance coding.
CREATE TABLE IF NOT EXISTS village_facilities (
    village_id    INTEGER NOT NULL REFERENCES villages(id),
    facility_id   INTEGER NOT NULL REFERENCES facilities(id),
    status        TEXT NOT NULL CHECK (status IN
                    ('in_village','absent','lt_5km','5_10km','gt_10km','nearest_place')),
    count         INTEGER,                -- e.g. "3 MBBS Doctor Practices"
    nearest_place TEXT,                   -- when status = nearest_place
    PRIMARY KEY (village_id, facility_id)
);
CREATE INDEX IF NOT EXISTS vf_facility ON village_facilities(facility_id, status);

CREATE TABLE IF NOT EXISTS land_use (
    village_id INTEGER NOT NULL REFERENCES villages(id),
    kind       TEXT NOT NULL,             -- "Total area", "Forest area", ...
    hectares   REAL NOT NULL,
    PRIMARY KEY (village_id, kind)
);
CREATE TABLE IF NOT EXISTS irrigation_sources (
    village_id INTEGER NOT NULL REFERENCES villages(id),
    source     TEXT NOT NULL,
    hectares   REAL NOT NULL,
    PRIMARY KEY (village_id, source)
);
CREATE TABLE IF NOT EXISTS village_commodities (
    village_id INTEGER NOT NULL REFERENCES villages(id),
    kind       TEXT NOT NULL CHECK (kind IN ('crop','manufactured','handicraft')),
    rank       INTEGER NOT NULL,          -- order listed on the page
    name       TEXT NOT NULL,
    PRIMARY KEY (village_id, kind, rank)
);

-- Raw section text, so nothing on the page is lost to a parser gap.
CREATE TABLE IF NOT EXISTS village_sections (
    village_id INTEGER NOT NULL REFERENCES villages(id),
    section    TEXT NOT NULL,
    text       TEXT NOT NULL,
    PRIMARY KEY (village_id, section)
);
-- Sentences no rule understood. This is the parser's to-do list:
--   SELECT section, sentence, COUNT(*) FROM unparsed_sentences
--   GROUP BY 1,2 ORDER BY 3 DESC LIMIT 30;
CREATE TABLE IF NOT EXISTS unparsed_sentences (
    village_id INTEGER NOT NULL REFERENCES villages(id),
    section    TEXT NOT NULL,
    sentence   TEXT NOT NULL
);
"""

CLEAN_TABLES = ("unparsed_sentences", "village_sections", "village_commodities",
                "irrigation_sources", "land_use", "village_facilities", "facilities",
                "villages", "subdistricts", "districts", "states")


def connect(db: Path) -> sqlite3.Connection:
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def shrink(html: str) -> bytes:
    html = re.sub(r"(?is)<script.*?</script>|<style.*?</style>|<!--.*?-->", "", html)
    return gzip.compress(re.sub(r"\s+", " ", html).encode())


def unshrink(blob: bytes) -> str:
    return gzip.decompress(blob).decode()


# --------------------------------------------------------------------------
# link extraction (runs during crawl, so we can keep walking)
# --------------------------------------------------------------------------

def clean_path(href: str) -> str | None:
    href = href.strip()  # hrefs on this site carry trailing spaces
    if not href or href.startswith(("javascript:", "#", "mailto:")):
        return None
    parts = urlsplit(urljoin(BASE, href))
    if parts.netloc not in ("www.onefivenine.com", "onefivenine.com"):
        return None
    return parts.path.rstrip() or "/"


def child_links(kind: str, url: str, html: str, with_lgd: bool = False):
    """Return (child_kind, path, label) for the next level down."""
    soup = BeautifulSoup(html, "html.parser")
    seg = url.strip("/").split("/")
    out: dict[str, tuple[str, str, str]] = {}
    for a in soup.find_all("a", href=True):
        path = clean_path(a["href"])
        if not path:
            continue
        p = path.strip("/").split("/")
        label = " ".join(a.get_text(" ", strip=True).split())
        child = None
        if kind == "index":
            if len(p) == 4 and p[:3] == ["india", "villag", "state"]:
                child = "state"
        elif kind == "state":
            if len(p) == 3 and p[:2] == ["india", "villag"] and p[2] != "state":
                child = "district"
        elif kind == "district":
            if len(p) == 4 and p[:3] == ["india", "census", "district"] and p[3] == seg[2]:
                child = "census_district"
            elif with_lgd and len(p) == 4 and p[:3] == seg[:3]:
                child = "block"
        elif kind == "census_district":
            if len(p) == 5 and p[:3] == ["india", "census", "subdistrict"] and p[3] == seg[3]:
                child = "census_subdistrict"
        elif kind == "census_subdistrict":
            if len(p) == 6 and p[:3] == ["india", "census", "village"] and p[3:5] == seg[3:5]:
                child = "census_village"
        elif kind == "block":
            if len(p) == 5 and p[:2] == ["india", "villages"] and p[2:4] == seg[2:4]:
                child = "village"
        if child and label and path not in out:
            out[path] = (child, path, label)
    return list(out.values())


# --------------------------------------------------------------------------
# crawl
# --------------------------------------------------------------------------

class Blocked(Exception):
    pass


class Fetcher:
    """One connection, one request at a time, with a delay that grows when
    the server says 429 and creeps back down while things are fine."""

    def __init__(self, delay: float):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "en"})
        self.base_delay = self.delay = delay
        self.last = 0.0

    def get(self, path: str) -> requests.Response:
        wait = self.delay * random.uniform(0.8, 1.3) - (time.monotonic() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.monotonic()
        r = self.s.get(BASE + path, timeout=30)
        body = r.text[:3000].lower()
        if r.status_code in (403, 503) and ("just a moment" in body or "cf-chl" in body):
            raise Blocked(f"Cloudflare challenge on {path}")
        return r

    def slow_down(self):
        self.delay = min(self.delay * 1.5, 30)

    def ok(self):
        self.delay = max(self.base_delay, self.delay * 0.98)


def enqueue(con, kind, url, parent, label):
    con.execute(
        "INSERT OR IGNORE INTO pages(url, kind, depth, parent_url, label) VALUES (?,?,?,?,?)",
        (url, kind, KINDS[kind], parent, label),
    )


def _norm(s: str) -> str:
    return s.lower().replace(" ", "-")


def in_scope(kind: str, label: str, url: str, args) -> bool:
    filters = {"state": args.state, "district": args.district,
               "census_subdistrict": args.subdistrict, "block": args.block}.get(kind)
    if not filters:
        return True
    slug = url.rsplit("/", 1)[-1]
    return any(_norm(f) in (_norm(label), _norm(slug)) for f in filters)


def cmd_crawl(args):
    con = connect(args.db)
    f = Fetcher(args.delay)

    robots = Robots(f.get("/robots.txt").text)
    for must_block in ("/india/village/x", "/foo.do?x", "/india/BusRoutes/x"):
        assert not robots.allowed(must_block), f"robots parser broken: {must_block}"

    enqueue(con, "index", ROOT, None, "India")
    # Re-scan stored listing pages against the *current* scope, so widening it
    # later (one district today, a whole state tomorrow) enqueues the new
    # children without refetching anything.
    for url, kind, blob in con.execute(
        "SELECT url, kind, html_gz FROM pages WHERE status='done' "
        "AND kind IN ('index','state','district','census_district')"
    ).fetchall():
        for ck, cu, cl in child_links(kind, url, unshrink(blob), args.with_lgd):
            if in_scope(ck, cl, cu, args):
                enqueue(con, ck, cu, url, cl)
    con.execute("UPDATE pages SET status='pending' WHERE status='failed' AND attempts < ?",
                (args.max_attempts,))
    con.commit()

    max_depth = KINDS[args.until]
    fetched = errors_in_row = 0
    started = time.monotonic()
    while args.limit is None or fetched < args.limit:
        row = con.execute(
            "SELECT url, kind FROM pages WHERE status='pending' AND depth <= ? "
            "ORDER BY depth, rowid LIMIT 1", (max_depth,)
        ).fetchone()
        if not row:
            break
        url, kind = row

        if not robots.allowed(url):
            con.execute("UPDATE pages SET status='blocked', error='robots.txt' WHERE url=?", (url,))
            con.commit()
            continue

        try:
            r = f.get(url)
            fetched += 1
            err = None
        except Blocked as e:
            print(f"\nSTOP: {e}. Not retrying; try later with a bigger --delay.", file=sys.stderr)
            break
        except requests.RequestException as e:
            r, err = None, repr(e)

        # 429: the server is telling us to slow down. Not the page's fault,
        # so don't burn an attempt; back off, slow the base rate, retry.
        if r is not None and r.status_code == 429:
            f.slow_down()
            ra = r.headers.get("Retry-After", "")
            pause = int(ra) if ra.isdigit() else 30
            print(f"  429 on {url}; pausing {pause}s, delay now {f.delay:.1f}s", file=sys.stderr)
            time.sleep(pause)
            continue

        if r is not None and r.status_code == 200:
            html = r.text
            marker = MUST_CONTAIN.get(kind)
            kids = child_links(kind, url, html, args.with_lgd)
            if (marker and not any(m in html for m in ((marker,) if isinstance(marker, str) else marker))) or (kind in ("census_district", "census_subdistrict") and not kids):
                status, note = "empty", "soft 404 / no expected content"
            else:
                status, note = "done", None
            con.execute(
                "UPDATE pages SET status=?, http_status=200, attempts=attempts+1, "
                "fetched_at=?, error=?, html_gz=? WHERE url=?",
                (status, now(), note, shrink(html), url),
            )
            for ck, cu, cl in kids:
                if in_scope(ck, cl, cu, args):
                    enqueue(con, ck, cu, url, cl)
            con.commit()
            f.ok()
            errors_in_row = 0
            rate = fetched / max(1e-9, time.monotonic() - started) * 3600
            print(f"[{fetched:>6}] {kind:<19} {status:<5} {url}  (+{len(kids)})  ~{rate:.0f}/h")
            continue

        code = r.status_code if r is not None else None
        err = err or f"HTTP {code}"
        con.execute(
            "UPDATE pages SET status='failed', http_status=?, attempts=attempts+1, error=? WHERE url=?",
            (code, err, url),
        )
        con.commit()
        print(f"[{fetched:>6}] FAIL {url}: {err}", file=sys.stderr)
        if code == 404:
            continue  # a dead link isn't the server pushing back
        errors_in_row += 1
        if errors_in_row >= 5:
            print("STOP: 5 failures in a row; something is wrong.", file=sys.stderr)
            break
        time.sleep(min(300, 5 * 2 ** errors_in_row))

    print_stats(con)


# --------------------------------------------------------------------------
# parsing helpers
# --------------------------------------------------------------------------

def _num(s, cast=float):
    m = re.search(r"-?\d[\d,]*(?:\.\d+)?", s or "")
    if not m:
        return None
    val = cast(float(m.group().replace(",", "")))
    return None if val < 0 else val  # the site prints -1.0 for "no data"


def _paren_count(s):
    """'49.3 %  ( 2151)' -> 2151"""
    m = re.search(r"\(\s*([\d,]+)\s*\)", s or "")
    return int(m.group(1).replace(",", "")) if m else None


def _text(node) -> str:
    if isinstance(node, Tag):
        node = node.get_text(" ", strip=True)
    return " ".join(str(node).split())


# Names that contain " and " themselves; protected before splitting lists.
COMPOUND_NAMES = ["Arts and Science"]


def split_list(s: str) -> list[str]:
    """'A, B and C' / 'A ;b ;c' -> ['A', 'B', 'C']"""
    for name in COMPOUND_NAMES:
        s = s.replace(name, name.replace(" and ", "\x00"))
    parts = re.split(r"\s*[,;]\s*|\s+and\s+", s.strip())
    return [p.strip().replace("\x00", " and ") for p in parts if p.strip()]


def split_sentences(text: str) -> list[str]:
    # Template sentences end either "word." or "Place ." (space before the
    # dot after a bolded place name).
    text = text.replace("&amp", "&")
    parts = re.split(r"\s*\.\s+|\s*\.\s*$", text)
    return [" ".join(p.split()) for p in parts if p and p.strip()]


BANDS = {"less than 5 km": "lt_5km", "5 - 10 km": "5_10km", "more than 10 km": "gt_10km"}
BAND_RX = r"(?P<band>less than 5 km|5 - 10 km|more than 10 km)"


def _facility_items(items: str) -> list[tuple[str, int | None]]:
    """Handle 'X, Y and Z Schools' and '1 Family Welfare centre , 3 MBBS ...'."""
    suffix = ""
    m = re.match(r"^(.*\S)\s+Schools$", items)
    if m:
        items, suffix = m.group(1), " School"
    out = []
    for it in split_list(items):
        if re.match(r"^NA\b", it):  # uninhabited villages: "NA Comunity Health care centre"
            continue
        c = re.match(r"^(\d+)\s+(.+)$", it)
        count, name = (int(c.group(1)), c.group(2)) if c else (None, it)
        name = re.sub(r"^Nearest\s+", "", name)
        if suffix and not name.lower().endswith("school"):
            name += suffix
        out.append((name.strip(), count))
    return out


# Rules for one sentence -> list of facility facts. First match wins.
# Each: (regex, status or None to take it from the band group, kind)
FACILITY_RULES: list[tuple[re.Pattern, str | None]] = [
    # "No Mobile Coverage is available in this village and nearest Mobile Coverage Avilable in 5 - 10 km"
    (re.compile(r"^No (?P<items>.+?) is available in this village and nearest .+? A[v]?[a]?ilable in " + BAND_RX + r"$", re.I), None),
    # "There is no Railway Station in less than 10 km" / "No Nearest State Highway in less than 10 km"
    (re.compile(r"^(?:There is no|No)\s+(?:Nearest\s+)?(?P<items>.+?) in less than 10 km$", re.I), "gt_10km"),
    # "Nearest ATM is in 5 - 10 km" / "Nearest Bus service available in less than 5 km"
    (re.compile(r"^Nearest (?P<items>.+?) (?:is|are|available) in " + BAND_RX + r"$", re.I), None),
    # "Nearest Govt Engineering College is in Dwarahat"
    (re.compile(r"^Nearest (?P<items>.+?) (?:is|are) in (?P<place>.+)$", re.I), "nearest_place"),
    # "No Drainage System Available in this Village"
    (re.compile(r"^No (?P<items>.+?) (?:is )?available in this village$", re.I), "absent"),
    # "... Schools are available in this Village" / "Cooperative Bank available in this village"
    # "Animal Driven Carts are there in this Village" / "District Road passes through this village"
    (re.compile(r"^(?P<items>.+?) (?:(?:is|are) )?(?:available in|are there in|passes through) this village$", re.I), "in_village"),
    # "LandLine available" / "Mobile Coverage is available"
    (re.compile(r"^(?P<items>.+?) (?:is )?available$", re.I), "in_village"),
    # "UnCovered Well is other Drinking Water sources"
    (re.compile(r"^(?P<items>.+?) (?:is|are) other Drinking Water sources$", re.I), "in_village"),
    # "Pucca road, Kuccha Road and Foot Path are other Roads and Transportation within the village"
    (re.compile(r"^(?P<items>.+?) (?:is|are) other Roads and Transportation within the village$", re.I), "in_village"),
    # "There is no system to Collect garbage on street"
    (re.compile(r"^There is no (?P<items>system to Collect garbage on street)$", re.I), "absent"),
]

# Sentences that carry attributes, not facilities. Each returns a dict of
# village columns, or rows for side tables.
POWER_AGRI = re.compile(r"(\d+(?:\.\d+)?) hours? agricultural power supply in summer and (\d+(?:\.\d+)?) hours? agricultural power supply in winter", re.I)
POWER_DOM = re.compile(r"(\d+(?:\.\d+)?) hours? power supply in summer and (\d+(?:\.\d+)?) hours? power supply in winter", re.I)
# Try the multi-word labels first so "Bhikiyasin Total area" yields "Total area".
AREA = re.compile(r"\b(Total Water fall area|Total irrigated area|Total unirrigated area|"
                  r"Culturable waste land area|Non-Agricultural area|[A-Z][a-z-]+ area)\s+is\s+([\d.]+) hectares")


def parse_census_village(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    wrapper = soup.find("div", class_="wrapper")
    if wrapper is None or "Census Parameter" not in wrapper.get_text():
        wrapper = next(w for w in soup.find_all("div", class_="wrapper") if "Census Parameter" in w.get_text())

    v: dict = {}
    facts: list[tuple[str, str, str, int | None, str | None]] = []  # (category, name, status, count, place)
    land, irrigation, commodities, unparsed, sections = [], [], [], [], {}

    h3 = wrapper.find("h3")
    v["name"] = re.sub(r"\s+Village\s+Details\s*$", "", _text(h3)).strip() if h3 else None

    intro = wrapper.find("p")
    intro_t = _text(intro) if intro else ""
    m = re.search(r"Pin code is (\d{6})", intro_t)
    v["pincode"] = m.group(1) if m else None
    m = re.search(r"is a Village in (.+?) (\w+)\s*,\s*(.+?) district and (.+?) State", intro_t)
    v["_subdistrict_type"] = m.group(2) if m else None

    # census table
    census = {}
    table = wrapper.find("table")
    for tr in table.find_all("tr") if table else []:
        tds = tr.find_all("td")
        if len(tds) == 2 and "Census Parameter" not in tds[0].get_text():
            census[" ".join(_text(tds[0]).split())] = _text(tds[1])

    def c(prefix):
        return next((val for k, val in census.items() if k.lower().startswith(prefix.lower())), None)

    v.update(
        population=_num(c("Total Population"), int),
        households=_num(c("Total No of Houses"), int),
        females=_paren_count(c("Female Population")),
        literates=_paren_count(c("Total Literacy")),
        female_literates=_paren_count(c("Female Literacy")),
        st_population=_paren_count(c("Scheduled Tribes")),
        sc_population=_paren_count(c("Scheduled Caste")),
        working_pct=_num(c("Working Population")),
        children_0_6=_num(c("Child(0 -6)"), int),
        girls_0_6=_paren_count(c("Girl Child")),
    )

    # Split the rest by <h3> headings. Text between one h3 and the next is
    # that section's body.
    current = None
    buf: list[str] = []
    for node in (table.next_siblings if table else []):
        if isinstance(node, Tag) and node.name == "h3":
            if current:
                sections[current] = " ".join(" ".join(buf).split())
            current, buf = _text(node), []
        elif current:
            buf.append(_text(node))
    if current:
        sections[current] = " ".join(" ".join(buf).split())

    for section, text in sections.items():
        if not text:
            continue
        if section.startswith("Location"):
            for pat, key, cast in [
                (r"Gram Panchayath name is (.+?)\s*\.", "gram_panchayat", str),
                (r"is ([\d.]+) km distance from Sub District HeadQuarter", "subdistrict_hq_km", float),
                (r"([\d.]+) km distance from\s+District HeadQuarter", "district_hq_km", float),
                (r"Nearest Statutory Town is (.+?) in", "nearest_town", str),
                (r"Nearest Statutory Town is .+? in ([\d.]+) km", "nearest_town_km", float),
            ]:
                m = re.search(pat, text)
                v[key] = cast(m.group(1).strip()) if m else None
            # the template glues words: "...hectares andTotal Water fall area"
            for kind, ha in AREA.findall(re.sub(r"and(?=[A-Z])", "and ", text)):
                land.append((kind, float(ha)))
            continue

        if section == "Agriculture":
            m = POWER_AGRI.search(text)
            if m:
                v["power_agri_summer_h"], v["power_agri_winter_h"] = float(m.group(1)), float(m.group(2))
                text = POWER_AGRI.sub("", text)
            m = re.search(r"Total irrigated area in this village is [\d.]+ hectares from (.+?) (?:are|is) the Sources? of irrigation", text)
            if m:
                for src, ha in re.findall(r"(?:from\s+)?(.+?)\s+([\d.]+) hectares(?:\s+and\s+|$)", m.group(1)):
                    irrigation.append((src.strip(), float(ha)))
                text = text.replace(m.group(0), "")
            for sentence in split_sentences(text):
                if sentence.strip(" .") in ("", "is available in this village"):
                    continue
                if re.match(r"^Total irrigated area in this village is [\d.]+ hectares$", sentence):
                    continue  # already in land_use from the Location section
                m = re.match(r"^(.+?) HandiCraft items? (?:is|are) in this village$", sentence, re.I)
                if m:
                    commodities += [("handicraft", x) for x in split_list(m.group(1))]
                    continue
                m = re.match(r"^(.+?) (?:is|are) agriculture commodities grow in this village$", sentence)
                if m:
                    commodities += [("crop", x) for x in split_list(m.group(1))]
                    continue
                m = re.match(r"^(.+?) (?:is|are) Products? Manufactured in this village$", sentence, re.I)
                if m:
                    commodities += [("manufactured", x) for x in split_list(m.group(1))]
                    continue
                unparsed.append((section, sentence))
            continue

        if section == "Other Amenities":
            m = POWER_DOM.search(text)
            if m:
                v["power_domestic_summer_h"], v["power_domestic_winter_h"] = float(m.group(1)), float(m.group(2))
            m = re.search(r",\s*([^,].*?)\s+(?:is|are)\s+the other amenities in the village", text)
            if m:
                facts += [(section, n, "in_village", cnt, None) for n, cnt in _facility_items(m.group(1))]
            continue

        if section == "Drinking-Water and Sanitation":
            # "Treated Tap Water Supply all round the year and in summer also available."
            # "Treated Tap Water Supply all round the year and in summer also available."
            # Both treated and untreated sentences can appear.
            for m in list(re.finditer(r"\b(Treated|Untreated) Tap Water Supply ([^.]*?)\s*available\.", text)):
                facts.append((section, f"{m.group(1)} Tap Water", "in_village", None, None))
                text = text.replace(m.group(0), "")
            m = re.search(r"Drain water is discharged (.+?)\.", text)
            if m:
                facts.append((section, f"Drain water discharged {m.group(1)}", "in_village", None, None))
                text = text.replace(m.group(0), "")

        for sentence in split_sentences(text):
            # Template glitch: "Open Drainage System No Drainage System Available
            # in this Village" says both things. Don't guess; leave it for review.
            if re.search(r"\S\s+No\s+\w+.*available", sentence, re.I) and not sentence.startswith("No "):
                unparsed.append((section, sentence))
                continue
            for rx, status in FACILITY_RULES:
                m = rx.match(sentence)
                if m:
                    st = status or BANDS[m.group("band")]
                    place = m.group("place").strip() if "place" in rx.groupindex else None
                    for name, cnt in _facility_items(m.group("items")):
                        facts.append((section, name, st, cnt, place))
                    break
            else:
                unparsed.append((section, sentence))

    return dict(village=v, facts=facts, land=land, irrigation=irrigation,
                commodities=commodities, sections=sections, unparsed=unparsed)


def parse_lgd_village(html: str) -> tuple[int | None, str | None]:
    """From a regular /india/villages/... page: (LGD code, census page path)."""
    soup = BeautifulSoup(html, "html.parser")
    code = None
    for span in soup.select("span.bodytextGreenBold"):
        if _text(span).startswith("LGD Code"):
            code = _num(_text(span.next_sibling), int)
            break
    a = soup.find("a", href=re.compile(r"/india/census/village/"))
    return code, (clean_path(a["href"]) if a else None)


# --------------------------------------------------------------------------
# parse: pages -> clean tables
# --------------------------------------------------------------------------

def cmd_parse(args):
    con = connect(args.db)
    with con:
        # Drop and recreate, so schema changes made in SCHEMA take effect.
        for t in CLEAN_TABLES:
            con.execute(f"DROP TABLE IF EXISTS {t}")
    con.executescript(SCHEMA)
    with con:
        con.execute("INSERT INTO states(name, url) SELECT label, url FROM pages "
                    "WHERE kind='state' AND status='done'")
        con.execute("""
            INSERT INTO districts(state_id, name, url, census_url)
            SELECT s.id, p.label, p.url,
                   (SELECT c.url FROM pages c WHERE c.parent_url = p.url
                     AND c.kind='census_district' AND c.status='done')
            FROM pages p JOIN states s ON s.url = p.parent_url
            WHERE p.kind='district' AND p.status='done'""")
        con.execute("""
            INSERT INTO subdistricts(district_id, name, url)
            SELECT d.id, p.label, p.url
            FROM pages p JOIN districts d ON d.census_url = p.parent_url
            WHERE p.kind='census_subdistrict' AND p.status='done'""")

    fac_ids: dict[tuple[str, str], int] = {}

    def fac_id(cat, name):
        key = (cat, name)
        if key not in fac_ids:
            cur = con.execute("INSERT INTO facilities(category, name) VALUES (?,?)", key)
            fac_ids[key] = cur.lastrowid
        return fac_ids[key]

    sd_ids = dict(con.execute("SELECT url, id FROM subdistricts"))
    n = bad = 0
    rows = con.execute(
        "SELECT url, parent_url, label, html_gz FROM pages WHERE kind='census_village' AND status='done'"
    ).fetchall()
    con.execute("BEGIN")
    for url, parent, label, blob in rows:
        if parent not in sd_ids:
            continue
        try:
            d = parse_census_village(unshrink(blob))
        except Exception as e:  # one odd page shouldn't sink the run
            bad += 1
            print(f"parse error {url}: {e!r}", file=sys.stderr)
            continue
        v = d["village"]
        sd_type = v.pop("_subdistrict_type", None)
        if sd_type:
            con.execute("UPDATE subdistricts SET type=? WHERE id=? AND type IS NULL", (sd_type, sd_ids[parent]))
        v["name"] = v.get("name") or label
        v["inhabited"] = int(v.get("population") is not None)
        if not v["inhabited"]:
            d["facts"] = []
        cols = ["subdistrict_id", "url", *v.keys()]
        cur = con.execute(
            f"INSERT INTO villages({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
            (sd_ids[parent], url, *v.values()),
        )
        vid = cur.lastrowid
        seen = set()
        for cat, name, status, cnt, place in d["facts"]:
            fid = fac_id(cat, name)
            if fid in seen:  # same facility twice on one page: keep the first
                continue
            seen.add(fid)
            con.execute("INSERT INTO village_facilities VALUES (?,?,?,?,?)", (vid, fid, status, cnt, place))
        con.executemany("INSERT OR IGNORE INTO land_use VALUES (?,?,?)", [(vid, k, h) for k, h in d["land"]])
        con.executemany("INSERT OR IGNORE INTO irrigation_sources VALUES (?,?,?)", [(vid, s, h) for s, h in d["irrigation"]])
        con.executemany("INSERT INTO village_commodities VALUES (?,?,?,?)",
                        [(vid, k, i, name) for i, (k, name) in enumerate(d["commodities"])])
        con.executemany("INSERT INTO village_sections VALUES (?,?,?)", [(vid, s, t) for s, t in d["sections"].items()])
        con.executemany("INSERT INTO unparsed_sentences VALUES (?,?,?)", [(vid, s, t) for s, t in d["unparsed"]])
        n += 1
    con.commit()

    # LGD codes, if the optional path was crawled
    lgd = 0
    for (blob,) in con.execute("SELECT html_gz FROM pages WHERE kind='village' AND status='done'").fetchall():
        code, census_url = parse_lgd_village(unshrink(blob))
        if code and census_url:
            lgd += con.execute("UPDATE villages SET lgd_code=? WHERE url=?", (code, census_url)).rowcount
    con.commit()

    print(f"parsed {n} census villages ({bad} errors), {lgd} LGD codes attached")
    print_stats(con)


# --------------------------------------------------------------------------
# stats / export
# --------------------------------------------------------------------------

def print_stats(con):
    print("\npages by kind/status:")
    for kind, status, cnt in con.execute(
        "SELECT kind, status, COUNT(*) FROM pages GROUP BY kind, status ORDER BY MIN(depth), kind, status"
    ):
        print(f"  {kind:<19} {status:<8} {cnt:>8}")
    v, f, u = con.execute(
        "SELECT (SELECT COUNT(*) FROM villages), (SELECT COUNT(*) FROM village_facilities), "
        "(SELECT COUNT(*) FROM unparsed_sentences)").fetchone()
    if v:
        print(f"\nvillages: {v}   facility facts: {f}   unparsed sentences: {u}")


def cmd_stats(args):
    print_stats(connect(args.db))


EXPORTS = {
    "villages": """
        SELECT s.name AS state, d.name AS district, sd.name AS subdistrict, v.*
        FROM villages v JOIN subdistricts sd ON sd.id = v.subdistrict_id
        JOIN districts d ON d.id = sd.district_id JOIN states s ON s.id = d.state_id
        ORDER BY 1, 2, 3, v.name""",
    "village_facilities": """
        SELECT vf.village_id, f.category, f.name AS facility, vf.status, vf.count, vf.nearest_place
        FROM village_facilities vf JOIN facilities f ON f.id = vf.facility_id
        ORDER BY 1, 2, 3""",
    "land_use": "SELECT * FROM land_use ORDER BY 1, 2",
    "irrigation_sources": "SELECT * FROM irrigation_sources ORDER BY 1, 2",
    "village_commodities": "SELECT * FROM village_commodities ORDER BY 1, 2, 3",
}


def cmd_export(args):
    con = connect(args.db)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, q in EXPORTS.items():
        cur = con.execute(q)
        with (out / f"{name}.csv").open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow([d[0] for d in cur.description])
            w.writerows(cur)
        print(f"wrote {out / name}.csv")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("crawl", help="fetch pages (resumable; Ctrl-C any time)")
    c.add_argument("--state", action="append", help="limit to state(s), by name or slug; repeatable")
    c.add_argument("--district", action="append", help="limit to district(s); repeatable")
    c.add_argument("--subdistrict", action="append", help="limit to census sub-district(s); repeatable")
    c.add_argument("--block", action="append", help="limit to block(s) on the --with-lgd path")
    c.add_argument("--with-lgd", action="store_true",
                   help="also crawl the site's own village pages for LGD codes (~2x the requests)")
    c.add_argument("--until", choices=list(KINDS), default="census_village",
                   help="don't fetch pages deeper than this kind (e.g. census_subdistrict = discovery only)")
    c.add_argument("--delay", type=float, default=2.5, help="base seconds between requests (default 2.5)")
    c.add_argument("--limit", type=int, help="max pages to fetch this run")
    c.add_argument("--max-attempts", type=int, default=3)
    c.set_defaults(fn=cmd_crawl)

    sub.add_parser("parse", help="rebuild clean tables from stored HTML").set_defaults(fn=cmd_parse)
    sub.add_parser("stats").set_defaults(fn=cmd_stats)
    e = sub.add_parser("export", help="write CSVs of the clean tables")
    e.add_argument("out")
    e.set_defaults(fn=cmd_export)

    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
