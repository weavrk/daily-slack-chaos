"""Real astrology for the Horoscopes section.

  python3 stars.py read                print today's sky facts and all 12 published readings
  python3 stars.py build lines.json    check the write-up, then make /tmp/payload.json and /tmp/body.txt

Readings: The AstroTwins (astrostyle.com). Sky dates and meanings: Cafe Astrology.
Planet positions are calculated from NASA JPL's published orbits, so retrogrades are always current.
Both sites forbid reposting their text, so "build" refuses lines that copy it.
"""
import concurrent.futures
import datetime
import html
import json
import math
import re
import sys
import zoneinfo

from drop import LOG, fetch, plain, today

SIGNS = ["Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo", "Libra", "Scorpio",
         "Sagittarius", "Capricorn", "Aquarius", "Pisces"]
READING = "https://astrostyle.com/horoscopes/daily/{}/"
SKY = "https://cafeastrology.com/thisweekinastrology.html"
COPIED_WORDS = 7  # this many words in a row from a source counts as copying
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
PHASES = ["new moon", "waxing crescent", "first quarter", "waxing gibbous",
          "full moon", "waning gibbous", "last quarter", "waning crescent"]
# https://ssd.jpl.nasa.gov/planets/approx_pos.html (1800-2050): a, e, I, L, perihelion, node, then change per century
ORBITS = {
    "Mercury": ((0.38709927, 0.20563593, 7.00497902, 252.25032350, 77.45779628, 48.33076593),
                (0.00000037, 0.00001906, -0.00594749, 149472.67411175, 0.16047689, -0.12534081)),
    "Venus": ((0.72333566, 0.00677672, 3.39467605, 181.97909950, 131.60246718, 76.67984255),
              (0.00000390, -0.00004107, -0.00078890, 58517.81538729, 0.00268329, -0.27769418)),
    "Earth": ((1.00000261, 0.01671123, -0.00001531, 100.46457166, 102.93768193, 0.0),
              (0.00000562, -0.00004392, -0.01294668, 35999.37244981, 0.32327364, 0.0)),
    "Mars": ((1.52371034, 0.09339410, 1.84969142, -4.55343205, -23.94362959, 49.55953891),
             (0.00001847, 0.00007882, -0.00813131, 19140.30268499, 0.44441088, -0.29257343)),
    "Jupiter": ((5.20288700, 0.04838624, 1.30439695, 34.39644051, 14.72847983, 100.47390909),
                (-0.00011607, -0.00013253, -0.00183714, 3034.74612775, 0.21252668, 0.20469106)),
    "Saturn": ((9.53667594, 0.05386179, 2.48599187, 49.95424423, 92.59887831, 113.66242448),
               (-0.00125060, -0.00050991, 0.00193609, 1222.49362201, -0.41897216, -0.28867794)),
    "Uranus": ((19.18916464, 0.04725744, 0.77263783, 313.23810451, 170.95427630, 74.01692503),
               (-0.00196176, -0.00004397, -0.00242939, 428.48202785, 0.40805281, 0.04240589)),
    "Neptune": ((30.06992276, 0.00859048, 1.77004347, -55.12002969, 44.96476227, 131.78422574),
                (0.00026291, 0.00005105, 0.00035372, 218.45945325, -0.32241464, -0.00508664)),
    "Pluto": ((39.48211675, 0.24882730, 17.14001206, 238.92903833, 224.06891629, 110.30393684),
              (-0.00031596, 0.00005170, 0.00004818, 145.20780515, -0.04062942, -0.01183482)),
}


def position(planet, century):
    a, e, i, l, w, node = (x + y * century for x, y in zip(*ORBITS[planet]))
    mean = math.radians((l - w) % 360)
    k = mean
    for _ in range(12):
        k -= (k - e * math.sin(k) - mean) / (1 - e * math.cos(k))
    x, y = a * (math.cos(k) - e), a * math.sqrt(1 - e * e) * math.sin(k)
    o, n, i = math.radians(w - node), math.radians(node), math.radians(i)
    co, so, cn, sn, ci = math.cos(o), math.sin(o), math.cos(n), math.sin(n), math.cos(i)
    return (co * cn - so * sn * ci) * x - (so * cn + co * sn * ci) * y, (co * sn + so * cn * ci) * x + (co * cn * ci - so * sn) * y


