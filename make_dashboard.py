#!/usr/bin/env python3
"""Build a self-contained HTML dashboard from the batch SQLite DB.

Usage:
    python make_dashboard.py --db data/batch/onefivenine_alappuzha.sqlite \
        --out data/batch/alappuzha_dashboard.html
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path


SCHEMA_DOC = [
    {
        "table": "geo_node",
        "what": "Every geographic entity (state, district, taluk, village/hamlet/locality, pin, census units).",
        "fields": [
            ("id", "TEXT PK", "Canonical key: <type>:<canonical URL path>, e.g. village:/india/villages/Alappuzha/Chengannur/Cheriyanad"),
            ("type", "TEXT", "state | district | taluk | village | pin | census_district | census_subdistrict"),
            ("name", "TEXT", "Display name from the page"),
            ("parent_id", "TEXT -> geo_node.id", "Hierarchy parent (village→taluk→district→state)"),
            ("state_id / district_id / taluk_id", "TEXT", "Denormalised ancestors for fast descendant queries"),
            ("kind", "TEXT", "Settlement class: official_village, other_village, hamlet, locality, village"),
            ("canonical_url", "TEXT", "Final URL after redirects"),
            ("lgd_code / census_code", "TEXT", "Reserved for Tier-2 detail pages"),
            ("lat / lng", "REAL", "Reserved for detail pages"),
            ("attrs", "JSON", "Extra page data: demographics, languages, politics, nearby, section info, multiple kinds"),
            ("first_seen_at / last_seen_at", "TIMESTAMP", "Provenance / refresh tracking"),
        ],
    },
    {
        "table": "geo_edge",
        "what": "Typed cross-links between entities (no hierarchy duplication; an edge is one row even if many pages show it).",
        "fields": [
            ("src_type, src_id", "TEXT", "Source entity (e.g. taluk:/india/villag/Alappuzha/Chengannur)"),
            ("dst_type, dst_id", "TEXT", "Target entity (e.g. pin:688540, bank:CNRB0002913, poi:205416)"),
            ("rel", "TEXT", "has_pin, has_bank, has_school, has_college, has_poi, pin_covers, pin_neighbor, nearby_*, other_route, census_of …"),
            ("attrs", "JSON", "Edge-only fields (place name, IFSC MICR, distance_km, category …)"),
            ("first_seen_at / last_seen_at", "TIMESTAMP", "Provenance / refresh tracking"),
        ],
    },
    {
        "table": "geo_edge_source",
        "what": "Every page/ordinal that asserted an edge (separate from the edge key).",
        "fields": [
            ("src_type, src_id, dst_type, dst_id, rel", "TEXT PK", "Edge key"),
            ("page_url", "TEXT PK", "Page where the edge appears"),
            ("ordinal", "INT PK", "Position on page (-1 when unordered)"),
        ],
    },
    {
        "table": "listing_item",
        "what": "Lossless record of every content-section entry shown on a page (navigation/ads/footer excluded).",
        "fields": [
            ("page_url", "TEXT PK", "Source page"),
            ("section", "TEXT PK", "Content section key: villages.official, villages.hamlets, pin_codes, banks, poi:ATMs, companies, post_offices …"),
            ("ordinal", "INT PK", "1-based order within section"),
            ("label", "TEXT", "Exact displayed text"),
            ("href", "TEXT", "Canonical link if any"),
            ("resolved_node_id / entity id", "TEXT", "Resolved entity key (NULL when unresolved/review)"),
            ("raw", "JSON", "Original attributes (kind, PIN, address, place_id, category …)"),
        ],
    },
    {
        "table": "school / college",
        "what": "Education directory rows from mandal school/college list pages.",
        "fields": [
            ("id", "TEXT PK", "school:<numeric id> / college:<numeric id>"),
            ("name, address", "TEXT", "Institution name and address text"),
            ("state, district, taluk, village", "TEXT", "Location hierarchy"),
            ("pin, post_office", "TEXT", "Postal fields parsed from 'Pin- / Post -'"),
            ("url, page_url", "TEXT", "Detail URL and source list page"),
        ],
    },
    {
        "table": "post_office",
        "what": "Post offices listed on PIN pages.",
        "fields": [
            ("id", "TEXT PK", "post_office:<pin>:<slug>"),
            ("pin, name, type, state, district", "TEXT", "Office record (type: Sub office / Branch office / Post office)"),
        ],
    },
    {
        "table": "pin_company",
        "what": "Registered companies and LLPs/foreign companies listed under a PIN.",
        "fields": [
            ("id", "TEXT PK", "pin_company:<pin>:<slug>"),
            ("pin", "TEXT", "PIN code"),
            ("name, address", "TEXT", "Company name and address"),
            ("category, kind, section", "TEXT", "registered_company | llp_foreign_company"),
        ],
    },
    {
        "table": "bus_route / bus_stop",
        "what": "City bus routes and ordered stops parsed from route pages.",
        "fields": [
            ("bus_route.id", "TEXT PK", "route:<operator>:<numeric id>"),
            ("route_no, route_name", "TEXT", "Route number and 'from to to' name"),
            ("from_stage, to_stage, city, operator", "TEXT", "Route metadata"),
            ("distance_km, stated_stops", "NUMBER", "Distance and page-stated stop count"),
            ("bus_stop (id, route_id, seq, name, stage_id, stage_url, role)", "COLUMNS", "Ordered stops: start / stop / end"),
        ],
    },
    {
        "table": "district_totals / subdistrict_population",
        "what": "Census district page totals and subdistrict population/house rows.",
        "fields": [
            ("district_totals: total/rural/urban × population/male/female", "INTEGER", "District census totals"),
            ("subdistrict_population: name, total_population, houses", "TEXT/INT", "One row per census subdistrict"),
            ("census_district_id, node_id, state_name, district_name, source_url", "TEXT", "Provenance and crosswalk"),
        ],
    },
    {
        "table": "page",
        "what": "Provenance of every fetched page.",
        "fields": [
            ("url / canonical_url", "TEXT PK", "Final URL after redirects"),
            ("entity_type", "TEXT", "Parser type (mandal, pin, school_list, bus_route, census_district, state_page, district_page)"),
            ("fetched_at, status", "TIMESTAMP/INT", "Fetch metadata"),
            ("content_hash", "TEXT", "sha256 of HTML for change detection/refresh"),
            ("raw_key", "TEXT", "Path/key of gzipped raw HTML archive"),
        ],
    },
]

PAGE_TYPES = [
    ("mandal", "Taluk/mandal hub page", "/india/villag/<District>/<Taluk>",
     "State/district/taluk nodes; village/hamlet/locality nodes by kind; pin & bank edges; college/school directory; POIs; companies/LLPs; demographics/languages/politics/nearby; content listings."),
    ("pin", "PIN code page", "/india/pincode/<6 digits>",
     "PIN node; villages/localities per mandal (pin_covers edges); post offices; neighbouring PINs; India Post areas; companies/LLPs; stated-count validation."),
    ("school_list", "Mandal school/college list", "/india/info/*_Mandal_(Schools|Colleges).html",
     "School/college rows with numeric id, hierarchy, PIN, post office, detail URL; taluk→institution edges."),
    ("bus_route", "City bus route page", "/india/BusRouteStage/..._Route.htm",
     "Route metadata; ordered stops (seq, stage id/url); other routes + route→route edges."),
    ("census_district", "Census district page", "/india/census/district/<District>",
     "Census district node + subdistrict nodes; district totals; subdistrict population/house rows; census→admin crosswalk edge."),
    ("state_page", "State page", "/india/villag/state/<State>",
     "State node, district nodes, state→district edges, district listings."),
    ("district_page", "District page", "/india/villag/<District>",
     "District node, taluk nodes/edges, village list link, PIN codes, nearby cities/districts/airports/rail, census links."),
]


def build(db_path: str, out_path: str):
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row

    def q(sql, *a):
        return [dict(r) for r in con.execute(sql, *a).fetchall()]

    def one(sql, *a):
        return con.execute(sql, *a).fetchone()[0]

    tables = [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    counts = {t: one(f"SELECT COUNT(*) FROM {t}") for t in tables}

    nodes_by_type = q("SELECT type, COUNT(*) n FROM geo_node GROUP BY type ORDER BY n DESC")
    village_kinds = q("SELECT kind, COUNT(*) n FROM geo_node WHERE type='village' GROUP BY kind ORDER BY n DESC")
    edge_rels = q("SELECT rel, COUNT(*) n FROM geo_edge GROUP BY rel ORDER BY n DESC")
    listing_sections = q("SELECT section, COUNT(*) n FROM listing_item GROUP BY section ORDER BY n DESC")
    pages_by_type = q("SELECT entity_type, COUNT(*) n FROM page GROUP BY entity_type ORDER BY n DESC")

    taluks = q("SELECT id, name FROM geo_node WHERE type='taluk' ORDER BY name")
    for t in taluks:
        t["children"] = q(
            "SELECT kind, COUNT(*) n FROM geo_node WHERE parent_id=? AND type='village' GROUP BY kind ORDER BY n DESC",
            (t["id"],),
        )
        t["schools"] = one("SELECT COUNT(*) FROM school WHERE taluk=(SELECT name FROM geo_node WHERE id=?)", (t["id"],))
    villages = q("""SELECT id, name, kind, taluk_id FROM geo_node
                    WHERE type='village' ORDER BY name LIMIT 5000""")
    schools = q("SELECT id,name,state,district,taluk,village,pin,post_office,address,url FROM school ORDER BY name")
    colleges = q("SELECT id,name,state,district,taluk,village,pin,address,url FROM college ORDER BY name")
    post_offices = q("SELECT pin,name,type,state,district FROM post_office ORDER BY pin,name")
    companies = q("SELECT pin,name,category,kind,address FROM pin_company ORDER BY pin,name LIMIT 500")
    total_companies = counts.get("pin_company", 0)
    bus_routes = q("SELECT id,route_no,route_name,from_stage,to_stage,city,operator,distance_km,stated_stops FROM bus_route ORDER BY city,route_no")
    stops = q("SELECT route_id,seq,name,stage_id,role FROM bus_stop ORDER BY route_id,seq")
    stops_by_route = defaultdict(list)
    for s in stops:
        stops_by_route[s["route_id"]].append(s)
    for r in bus_routes:
        r["stops"] = stops_by_route.get(r["id"], [])
        r["n_stops"] = len(r["stops"])
    pages = q("SELECT url,entity_type,status,fetched_at,content_hash,raw_key FROM page ORDER BY entity_type,url")
    edges_sample = q("SELECT src_type,src_id,dst_type,dst_id,rel,attrs FROM geo_edge ORDER BY rel, dst_id LIMIT 400")
    listings_sample = q("""SELECT page_url,section,ordinal,label,href,resolved_node_id,raw
                           FROM listing_item ORDER BY section, page_url, ordinal LIMIT 600""")
    district_totals = q("SELECT * FROM district_totals")
    subdistricts = q("SELECT name,district_name,state_name,total_population,houses FROM subdistrict_population ORDER BY name")

    # combine warning lists from batch stats files if present
    warnings = []
    for sf in ["data/batch/batch_a_stats.json", "data/batch/batch_a_retry2_stats.json", "data/batch/batch_b_stats.json"]:
        p = Path(sf)
        if p.exists():
            try:
                st = json.loads(p.read_text())
                for w in st.get("warnings", []):
                    warnings.append(w)
            except Exception:
                pass

    data = {
        "meta": {
            "title": "onefivenine scraper — Alappuzha district demo",
            "subtitle": "Local end-to-end batch · 183 pages · SQLite relational store + geography graph",
            "db": db_path,
        },
        "counts": counts,
        "nodes_by_type": nodes_by_type,
        "village_kinds": village_kinds,
        "edge_rels": edge_rels,
        "listing_sections": listing_sections,
        "pages_by_type": pages_by_type,
        "taluks": taluks,
        "villages": villages,
        "schools": schools,
        "colleges": colleges,
        "post_offices": post_offices,
        "companies": companies,
        "total_companies": total_companies,
        "bus_routes": bus_routes,
        "pages": pages,
        "edges_sample": edges_sample,
        "listings_sample": listings_sample,
        "district_totals": district_totals,
        "subdistricts": subdistricts,
        "warnings": warnings,
        "schema": SCHEMA_DOC,
        "page_types": [{"key": k, "name": n, "url": u, "yields": y} for k, n, u, y in PAGE_TYPES],
        "notes": {
            "rate": "8 workers (~2.7 pages/s) triggered 429 after 35 pages; 1–2 workers with backoff succeeded on all remaining pages. Pool starts at 1 req/s.",
            "projection": "Full core Tier 1 (~63,800 pages): ~1.1 GB gz raw archive; ~3 GB SQLite upper bound; ~18 h at 1 req/s.",
            "orphans": "25 orphan village nodes come from PIN pages pointing to neighbouring districts' taluks (Kottayam, Ernakulam, Kollam, Pathanamthitta) not fetched in this one-district batch.",
            "excluded": "Banks and rail pages are deferred because branch data is RBI IFSC upstream and rail train pages are ~35% broken/upstream timetable data.",
        },
    }

    html = TEMPLATE.replace("__DATA_JSON__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(html, encoding="utf-8")
    print(f"wrote {out_path} ({Path(out_path).stat().st_size/1e6:.2f} MB)")


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>onefivenine scraper — Alappuzha district demo</title>
<style>
:root{--bg:#0d1117;--panel:#161b22;--panel2:#1c2430;--line:#2a3441;--text:#e6edf3;--muted:#8b949e;--accent:#58a6ff;--green:#3fb950;--amber:#d29922;--purple:#bc8cff;--red:#f85149;}
*{box-sizing:border-box} body{margin:0;background:var(--bg);color:var(--text);font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
header{padding:28px 32px 18px;border-bottom:1px solid var(--line);background:linear-gradient(180deg,#111827,#0d1117)}
h1{margin:0 0 6px;font-size:26px;letter-spacing:-.3px} .sub{color:var(--muted);font-size:14px}
nav{display:flex;gap:6px;flex-wrap:wrap;padding:12px 24px;border-bottom:1px solid var(--line);background:#0f1520;position:sticky;top:0;z-index:5}
nav button{background:var(--panel);color:var(--text);border:1px solid var(--line);border-radius:8px;padding:8px 13px;cursor:pointer;font-size:13px}
nav button:hover{border-color:var(--accent)} nav button.active{background:#1f6feb33;border-color:var(--accent);color:#fff;font-weight:600}
main{padding:22px 28px;max-width:1500px;margin:0 auto}
section{display:none} section.active{display:block}
h2{font-size:19px;margin:0 0 12px;letter-spacing:-.2px} h3{font-size:15px;margin:20px 0 8px;color:#c9d1d9}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:18px}
.kpi{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:13px 15px}
.kpi .n{font-size:24px;font-weight:700;color:var(--accent)} .kpi .l{color:var(--muted);font-size:12px;margin-top:2px}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(360px,1fr));gap:16px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:16px;margin-bottom:14px}
.bar-row{display:grid;grid-template-columns:190px 1fr 72px;gap:10px;align-items:center;margin:5px 0;font-size:13px}
.bar-row .lbl{color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.bar{height:14px;background:#1f2937;border-radius:4px;overflow:hidden} .bar i{display:block;height:100%;background:linear-gradient(90deg,#1f6feb,#58a6ff);border-radius:4px}
.bar-row .n{text-align:right;font-variant-numeric:tabular-nums}
.toolbar{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:10px}
input[type=search],select{background:var(--bg);color:var(--text);border:1px solid var(--line);border-radius:8px;padding:7px 10px;font-size:13px}
input[type=search]{min-width:240px}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th,td{padding:6px 8px;border-bottom:1px solid #222b36;text-align:left;vertical-align:top}
th{position:sticky;top:0;background:var(--panel2);color:#c9d1d9;font-weight:600;z-index:1}
tbody tr:hover{background:#1b2634} .scroll{max-height:540px;overflow:auto;border:1px solid var(--line);border-radius:8px}
.tag{display:inline-block;padding:2px 7px;border-radius:999px;font-size:11px;border:1px solid var(--line);background:#111827;color:var(--muted);margin:1px}
.tag.g{color:var(--green);border-color:#23863666} .tag.a{color:var(--amber);border-color:#9e6a0366} .tag.p{color:var(--purple);border-color:#8957e566} .tag.r{color:var(--red);border-color:#da363366}
.muted{color:var(--muted)} .small{font-size:12px} code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px;background:#0b1220;padding:1px 5px;border-radius:4px;color:#a5d6ff}
.taluk-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:10px}
.taluk-card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px;cursor:pointer;transition:.12s}
.taluk-card:hover{border-color:var(--accent)} .taluk-card.active{border-color:var(--accent);background:#1f6feb1a}
.taluk-card .tn{font-weight:600;margin-bottom:4px} .taluk-card .tc{color:var(--muted);font-size:12px}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px;max-height:260px;overflow:auto;padding:4px}
.chip{background:#111827;border:1px solid var(--line);border-radius:999px;padding:3px 9px;font-size:12px}
.schema-card{border-left:3px solid var(--accent)} .schema-card h3{margin-top:0;color:#fff}
.kv{display:grid;grid-template-columns:230px 1fr;gap:4px 14px;font-size:12.5px;margin:6px 0}
.kv .k{color:#79c0ff;font-family:ui-monospace,monospace;font-size:12px} .kv .v{color:#c9d1d9}
.warn{background:#2d220d;border:1px solid #9e6a0366;color:#e3b341;border-radius:8px;padding:10px 12px;margin:6px 0;font-size:12.5px}
.note{background:#0f2233;border:1px solid #1f6feb55;color:#9ecbff;border-radius:8px;padding:10px 12px;margin:6px 0;font-size:12.5px}
a{color:var(--accent);text-decoration:none} a:hover{text-decoration:underline}
.stats-pills{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px}
.pill{background:var(--panel);border:1px solid var(--line);border-radius:999px;padding:5px 11px;font-size:12px;color:var(--muted)}
.pill b{color:var(--text)}
.stop-list{max-height:300px;overflow:auto;margin-top:8px;border:1px solid var(--line);border-radius:8px}
.stop-list div{padding:4px 9px;border-bottom:1px solid #1f2937;font-size:12.5px}
.stop-list div:last-child{border-bottom:none}
.flex-between{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}
</style>
</head>
<body>
<header>
  <h1>onefivenine scraper — Alappuzha district demo</h1>
  <div class="sub" id="subtitle"></div>
</header>
<nav id="tabs"></nav>
<main>
  <section id="overview" class="active"></section>
  <section id="geography"></section>
  <section id="data"></section>
  <section id="schema"></section>
  <section id="quality"></section>
</main>
<script>
const D = __DATA_JSON__;
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fmt = n => (n==null?'':Number(n).toLocaleString('en-IN'));
const tags = s => String(s||'').split(',').map(x=>x.trim()).filter(Boolean).map(x=>`<span class="tag">${esc(x)}</span>`).join(' ');
$('#subtitle').textContent = D.meta.subtitle;

const TABS = [['overview','Overview'],['geography','Geography graph'],['data','Data tables'],['schema','Params & parsers'],['quality','QA & notes']];
$('#tabs').innerHTML = TABS.map((t,i)=>`<button data-tab="${t[0]}" class="${i===0?'active':''}">${t[1]}</button>`).join('');
document.querySelectorAll('#tabs button').forEach(b=>b.onclick=()=>{
  document.querySelectorAll('#tabs button').forEach(x=>x.classList.toggle('active', x===b));
  document.querySelectorAll('main section').forEach(s=>s.classList.toggle('active', s.id===b.dataset.tab));
  if(b.dataset.tab==='geography') renderGeography();
  if(b.dataset.tab==='data') renderData();
});

function barList(items, total, labelKey='label', nKey='n'){
  const max = Math.max(1, ...items.map(x=>x[nKey]));
  return items.map(x=>`<div class="bar-row"><div class="lbl" title="${esc(x[labelKey])}">${esc(x[labelKey])}</div><div class="bar"><i style="width:${Math.max(2,(x[nKey]/max)*100)}%"></i></div><div class="n">${fmt(x[nKey])}</div></div>`).join('');
}

// ---------- Overview ----------
function renderOverview(){
  const c = D.counts;
  const kpis = [
    ['183','pages fetched (unique)'], [fmt(c.geo_node),'geo nodes'], [fmt(c.geo_edge),'typed edges'],
    [fmt(c.listing_item),'listing rows preserved'], [fmt(c.school),'schools'], [fmt(c.college),'colleges'],
    [fmt(c.post_office),'post offices'], [fmt(c.pin_company),'companies / LLPs'],
    [fmt(c.bus_route),'bus routes'], [fmt(c.bus_stop),'bus stops'], [fmt(c.page),'provenance rows'], ['9.3 MB','SQLite DB']
  ];
  const nodesTotal = D.nodes_by_type.reduce((a,b)=>a+b.n,0);
  const edgesTotal = D.edge_rels.reduce((a,b)=>a+b.n,0);
  $('#overview').innerHTML = `
    <div class="kpis">${kpis.map(k=>`<div class="kpi"><div class="n">${k[0]}</div><div class="l">${k[1]}</div></div>`).join('')}</div>
    <div class="grid2">
      <div class="card"><h2>Geo nodes by type <span class="muted small">(${fmt(nodesTotal)})</span></h2>${barList(D.nodes_by_type.map(x=>({label:x.type,n:x.n})), nodesTotal)}</div>
      <div class="card"><h2>Village / settlement kinds</h2>${barList(D.village_kinds.map(x=>({label:x.kind,n:x.n})), 0)}</div>
      <div class="card"><h2>Edge relations <span class="muted small">(${fmt(edgesTotal)})</span></h2>${barList(D.edge_rels.map(x=>({label:x.rel,n:x.n})), edgesTotal)}</div>
      <div class="card"><h2>Pages fetched by type</h2>${barList(D.pages_by_type.map(x=>({label:x.entity_type,n:x.n})), 0)}</div>
      <div class="card"><h2>Preserved listing rows by section (top 16)</h2>${barList(D.listing_sections.slice(0,16).map(x=>({label:x.section,n:x.n})), 0)}</div>
      <div class="card"><h2>Census district</h2>
        ${D.district_totals.map(d=>`<div class="kv"><div class="k">district</div><div>${esc(d.district_name)} (${esc(d.state_name)})</div>
        <div class="k">total / male / female</div><div>${fmt(d.total_population)} / ${fmt(d.total_male)} / ${fmt(d.total_female)}</div>
        <div class="k">rural / urban</div><div>${fmt(d.rural_population)} / ${fmt(d.urban_population)}</div></div>`).join('')}
        <div class="chips">${D.subdistricts.map(s=>`<span class="chip">${esc(s.name)}: ${fmt(s.total_population)}</span>`).join('')}</div>
      </div>
    </div>
    <div class="note">Graph navigation verified: <code>Cheriyanad village → Chengannur taluk → Alappuzha district → Kerala state</code>. All records loaded into SQLite with upserts; edge sources kept separately; raw gz archive is 3.07 MB for 183 pages.</div>`;
}
renderOverview();

// ---------- Geography ----------
let activeTaluk = null;
function renderGeography(){
  const sec = $('#geography');
  if(!sec.dataset.init){
    sec.dataset.init = '1';
    sec.innerHTML = `
      <h2>Geography graph <span class="muted small">state → district → taluk → village / hamlet / locality; click a taluk</span></h2>
      <div class="stats-pills">
        <span class="pill"><b>${fmt(D.villages.length)}</b> settlements loaded</span>
        <span class="pill"><b>${D.taluks.length}</b> taluks</span>
        <span class="pill"><b>${fmt(D.counts.geo_node)}</b> geo nodes</span>
        <span class="pill"><b>${fmt(D.counts.geo_edge)}</b> edges</span>
      </div>
      <div class="toolbar"><input type="search" id="vilSearch" placeholder="Search villages / hamlets / localities…"><span class="muted small">Filter affects the selected taluk list</span></div>
      <div class="taluk-grid" id="talukGrid"></div>
      <div class="card" id="talukDetail" style="margin-top:14px"></div>
      <div class="card"><h3>Cross-link sample (edges)</h3><div class="scroll" style="max-height:300px"><table><thead><tr><th>src</th><th>rel</th><th>dst</th><th>attrs</th></tr></thead><tbody>${D.edges_sample.slice(0,120).map(e=>`<tr><td class="small">${esc(e.src_id)}</td><td><span class="tag">${esc(e.rel)}</span></td><td class="small">${esc(e.dst_id)}</td><td class="small muted">${esc(e.attrs)}</td></tr>`).join('')}</tbody></table></div></div>`;
    $('#talukGrid').innerHTML = D.taluks.map(t=>`<div class="taluk-card" data-id="${esc(t.id)}"><div class="tn">${esc(t.name)}</div><div class="tc">${t.children.reduce((a,b)=>a+b.n,0)} settlements · ${t.schools} schools</div><div>${t.children.map(c=>`<span class="tag">${esc(c.kind)} ${c.n}</span>`).join('')}</div></div>`).join('');
    $('#talukGrid').querySelectorAll('.taluk-card').forEach(c=>c.onclick=()=>{activeTaluk=c.dataset.id; document.querySelectorAll('.taluk-card').forEach(x=>x.classList.toggle('active',x===c)); renderTaluk();});
    $('#vilSearch').oninput = renderTaluk;
    activeTaluk = D.taluks[0]?.id;
    $('#talukGrid').querySelector('.taluk-card')?.classList.add('active');
    renderTaluk();
  }
}
function renderTaluk(){
  const t = D.taluks.find(x=>x.id===activeTaluk);
  const q = ($('#vilSearch')?.value||'').toLowerCase();
  const vs = D.villages.filter(v=>v.taluk_id===activeTaluk && (!q || v.name.toLowerCase().includes(q)));
  const byKind = {}; vs.forEach(v=>(byKind[v.kind]=byKind[v.kind]||[]).push(v));
  $('#talukDetail').innerHTML = t ? `<div class="flex-between"><h3 style="margin:0">${esc(t.name)} taluk</h3><span class="muted small">${esc(t.id)}</span></div>
    <div class="mini-kpis" style="margin:8px 0">${t.children.map(c=>`<span class="tag">${esc(c.kind)}: ${c.n}</span>`).join(' ')}</div>
    ${Object.entries(byKind).map(([k,arr])=>`<h3>${esc(k)} <span class="muted small">(${arr.length})</span></h3><div class="chips">${arr.map(v=>`<span class="chip" title="${esc(v.id)}">${esc(v.name)}</span>`).join('')}</div>`).join('') || '<div class="muted">No matching villages.</div>'}`
    : '<div class="muted">No taluk selected.</div>';
}

// ---------- Data tables ----------
let dataInit = false;
const DATA_TABLES = [
  ['schools','Schools','schools', ['name','taluk','village','pin','post_office','address']],
  ['colleges','Colleges','colleges', ['name','taluk','village','pin','address']],
  ['post_offices','Post offices','post_offices', ['pin','name','type','district']],
  ['companies','Companies / LLPs (sample 500)','companies', ['pin','name','category','kind','address']],
  ['bus','Bus routes','bus_routes', ['route_no','route_name','city','operator','distance_km','stated_stops']],
  ['pages','Fetched pages','pages', ['url','entity_type','status','content_hash','raw_key']],
  ['edges','Edges (sample 400)','edges_sample', ['src_id','rel','dst_id','attrs']],
  ['listings','Listing rows (sample 600)','listings_sample', ['page_url','section','ordinal','label','resolved_node_id']]
];
function renderData(){
  const sec = $('#data');
  if(dataInit) return; dataInit = true;
  sec.innerHTML = `<h2>Collected data tables <span class="muted small">search/filter any table · click a bus route to see ordered stops</span></h2>
    <div class="toolbar" id="dataTabs">${DATA_TABLES.map((t,i)=>`<button data-ti="${i}" class="${i===0?'active':''}" style="background:var(--panel);color:var(--text);border:1px solid var(--line);border-radius:8px;padding:7px 12px;cursor:pointer">${t[1]} <span class="muted">${t[0]==='companies'?fmt(D.total_companies):fmt((D[t[2]]||[]).length)}</span></button>`).join('')}</div>
    <div class="toolbar"><input type="search" id="tableSearch" placeholder="Filter rows…"><span class="muted small" id="tableCount"></span></div>
    <div id="tableWrap"></div>`;
  let cur = 0;
  const buttons = sec.querySelectorAll('#dataTabs button');
  buttons.forEach(b=>b.onclick=()=>{buttons.forEach(x=>x.classList.toggle('active',x===b)); cur=+b.dataset.ti; drawTable();});
  $('#tableSearch').oninput = ()=>drawTable(cur);
  drawTable(0);
}
function drawTable(ti){
  const [label,title,key,cols] = DATA_TABLES[ti];
  const q = ($('#tableSearch')?.value||'').toLowerCase();
  let rows = D[key] || [];
  if(q) rows = rows.filter(r=>cols.some(c=>String(r[c]??'').toLowerCase().includes(q)));
  $('#tableCount').textContent = `${rows.length.toLocaleString()} rows`;
  const wrap = $('#tableWrap');
  if(key==='bus_routes'){
    wrap.innerHTML = `<div class="scroll"><table><thead><tr>${cols.map(c=>`<th>${esc(c)}</th>`).join('')}<th>stops</th></tr></thead><tbody>${rows.map((r,i)=>`<tr data-ri="${i}" style="cursor:pointer"><td>${esc(r.route_no)}</td><td>${esc(r.route_name)}</td><td>${esc(r.city)}</td><td>${esc(r.operator)}</td><td>${r.distance_km??''}</td><td>${r.stated_stops??''}</td><td><span class="tag">${r.n_stops} stops ▾</span></td></tr>`).join('')}</tbody></table></div><div id="stopPanel" class="card" style="margin-top:12px;display:none"></div>`;
    wrap.querySelectorAll('tbody tr').forEach(tr=>tr.onclick=()=>{
      const r = rows[+tr.dataset.ri];
      const p = $('#stopPanel'); p.style.display='block';
      p.innerHTML = `<div class="flex-between"><h3 style="margin:0">${esc(r.route_no)} · ${esc(r.route_name)}</h3><span class="muted small">${esc(r.city)} · ${esc(r.operator)}</span></div><div class="stop-list">${r.stops.map(s=>`<div><b>${s.seq}.</b> ${esc(s.name)} <span class="muted small">${esc(s.role||'')} ${s.stage_id?('· stage '+esc(s.stage_id)):''}</span></div>`).join('')}</div>`;
      p.scrollIntoView({behavior:'smooth',block:'nearest'});
    });
    return;
  }
  wrap.innerHTML = `<div class="scroll"><table><thead><tr>${cols.map(c=>`<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>${rows.slice(0,1000).map(r=>`<tr>${cols.map(c=>`<td>${esc(r[c]==null?'':r[c])}</td>`).join('')}</tr>`).join('')}</tbody></table></div>${rows.length>1000?'<div class="muted small" style="margin-top:6px">showing first 1,000 filtered rows</div>':''}`;
}

// ---------- Schema / params / parsers ----------
function renderSchema(){
  const sec = $('#schema');
  if(sec.dataset.init) return; sec.dataset.init='1';
  sec.innerHTML = `
    <h2>Parameters / schema</h2>
    <div class="note">Every table below is written by <code>load.py</code> from the JSONL record stream. Identity rule: canonical URL path first; edge key excludes attrs/sources so one edge = one row; source URLs live in <code>geo_edge_source</code>; <code>listing_item</code> keeps every content-section entry for lossless review.</div>
    <div class="grid2">${D.schema.map(t=>`<div class="card schema-card"><h3>${esc(t.table)}</h3><div class="muted small">${esc(t.what)}</div>${t.fields.map(f=>`<div class="kv"><div class="k">${esc(f[0])}</div><div><span class="tag">${esc(f[1])}</span> ${esc(f[2])}</div></div>`).join('')}</div>`).join('')}</div>
    <h2 style="margin-top:24px">Page types / parsers built</h2>
    <div class="grid2">${D.page_types.map(p=>`<div class="card"><h3>${esc(p.name)} <span class="tag g">${esc(p.key)}</span></h3><div class="small muted">URL: <code>${esc(p.url)}</code></div><p class="small" style="margin:8px 0 0">${esc(p.yields)}</p></div>`).join('')}</div>
    <div class="card"><h3>Supporting modules</h3>
      <div class="kv"><div class="k">seed_sitemaps.py</div><div>classifies 77 sitemaps / 2,632,736 URLs into projects; builds hierarchy roots (36 states, 812 districts)</div></div>
      <div class="kv"><div class="k">crawl.py</div><div>pool task + <code>--local</code>; timed_get, raw gz upload, parse, hub.record, page provenance</div></div>
      <div class="kv"><div class="k">collect_local.py</div><div>concurrent local batch fetcher with 429 exponential backoff and stats JSON</div></div>
      <div class="kv"><div class="k">load.py</div><div>JSONL → SQLite relational tables, upserts, geography indexes, QA report</div></div>
      <div class="kv"><div class="k">setup_family.py</div><div>registers projects/pools/probes on scrape-hub; seeds queues from inventory</div></div>
    </div>`;
}

// ---------- Quality ----------
function renderQuality(){
  const sec = $('#quality');
  if(sec.dataset.init) return; sec.dataset.init='1';
  sec.innerHTML = `
    <h2>QA & notes</h2>
    <div class="grid2">
      <div class="card"><h3>Rate-limit finding</h3><div class="note">${esc(D.notes.rate)}</div>
        <div class="note">${esc(D.notes.projection)}</div></div>
      <div class="card"><h3>Unresolved / orphans</h3><div class="note">${esc(D.notes.orphans)}</div>
        <div class="note">${esc(D.notes.excluded)}</div></div>
    </div>
    <div class="card"><h3>Parser warnings preserved (${D.warnings.length})</h3>
      ${D.warnings.length ? D.warnings.map(w=>`<div class="warn"><b>${esc(w.url)}</b><br>${esc(w.warning)}</div>`).join('') : '<div class="muted">No warnings recorded in batch stats files.</div>'}
    </div>
    <div class="card"><h3>What is NOT lost</h3>
      <ul class="small">
        <li>Raw HTML is archived gzipped (183 files, 3.07 MB) and tracked in <code>page.raw_key</code> + <code>content_hash</code>.</li>
        <li><code>listing_item</code> keeps every content-section anchor/bullet/row with exact label, href, section and order — 10,964 rows loaded.</li>
        <li>Source discrepancies (count mismatches, duplicates, empty sections, missing endpoints) become warnings/QA flags, never dropped records.</li>
        <li>Graph identity is canonical URL path (or numeric site id for schools/colleges/routes); aliases can be recorded via <code>geo_alias</code>; same entity from mandal and PIN pages merges by node id.</li>
      </ul>
    </div>`;
}

renderGeography(); renderData(); renderSchema(); renderQuality();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="data/batch/onefivenine_alappuzha.sqlite")
    ap.add_argument("--out", default="data/batch/alappuzha_dashboard.html")
    args = ap.parse_args()
    build(args.db, args.out)
