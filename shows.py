"""Keeps reality-shows.csv, the log of shows and cast the Hot Take section searches.

  python3 shows.py update [--all]   add new shows, refresh stale rows (--all: every row)
  python3 shows.py add "<show>" "<name>"   log a cast member found in a story (goes in extra_people)
  python3 shows.py list             print the log, what's on now first

Edit the CSV by hand any time. "extra_people" is never overwritten by updates.
Set "search" to no to stop searching a show. Rows are never deleted.
"""
import csv
import datetime
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

from drop import fetch

CSV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reality-shows.csv")
FIELDS = ["show", "network", "search", "status", "season", "premiere", "current_cast", "past_cast", "extra_people", "wikipedia", "last_checked"]
REFRESH_DAYS = 7
PER_RUN = 12  # Wikipedia blocks fast readers, so a normal run refreshes a few rows
GUIDES = "https://www.realityblurred.com/realitytv/topic/reality-tv-schedule/"
OTHER_NETWORKS = r"\b(Netflix|Peacock|Hulu|ABC|TLC)\b"
DATING = r"\b(love|dating|daters?|bachelor\w*|romance|boyfriend|housewives|wives|selling|traitors|temptation|90 day|ultimatum|villa)\b"


def load():
    if not os.path.exists(CSV):
        return []
    with open(CSV, newline="") as f:
        return list(csv.DictReader(f))


def save(rows):
    order = {"on now": 0, "coming soon": 1, "recently on": 2, "off season": 3}
    rows.sort(key=lambda r: (r["network"] != "Bravo", order.get(r["status"], 4), r["show"]))
    with open(CSV, "w", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerows({k: r.get(k, "") for k in FIELDS} for r in rows)


def clean(text):
    text = re.sub(r"<(sup|style)\b.*?</\1>", "", text, flags=re.S)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())


def simple(name):
    name = name.lower().replace("é", "e")
    return re.sub(r"[^a-z0-9]", "", re.sub(r"^the ", "", name))


# ---------- what's premiering, from Reality Blurred's quarterly guides