def longitude(body, when):
    """Degrees around the zodiac as seen from Earth: 0 is the start of Aries."""
    days = (when - datetime.datetime(2000, 1, 1, 12, tzinfo=datetime.timezone.utc)).total_seconds() / 86400
    if body == "Moon":
        sin = lambda start, speed: math.sin(math.radians(start + speed * days))
        return (218.316 + 13.176396 * days + 6.289 * sin(134.963, 13.064993) + 1.274 * sin(100.737, 11.316505)
                + 0.658 * sin(235.700, 24.381498) + 0.214 * sin(269.926, 26.129986)
                - 0.186 * sin(357.529, 0.985600) - 0.114 * sin(186.544, 26.458700)) % 360
    century = days / 36525
    earth = position("Earth", century)
    x, y = (0, 0) if body == "Sun" else position(body, century)
    return (math.degrees(math.atan2(y - earth[1], x - earth[0])) + 1.397 * century) % 360


def retrograde(planet, when):
    half = datetime.timedelta(hours=12)
    return (longitude(planet, when + half) - longitude(planet, when - half)) % 360 > 180


def sign(body, when):
    return SIGNS[int(longitude(body, when) // 30)]


def text(page):
    page = re.sub(r"(?is)<(script|style).*?</\1>", "", page)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page))).strip()


def covers(heading, day):
    """True if "December 17, 2026", "December 19-20, 2026" or "December 31 - January 1" includes the day."""
    dates, month = [], None
    for name, number in re.findall(r"(?:(" + "|".join(MONTHS) + r")[a-z]*\.? )?\b(\d{1,2})\b(?!\d)", heading):
        month = MONTHS.index(name) + 1 if name else month
        if month:
            dates.append((month, int(number)))
    return bool(dates) and (day.month, day.day) in (dates[0], dates[-1])


def reading(name, day):
    page = fetch(READING.format(name.lower()))
    for block in re.findall(r'<div class="horoscope-content"[^>]*display:\s*block[^>]*>(.*?)</div>\s*</div>', page, re.S):
        found = re.search(r"<h1[^>]*>(.*?)</h1>\s*<div[^>]*>(.*)", block, re.S)
        if found and covers(text(found.group(1)).split(" for ")[-1], day) and len(text(found.group(2))) > 80:
            return text(found.group(2))
    raise ValueError(f"no {name} reading dated {day}")


def readings(day):
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        return dict(zip(SIGNS, pool.map(lambda s: reading(s, day), SIGNS)))


def sky(now):
    day = now.astimezone(zoneinfo.ZoneInfo("America/New_York")).date()
    out = ["RIGHT NOW (calculated):"]
    for planet in ORBITS:
        if planet != "Earth":
            out.append(f"- {planet} in {sign(planet, now)}, {'RETROGRADE' if retrograde(planet, now) else 'direct (not retrograde)'}")
    phase = (longitude("Moon", now) - longitude("Sun", now)) % 360
    out.append(f"- Sun in {sign('Sun', now)}, Moon in {sign('Moon', now)}, {PHASES[int((phase + 22.5) % 360 // 45)]}")
    state = retrograde("Mercury", now)
    turn = next(t for t in (now + datetime.timedelta(hours=6 * n) for n in range(600)) if retrograde("Mercury", t) != state)
    out.append(f"- Mercury next turns {'direct' if state else 'retrograde'} around {turn:%B} {turn.day}")
    try:
        page = text(fetch(SKY))
    except Exception as error:
        return "\n".join(out + [f"Cafe Astrology could not be read ({error}). Use only the facts above."]), ""
    month = r"(?:" + "|".join(MONTHS) + r")[a-z]*"
    events = {}
    for m, d, y, what in re.findall(rf"({month}) (\d{{1,2}}) ?, (20\d\d), \d{{1,2}}:\d\d [AP]M, (.{{5,75}}?)(?= {month} \d{{1,2}} ?, 20| \(Times| See also)", page):
        when = datetime.date(int(y), MONTHS.index(m[:3]) + 1, int(d))
        if -14 <= (when - day).days <= 21:
            events[(when, what)] = None
    out.append("\nDATES (Cafe Astrology, Eastern time):")
    out += [f"- {when:%a %b} {when.day}: {what}" for when, what in sorted(events)]
    # The page moves to next week early, so only use its commentary when it is about this week.
    week = re.search(rf"This Week in Astrology: ({month}) (\d{{1,2}})\D.*?(20\d\d)", page)
    notes = ""
    if week:
        start = datetime.date(int(week.group(3)), MONTHS.index(week.group(1)[:3]) + 1, int(week.group(2)))
        if 0 <= (day - start).days < 7:
            notes = page[week.end():][:7000]
    return "\n".join(out), notes


