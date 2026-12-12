"""ESPN public standings (site.web.api.espn.com). Returns {team display name: rank}, 1 = best.
site.api.espn.com refuses API traffic (403 from the CDN for any client) — site.web.api.espn.com
serves the same JSON. Soccer and racing tables carry an explicit rank; US leagues are ordered
by win% with playoff seed as the tie-break. College football is the exception: ESPN only
serves *conference* standings for it, so this module orders it the way the comp's rules do —
the playoff field by how deep each team has gone and then by seed, everyone else on the AP
poll, its "others receiving votes", then win-loss record and strength of schedule. Before the
field is set, the playoff committee's ranking leads once it starts in November (it, not the
AP poll, decides who gets in) and the AP Top 25 leads before that. MLB's 'points' stat is
games-back, not table points —
championship points are only trusted for racing (championshipPts).
"""
import json, datetime, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor

def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "utc-scoreboard/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        # ESPN says why in the body; without it a 400 in the log is just a 400
        try:
            body = " ".join(e.read(300).decode("utf-8", "replace").split())
        except Exception:
            body = ""
        raise urllib.error.HTTPError(url, e.code, e.reason + (f" — {body}" if body else ""),
                                     e.headers, None) from None

def _entries(node, out):
    """Walk ESPN's nested 'children' groups and collect every standings entry."""
    if isinstance(node, dict):
        for e in node.get("standings", {}).get("entries", []):
            out.append(e)
        for c in node.get("children", []):
            _entries(c, out)
    elif isinstance(node, list):
        for c in node:
            _entries(c, out)
    return out

def _stat(entry, *names):
    for s in entry.get("stats", []):
        if s.get("name") in names or s.get("abbreviation") in names:
            return s.get("value")
    return None

def _overall(entry):
    """The W-L[-T] numbers from the 'overall' record stat. NHL's reads '4-1-0, 8 PTS', so
    only what's before the comma is the record."""
    for s in entry.get("stats", []):
        if s.get("name") == "overall":
            raw = (s.get("displayValue") or s.get("summary") or "").split(",")[0].strip()
            try:
                return [int(x) for x in raw.split("-")]
            except ValueError:
                return None
    return None


def _record_winpct(entry):
    """Win% from the overall 'W-L' or 'W-L-T' record string; 0.0 before any games."""
    n = _overall(entry)
    if n is None:
        return None
    games = sum(n)
    if len(n) < 2 or games == 0:
        return 0.0
    return (n[0] + 0.5 * (n[2] if len(n) > 2 else 0)) / games

COLLEGE = "football/college-football"


def _with_locations(table, locs):
    """'Texas' -> Texas Longhorns, distinct from 'Texas A&M' and 'North Texas'.
    Only unambiguous locations are added, so a shared one is never guessed at."""
    for loc, names in locs.items():
        if len(names) == 1 and loc not in table:
            only = next(iter(names))
            if only in table:
                table[loc] = table[only]
    return table


def _record(entry):
    """(wins, losses) from the overall record string, falling back to the W/L stats."""
    n = _overall(entry)
    if n and len(n) >= 2:
        return n[0], n[1]
    w, l = _stat(entry, "wins"), _stat(entry, "losses")
    return int(w or 0), int(l or 0)


def _team_keys(team):
    """The keys a poll entry is filed under: ESPN team id first (exact), display name second."""
    name = team.get("displayName") or " ".join(
        x for x in (team.get("location"), team.get("name")) if x).strip()
    return [k for k in (str(team.get("id") or ""), name) if k]


