# onefivenine census village crawler

A slow, resumable crawler for the 2011-census village pages on onefivenine.com
(e.g. `/india/census/village/Almora/BHIKIYASAIN/Bhikiyasin`), storing them in a
relational SQLite database.

```bash
uv run crawl.py crawl --state Uttarakhand --district Almora --subdistrict BHIKIYASAIN
uv run crawl.py parse
uv run crawl.py stats
uv run crawl.py export out/
```

`crawl` can be stopped with Ctrl-C at any point and re-run; it picks up where it
stopped. Widen the scope by re-running with fewer filters (drop `--subdistrict`,
then `--district`): stored listing pages get re-scanned, so nothing is refetched.

## Before you crawl a lot of it

The data on these pages is the Census 2011 **Village Directory** and **Primary
Census Abstract**, rendered into sentences by a template. The government publishes
both as per-state spreadsheets (censusindia.gov.in, also mirrored on data.gov.in).
If what you want is the data rather than the exercise, those files are cleaner
than anything we can reverse out of prose: they have the census village code,
exact distance codes and the columns the template leaves out. I'd check them
first for anything bigger than a few districts.

robots.txt allows the paths we use for `User-agent: *` but sets
`Content-Signal: ai-train=no`, so don't feed this into model training.

## How the site is laid out

```
/india/villages/                              36 states/UTs
/india/villag/state/<State>                   districts
/india/villag/<District>                      has a link to the census district
/india/census/district/<District>             census sub-districts (tehsils)
/india/census/subdistrict/<D>/<SubDistrict>   every village, one page, no pagination
/india/census/village/<D>/<SD>/<Village>      the data
```

There's no census page above district (`/india/census/state/...` returns the
generic page), so we enter the census tree from the site's regular district pages.

## Decisions, and why

**Fetch and parse are separate commands.** `crawl` stores each page's HTML
(scripts and styles stripped, gzipped, ~9 KB a page) in the `pages` table and
only extracts links. `parse` throws away and rebuilds every clean table from
that stored HTML. A parser bug costs a re-parse (seconds), never a re-crawl
(days). This is the decision I'd keep in any scraper.

**The crawl frontier is a SQLite table.** Every URL is a row with a status
(`pending/done/failed/empty/blocked`), so resuming, retrying and seeing progress
are all just queries. Shallower pages are fetched first, so a scope is fully
discovered before the long run of village pages starts.

**Our own robots.txt check.** Python's `urllib.robotparser` gets this site wrong:
there are two `User-agent: *` groups (Cloudflare's `Allow: /`, then the site's
real `Disallow`s) and robotparser only reads the first, so it would allow
`/india/village/`. It also doesn't understand `*` wildcards. The `Robots` class
merges all `*` groups and uses longest-match, and the crawler asserts on a few
known-blocked paths at startup.

**2.5 s between requests, and it adapts.** At 1 req/s the site started answering
429 after about 70 requests. On a 429 the crawler pauses (honouring
`Retry-After`), multiplies its delay by 1.5, and creeps back toward the base
delay while things are fine. A Cloudflare challenge page stops the crawl outright
instead of retrying into it.

**Soft 404s are detected by content.** The site answers unknown URLs with HTTP
200 and a generic 157 KB page. A census village page without a population table,
or a census listing page with no children, is marked `empty` rather than `done`.

**Names come from link text, parents from the path we walked.** Slugs aren't
names: duplicate district names get a suffix (`/india/villag/Hamirpur` is
Himachal's, `/india/villag/Hamirpur-Uttar-Pradesh` is UP's), and characters are
escaped oddly (`Anjuna-_3act_4a` is "Anjuna (ct)"). So nothing is parsed out of
URLs.

**Facilities are a fact table, not columns.** The amenity sentences all reduce to
"facility X has status S for village V", where S is the Village Directory's own
coding: `in_village`, `absent`, `lt_5km`, `5_10km`, `gt_10km`, or
`nearest_place` with a town name. So the schema is `facilities` (a dimension,
one row per distinct facility) and `village_facilities` (the facts), instead of a
hundred mostly-empty columns. Rates are left out of `villages`; we store counts
and you compute rates.

## Tables

| table | one row per |
|---|---|
| `states`, `districts`, `subdistricts`, `villages` | the hierarchy; `villages` also has population counts, distances, power hours |
| `facilities` | distinct (category, facility), e.g. (Education, Govt Primary School) |
| `village_facilities` | village × facility: status, count, nearest place |
| `land_use` | village × land kind (Total area, Forest area, ...), hectares |
| `irrigation_sources` | village × source, hectares |
| `village_commodities` | village × crop / manufactured product, in page order |
| `village_sections` | raw text of every section, so nothing is lost |
| `unparsed_sentences` | sentences no rule understood |
| `pages` | crawl state + stored HTML |

Example: which Bhikiyasain villages have no bus service within 10 km?

```sql
SELECT v.name, v.population
FROM village_facilities vf
JOIN facilities f ON f.id = vf.facility_id
JOIN villages v   ON v.id = vf.village_id
WHERE f.name LIKE '%Bus service%' AND vf.status = 'gt_10km'
ORDER BY v.population DESC;
```

## Improving the parser

The amenity text is template output, and the template has variants and bugs
(Baraipur's page says "Open Drainage System No Drainage System Available"). Every
sentence the rules in `FACILITY_RULES` don't recognise goes to
`unparsed_sentences`. The loop is:

```sql
SELECT section, sentence, COUNT(*) n FROM unparsed_sentences
GROUP BY 1, 2 ORDER BY n DESC LIMIT 30;
```

then add or fix a rule in `crawl.py`, `uv run crawl.py parse`, repeat. No
refetching. I've only seen pages from Goa, Varanasi and Almora so far, so expect
new variants from other states.

## First real run: Bhikiyasain tehsil (Almora)

387 village pages plus 5 listing pages, at about 1,375 pages an hour, with no 429s
at the 2.5 s base delay. Parsing gave 11,450 facility facts across 65 facilities,
1,479 land-use rows and 1,098 crops/products, with 0 parse errors.

The unparsed log started at 58 sentences: a singular irrigation sentence ("is
the Source of irrigation") and a "HandiCraft item" sentence. Both got rules, and
it's at 0 now, but that's for one hill tehsil. Expect more variants elsewhere.

The bigger finding was 21 **uninhabited villages**. The census lists them with
no population, and the page renders that as `-1.0 %` and empty counts, along with
the template's default sentences: "School available in this Village", both
treated *and* untreated tap water, and `NA Comunity Health care centre , NA …`.
The first parser stored all of that as facilities present in the village. Now
`-1` becomes NULL, `NA` items are skipped, and villages with no population get
`inhabited = 0`, keep their land use and raw text, and get no facility facts.

## Sharp edges

- **No village code on census pages.** They show a pin code but not the census /
  LGD village code, so `villages.lgd_code` is empty unless you also crawl with
  `--with-lgd`, which walks the site's regular village pages (about twice the
  requests) and joins them through the link those pages carry to their census
  page. Without a code, a village is identified by its URL.
- **Duplicate village names inside one tehsil** would share a slug, and I haven't
  checked how the site handles that. Census tehsils do have repeated names.
- Facility names are kept as the site writes them, typos included ("Comunity
  Health care centre"). "Bus service" and "Public Bus service" appear as separate
  facilities because the template uses both and I can't tell if they mean the same.
- "Total Water fall area" is what the page says. I don't know which Village
  Directory column that is.
- Scale: about 6.4 lakh census villages at 2.5 s each is roughly 18 days for all
  of India from one connection. A state is hours to a day or two.
