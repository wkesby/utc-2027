"""Trade windows: drop a pick, then re-draft into the gap in reverse ladder order.

The commissioner's file is data/trade.json — who dropped what, and the pick order. Picks are
made in the app (the Trade page): each one lands in Firestore as meta/trade-<window>-<NN>,
one document per slot, so a slot can only be filled once and anyone can see it the moment
it is made. This module is the referee behind that:

    python -m utc.trade        hourly, before the standings build: read the slot documents,
                               check each one against the rules below, write the good ones
                               into data/picks.json and data/trade.json
    python -m utc.trade open   (re)apply the drops in data/trade.json to data/picks.json

The rules a pick has to pass (the app checks the same ones before it lets you lock in):
  - the slot is that drafter's, and still empty
  - the sport is one they dropped a pick in and haven't refilled yet
  - nobody with an empty slot ahead of that one still has a gap in the same sport — the
    pick can't depend on a pick an earlier drafter has yet to make
  - nobody else currently holds that team or player in that sport
  - the sport isn't locked for this window (competitions already in their finals)

So the order only binds where it matters. The posted order is still who-goes-before-whom,
but a drafter doesn't wait for a turn to fill a sport nobody ahead of them needs: Wayne's
MotoGP pick (only he dropped one) is open from the first minute, while his NBA pick waits
for Ben Cav, who is ahead of him and also short an NBA team. Each pick is filed in the
latest of the drafter's slots where that still holds (see slot_for), which keeps their
earlier slots for the sports they have to compete for. Replayed in slot order, the result
is always a draft that could have happened one pick at a time.

A dropped pick scores nothing from the moment the window opens until its replacement is
picked: the slot shows as vacant and the dropped team is back in the pool for anyone with a
gap in that sport, the drafter who dropped it included.

Never allowed to break the standings run: no window, no config or no network just means
nothing changes this hour."""
import datetime, json, re, sys

from .sports import SPORTS

TRADE = "data/trade.json"
PICKS = "data/picks.json"
OUT = "docs/trade.json"
MAXLEN = 60


def _load(path):
    with open(path) as f:
        return json.load(f)


def _save(path, obj):
    with open(path, "w") as f:
        json.dump(obj, f, indent=1)


def window(path=TRADE):
    """The current window, or None when there isn't one."""
    try:
        t = _load(path)
    except (OSError, ValueError):
        return None
    if not (t.get("window") and t.get("order")):
        return None
    for j, p in enumerate(t.get("picks", [])):      # picks recorded before slots could fill out of order
        p.setdefault("i", j)
    return t


def slot_id(t, i):
    return f"trade-{t['window']}-{i + 1:02d}"


# ---------------------------------------------------------------- names

def _words(s):
    from .engine import ALIAS, norm
    return re.sub(r"[^a-z0-9]+", " ", norm(ALIAS.get(s, s))).split()