def polls(path, season=""):
    """Every poll ESPN publishes for the competition, sorted into the ones the comp uses:

        ap      {team: AP Top 25 rank}
        others  {team: AP points} for "others receiving votes"
        cfp     {team: playoff committee rank}        (from early November)
        seeds   {team: playoff seed}                  (once the 12-team field is set)

    Every map is keyed by ESPN team id with the display name as a fallback key. Anything
    that can't be read is simply empty, so the caller falls back a step at a time."""
    out = {"ap": {}, "others": {}, "cfp": {}, "seeds": {}}
    url = f"https://site.web.api.espn.com/apis/site/v2/sports/{path}/rankings"
    if season:
        url += f"?season={season}"
    try:
        data = _get(url)
    except Exception:
        return out

    def put(table, team, value):
        for k in _team_keys(team):
            table.setdefault(k, value)

    seen = set()
    for poll in data.get("rankings") or []:
        kind = str(poll.get("type") or "").lower()
        blob = f" {kind} {poll.get('shortName', '')} {poll.get('name', '')} ".lower()
        if kind == "tournament" or "seeding" in blob:
            what = "seeds"
        elif kind == "cfp" or "playoff" in blob:
            what = "cfp"
        elif kind == "ap" or " ap " in blob or "associated press" in blob:
            what = "ap"
        else:
            continue                                  # the coaches' poll and anything else
        if what in seen:
            continue                                  # first of each kind is the current one
        seen.add(what)
        for r in poll.get("ranks") or []:
            team, cur = r.get("team") or {}, r.get("current")
            if what in ("ap", "cfp") and cur:
                put(out[what], team, int(cur))
            # The committee poll carries a seed on the playoff teams it ranks; the seedings
            # poll *is* the field, 1 to 12, and is the only place an automatic qualifier
            # from outside the committee's 25 shows up (Boise State, 12 seed, 2026).
            seed = r.get("seed") or (cur if what == "seeds" else None)
            if what != "ap" and seed:
                try:
                    put(out["seeds"], team, int(seed))
                except (TypeError, ValueError):
                    pass
        if what == "ap":
            for r in poll.get("others") or []:
                try:
                    pts = float(r.get("points") or 0)
                except (TypeError, ValueError):
                    continue
                if pts > 0:
                    put(out["others"], r.get("team") or {}, pts)
    return out


def ap_ranks(path, season=""):
    """{team id and name: AP rank} for the current AP Top 25, or {} if it can't be read."""
    return polls(path, season)["ap"]


PLAYOFF_ROUNDS = (("national championship", 4), ("semifinal", 3), ("quarterfinal", 2), ("first round", 1))


def _playoff_round(event):
    """1-4 for a College Football Playoff game (first round, quarter, semi, final), else None.
    ESPN labels them in the event's notes: 'College Football Playoff First Round Game',
    '... Quarterfinal at the Rose Bowl', and so on. Ordinary bowls carry no playoff label."""
    comp = (event.get("competitions") or [{}])[0]
    text = " ".join(str(n.get("headline") or "") for n in
                    (event.get("notes") or []) + (comp.get("notes") or [])).lower()
    if "playoff" not in text and "national championship" not in text:
        return None
    for label, rnd in PLAYOFF_ROUNDS:
        if label in text:
            return rnd
    return None


def _postseason_events(path, season):
    """Every postseason game of the season. ESPN files the whole bowl season as week 1 of
    season type 3, so one call covers it; if that ever stops working, fall back to walking
    the scoreboard a day at a time from mid-December (see scoreboard() on why not a range)."""
    try:
        url = (f"https://site.web.api.espn.com/apis/site/v2/sports/{path}/scoreboard"
               f"?seasontype=3&week=1&groups=80&limit=300" + (f"&dates={season}" if season else ""))
        events = _get(url).get("events") or []
        if events:
            return events
    except Exception:
        pass
    year = int(season) if season else datetime.date.today().year
    first, last = datetime.date(year, 12, 12), datetime.date(year + 1, 1, 31)
    today = datetime.date.today()
    if today < first:
        return []
    days = [first + datetime.timedelta(days=n) for n in range((min(today, last) - first).days + 1)]

    def one(day):
        try:
            return scoreboard(path, day)
        except Exception:
            return []

    with ThreadPoolExecutor(max_workers=SCOREBOARD_WORKERS) as pool:
        fetched = list(pool.map(one, days))
    seen, out = set(), []
    for evs in fetched:
        for e in evs:
            if e.get("id") not in seen:
                seen.add(e.get("id"))
                out.append(e)
    return out


