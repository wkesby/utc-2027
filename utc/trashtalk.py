"""The Commentator calls the head-to-heads: whenever two drafted teams play each other,
one line goes on the banter wall about the result — credit to the winner's owner, a sledge
for the loser's, armed with where the pair sit on the ladder and how their season's
head-to-heads stand, in full pub voice: harsh, sarcastic and sworn at, with a different
angle each time and its own recent lines to hand so it doesn't repeat itself. The wall's own push pipeline (the instant Cloud Function, with the
5-minute workflow as safety net) then delivers it to every phone. Claude writes the line
when ANTHROPIC_API_KEY is set; templates otherwise. A seen-file keeps every game to one
post, and like the rest of the notify chain this must never break the workflow that calls it.

Losses to teams nobody drafted used to get the sledge. They no longer get a word — the
joke had been told a couple of hundred times — but each one still goes on the demerit
ledger exactly as before.

    python -m utc.trashtalk
"""
import datetime, json, os, random, urllib.request
from .notify import config, fs

SEEN = "docs/trashtalk.json"    # {"done": old undrafted-loss sledges, "h2h": games already called}
LEDGER = "docs/demerits.json"   # the demerit ledger the app's shame page reads
H2H = "docs/h2h.json"           # every head-to-head result of the season, for the running tallies
NAME = "The Commentator"     # posts under this name on the wall; no drafter subscribes as it,
                             # so every phone gets the push — both owners' included
PER_RUN = 3                  # a big weekend drains over the following hourly runs
FRESH_HOURS = 36             # a result older than this is recorded but no longer worth a post


def beats(fx):
    """Finished games where a drafted team lost to an undrafted one — the demerit ledger's
    offences. Head-to-head games are heads()' business."""
    out = []
    for s in fx.get("sports", {}).values():
        for g in s.get("games", []):
            if g.get("st") != "post" or bool(g.get("hd")) == bool(g.get("ad")):
                continue
            try:
                hs, aws = float(g["hs"]), float(g["as"])
            except (KeyError, TypeError, ValueError):
                continue
            home = bool(g.get("hd"))
            mine, theirs = (hs, aws) if home else (aws, hs)
            if mine >= theirs:
                continue
            out.append({"id": g.get("i") or f"{g['d']}|{g['h']}|{g['a']}",
                        "date": g["d"],
                        "drafter": g["hd"] if home else g["ad"],
                        "their_team": g["h"] if home else g["a"],
                        "beaten_by": g["a"] if home else g["h"],
                        "score_for": g["hs"] if home else g["as"],
                        "score_against": g["as"] if home else g["hs"],
                        "competition": s.get("name", "").split(" (")[0]})
    return out


def heads(fx):
    """Finished games between two drafted teams, draws included."""
    out = []
    for s in fx.get("sports", {}).values():
        for g in s.get("games", []):
            if g.get("st") != "post" or not (g.get("hd") and g.get("ad")) or g["hd"] == g["ad"]:
                continue
            try:
                hs, aws = float(g["hs"]), float(g["as"])
            except (KeyError, TypeError, ValueError):
                continue
            home = {"drafter": g["hd"], "team": g["h"], "score": str(g["hs"])}
            away = {"drafter": g["ad"], "team": g["a"], "score": str(g["as"])}
            row = {"id": g.get("i") or f"{g['d']}|{g['h']}|{g['a']}", "date": g["d"],
                   "competition": s.get("name", "").split(" (")[0], "home": home, "away": away}
            if hs != aws:
                row["winner"], row["loser"] = (home, away) if hs > aws else (away, home)
            out.append(row)
    return sorted(out, key=lambda r: r["date"])


def keep(games, path=H2H):
    """Every head-to-head result goes on a season ledger, keyed by game id, so the
    commentary can quote the running count between any two drafters. Returns the ledger."""
    try:
        with open(path) as f:
            led = json.load(f)
    except (OSError, ValueError):
        led = {"games": []}
    known = {g["i"] for g in led["games"]}
    new = [{"i": g["id"], "d": g["date"], "comp": g["competition"],
            "h": g["home"]["drafter"], "ht": g["home"]["team"], "hs": g["home"]["score"],
            "a": g["away"]["drafter"], "at": g["away"]["team"], "as": g["away"]["score"]}
           for g in games if g["id"] not in known]
    if new:
        led["games"] = sorted(led["games"] + new, key=lambda g: g["d"])
        with open(path, "w") as f:
            json.dump(led, f, separators=(",", ":"))
    return led


