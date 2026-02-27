#!/usr/bin/env python3
import csv
import json
import re
import time
from collections import defaultdict
from dataclasses import dataclass
from html import unescape
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
OUT_DIR = ROOT / "public" / "data"

YEARS = [1789, 1792] + list(range(1796, 2025, 4))
DAVE_YEARS = [y for y in YEARS if y >= 1824]
EARLY_YEARS = [y for y in YEARS if y < 1824]

MIT_STATE_FILE = RAW_DIR / "1976-2020-president.tab"
MIT_COUNTY_FILE = RAW_DIR / "countypres_2000-2024.tab"

DAVE_NATIONAL_URL = "https://uselectionatlas.org/RESULTS/national.php?year={year}&f=0&off=0&elect=0"
DAVE_EVOTE_URL = "https://uselectionatlas.org/RESULTS/evote.php?year={year}&f=0"
NARA_URL = "https://www.archives.gov/electoral-college/{year}"

# Canonical modern map states + DC.
STATE_INFO = [
    ("AL", "Alabama", "01"),
    ("AK", "Alaska", "02"),
    ("AZ", "Arizona", "04"),
    ("AR", "Arkansas", "05"),
    ("CA", "California", "06"),
    ("CO", "Colorado", "08"),
    ("CT", "Connecticut", "09"),
    ("DE", "Delaware", "10"),
    ("DC", "District of Columbia", "11"),
    ("FL", "Florida", "12"),
    ("GA", "Georgia", "13"),
    ("HI", "Hawaii", "15"),
    ("ID", "Idaho", "16"),
    ("IL", "Illinois", "17"),
    ("IN", "Indiana", "18"),
    ("IA", "Iowa", "19"),
    ("KS", "Kansas", "20"),
    ("KY", "Kentucky", "21"),
    ("LA", "Louisiana", "22"),
    ("ME", "Maine", "23"),
    ("MD", "Maryland", "24"),
    ("MA", "Massachusetts", "25"),
    ("MI", "Michigan", "26"),
    ("MN", "Minnesota", "27"),
    ("MS", "Mississippi", "28"),
    ("MO", "Missouri", "29"),
    ("MT", "Montana", "30"),
    ("NE", "Nebraska", "31"),
    ("NV", "Nevada", "32"),
    ("NH", "New Hampshire", "33"),
    ("NJ", "New Jersey", "34"),
    ("NM", "New Mexico", "35"),
    ("NY", "New York", "36"),
    ("NC", "North Carolina", "37"),
    ("ND", "North Dakota", "38"),
    ("OH", "Ohio", "39"),
    ("OK", "Oklahoma", "40"),
    ("OR", "Oregon", "41"),
    ("PA", "Pennsylvania", "42"),
    ("RI", "Rhode Island", "44"),
    ("SC", "South Carolina", "45"),
    ("SD", "South Dakota", "46"),
    ("TN", "Tennessee", "47"),
    ("TX", "Texas", "48"),
    ("UT", "Utah", "49"),
    ("VT", "Vermont", "50"),
    ("VA", "Virginia", "51"),
    ("WA", "Washington", "53"),
    ("WV", "West Virginia", "54"),
    ("WI", "Wisconsin", "55"),
    ("WY", "Wyoming", "56"),
]

STATE_NAME_TO_CODE = {name.lower(): code for code, name, _ in STATE_INFO}
STATE_CODE_TO_NAME = {code: name for code, name, _ in STATE_INFO}
STATE_CODE_TO_FIPS = {code: fips for code, _, fips in STATE_INFO}

STATE_ALIASES = {
    "d. c.": "district of columbia",
    "d.c.": "district of columbia",
    "d c": "district of columbia",
    "district of columbia": "district of columbia",
    "rhode isl.": "rhode island",
    "rhode island and providence plantations": "rhode island",
}


def clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def parse_int(s: str) -> int:
    t = clean_text(s).replace(",", "")
    t = t.replace("(", "").replace(")", "")
    if t in {"", "-", "—"}:
        return 0
    m = re.search(r"-?\d+", t)
    return int(m.group(0)) if m else 0


def parse_pct(s: str) -> Optional[float]:
    t = clean_text(s).replace("%", "")
    if t in {"", "-", "—"}:
        return None
    try:
        return float(t)
    except ValueError:
        return None


def normalize_candidate_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", clean_text(name).lower())


def normalize_state_name(raw: str) -> str:
    s = clean_text(raw)
    s = re.sub(r"\*+", "", s)
    s = re.sub(r"\s+\d+$", "", s)
    s = s.replace("&", "and")
    key = s.lower().strip().strip(".")
    key = STATE_ALIASES.get(key, key)
    key = re.sub(r"\s+", " ", key)
    if key in STATE_NAME_TO_CODE:
        return STATE_CODE_TO_NAME[STATE_NAME_TO_CODE[key]]
    # Title fallback.
    return " ".join(p.capitalize() for p in key.split())


