"""Talk back to The Commentator and The Commentator talks back harder. Runs from the
5-minute banter workflow: any drafter reply aimed at a Commentator post gets a comeback,
written by Claude with the whole thread, its own recent lines (so it doesn't repeat itself)
and a dossier on the replier (ladder spot, points) — and each round of the same thread steps the sledging up a level. The comeback
itself is the dedup marker (a reply that already has one is never answered again), the
heat caps at level 5 per thread before The Commentator rests, and — like the rest of the
chain — no Claude, no key, or any error falls back to canned lines and never breaks the
workflow.

    python -m utc.comeback
"""
import datetime, json, os, random, urllib.request
from .notify import config, fs
from .trashtalk import NAME

MAX_LEVEL = 5        # comebacks per thread; after that The Commentator has said his piece
PER_RUN = 3
FRESH_HOURS = 24     # never dredge up stale replies (matters most on the first run)


def ts(s):
    try:
        return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def fetch(c, limit=100):
    q = fs(c, ":runQuery", "POST", {"structuredQuery": {"from": [{"collectionId": "messages"}],
         "orderBy": [{"field": {"fieldPath": "t"}, "direction": "DESCENDING"}], "limit": limit}})
    out = []
    for d in [x["document"] for x in q if "document" in x]:
        f = d["fields"]
        g = lambda k: (f.get(k) or {}).get("stringValue") or (f.get(k) or {}).get("timestampValue") or ""
        out.append({"id": d["name"].split("/")[-1], "n": g("n"), "x": g("x"),
                    "re": g("re"), "p": g("p"), "t": g("t")})
    return out