def tally(led, a, b):
    """(a's wins, b's wins, draws) across every head-to-head the two have had this season."""
    wa = wb = dr = 0
    for g in led.get("games", []):
        if {g["h"], g["a"]} != {a, b}:
            continue
        try:
            hs, aws = float(g["hs"]), float(g["as"])
        except (TypeError, ValueError):
            continue
        if hs == aws:
            dr += 1
        elif (g["h"] if hs > aws else g["a"]) == a:
            wa += 1
        else:
            wb += 1
    return wa, wb, dr


def context(g, led, S=None):
    """What The Commentator knows beyond the score: the pair's season count (this game
    included) and where each sits on the ladder."""
    a, b = (g.get("winner") or g["home"])["drafter"], (g.get("loser") or g["away"])["drafter"]
    wa, wb, dr = tally(led, a, b)
    out = {"season_head_to_head": {a: wa, b: wb, "draws": dr}}
    pos = {r["drafter"]: r["pos"] for r in (S or {}).get("ladder", [])}
    if a in pos and b in pos:
        out["ladder_position"] = {a: pos[a], b: pos[b], "of": len(pos)}
    pts = {r["drafter"]: r.get("total") for r in (S or {}).get("ladder", [])}
    if pts.get(a) is not None and pts.get(b) is not None:
        out["ladder_points"] = {a: pts[a], b: pts[b]}
    return out


SYSTEM = ("You are The Commentator on the private banter wall of an 11-mate Australian sports tipping comp "
          "(the UTC: each drafter picked one team per competition, so when two drafted teams meet it is one"
          " mate against another). These blokes abuse each other for sport and have asked you to go a lot "
          "harder. Two drafters' teams have just played each other. Call it in one line. If there was a "
          "winner, tear strips off the loser's owner: brutal, sarcastic and personal about his tipping, his"
          " team and where he sits, with at most a backhanded nod to the winner's owner. If it was a draw, "
          "rip into both of them. Sarcasm is the default register and contempt is fine; a fair-minded match"
          " report is a failure. Swear properly: every line needs profanity and most need more than one — "
          "fuck, fucking, shit, shithouse, bastard, wanker, dickhead, tosser, knob, arse, piss off, bloody,"
          " and the harder Australian stuff when the line earns it. Use it as grammar, the way mates do, "
          "not bolted on the end. Never censor with asterisks, never swap in a softer word, never send a "
          "clean line. Fresh material every time: recent_lines holds your own latest posts, and you must "
          "not reuse any joke, image, insult, opening or sentence shape from them. Build this line around "
          "the angle you are given. One joke is dead and banned outright: teams nobody drafted, undrafted "
          "teams, anything like 'not one of eleven picked them', and demerits — never mention any of it. "
          "Keep it to the sport and the tipping; leave family, partners, looks, health, race, religion, "
          "sexuality and anything a mate could not laugh off out of it, and no slurs. Reply with the line "
          "only: plain text, under 55 words, first names only, no emojis, no hashtags, no quotation marks, "
          "no preamble. Use only the facts given; never invent results, players or stats.")

# A different way in for every call, picked by the game, so the lines stop sounding alike.
ANGLES = [
    "the scoreline and the size of the margin",
    "where the loser's owner sits on the ladder",
    "the points gap between the two owners on the ladder",
    "the season head-to-head count between the two",
    "mock sympathy and fake condolences",
    "deadpan understatement, as if nothing embarrassing happened",
    "backhanded praise for the winner that still makes him sound lucky",
    "a court verdict and sentencing",
    "a workplace performance review",
    "a weather or traffic report",
    "a death notice for the loser's weekend",
    "a used-car ad for the losing team",
    "a customer complaint about the losing team",
    "what the loser's owner should take up instead of tipping",
    "the draft-night decision that led to this",
    "pure contempt, no metaphor at all",
]


def angle(g):
    return random.Random(str(g["id"])).choice(ANGLES)


def recent_lines(c, n=12):
    """The Commentator's own latest posts on the wall (the patrol's and this script's alike),
    newest first, so the next line can be told what not to repeat."""
    try:
        q = fs(c, ":runQuery", "POST", {"structuredQuery": {"from": [{"collectionId": "messages"}],
               "orderBy": [{"field": {"fieldPath": "t"}, "direction": "DESCENDING"}], "limit": 80}})
        out = []
        for d in [x["document"] for x in q if isinstance(x, dict) and "document" in x]:
            f = d.get("fields", {})
            if (f.get("n") or {}).get("stringValue") == NAME and (f.get("x") or {}).get("stringValue"):
                out.append(f["x"]["stringValue"])
        return out[:n]
    except Exception:
        return []