def copied(line, source):
    words, source = plain(line).split(), f" {plain(source)} "
    return any(f" {' '.join(words[i:i + COPIED_WORDS])} " in source for i in range(len(words) - COPIED_WORDS + 1))


def build(path):
    with open(path) as f:
        lines = json.load(f)
    with open(LOG) as f:
        log = f" {plain(f.read())} "
    day = today()
    sources = readings(day)
    sources["lead"] = sky(datetime.datetime.now(datetime.timezone.utc))[1]
    problems = [f"missing: {k}" for k in sources if not str(lines.get(k, "")).strip()]
    problems += [f"unknown: {k}" for k in lines if k not in sources]
    for k in sources:
        line = str(lines.get(k, "")).strip()
        limit = 110 if k == "lead" else 22
        if len(line.split()) > limit:
            problems.append(f"{k}: over {limit} words")
        if line and copied(line, sources[k]):
            problems.append(f"{k}: copies the source, use your own words")
        if line and f" {plain(line)} " in log:
            problems.append(f"{k}: already posted before, rewrite it")
    if problems:
        sys.exit("Not built:\n" + "\n".join(problems))
    message = f"*🔮 Horoscopes: {day:%A, %B} {day.day}*\n{lines['lead'].strip()}\n\n"
    for glyph, s in zip("♈♉♊♋♌♍♎♏♐♑♒♓", SIGNS):
        message += f"{glyph} *<{READING.format(s.lower())}|{s}>:* {lines[s].strip()}\n"
    message += (f"\n_Tap your sign to read more. Readings condensed from <https://astrostyle.com/horoscopes/|The AstroTwins>, "
                f"sky notes from <{SKY}|Cafe Astrology>._")
    with open("/tmp/payload.json", "w") as f:
        json.dump({"username": "internet", "icon_emoji": ":nail_care:", "text": message,
                   "unfurl_links": False, "unfurl_media": False}, f)
    with open("/tmp/body.txt", "w") as f:
        f.write(f"{day} | {message}")
    print(f"{message}\n\nBuilt. Key: {day}")


if __name__ == "__main__":
    if sys.argv[1:] == ["read"]:
        try:
            found = readings(today())
        except Exception as error:
            sys.exit(f"No horoscopes today: {error}. Do media instead.")
        facts, notes = sky(datetime.datetime.now(datetime.timezone.utc))
        print(facts)
        print(f"\nWHAT IT MEANS (Cafe Astrology, for ideas only, do not copy):\n{notes or 'Nothing for this week. Stick to the facts above.'}")
        print("\nREADINGS (The AstroTwins, condense, do not copy):")
        for s in SIGNS:
            print(f"\n{s}: {found[s]}")
    elif len(sys.argv) == 3 and sys.argv[1] == "build":
        build(sys.argv[2])
    else:
        sys.exit(__doc__)