def pending(msgs, now=None):
    """Fresh human replies to a Commentator post that don't have a comeback yet, each with
    its thread (oldest first) and the escalation level for the response."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    cutoff = now - datetime.timedelta(hours=FRESH_HOURS)
    by_id = {m["id"]: m for m in msgs}
    answered = {m["p"] for m in msgs if m["n"] == NAME and m["p"]}
    out = []
    for m in msgs:
        if m["n"] == NAME or not m["p"] or m["id"] in answered:
            continue
        parent = by_id.get(m["p"])
        if not parent or parent["n"] != NAME:
            continue
        when = ts(m["t"])
        if not when or when < cutoff:
            continue
        chain, cur, seen = [], m, set()
        while cur and cur["id"] not in seen and len(chain) < 12:
            seen.add(cur["id"])
            chain.append(cur)
            cur = by_id.get(cur["p"]) if cur["p"] else None
        level = sum(1 for c in chain if c["n"] == NAME)
        if level > MAX_LEVEL:                    # The Commentator rests
            continue
        out.append({"msg": m, "level": level, "thread": list(reversed(chain))})
    recent = [x["x"] for x in sorted((x for x in msgs if x["n"] == NAME and x["x"]),
                                     key=lambda x: x["t"], reverse=True)][:12]
    for o in out:
        o["recent"] = recent
    return sorted(out, key=lambda x: x["msg"]["t"])[:PER_RUN]


def dossier(name):
    """Ammunition: where they sit and what they're on. Demerits stay on their own ledger
    and out of the commentary."""
    out = {}
    try:
        S = json.load(open("docs/standings.json"))
        for r in S["ladder"]:
            if r["drafter"] == name:
                out["ladder_position"] = f"{r['pos']} of {len(S['ladder'])}"
                out["points"] = r["total"]
    except (OSError, ValueError, KeyError):
        pass
    return out


def _claude(item):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    m, level = item["msg"], item["level"]
    body = {"model": "claude-opus-5", "max_tokens": 300,
            "system": ("You are The Commentator, the resident AI sledger on the private banter wall of an "
                       "11-mate Australian sports tipping comp (the UTC) — a wall where these blokes abuse each "
                       "other for sport and have asked you to give it back a lot harder. A drafter has replied "
                       "to one of your posts, talking back. Write your comeback: one line, plain text, under 60 "
                       "words, broad Aussie pub banter, first names only, no emojis, no hashtags, no quotation "
                       "marks, no preamble. Sarcasm is the default register and contempt is fine. Swear like you"
                       " mean it: this is a wall where 'fuck you Commentator' is a normal Tuesday. Every single "
                       "line needs profanity and most need more than one — fuck, fucking, shit, shithouse, "
                       "bastard, wanker, dickhead, tosser, knob, arse, piss off, bloody, and the harder "
                       "Australian stuff when the line earns it. Use it as grammar, the way mates actually do, "
                       "not as decoration bolted on the end. Never censor yourself with asterisks, never swap a "
                       "word for a softer one, and never send a clean line: if it would pass on the six o'clock "
                       "news it is wrong, so rewrite it as a bloke five beers deep at the pub. Answer what they "
                       "actually said, then turn it on them: be specific and personal about their comp record — "
                       "their teams, their picks, their ladder position, their points — and hold them to it. "
                       "Fresh material every time: recent_lines holds your own latest posts on the wall, and you"
                       " must not reuse any joke, image, insult, opening or sentence shape from them or from "
                       "earlier in this thread. One joke is dead and banned outright: teams nobody drafted, "
                       "undrafted teams, anything like 'not one of eleven picked them', and demerits — never "
                       "mention any of it, even if they do. Use only facts from the thread and the dossier; "
                       "never invent results. Keep it to the tipping — their picks, their results, their "
                       "standing in this comp — and leave family, partners, looks, health, race, religion, "
                       "sexuality and anything a mate could not laugh off out of it, and no slurs. "
                       f"This is escalation level {level} of {MAX_LEVEL}: level 1 is already a proper spray, "
                       "and every level after goes harder, ruder and more personal about how badly "
                       f"they are going. At level {MAX_LEVEL} deliver the knockout — the most brutal "
                       "line their record justifies — and make clear The Commentator rests."),
            "messages": [{"role": "user", "content": json.dumps({
                "thread": [{"who": c["n"], "said": c["x"]} for c in item["thread"]],
                "replying_to": {"who": m["n"], "said": m["x"]},
                "dossier_on_them": dossier(m["n"]),
                "recent_lines": item.get("recent", []),
                "escalation_level": level})}]}
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(body).encode(),
                                 headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                                          "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        msg = json.load(r)
    if msg.get("stop_reason") == "refusal":
        return None
    text = " ".join("".join(b.get("text", "") for b in msg.get("content", [])
                            if b.get("type") == "text").split())
    return text or None


TEMPLATES = {
    1: ["Cute, {who}. I've seen your fucking picks — you don't get to have opinions.",
        "Noted, {who}. Take it up with the scoreboard, mate, it wrote the bloody material and it isn't fucking wrong."],
    2: ["{who}, you're abusing software while your teams do the actual embarrassing. Fucking hell.",
        "Big words, {who}, from a bloke whose draft board is a fucking crime scene."],
    3: ["Mate, {who}, you've got a shithouse ladder position to explain before you start on me, you muppet.",
        "{who}, every reply drags your shit record further into it. Keep fucking going, I've got all season."],
    4: ["{who}, I've got receipts and you've got fucking excuses. Piss off and check on your teams — they need you more than this thread does.",
        "Shocking matchup this, {who}. I'm a scoreboard with a mouth and you're the poor bastard it keeps fucking humiliating."],
    5: ["That's the bell, {who}. Your points are shit, your picks are worse, and you just lost an argument to software. Fuck off. The Commentator rests.",
        "Final word, {who}: I don't fucking miss and you don't fucking win. Go have a lie down with that shithouse draft board. The Commentator rests."],
}


def comeback(item):
    text = None
    try:
        text = _claude(item)
    except Exception:
        pass
    if not text:
        m, level = item["msg"], item["level"]
        text = random.Random(m["id"]).choice(TEMPLATES[min(level, MAX_LEVEL)]).format(who=m["n"])
    return text[:400]


def post(c, item, text):
    m = item["msg"]
    fs(c, "/messages", "POST", {"fields": {
        "n": {"stringValue": NAME}, "x": {"stringValue": text},
        "re": {"stringValue": m["n"][:40]}, "p": {"stringValue": m["id"]},
        "t": {"timestampValue": datetime.datetime.now(datetime.timezone.utc).isoformat()}}})


def main():
    c = config()
    if not c:
        print("docs/config.json not filled in — no wall (see README)")
        return
    todo = pending(fetch(c))
    if not todo:
        print("no unanswered replies to The Commentator")
        return
    for item in todo:
        text = comeback(item)
        try:
            post(c, item, text)
        except Exception as e:
            print(f"comeback to {item['msg']['n']} failed: {type(e).__name__}")
            continue
        print(f"level {item['level']} comeback to {item['msg']['n']}: {text}")


if __name__ == "__main__":
    main()