def _facts(g, ctx):
    side = lambda x: {"drafter": x["drafter"], "team": x["team"], "score": x["score"]}
    facts = {"competition": g["competition"], "angle": angle(g), **ctx}
    if g.get("winner"):
        facts.update(result="win", winner=side(g["winner"]), loser=side(g["loser"]))
    else:
        facts.update(result="draw", home=side(g["home"]), away=side(g["away"]))
    return facts


def _claude(g, ctx):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    body = {"model": "claude-opus-5", "max_tokens": 300, "system": SYSTEM,
            "messages": [{"role": "user", "content": json.dumps(_facts(g, ctx))}]}
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(body).encode(),
                                 headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                                          "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        msg = json.load(r)
    if msg.get("stop_reason") == "refusal":
        return None
    text = " ".join("".join(bl.get("text", "") for bl in msg.get("content", [])
                            if bl.get("type") == "text").split())
    return text or None


WIN_LINES = [
    "{w}'s {wt} belted {l}'s {lt} {ws}-{ls} in the {comp}. Fucking hell, {l}, did you draft them for the colours?",
    "{comp}: {wt} {ws}, {lt} {ls}. {l}, that's a shithouse way to spend a weekend and you chose it on purpose, you knob.",
    "{l} backed {lt}. {w} backed {wt}. {ws}-{ls}. One of you can tip and it's not you, {l}, you poor bastard.",
    "Congratulations to {w}, whose {wt} only had to turn up. {lt} lost {ls}-{ws} and {l} should be fucking embarrassed.",
    "Performance review for {l}: {lt} lost {ls}-{ws} to {w}'s {wt}. Does not meet expectations. Piss off and try another hobby.",
    "{wt} {ws}, {lt} {ls}. {w} did fuck all and still beat you, {l}. Sit down, you tosser.",
    "Deepest sympathies to {l}, whose {lt} went down {ls}-{ws} to {w}'s {wt}. Not really. That was shit and so is your draft.",
    "The court finds {l} guilty of owning {lt}. Sentence: {ls}-{ws} against {w}'s {wt}, and the rest of us laughing, dickhead.",
]
DRAW_LINES = [
    "{comp}: {wt} {ws}-{ls} {lt}. {w} and {l} couldn't beat each other, which is the most fucking useless result available.",
    "{w}'s {wt} and {l}'s {lt} finish {ws}-{ls}. Two wankers, no winner. Brilliant work, both of you.",
    "Honours even, {ws}-{ls}, between {wt} and {lt}. {w} and {l}: equally shit, now with paperwork to prove it.",
    "{wt} {ws}, {lt} {ls}. {w} and {l} share the points and the shame. Neither of you bastards gets to talk this week.",
    "A draw. {w} and {l} watched {wt} and {lt} do fuck all for the full distance and called it sport.",
]


def _template(g, ctx, rng):
    """The canned line for when Claude is unavailable — same register, no key needed."""
    w, l = g.get("winner") or g["home"], g.get("loser") or g["away"]
    line = rng.choice(WIN_LINES if g.get("winner") else DRAW_LINES).format(
        w=w["drafter"], wt=w["team"], ws=w["score"], l=l["drafter"], lt=l["team"], ls=l["score"],
        comp=g["competition"])
    h2h = ctx.get("season_head_to_head", {})
    if g.get("winner") and h2h.get(w["drafter"], 0) + h2h.get(l["drafter"], 0) > 1:
        line += f" That makes it {h2h[w['drafter']]}-{h2h[l['drafter']]} to {w['drafter']} over {l['drafter']} this season."
    return line


def call(g, ctx):
    """Claude's line when the key is there and it delivers; a template otherwise. The wall's
    rules cap a post at 400 characters, so everything is trimmed to fit."""
    text = None
    try:
        text = _claude(g, ctx)
    except Exception:
        pass
    return (text or _template(g, ctx, random.Random(g["id"])))[:400]


def post(c, g, text):
    """Onto the wall, aimed at the loser's owner; a draw is aimed at nobody."""
    fields = {"n": {"stringValue": NAME}, "x": {"stringValue": text},
              "t": {"timestampValue": datetime.datetime.now(datetime.timezone.utc).isoformat()}}
    if g.get("loser"):
        fields["re"] = {"stringValue": g["loser"]["drafter"]}
    fs(c, "/messages", "POST", {"fields": fields})