def clash(a, b):
    """True when two names are the same team or player, or one is just a shorter way of
    writing the other ('Lakers' / 'Los Angeles Lakers'). Deliberately strict the other way:
    'Alex Marquez' and 'Marc Marquez' share a word but neither contains the other."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return False
    if wa == wb:
        return True
    short, long_ = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    n = len(short)
    return any(long_[i:i + n] == short for i in range(len(long_) - n + 1))


# ---------------------------------------------------------------- state

def gaps(t, drafter):
    """Sports this drafter still has to refill, in the order they were listed as dropped."""
    filled = {p["s"] for p in t.get("picks", []) if p["n"] == drafter}
    return [s for s in t.get("drops", {}).get(drafter, {}) if s not in filled]


def taken(t):
    """Slot indexes already filled."""
    return {p["i"] for p in t.get("picks", [])}


def is_open(t):
    return bool(t) and not t.get("closed") and len(taken(t)) < len(t["order"])


def waiting_on(t, slot, sport):
    """The first drafter with an empty slot ahead of this one who still has a gap in the
    sport — the pick this one would depend on — or None when the way is clear."""
    done, owner = taken(t), t["order"][slot]
    for i in range(slot):
        n = t["order"][i]
        if i not in done and n != owner and sport in gaps(t, n):
            return n
    return None


def slot_for(t, drafter, sport):
    """The slot a pick by this drafter in this sport goes into: the latest of their empty
    slots that no earlier drafter's outstanding pick in the sport could affect. None when
    they have no gap there or the pick still depends on someone ahead of them."""
    if sport not in gaps(t, drafter):
        return None
    done, best = taken(t), None
    for i, n in enumerate(t["order"]):
        if i in done:
            continue
        if n == drafter:
            best = i
        elif sport in gaps(t, n):
            break                          # everything of theirs after this slot depends on n
    return best


def holders(P, sport):
    return {d: P["picks"][d][sport] for d in P["drafters"] if P["picks"][d].get(sport)}


def check(P, t, slot, n, s, k):
    """Why this pick can't stand, or None if it can. P must already carry every pick of the
    window made so far (apply() does that)."""
    if t.get("closed"):
        return "the trade window is closed"
    if not 0 <= slot < len(t["order"]):
        return "there is no such slot in this window"
    if slot in taken(t):
        return f"slot {slot + 1} is already filled"
    if n != t["order"][slot]:
        return f"slot {slot + 1} belongs to {t['order'][slot]}, not {n}"
    if s not in SPORTS:
        return f"unknown competition '{s}'"
    if s in t.get("locked", []):
        return f"{SPORTS[s][0]} is locked for this window"
    if s not in gaps(t, n):
        return f"{n} has no vacancy in {SPORTS[s][0]}"
    ahead = waiting_on(t, slot, s)
    if ahead:
        return f"{n}'s {SPORTS[s][0]} pick has to wait for {ahead}, who picks first and needs one too"
    k = (k or "").strip()
    if not k or len(k) > MAXLEN:
        return "the pick needs a name (60 characters at most)"
    for d, held in holders(P, s).items():
        if clash(k, held):
            return f"{held} already belongs to {d}"
    return None


def apply(P, t):
    """Make data/picks.json agree with the window: every dropped slot is vacant, then each
    recorded pick fills its slot. Idempotent — safe to run every hour. Returns True if P
    changed."""
    before = json.dumps(P, sort_keys=True)
    traded = P.setdefault("traded", {})
    filled = {(p["n"], p["s"]): p for p in t.get("picks", [])}
    for d, dropped in t.get("drops", {}).items():
        for s, team in dropped.items():
            new = filled.get((d, s))
            P["picks"][d][s] = new["k"] if new else None
            mark = traded.setdefault(s, {})
            if new and not clash(new["k"], team):
                mark[d] = {"out": team, "window": t["window"]}
            else:
                mark.pop(d, None)       # still vacant, or took the same team straight back
            if not mark:
                traded.pop(s)
    if not traded:
        P.pop("traded")
    return json.dumps(P, sort_keys=True) != before


# ---------------------------------------------------------------- Firestore

def live_picks(cfg, t):
    """{slot index: pick} for every slot document of this window on the wall's database."""
    from .notify import fs, val
    out, token = {}, ""
    prefix = f"trade-{t['window']}-"
    for _ in range(10):
        page = fs(cfg, "/meta", extra="pageSize=300" + (f"&pageToken={token}" if token else ""))
        for doc in page.get("documents", []):
            name = doc["name"].rsplit("/", 1)[-1]
            if not name.startswith(prefix):
                continue
            try:
                i = int(name[len(prefix):]) - 1
            except ValueError:
                continue
            f = doc.get("fields", {})
            out[i] = {"n": val(f, "n"), "s": val(f, "s"), "k": val(f, "k").strip(),
                      "by": val(f, "by"), "t": val(f, "t"), "c": doc.get("createTime", "")}
        token = page.get("nextPageToken", "")
        if not token:
            break
    return out


def _made(p):
    """When a slot document was created, as the server stamped it (the phone's own clock
    only as a fallback), for replaying picks in the order they were actually made."""
    raw = p.get("c") or p.get("t") or ""
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d)?)(\.\d+)?", raw)
    if not m:
        return datetime.datetime.min
    stamp = datetime.datetime.fromisoformat(m.group(1))
    return stamp + datetime.timedelta(seconds=float(m.group(2) or 0))


def sync(P, t, live):
    """Bring the recorded picks into line with the slot documents. Firestore is the truth
    while the window is open: the books are rebuilt from the documents each run, replayed in
    the order they were made, so a pick undone in the app (its document deleted) comes back
    off and each new one is refereed against everything made before it. A pick that breaks
    a rule is left off the books and reported. Returns (changed, problem)."""
    before = json.dumps(t.get("picks", []), sort_keys=True)
    if not live and len(t.get("picks", [])) > 1:
        # an empty read against a window with several picks on the books is far more
        # likely a bad read than everyone undoing at once
        print("trade: no slot documents came back — keeping the recorded picks as they are")
        apply(P, t)
        return False, None
    was = {p["i"]: p for p in t.get("picks", [])}
    t["picks"], problem = [], None
    apply(P, t)
    for i, p in sorted(live.items(), key=lambda kv: (_made(kv[1]), kv[0])):
        why = check(P, t, i, p["n"], p["s"], p["k"])
        if why:
            problem = problem or {"slot": i, "n": p["n"], "s": p["s"], "k": p["k"], "why": why}
            print(f"trade: slot {i + 1} rejected — {why}")
            continue
        t["picks"].append({"i": i, "n": p["n"], "s": p["s"], "k": p["k"], "by": p["by"], "t": p["t"]})
        apply(P, t)
        if i not in was or was[i]["k"] != p["k"]:
            print(f"trade: slot {i + 1} — {p['n']} takes {p['k']} ({SPORTS[p['s']][0]})")
    for i in sorted(set(was) - taken(t)):
        print(f"trade: slot {i + 1} ({was[i]['n']} — {was[i]['k']}) is off the books")
    changed = json.dumps(t["picks"], sort_keys=True) != before
    if len(taken(t)) == len(t["order"]) and not t.get("closed"):
        t["closed"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="minutes")
        changed = True
        print("trade: every slot is filled — window closed")
    return changed, problem