def state_code_from_name(name: str) -> Optional[str]:
    raw = clean_text(name).replace("*", "").replace(".", "")
    raw = re.sub(r"\s+\d+$", "", raw).strip()
    if raw.upper() in STATE_CODE_TO_NAME:
        return raw.upper()

    n = normalize_state_name(name).lower()
    return STATE_NAME_TO_CODE.get(n)


def clean_nara_candidate(name: str) -> str:
    c = clean_text(name)
    c = re.sub(r"\s*\d+$", "", c)
    c = c.replace("Others 1", "Others").replace("Others 2", "Others")
    if "," in c:
        c = c.split(",", 1)[0]
    return c.strip()


def party_category(party: str) -> str:
    p = clean_text(party).upper()
    if p in {"DEMOCRAT", "DEMOCRATIC", "DEMOCRATIC PARTY"}:
        return "democrat"
    if p.startswith("REPUBLICAN") and "DEMOCRATIC-REPUBLICAN" not in p and "NATIONAL REPUBLICAN" not in p:
        return "republican"
    if p == "DEMOCRATIC-FARMER-LABOR":
        return "democrat"
    return "third"


@dataclass
class EvYearData:
    candidate_parties: Dict[str, str]
    states: Dict[str, dict]
    national: dict


session = requests.Session()
session.headers.update({"User-Agent": "elections-map-builder/1.0"})


def fetch(url: str) -> str:
    resp = session.get(url, timeout=45)
    resp.raise_for_status()
    return resp.text