def playoff_reached(path, season, seeds):
    """{team: the playoff round a team has reached} — 1 first round, 2 quarter-final,
    3 semi-final, 4 final, 5 champion. Everyone starts where the bracket puts them (in a
    12-team field the top four seeds have a bye into the quarter-finals) and each finished
    playoff game moves its winner on a round and leaves its loser where they fell. If the
    results can't be read, teams simply stay at their starting round, which orders the
    field by seed. Byes are worked out from the size of the field — ESPN's own
    firstRoundBye flag reads false for every team, top four included."""
    size = len(set(seeds.values()))
    byes = (1 << max(size - 1, 0).bit_length()) - size if size else 0
    reached = {k: (2 if seed <= byes else 1) for k, seed in seeds.items()}
    try:
        events = _postseason_events(path, season)
    except Exception:
        events = []
    for e in events:
        rnd = _playoff_round(e)
        comp = (e.get("competitions") or [{}])[0]
        done = (comp.get("status") or e.get("status") or {}).get("type", {}).get("completed")
        sides = comp.get("competitors") or []
        if not rnd or not done or len(sides) != 2:
            continue
        won = [c for c in sides if c.get("winner")]
        if len(won) != 1:                      # no winner flag: fall back to the score
            try:
                a, b = (float(c.get("score") or 0) for c in sides)
            except (TypeError, ValueError):
                continue
            if a == b:
                continue
            won = [sides[0] if a > b else sides[1]]
        for c in sides:
            keys = _team_keys(c.get("team") or {})
            if not any(k in seeds for k in keys):
                continue                       # not one of the twelve — some other bracket
            for k in keys:
                reached[k] = max(reached.get(k, 0), rnd + 1 if c is won[0] else rnd)
    return reached


def sos(path, season=""):
    """{team id and name: strength-of-schedule rating}, higher = tougher, from ESPN's FPI.
    Only ever a tie-break behind the record, so any failure just returns {} and equally
    matched teams share a rank instead."""
    url = f"https://site.web.api.espn.com/apis/fitt/v3/sports/{path}/powerindex?limit=300"
    if season:
        url += f"&season={season}"
    try:
        data = _get(url)
    except Exception:
        return {}
    out = {}
    for t in data.get("teams") or []:
        team = t.get("team") or {}
        name = team.get("displayName") or " ".join(
            x for x in (team.get("location"), team.get("name")) if x).strip()
        for cat in t.get("categories") or []:
            names = [str(n).lower() for n in (cat.get("names") or [])]
            values = cat.get("values") or []
            for i, n in enumerate(names):
                if n in ("sos", "strengthofschedule") and i < len(values):
                    try:
                        v = float(values[i])
                    except (TypeError, ValueError):
                        continue
                    if team.get("id"):
                        out[str(team["id"])] = v
                    if name:
                        out.setdefault(name, v)
    return out


def _hockey_key(hk):
    """NHL tables run on points — two a win, one an overtime or shootout loss — not win
    percentage, and ESPN doesn't publish a winPercent for hockey at all. Ties split the
    way the league splits them: fewer games played, then regulation wins, then
    regulation-plus-overtime wins, then goal difference."""
    return (-(hk.get("points") or 0), hk.get("gp") or 0, -(hk.get("regWins") or 0),
            -(hk.get("rotWins") or 0), -(hk.get("diff") or 0))