# ---------------------------------------------------------------- what the app reads

def pool(P, t, tables=None, team_lists=None):
    """{sport: [{k, r, by}]} — what is available in each sport someone has a gap in, best
    first. Sports with a live table list every team nobody holds, with its current rank;
    the rest fall back to the suggestions in data/trade.json (the app also takes any name
    typed in). Dropped teams are always listed, tagged with who let them go."""
    from .engine import match, resolve_pick
    tables, team_lists = tables or {}, team_lists or {}
    out = {}
    sports = {s for d in t.get("drops", {}).values() for s in d}
    for s in SPORTS:
        if s not in sports:
            continue
        held = holders(P, s)
        table, teams = tables.get(s) or {}, team_lists.get(s) or []
        dropped = {team: d for d, drops in t["drops"].items() for sp, team in drops.items() if sp == s}
        names = []
        if teams:
            taken = {resolve_pick(pick, teams) for pick in held.values()}
            names = [display for display, _loc in teams if display not in taken]
        names = [n for n in names if not any(clash(n, h) for h in held.values())]
        for n in list(t.get("pool", {}).get(s, [])) + list(dropped):
            if not any(clash(n, h) for h in held.values()) and not any(clash(n, x) for x in names):
                names.append(n)
        rows = []
        for i, n in enumerate(names):
            by = next((d for team, d in dropped.items() if clash(n, team)), None)
            rows.append({"k": n, "r": match(n, table) if table else None, "by": by, "_i": i})
        rows.sort(key=lambda r: (r["r"] is None, r["r"] or 0, r["_i"]))
        out[s] = [{k: v for k, v in r.items() if k != "_i"} for r in rows]
    return out


def _alias():
    from .engine import ALIAS
    return ALIAS


def publish(P, t, tables=None, team_lists=None, problem=None, path=OUT):
    """docs/trade.json — everything the app's Trade page needs, including the alias map so
    it compares names exactly the way check() does."""
    doc = {"generated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="minutes"),
           "window": t["window"], "title": t.get("title", "Trade window"),
           "open": is_open(t), "closed": t.get("closed"), "locked": t.get("locked", []),
           "order": t["order"], "drops": t.get("drops", {}), "picks": t.get("picks", []),
           "names": {s: SPORTS[s][0].split(" (")[0] for s in SPORTS},
           "pool": pool(P, t, tables, team_lists), "problem": problem,
           "alias": _alias(), "maxlen": MAXLEN}
    _save(path, doc)
    return doc


def team_lists_for(t):
    """ESPN's full team list for each sport with a gap, so the pool can name every team
    nobody holds. A sport that can't be read just falls back to the suggestions."""
    import importlib
    out = {}
    for s in {s for d in t.get("drops", {}).values() for s in d}:
        kind, _, arg = SPORTS[s][1].partition(":")
        if kind != "espn" or arg.startswith("racing"):
            continue
        try:
            out[s] = importlib.import_module("feeds.espn").teams(arg)
        except Exception as e:
            print(f"trade: no team list for {s} ({type(e).__name__}) — suggestions only")
    return out


def main(argv):
    t = window()
    if not t:
        print("trade: no window on file")
        return
    P = _load(PICKS)
    if argv[1:] == ["open"]:
        if apply(P, t):
            _save(PICKS, P)
        print(f"trade: {t['window']} — drops applied; {len(t['order'])} slots, {len(taken(t))} filled")
        return
    changed, problem, had_problem = apply(P, t), None, "problem" in t
    if not t.get("closed"):
        try:
            from .notify import config
            cfg = config()
            if cfg:
                more, problem = sync(P, t, live_picks(cfg, t))
                changed = changed or more
            else:
                print("trade: docs/config.json has no Firebase project — nothing to read")
        except Exception as e:
            print(f"trade: couldn't read the slot documents ({type(e).__name__}: {e}) — no change")
    if problem:
        t["problem"] = problem
    else:
        t.pop("problem", None)
    if changed or problem or had_problem:
        _save(TRADE, t)
        _save(PICKS, P)
    print(f"trade: {t['window']} — {len(t.get('picks', []))} of {len(t['order'])} slots filled"
          + (" (closed)" if t.get("closed") else ""))


if __name__ == "__main__":
    main(sys.argv)