def parse_date(text, near):
    m = re.search(r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? (\d{1,2})", text)
    if not m:
        return None
    month = "JanFebMarAprMayJunJulAugSepOctNovDec".index(m.group(1)) // 3 + 1
    # Guides leave the year out, so take whichever is nearest to when the guide came out.
    options = []
    for year in (near.year - 1, near.year, near.year + 1):
        try:
            options.append(datetime.date(year, month, int(m.group(2))))
        except ValueError:
            pass
    return min(options, key=lambda d: abs((d - near).days)) if options else None


def guide_shows():
    today = datetime.date.today()
    pattern = r"https://www\.realityblurred\.com/realitytv/(\d{4})/(\d{2})/(?:winter|spring|summer|fall)-[a-z0-9-]*(?:schedule|premiere|guide|shows)[a-z0-9-]*/"
    index = fetch(GUIDES)
    newest = max(re.finditer(pattern, index), key=lambda m: m.groups(), default=None)
    guides = {}
    # The newest guide links back to the previous one, which covers shows still airing.
    for m in re.finditer(pattern, index + (fetch(newest.group(0)) if newest else "")):
        published = datetime.date(int(m.group(1)), int(m.group(2)), 1)
        if (today - published).days < 200:
            guides[m.group(0)] = published
    for url, published in guides.items():
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", fetch(url), re.S):
            cell = re.search(r"<td[^>]*>(.*?)</td>", row, re.S)
            title = re.search(r"<strong>(.*?)</strong>", cell.group(1), re.S) if cell else None
            if not title:
                continue
            name, rest = clean(title.group(1)), clean(cell.group(1)[title.end():])
            date = parse_date(rest, published)
            bravo = re.search(r"\bBravo\b", rest)
            other = re.search(OTHER_NETWORKS, rest)
            if name and date and (bravo or (other and re.search(DATING, name, re.I))):
                yield name, "Bravo" if bravo else other.group(1), date


# ---------- seasons and cast, from Wikipedia

def wikipedia(page):
    url = "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "parse", "page": page, "prop": "text", "redirects": 1, "format": "json", "formatversion": 2})
    for wait in (0, 30, 60):
        time.sleep(wait)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "reality-show-log/1.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r).get("parse", {}).get("text", "")
        except urllib.error.HTTPError as e:
            if e.code != 429:
                raise
    return None


def table_rows(table):
    for row in re.findall(r"<tr\b.*?</tr>", table, re.S):
        cells = []
        for attrs, body in re.findall(r"<t[hd]\b([^>]*)>(.*?)</t[hd]>", row, re.S):
            span = re.search(r'colspan="?(\d+)', attrs)
            cells.append((clean(body), int(span.group(1)) if span else 1))
        if cells:
            yield cells


def read_page(page_html):
    today = datetime.date.today()
    info = {}
    for table in re.findall(r"<table\b[^>]*wikitable.*?</table>", page_html, re.S):
        rows = list(table_rows(table))
        head = rows[0][0][0].lower() if rows else ""
        if head.startswith("cast member") and "current_cast" not in info:
            current, past = [], []
            for (name, _), *seasons in (r for r in rows[1:] if len(r) > 1 and not r[0][0].isdigit()):
                roles = ["" if role.lower() in ("guest", "does not appear") else role
                         for role, span in seasons for _ in range(span)]
                if roles[-1]:
                    current.append(name)
                elif "Main" in roles or sum(map(bool, roles)) >= 2:
                    past.append(name)
            info.update(current_cast=current, past_cast=past)
        elif head in ("season", "series") and "season" not in info:
            dated = [(r[0][0], re.findall(r"\( (\d{4}-\d\d-\d\d) \)", " ".join(c[0] for c in r)), " ".join(c[0] for c in r)) for r in rows]
            dated = [d for d in dated if d[1]]
            if dated:
                season, dates, text = dated[-1]
                start, end = datetime.date.fromisoformat(dates[0]), datetime.date.fromisoformat(dates[-1])
                running = "TBA" in text and len(dates) == 1
                if start > today:
                    status = "coming soon"
                elif running or end >= today:
                    status = "on now"
                else:
                    status = "recently on" if (today - end).days <= 60 else "off season"
                info.update(season=season, premiere=start.isoformat(), status=status)
    # The info box has newly announced cast before the table does, and hosts for shows with no table.
    box = re.search(r'<table\b[^>]*infobox.*?</table>', page_html, re.S)
    for label in ("Starring",) if "current_cast" in info else ("Starring", "Presented by", "Hosted by"):
        row = re.search(rf"<th[^>]*>\s*{label}\s*</th>\s*<td[^>]*>(.*?)</td>", box.group(0), re.S) if box else None
        if row:
            names = [clean(n) for n in re.split(r"</li>|<br\s*/?>", row.group(1))]
            known = info.get("current_cast", []) + info.get("past_cast", [])
            info["current_cast"] = info.get("current_cast", []) + [
                n for n in names if n not in known and 2 <= len(n.split()) <= 4 and not re.search(r"cast|season|participant|contestant|\d|\(", n, re.I)]
    return info


def add(show, name):
    rows = load()
    for row in rows:
        if simple(row["show"]) == simple(show):
            people = "; ".join(row[k] for k in ("current_cast", "past_cast", "extra_people") if row[k]).split("; ")
            if name in people:
                print(f"Already logged: {name}")
                return
            row["extra_people"] = "; ".join(filter(None, [row["extra_people"], name]))
            save(rows)
            print(f"Added {name} to {row['show']}")
            return
    sys.exit(f"No show called {show} in the log.")


def update(everything=False):
    today = datetime.date.today()
    rows = load()
    known = {simple(r["show"]): r for r in rows}
    try:
        for name, network, date in guide_shows():
            row = known.get(simple(name))
            if not row:
                row = {"show": name, "network": network, "search": "yes", "wikipedia": name}
                rows.append(row)
                known[simple(name)] = row
                print(f"Added: {name}")
            if date.isoformat() > row.get("premiere", ""):
                row["premiere"] = date.isoformat()
                age = (today - date).days
                row["status"] = "coming soon" if age < 0 else "on now" if age <= 75 else "recently on"
    except Exception as e:
        print(f"(premiere guide skipped: {e})")

    stale = [r for r in rows if everything or not r.get("last_checked")
             or (today - datetime.date.fromisoformat(r["last_checked"])).days >= REFRESH_DAYS]
    stale.sort(key=lambda r: r.get("last_checked") or "")
    for row in stale if everything else stale[:PER_RUN]:
        try:
            page = wikipedia(row["wikipedia"]) if row.get("wikipedia") else ""
        except Exception as e:
            print(f"({row['show']} skipped: {e})")
            continue
        if page is None:
            print("(Wikipedia is rate limiting; the rest will refresh next time)")
            break
        info = read_page(page)
        before = {n for n in row.get("current_cast", "").split("; ") if n}
        if info.get("premiere", "9") < row.get("premiere", ""):
            for k in ("status", "season", "premiere"):  # the guide knows of a newer season
                info.pop(k, None)
        for k, v in info.items():
            if v:
                row[k] = "; ".join(v) if isinstance(v, list) else v
        after = {n for n in row.get("current_cast", "").split("; ") if n}
        if before and after != before:
            print(f"{row['show']}: in {sorted(after - before)}, out {sorted(before - after)}")
        row["last_checked"] = today.isoformat()
        time.sleep(4)
    # A premiere date passes between refreshes.
    for row in rows:
        if row.get("status") == "coming soon" and row.get("premiere", "9") <= today.isoformat():
            row["status"] = "on now"
    save(rows)
    print(f"{len(rows)} shows in the log.")


if __name__ == "__main__":
    if sys.argv[1:2] == ["update"]:
        update("--all" in sys.argv)
    elif len(sys.argv) == 4 and sys.argv[1] == "add":
        add(sys.argv[2], sys.argv[3])
    elif sys.argv[1:] == ["list"]:
        for r in load():
            cast = [n for n in r["current_cast"].split("; ") if n]
            past = [n for n in r["past_cast"].split("; ") if n]
            print(f"{r['network']:8} | {r['status'] or '?':11} | {r['premiere']:10} | {r['show']} | {len(cast)} current, {len(past)} past")
    else:
        sys.exit(__doc__)