def scrape_dave_evote(year: int) -> Optional[EvYearData]:
    html = fetch(DAVE_EVOTE_URL.format(year=year))
    soup = BeautifulSoup(html, "lxml")

    target = None
    for table in soup.find_all("table"):
        txt = table.get_text(" ", strip=True)
        if "Candidate" in txt and "Party" in txt and "Total" in txt:
            target = table
            break
    if target is None:
        return None

    rows = target.find_all("tr")

    pres_count = None
    for tr in rows:
        text = tr.get_text(" ", strip=True)
        if "President" in text and "Vice President" in text:
            tds = tr.find_all("td")
            if len(tds) >= 3:
                pres_count = parse_int(tds[2].get("colspan", "0"))
            break

    candidate_row = None
    party_row = None
    for tr in rows:
        tds = tr.find_all("td")
        if not tds:
            continue
        first = clean_text(tds[0].get_text(" ", strip=True)).lower()
        if first == "candidate":
            candidate_row = tds
        elif first == "party":
            party_row = tds

    if not candidate_row:
        return None

    candidate_cells = [clean_text(td.get_text(" ", strip=True)) for td in candidate_row[2:]]
    if pres_count is None or pres_count <= 0 or pres_count > len(candidate_cells):
        pres_count = max(1, len(candidate_cells) // 2)

    pres_candidates = candidate_cells[:pres_count]

    party_cells = [clean_text(td.get_text(" ", strip=True)) for td in (party_row[2:] if party_row else [])]
    pres_parties = party_cells[:pres_count] if party_cells else []
    while len(pres_parties) < len(pres_candidates):
        pres_parties.append("Other")

    candidate_parties = {pres_candidates[i]: pres_parties[i] for i in range(len(pres_candidates))}

    states: Dict[str, dict] = {}
    national = {
        "electoral_votes_total": None,
        "winner": None,
        "winner_party": None,
        "winner_category": None,
        "winner_electoral_votes": None,
        "ev_breakdown": [],
    }

    skip_first = {"candidate", "home state", "party"}
    for tr in rows:
        tds = tr.find_all("td")
        if not tds:
            continue

        first_text = clean_text(tds[0].get_text(" ", strip=True))
        first_lower = first_text.lower()

        if first_lower in skip_first:
            continue

        # National totals row.
        if tds[0].find("b") and first_lower == "total" and len(tds) >= 2 + pres_count:
            total_ev = parse_int(tds[1].get_text(" ", strip=True))
            cand_totals = [parse_int(tds[2 + i].get_text(" ", strip=True)) for i in range(pres_count)]
            win_idx = max(range(pres_count), key=lambda i: cand_totals[i]) if cand_totals else None
            ev_breakdown = []
            for i, cand in enumerate(pres_candidates):
                ev_breakdown.append(
                    {
                        "candidate": cand,
                        "party": candidate_parties.get(cand, "Other"),
                        "category": party_category(candidate_parties.get(cand, "Other")),
                        "electoral_votes": cand_totals[i],
                    }
                )
            national.update(
                {
                    "electoral_votes_total": total_ev,
                    "winner": pres_candidates[win_idx] if win_idx is not None else None,
                    "winner_party": candidate_parties.get(pres_candidates[win_idx], "Other") if win_idx is not None else None,
                    "winner_category": party_category(candidate_parties.get(pres_candidates[win_idx], "Other")) if win_idx is not None else None,
                    "winner_electoral_votes": cand_totals[win_idx] if win_idx is not None else None,
                    "ev_breakdown": ev_breakdown,
                }
            )
            continue

        cls = tds[0].get("class") or []
        looks_like_state = "state_name" in cls or (
            len(tds) >= 2 + pres_count and first_text and any(ch.isdigit() for ch in clean_text(tds[1].get_text(" ", strip=True)))
        )
        if not looks_like_state:
            continue

        code = state_code_from_name(first_text)
        if not code:
            continue

        total_ev = parse_int(tds[1].get_text(" ", strip=True))
        cand_vals = [parse_int(tds[2 + i].get_text(" ", strip=True)) for i in range(pres_count)]
        win_idx = max(range(pres_count), key=lambda i: cand_vals[i]) if cand_vals else None
        winner = pres_candidates[win_idx] if win_idx is not None and cand_vals[win_idx] > 0 else None
        winner_party = candidate_parties.get(winner, "Other") if winner else None

        states[code] = {
            "state_code": code,
            "state_name": STATE_CODE_TO_NAME[code],
            "electoral_votes_total": total_ev,
            "winner": winner,
            "winner_party": winner_party,
            "winner_category": party_category(winner_party or "Other") if winner else None,
            "winner_electoral_votes": cand_vals[win_idx] if winner and win_idx is not None else 0,
            "ev_breakdown": [
                {
                    "candidate": pres_candidates[i],
                    "party": candidate_parties.get(pres_candidates[i], "Other"),
                    "category": party_category(candidate_parties.get(pres_candidates[i], "Other")),
                    "electoral_votes": cand_vals[i],
                }
                for i in range(pres_count)
            ],
        }

    return EvYearData(candidate_parties=candidate_parties, states=states, national=national)


def extract_tooltip_html(onmouseover_value: str) -> Optional[str]:
    if not onmouseover_value:
        return None
    m = re.search(r"showAltMsg\('(.+?)'\)", onmouseover_value)
    if not m:
        return None
    return unescape(m.group(1).replace("\\'", "'"))


def scrape_dave_popular_by_state(year: int) -> Dict[str, dict]:
    html = fetch(DAVE_NATIONAL_URL.format(year=year))
    if "Error: Can't connect to Database" in html:
        return {}

    soup = BeautifulSoup(html, "lxml")
    out: Dict[str, dict] = {}

    for area in soup.find_all("area"):
        href = area.get("href", "")
        if f"state.php?year={year}" not in href:
            continue

        state_raw = clean_text(area.get("alt", ""))
        code = state_code_from_name(state_raw)
        if not code or code in out:
            continue

        tooltip = extract_tooltip_html(area.get("onmouseover", ""))
        if not tooltip:
            continue

        tsoup = BeautifulSoup(tooltip, "lxml")
        tables = tsoup.find_all("table")
        total_votes = None
        margin_votes = None
        candidates = []

        if len(tables) >= 1:
            for tr in tables[0].find_all("tr"):
                tds = tr.find_all("td")
                if len(tds) < 2:
                    continue
                label = clean_text(tds[0].get_text(" ", strip=True)).lower()
                val = parse_int(tds[1].get_text(" ", strip=True))
                if "total vote" in label:
                    total_votes = val
                elif "margin" in label:
                    margin_votes = val

        if len(tables) >= 2:
            for tr in tables[1].find_all("tr"):
                tds = tr.find_all("td")
                if len(tds) < 4:
                    continue
                cname = clean_text(tds[0].get_text(" ", strip=True))
                pcode = clean_text(tds[1].get_text(" ", strip=True)).replace("(", "").replace(")", "")
                votes = parse_int(tds[2].get_text(" ", strip=True))
                pct = parse_pct(tds[3].get_text(" ", strip=True))
                if cname:
                    candidates.append(
                        {
                            "candidate": cname,
                            "party_code": pcode,
                            "votes": votes,
                            "pct": pct,
                        }
                    )

        candidates.sort(key=lambda c: c["votes"], reverse=True)
        winner = candidates[0]["candidate"] if candidates else None
        winner_pct = candidates[0]["pct"] if candidates else None
        runner_up_pct = candidates[1]["pct"] if len(candidates) > 1 else None
        margin_pct = (winner_pct - runner_up_pct) if (winner_pct is not None and runner_up_pct is not None) else None

        out[code] = {
            "state_code": code,
            "state_name": STATE_CODE_TO_NAME[code],
            "popular_total_votes": total_votes,
            "popular_margin_votes": margin_votes,
            "popular_margin_pct": margin_pct,
            "popular_winner": winner,
            "popular_winner_pct": winner_pct,
            "popular_runner_up_pct": runner_up_pct,
            "candidates": candidates,
        }

    return out


def parse_nara_early(year: int) -> Optional[EvYearData]:
    html = fetch(NARA_URL.format(year=year))
    soup = BeautifulSoup(html, "lxml")
    tables = soup.find_all("table")
    if len(tables) < 2:
        return None

    t = tables[1]
    rows = t.find_all("tr")
    if not rows:
        return None

    states: Dict[str, dict] = {}
    candidate_parties: Dict[str, str] = {}

    first_cells = [clean_text(c.get_text(" ", strip=True)) for c in rows[0].find_all(["th", "td"])]

    national_total_ev = 0
    national_candidate_totals: Dict[str, int] = defaultdict(int)

    # 1789 special layout (states as columns).
    if first_cells and first_cells[0].lower().startswith("name of candidate"):
        state_names = [normalize_state_name(c) for c in first_cells[1:-1]]
        per_state: Dict[str, Dict[str, int]] = {s: {} for s in state_names}
        state_total_ev: Dict[str, int] = {s: 0 for s in state_names}

        for row in rows[1:]:
            cells = [clean_text(c.get_text(" ", strip=True)) for c in row.find_all(["th", "td"])]
            if not cells:
                continue
            label = cells[0].lower()
            if label.startswith("total electoral vote"):
                for i, s in enumerate(state_names):
                    state_total_ev[s] = parse_int(cells[i + 1]) if i + 1 < len(cells) else 0
                break
            cand = clean_nara_candidate(cells[0])
            candidate_parties[cand] = "Other"
            for i, s in enumerate(state_names):
                v = parse_int(cells[i + 1]) if i + 1 < len(cells) else 0
                per_state[s][cand] = v
                national_candidate_totals[cand] += v

        national_total_ev = sum(state_total_ev.values())

        for sname, cand_votes in per_state.items():
            code = state_code_from_name(sname)
            if not code:
                continue
            total_ev = state_total_ev.get(sname, sum(cand_votes.values()))
            if total_ev <= 0:
                continue
            if cand_votes:
                winner = max(cand_votes, key=lambda c: cand_votes[c])
                wvotes = cand_votes[winner]
            else:
                winner = None
                wvotes = 0
            states[code] = {
                "state_code": code,
                "state_name": STATE_CODE_TO_NAME[code],
                "electoral_votes_total": total_ev,
                "winner": winner,
                "winner_party": "Other" if winner else None,
                "winner_category": "third" if winner else None,
                "winner_electoral_votes": wvotes,
                "ev_breakdown": [
                    {
                        "candidate": c,
                        "party": "Other",
                        "category": "third",
                        "electoral_votes": v,
                    }
                    for c, v in sorted(cand_votes.items(), key=lambda kv: kv[1], reverse=True)
                ],
            }

    else:
        if len(rows) < 3:
            return None

        candidate_row = [clean_text(c.get_text(" ", strip=True)) for c in rows[1].find_all(["th", "td"])]
        candidates = [clean_nara_candidate(c) for c in candidate_row]
        candidates = [c for c in candidates if c]
        pres_candidates = list(candidates)

        # From 1804 onward NARA separates President vs Vice-President columns.
        header_cells = rows[0].find_all(["th", "td"])
        if len(header_cells) >= 4:
            pres_hdr = clean_text(header_cells[2].get_text(" ", strip=True)).lower()
            pres_colspan = parse_int(header_cells[2].get("colspan", "0"))
            if "for president" in pres_hdr and "and for vice-president" not in pres_hdr and pres_colspan > 0:
                pres_candidates = candidates[: min(pres_colspan, len(candidates))]

        for c in candidates:
            candidate_parties[c] = "Other"

        for row in rows[2:]:
            cells = [clean_text(c.get_text(" ", strip=True)) for c in row.find_all(["th", "td"])]
            if not cells:
                continue
            label = cells[0].lower()
            if label.startswith("notes"):
                break
            if label.startswith("totals"):
                national_total_ev = parse_int(cells[1]) if len(cells) > 1 else 0
                continue

            code = state_code_from_name(cells[0])
            if not code:
                continue

            total_ev = parse_int(cells[1]) if len(cells) > 1 else 0
            cand_votes = {}
            for i, cand in enumerate(pres_candidates):
                cand_votes[cand] = parse_int(cells[2 + i]) if (2 + i) < len(cells) else 0
                national_candidate_totals[cand] += cand_votes[cand]

            if total_ev <= 0:
                continue
            winner = max(cand_votes, key=lambda c: cand_votes[c]) if cand_votes else None
            wvotes = cand_votes[winner] if winner else 0
            states[code] = {
                "state_code": code,
                "state_name": STATE_CODE_TO_NAME[code],
                "electoral_votes_total": total_ev,
                "winner": winner,
                "winner_party": "Other" if winner else None,
                "winner_category": "third" if winner else None,
                "winner_electoral_votes": wvotes,
                "ev_breakdown": [
                    {
                        "candidate": c,
                        "party": "Other",
                        "category": "third",
                        "electoral_votes": v,
                    }
                    for c, v in sorted(cand_votes.items(), key=lambda kv: kv[1], reverse=True)
                ],
            }

        if national_total_ev == 0:
            national_total_ev = sum(s["electoral_votes_total"] for s in states.values())

    if not states:
        return None

    winner = max(national_candidate_totals, key=lambda c: national_candidate_totals[c]) if national_candidate_totals else None
    winner_ev = national_candidate_totals[winner] if winner else None

    national = {
        "electoral_votes_total": national_total_ev,
        "winner": winner,
        "winner_party": "Other" if winner else None,
        "winner_category": "third" if winner else None,
        "winner_electoral_votes": winner_ev,
        "ev_breakdown": [
            {
                "candidate": c,
                "party": "Other",
                "category": "third",
                "electoral_votes": v,
            }
            for c, v in sorted(national_candidate_totals.items(), key=lambda kv: kv[1], reverse=True)
        ],
    }

    return EvYearData(candidate_parties=candidate_parties, states=states, national=national)


def load_mit_state() -> Tuple[Dict[int, Dict[str, dict]], Dict[int, dict]]:
    by_year_state: Dict[int, Dict[str, dict]] = defaultdict(dict)
    national_cand_votes: Dict[int, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    national_state_totals: Dict[int, Dict[str, int]] = defaultdict(dict)

    grouped = defaultdict(lambda: {"total": 0, "cands": defaultdict(int), "party": {}})

    with MIT_STATE_FILE.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        for row in reader:
            year = int(row["year"])
            if year < 1976 or year > 2020:
                continue
            state = clean_text(row["state_po"]).strip('"')
            if state not in STATE_CODE_TO_NAME:
                continue
            cand = clean_text(row["candidate"]).strip('"')
            party = clean_text(row.get("party_simplified", "OTHER")).strip('"')
            votes = parse_int(row["candidatevotes"])
            total = parse_int(row["totalvotes"])
            key = (year, state)
            grouped[key]["total"] = max(grouped[key]["total"], total)
            grouped[key]["cands"][cand] += votes
            grouped[key]["party"][cand] = party

    for (year, state), data in grouped.items():
        cand_votes = data["cands"]
        total = data["total"]
        if total <= 0:
            total = sum(cand_votes.values())

        winner = max(cand_votes, key=lambda c: cand_votes[c])
        sorted_cands = sorted(cand_votes.items(), key=lambda kv: kv[1], reverse=True)
        runner_votes = sorted_cands[1][1] if len(sorted_cands) > 1 else 0

        winner_votes = cand_votes[winner]
        winner_pct = (winner_votes / total * 100.0) if total else None
        runner_pct = (runner_votes / total * 100.0) if total else None
        margin_pct = ((winner_votes - runner_votes) / total * 100.0) if total else None

        winner_party = data["party"].get(winner, "OTHER")

        by_year_state[year][state] = {
            "state_code": state,
            "state_name": STATE_CODE_TO_NAME[state],
            "winner": winner,
            "winner_party": winner_party,
            "winner_category": party_category(winner_party),
            "popular_total_votes": total,
            "popular_winner_votes": winner_votes,
            "popular_winner_pct": winner_pct,
            "popular_runner_up_pct": runner_pct,
            "popular_margin_pct": margin_pct,
            "popular_margin_votes": winner_votes - runner_votes,
            "candidate_votes": {c: v for c, v in sorted_cands},
            "candidate_parties": {c: data["party"].get(c, "OTHER") for c, _ in sorted_cands},
        }

        national_state_totals[year][state] = total
        for cand, votes in cand_votes.items():
            national_cand_votes[year][cand] += votes

    national = {}
    for year in sorted(national_cand_votes.keys()):
        total = sum(national_state_totals[year].values())
        cand_votes = national_cand_votes[year]
        winner = max(cand_votes, key=lambda c: cand_votes[c])
        winner_votes = cand_votes[winner]
        national[year] = {
            "candidate_votes": dict(cand_votes),
            "total_votes": total,
            "popular_winner": winner,
            "popular_winner_votes": winner_votes,
            "popular_winner_pct": (winner_votes / total * 100.0) if total else None,
        }

    return by_year_state, national


def load_mit_county() -> Tuple[Dict[int, Dict[str, List[dict]]], Dict[int, Dict[str, dict]], Dict[int, dict]]:
    county_groups = defaultdict(lambda: {"total": 0, "state": None, "county": None, "cands": defaultdict(int), "party": {}})
    state_cands = defaultdict(lambda: defaultdict(lambda: defaultdict(int)))

    with MIT_COUNTY_FILE.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        for row in reader:
            year = int(row["year"])
            if year < 2000 or year > 2024:
                continue
            if clean_text(row.get("mode", "")).upper() != "TOTAL":
                continue
            state = clean_text(row["state_po"]).strip('"')
            if state not in STATE_CODE_TO_NAME:
                continue
            cfips = clean_text(row.get("county_fips", ""))
            if not cfips:
                continue
            cfips = cfips.zfill(5)
            county = clean_text(row.get("county_name", "")).strip('"').title()
            cand = clean_text(row["candidate"]).strip('"')
            party = clean_text(row.get("party", "OTHER")).strip('"')
            votes = parse_int(row["candidatevotes"])
            total = parse_int(row["totalvotes"])

            key = (year, state, cfips)
            g = county_groups[key]
            g["total"] = max(g["total"], total)
            g["state"] = state
            g["county"] = county
            g["cands"][cand] += votes
            g["party"][cand] = party

            state_cands[year][state][cand] += votes

    county_out: Dict[int, Dict[str, List[dict]]] = defaultdict(lambda: defaultdict(list))

    for (year, state, cfips), g in county_groups.items():
        cands = g["cands"]
        total = g["total"] or sum(cands.values())
        winner = max(cands, key=lambda c: cands[c])
        sorted_cands = sorted(cands.items(), key=lambda kv: kv[1], reverse=True)
        runner_votes = sorted_cands[1][1] if len(sorted_cands) > 1 else 0
        winner_votes = cands[winner]

        winner_pct = (winner_votes / total * 100.0) if total else None
        runner_pct = (runner_votes / total * 100.0) if total else None
        margin_pct = ((winner_votes - runner_votes) / total * 100.0) if total else None

        winner_party = g["party"].get(winner, "OTHER")

        county_out[year][state].append(
            {
                "fips": cfips,
                "county": g["county"],
                "winner": winner,
                "winner_party": winner_party,
                "winner_category": party_category(winner_party),
                "winner_votes": winner_votes,
                "winner_pct": winner_pct,
                "runner_up_pct": runner_pct,
                "margin_pct": margin_pct,
                "total_votes": total,
            }
        )

    # Sort counties for stable output.
    for year in county_out:
        for state in county_out[year]:
            county_out[year][state].sort(key=lambda x: x["fips"])

    state_out: Dict[int, Dict[str, dict]] = defaultdict(dict)
    national_out: Dict[int, dict] = {}

    for year, states in state_cands.items():
        national_votes = defaultdict(int)
        national_total = 0
        for state, cand_votes in states.items():
            total = sum(cand_votes.values())
            if total <= 0:
                continue
            winner = max(cand_votes, key=lambda c: cand_votes[c])
            sorted_cands = sorted(cand_votes.items(), key=lambda kv: kv[1], reverse=True)
            winner_votes = sorted_cands[0][1]
            runner_votes = sorted_cands[1][1] if len(sorted_cands) > 1 else 0
            winner_pct = winner_votes / total * 100.0
            runner_pct = runner_votes / total * 100.0
            margin_pct = (winner_votes - runner_votes) / total * 100.0

            winner_party = None
            # Infer winner party from counties where winner matches.
            for rec in county_out.get(year, {}).get(state, []):
                if normalize_candidate_name(rec["winner"]) == normalize_candidate_name(winner):
                    winner_party = rec["winner_party"]
                    break
            winner_party = winner_party or "OTHER"

            state_out[year][state] = {
                "state_code": state,
                "state_name": STATE_CODE_TO_NAME[state],
                "winner": winner,
                "winner_party": winner_party,
                "winner_category": party_category(winner_party),
                "popular_total_votes": total,
                "popular_winner_votes": winner_votes,
                "popular_winner_pct": winner_pct,
                "popular_runner_up_pct": runner_pct,
                "popular_margin_pct": margin_pct,
                "popular_margin_votes": winner_votes - runner_votes,
                "candidate_votes": dict(cand_votes),
            }

            national_total += total
            for cand, votes in cand_votes.items():
                national_votes[cand] += votes

        if national_total > 0:
            w = max(national_votes, key=lambda c: national_votes[c])
            national_out[year] = {
                "candidate_votes": dict(national_votes),
                "total_votes": national_total,
                "popular_winner": w,
                "popular_winner_votes": national_votes[w],
                "popular_winner_pct": national_votes[w] / national_total * 100.0,
            }

    return county_out, state_out, national_out


def resolve_party_for_candidate(candidate: str, party_map: Dict[str, str]) -> str:
    if not candidate:
        return "Other"
    cand_norm = normalize_candidate_name(candidate)
    best = None
    best_score = -1
    for name, party in party_map.items():
        n = normalize_candidate_name(name)
        if not n:
            continue
        score = -1
        if cand_norm == n:
            score = 1000
        elif cand_norm and (cand_norm in n or n in cand_norm):
            score = min(len(cand_norm), len(n))
        elif cand_norm and n and (cand_norm.split(" ")[0:1] == n.split(" ")[0:1]):
            score = 1
        if score > best_score:
            best = party
            best_score = score
    return best or "Other"


def merge_data(
    mit_state: Dict[int, Dict[str, dict]],
    mit_state_national: Dict[int, dict],
    county_state: Dict[int, Dict[str, dict]],
    county_national: Dict[int, dict],
    dave_ev: Dict[int, EvYearData],
    dave_pop: Dict[int, Dict[str, dict]],
    nara_ev: Dict[int, EvYearData],
    county_data: Dict[int, Dict[str, List[dict]]],
) -> dict:
    elections = {}

    for year in YEARS:
        if year in dave_ev:
            ev_data = dave_ev[year]
        else:
            ev_data = nara_ev.get(year)

        if not ev_data:
            continue

        states = {}
        for code, ev_state in ev_data.states.items():
            states[code] = {
                "state_code": code,
                "state_name": STATE_CODE_TO_NAME[code],
                "electoral_votes_total": ev_state.get("electoral_votes_total"),
                "winner_electoral_votes": ev_state.get("winner_electoral_votes", 0),
                "ev_breakdown": ev_state.get("ev_breakdown", []),
                "winner": ev_state.get("winner"),
                "winner_party": ev_state.get("winner_party"),
                "winner_category": ev_state.get("winner_category"),
                "popular_total_votes": None,
                "popular_winner_votes": None,
                "popular_winner_pct": None,
                "popular_runner_up_pct": None,
                "popular_margin_pct": None,
                "popular_margin_votes": None,
                "swing": False,
            }

        # Choose popular source priority.
        if year in mit_state:
            pop_source = mit_state[year]
            pop_source_type = "mit_state"
        elif year == 2024 and year in county_state:
            pop_source = county_state[year]
            pop_source_type = "mit_county_agg"
        elif year in dave_pop:
            pop_source = dave_pop[year]
            pop_source_type = "dave"
        else:
            pop_source = {}
            pop_source_type = "none"

        # Apply popular data.
        for code, pop in pop_source.items():
            if code not in states:
                states[code] = {
                    "state_code": code,
                    "state_name": STATE_CODE_TO_NAME.get(code, code),
                    "electoral_votes_total": None,
                    "winner_electoral_votes": None,
                    "ev_breakdown": [],
                    "winner": None,
                    "winner_party": None,
                    "winner_category": None,
                    "popular_total_votes": None,
                    "popular_winner_votes": None,
                    "popular_winner_pct": None,
                    "popular_runner_up_pct": None,
                    "popular_margin_pct": None,
                    "popular_margin_votes": None,
                    "swing": False,
                }

            s = states[code]
            s["popular_total_votes"] = pop.get("popular_total_votes")
            s["popular_winner_votes"] = pop.get("popular_winner_votes")
            s["popular_winner_pct"] = pop.get("popular_winner_pct")
            s["popular_runner_up_pct"] = pop.get("popular_runner_up_pct")
            s["popular_margin_pct"] = pop.get("popular_margin_pct")
            s["popular_margin_votes"] = pop.get("popular_margin_votes")

            pop_winner = pop.get("winner") or pop.get("popular_winner")
            if pop_winner:
                s["winner"] = pop_winner

                party_map = ev_data.candidate_parties
                pop_party = pop.get("winner_party")
                if not pop_party:
                    pop_party = resolve_party_for_candidate(pop_winner, party_map)
                s["winner_party"] = pop_party
                s["winner_category"] = party_category(pop_party)

            margin = s.get("popular_margin_pct")
            s["swing"] = bool(margin is not None and abs(margin) <= 5.0)

        # National summary.
        national = dict(ev_data.national)

        # Popular vote summary by source.
        pop_total = None
        pop_winner_votes = None
        pop_winner_pct = None

        if pop_source_type == "mit_state":
            nat = mit_state_national.get(year)
            if nat:
                pop_total = nat["total_votes"]
                winner_name = national.get("winner")
                cand_votes = nat["candidate_votes"]
                if winner_name:
                    # fuzzy match to EV winner
                    best_key = None
                    best_score = -1
                    wn = normalize_candidate_name(winner_name)
                    for cand in cand_votes:
                        cn = normalize_candidate_name(cand)
                        score = 0
                        if wn == cn:
                            score = 1000
                        elif wn in cn or cn in wn:
                            score = min(len(wn), len(cn))
                        if score > best_score:
                            best_score = score
                            best_key = cand
                    if best_key:
                        pop_winner_votes = cand_votes[best_key]
                if pop_winner_votes is None:
                    top_c = max(cand_votes, key=lambda c: cand_votes[c])
                    pop_winner_votes = cand_votes[top_c]
                pop_winner_pct = (pop_winner_votes / pop_total * 100.0) if pop_total else None

        elif pop_source_type == "mit_county_agg":
            nat = county_national.get(year)
            if nat:
                pop_total = nat["total_votes"]
                winner_name = national.get("winner")
                cand_votes = nat["candidate_votes"]
                if winner_name:
                    wn = normalize_candidate_name(winner_name)
                    best_key = None
                    best_score = -1
                    for cand in cand_votes:
                        cn = normalize_candidate_name(cand)
                        score = 0
                        if wn == cn:
                            score = 1000
                        elif wn in cn or cn in wn:
                            score = min(len(wn), len(cn))
                        if score > best_score:
                            best_score = score
                            best_key = cand
                    if best_key:
                        pop_winner_votes = cand_votes[best_key]
                if pop_winner_votes is None:
                    top_c = max(cand_votes, key=lambda c: cand_votes[c])
                    pop_winner_votes = cand_votes[top_c]
                pop_winner_pct = (pop_winner_votes / pop_total * 100.0) if pop_total else None

        elif pop_source_type == "dave":
            # Sum states where popular vote exists.
            total_votes = 0
            cand_votes = defaultdict(int)
            for ps in pop_source.values():
                if ps.get("popular_total_votes"):
                    total_votes += ps["popular_total_votes"]
                for c in ps.get("candidates", []):
                    cand_votes[c["candidate"]] += c["votes"]
            if total_votes > 0 and cand_votes:
                pop_total = total_votes
                winner_name = national.get("winner")
                if winner_name:
                    wn = normalize_candidate_name(winner_name)
                    best_key = None
                    best_score = -1
                    for cand in cand_votes:
                        cn = normalize_candidate_name(cand)
                        score = 0
                        if wn == cn:
                            score = 1000
                        elif wn in cn or cn in wn:
                            score = min(len(wn), len(cn))
                        if score > best_score:
                            best_score = score
                            best_key = cand
                    if best_key:
                        pop_winner_votes = cand_votes[best_key]
                if pop_winner_votes is None:
                    top_c = max(cand_votes, key=lambda c: cand_votes[c])
                    pop_winner_votes = cand_votes[top_c]
                pop_winner_pct = pop_winner_votes / pop_total * 100.0

        national["popular_votes_total"] = pop_total
        national["winner_popular_votes"] = pop_winner_votes
        national["winner_popular_pct"] = pop_winner_pct

        elections[str(year)] = {
            "year": year,
            "national": national,
            "states": states,
            "has_county_data": year in county_data,
        }

    payload = {
        "meta": {
            "title": "US Presidential Elections 1789-2024",
            "years": YEARS,
            "sources": [
                {
                    "name": "MIT Election Data and Science Lab - U.S. President 1976-2020",
                    "url": "https://doi.org/10.7910/DVN/42MVDX",
                },
                {
                    "name": "MIT Election Data and Science Lab - County Presidential Election Returns 2000-2024",
                    "url": "https://doi.org/10.7910/DVN/VOQCHQ",
                },
                {
                    "name": "Dave Leip's Atlas of U.S. Presidential Elections",
                    "url": "https://uselectionatlas.org/RESULTS/",
                },
                {
                    "name": "NARA Electoral College Results (1789-1820 fallback)",
                    "url": "https://www.archives.gov/electoral-college",
                },
            ],
            "notes": [
                "County-level data is from MIT and available for 2000-2024.",
                "Dave Leip pages currently return database errors for 1789-1820; NARA fills that gap for electoral results.",
            ],
        },
        "states": [
            {
                "code": code,
                "name": name,
                "fips": fips,
            }
            for code, name, fips in STATE_INFO
        ],
        "elections": elections,
        "county_results": {
            str(year): {state: rows for state, rows in states.items()}
            for year, states in sorted(county_data.items())
        },
    }
    return payload


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    mit_state, mit_state_nat = load_mit_state()
    county_data, county_state, county_nat = load_mit_county()

    dave_ev: Dict[int, EvYearData] = {}
    dave_pop: Dict[int, Dict[str, dict]] = {}
    nara_ev: Dict[int, EvYearData] = {}

    for y in DAVE_YEARS:
        try:
            dave_ev[y] = scrape_dave_evote(y)
        except Exception as exc:
            print(f"[warn] Dave EV scrape failed for {y}: {exc}")
        try:
            dave_pop[y] = scrape_dave_popular_by_state(y)
        except Exception as exc:
            print(f"[warn] Dave popular scrape failed for {y}: {exc}")
        time.sleep(0.05)

    for y in EARLY_YEARS:
        try:
            parsed = parse_nara_early(y)
            if parsed:
                nara_ev[y] = parsed
        except Exception as exc:
            print(f"[warn] NARA parse failed for {y}: {exc}")
        time.sleep(0.05)

    payload = merge_data(
        mit_state=mit_state,
        mit_state_national=mit_state_nat,
        county_state=county_state,
        county_national=county_nat,
        dave_ev=dave_ev,
        dave_pop=dave_pop,
        nara_ev=nara_ev,
        county_data=county_data,
    )

    out_file = OUT_DIR / "elections_data.json"
    out_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"Wrote {out_file} ({out_file.stat().st_size / 1024 / 1024:.2f} MB)")


if __name__ == "__main__":
    main()