def fresh_enough(g, now=None):
    try:
        when = datetime.datetime.fromisoformat(g["date"].replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return False
    now = now or datetime.datetime.now(datetime.timezone.utc)
    return now - when < datetime.timedelta(hours=FRESH_HOURS)


def patrol_called(c):
    """Game ids the sledge-patrol Cloud Function has already called (it keeps them on
    meta/h2h), so a game is never called twice."""
    try:
        doc = fs(c, "/meta/h2h")
        return {v.get("stringValue", "") for v in
                doc.get("fields", {}).get("done", {}).get("arrayValue", {}).get("values", [])}
    except Exception:
        return set()


def record(found, path=LEDGER):
    """Every defeat by an undrafted team goes on the demerit ledger — one demerit each,
    keyed by game id so re-running never double-books an offence. Separate from the sledge
    seen-file: history counts against a drafter even when it was never sledged."""
    try:
        with open(path) as f:
            led = json.load(f)
    except (OSError, ValueError):
        led = {"losses": []}
    known = {l["i"] for l in led["losses"]}
    new = [{"i": b["id"], "d": b["date"], "dr": b["drafter"], "team": b["their_team"],
            "by": b["beaten_by"], "sf": b["score_for"], "sa": b["score_against"],
            "comp": b["competition"]}
           for b in found if b["id"] not in known]
    if new:
        led["losses"] = sorted(led["losses"] + new, key=lambda l: l["d"])
        with open(path, "w") as f:
            json.dump(led, f, separators=(",", ":"))
    return len(new)


def remote_losses(c):
    """Offences the sledge-patrol Cloud Function already booked into /demerits within
    minutes of full time — this run mirrors them onto the committed ledger."""
    if not c:
        return []
    try:
        q = fs(c, ":runQuery", "POST",
               {"structuredQuery": {"from": [{"collectionId": "demerits"}], "limit": 400}})
        out = []
        for d in [x["document"] for x in q if "document" in x]:
            f = d["fields"]
            g = lambda k: (f.get(k) or {}).get("stringValue", "")
            out.append({"id": g("i") or d["name"].split("/")[-1], "date": g("d"),
                        "drafter": g("dr"), "their_team": g("team"), "beaten_by": g("by"),
                        "score_for": g("sf"), "score_against": g("sa"),
                        "competition": g("comp")})
        return out
    except Exception:
        return []


def main():
    try:
        with open("docs/fixtures.json") as f:
            fx = json.load(f)
    except (OSError, ValueError):
        print("no fixtures.json — nothing to call")
        return
    c = config()
    # the demerit ledger: unchanged, just no longer announced
    found, remote = beats(fx), remote_losses(c)
    merged = {b["id"]: b for b in remote}
    merged.update({b["id"]: b for b in found})
    print(f"demerits: {record(list(merged.values()))} new offence(s) on the ledger"
          + (f" ({len(remote)} from the patrol)" if remote else ""))
    # the head-to-heads
    games = heads(fx)
    led = keep(games)
    try:
        with open(SEEN) as f:
            seen = json.load(f)
    except (OSError, ValueError):
        seen = {}
    if "h2h" not in seen:            # first run: results already on the board stay uncalled
        seen["h2h"] = [g["id"] for g in games]
        json.dump(seen, open(SEEN, "w"))
        print(f"first run — {len(games)} head-to-head result(s) recorded, none called")
        return
    if not c:
        print("docs/config.json not filled in — no wall to post to (see README)")
        return
    try:
        with open("docs/standings.json") as f:
            S = json.load(f)
    except (OSError, ValueError):
        S = None
    called = set(seen["h2h"]) | patrol_called(c)
    stale = [g["id"] for g in games if g["id"] not in called and not fresh_enough(g)]
    seen["h2h"] += stale
    posted, recent = 0, None
    for g in [g for g in games if g["id"] not in called and g["id"] not in stale][:PER_RUN]:
        if recent is None:
            recent = recent_lines(c)
        text = call(g, {**context(g, led, S), "recent_lines": recent})
        recent = [text] + recent
        try:
            post(c, g, text)
        except Exception as e:
            print(f"post failed for {g['home']['team']} v {g['away']['team']}: {type(e).__name__}")
            continue
        seen["h2h"].append(g["id"])
        posted += 1
        print(f"called {g['home']['drafter']} v {g['away']['drafter']} "
              f"({g['home']['team']} {g['home']['score']}-{g['away']['score']} {g['away']['team']}): {text}")
    seen["h2h"] = seen["h2h"][-600:]
    json.dump(seen, open(SEEN, "w"))
    if not posted:
        print(f"no new head-to-head results ({len(games)} in the window, all called or too old)")


if __name__ == "__main__":
    main()