def _college_table(path, season, rows, locs):
    """College football, ordered the way the comp's rules judge it.

    Once the playoff field is set: the twelve playoff teams first, by how far each has gone
    and then by seed (so before a ball is kicked it is simply seed order, and a team knocked
    out in the same round as another sits behind the better seed). Everyone else follows on
    the AP Top 25, then AP "others receiving votes", then win-loss record, then strength of
    schedule — the rules' order for teams that miss the playoff.

    Before the field is set: the playoff committee's Top 25 leads from the week it first
    appears, because that ranking — not the AP poll — decides who makes the playoff; AP
    fills in behind it. Before the committee's first ranking it is the AP poll alone.

    ESPN's standings endpoint can't do any of this — it serves *conference* standings, so
    every 1-0 team ties on win percentage and the tie-break was the team's seed within its
    own conference, which means nothing across the FBS (it had Texas A&M 79th in a week they
    won by 50). Returns {} if no poll can be read, so the caller falls back to the generic
    ordering."""
    p = polls(path, season)
    if not (p["ap"] or p["cfp"] or p["seeds"]):
        return {}
    tough = sos(path, season)
    seeds = p["seeds"]
    reached = playoff_reached(path, season, seeds) if seeds else {}
    keyed = []
    for name, _rank, winpct, _seed, _pts, wins, losses, tid, _hk in rows:
        get = lambda table: table.get(tid) or table.get(name)
        seed, cfp, ap, votes = get(seeds), get(p["cfp"]), get(p["ap"]), get(p["others"])
        if seed:                                   # in the playoff: depth, then seed
            key = (0, -(get(reached) or 1), seed)
        elif cfp and not seeds:                    # committee ranking, field not yet set
            key = (1, cfp)
        elif ap:
            key = (2, ap)
        elif votes:
            key = (3, -votes)
        else:
            key = (4, -(winpct or 0.0), -(wins or 0), -(tough.get(tid) or tough.get(name) or 0.0))
        keyed.append((key, name))
    keyed.sort()
    out, last, rank = {}, None, 0
    for i, (key, name) in enumerate(keyed):
        if key != last:                            # equal standing shares a rank
            rank, last = i + 1, key
        out[name] = rank
    return _with_locations(out, locs)


def standings(path):
    """path like 'soccer/eng.1' or 'football/nfl@2026' — @year pins the comp's season.
    Without the pin ESPN serves whatever it calls current, which off-season means last
    season's table (NBA/NHL/UCL) or the wrong championship entirely (F1). Returns {} until
    the pinned season exists and someone has actually played, so the page shows 'awaiting'
    instead of an alphabetical placeholder ladder."""
    path, _, season = path.partition("@")
    params = []
    if season:
        params.append(f"season={season}")
    if path.split("/")[0] in ("football", "basketball", "hockey", "baseball"):
        params.append("seasontype=2")   # regular season only — preseason results don't count
    url = f"https://site.web.api.espn.com/apis/v2/sports/{path}/standings"
    if params:
        url += "?" + "&".join(params)
    data = _get(url)
    year = data.get("season", {}).get("year")
    if season and year and str(year) != season:
        return {}
    rows, started, locs = [], False, {}
    for e in _entries(data, []):
        team = e.get("team", {})
        name = team.get("displayName") or e.get("athlete", {}).get("displayName")
        if not name:
            continue
        loc = team.get("location")
        if loc and loc != name:
            locs.setdefault(loc, set()).add(name)
        rank = _stat(e, "rank")
        winpct = _stat(e, "winPercent", "winPercentage")
        if winpct is None:
            winpct = _record_winpct(e)
        seed = _stat(e, "playoffSeed")
        pts = _stat(e, "championshipPts")
        played = _stat(e, "gamesPlayed") or (_stat(e, "wins") or 0) + (_stat(e, "losses") or 0)
        started = started or bool(played) or bool(pts)
        wins, losses = _record(e)
        hk = None
        if path.startswith("hockey/") and _stat(e, "points") is not None:
            hk = {"points": _stat(e, "points"), "gp": _stat(e, "gamesPlayed"),
                  "regWins": _stat(e, "regWins"), "rotWins": _stat(e, "rotWins"),
                  "diff": _stat(e, "pointDifferential", "differential")}
        rows.append((name, rank, winpct, seed, pts, wins, losses, str(team.get("id") or ""), hk))
    if not started:
        return {}
    with_locations = lambda table: _with_locations(table, locs)

    if path == COLLEGE:                 # playoff and polls, not ESPN's conference standings
        table = _college_table(path, season, rows, locs)
        if table:
            return table

    if rows and all(r[1] is not None for r in rows):
        return with_locations({n: int(r) for n, r, *_ in rows})
    if any(r[8] for r in rows):             # hockey: league points, see _hockey_key
        key = lambda r: _hockey_key(r[8] or {})
    elif any(r[2] is not None for r in rows):
        key = lambda r: (-(r[2] or 0), r[3] if (r[3] or 0) > 0 else 999)
    else:
        key = lambda r: (-(r[4] or 0),)
    ordered = sorted(rows, key=key)
    out, last, rank = {}, None, 0
    for i, r in enumerate(ordered):
        v = key(r)
        if v != last:
            rank = i + 1; last = v
        out[r[0]] = rank
    return with_locations(out)


SCOREBOARD_WORKERS = 6   # a month of days per sport, a few at a time


def scoreboard(path, day):
    """One day's scoreboard events. ESPN's scoreboard takes a single YYYYMMDD. It used to
    accept a YYYYMMDD-YYYYMMDD range as well, until mid-September 2026 when every range
    started coming back 400 Bad Request (college football first, then the lot at the UTC
    date roll) — so a window is one call per day, never a range."""
    url = f"https://site.web.api.espn.com/apis/site/v2/sports/{path}/scoreboard?dates={day:%Y%m%d}"
    return _get(url).get("events", [])


def fixtures(path, days=10, past=0):
    """Games for a competition inside a window: [{date, home, away, ...}], soonest first.
    With past > 0 the window reaches back that many days and finished games are kept, each
    carrying its state ('in'/'post'), score and status line — that is the result history and
    the score fallback the app shows when it can't reach ESPN itself. Every game also carries
    ESPN's event id so a live page can overlay fresher scores onto the same game.
    Preseason events are dropped so the look-ahead matches what actually scores.
    The window is fetched a day at a time (see scoreboard); a game sitting on a midnight
    can show up on both of its days, so events are deduplicated by id. A day that fails
    is skipped and noted; only a window with nothing back at all raises, so the caller
    records the feed as down rather than publishing an empty fixture list as if true."""
    path, _, season = path.partition("@")
    today = datetime.date.today()
    window = [today + datetime.timedelta(days=n) for n in range(-past, days + 1)]

    def one(day):
        try:
            return day, scoreboard(path, day), None
        except Exception as e:
            return day, [], e

    with ThreadPoolExecutor(max_workers=SCOREBOARD_WORKERS) as pool:
        fetched = list(pool.map(one, window))
    errors = [(day, err) for day, _, err in fetched if err]
    if errors and len(errors) == len(window):
        raise errors[0][1]
    if errors:
        print(f"espn {path}: {len(errors)} of {len(window)} days failed, "
              f"e.g. {errors[0][0]:%Y%m%d}: {errors[0][1]}")
    events, seen = [], set()
    for _, evs, _ in fetched:
        for e in evs:
            key = e.get("id") or (e.get("date"), e.get("name"))
            if key in seen:
                continue
            seen.add(key)
            events.append(e)
    out = []
    for e in events:
        s = e.get("season") or {}
        if s.get("type") == 1:                       # preseason never scores
            continue
        if season and s.get("year") and str(s["year"]) != season:
            continue                                 # a different season to the one this comp scores
        comp = (e.get("competitions") or [{}])[0]
        stype = (comp.get("status") or e.get("status") or {}).get("type", {})
        if stype.get("completed") and not past:      # results only wanted when a window asks for them
            continue
        home = away = None
        hloc = aloc = None
        hs = aws = None
        for c in comp.get("competitors", []):
            team = c.get("team", {})
            nm, loc = team.get("displayName"), team.get("location")
            if c.get("homeAway") == "home": home, hloc, hs = nm, loc, c.get("score")
            elif c.get("homeAway") == "away": away, aloc, aws = nm, loc, c.get("score")
        if home and away and e.get("date"):
            g = {"date": e["date"], "home": home, "away": away,
                 "home_loc": hloc, "away_loc": aloc, "id": e.get("id"),
                 "state": stype.get("state") or "pre"}
            if g["state"] in ("in", "post"):
                g["home_score"], g["away_score"] = hs, aws
                g["detail"] = stype.get("shortDetail") or ""
            out.append(g)
    return sorted(out, key=lambda g: g["date"])


def teams(path):
    """Every team in a competition as (display name, location). Used to resolve a draft
    name to exactly one club before fixtures are matched."""
    path, _, season = path.partition("@")
    url = f"https://site.web.api.espn.com/apis/v2/sports/{path}/standings"
    if season:
        url += f"?season={season}"
    out = []
    for e in _entries(_get(url), []):
        t = e.get("team", {})
        if t.get("displayName"):
            out.append((t["displayName"], t.get("location") or ""))
    return out
