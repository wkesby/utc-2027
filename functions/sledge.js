// The sledge patrol's brain, kept pure so it can be unit-tested with plain node.
// Mirrors utc/trashtalk.py. The Commentator calls head-to-heads only: a finished game
// between two drafted teams gets one line on the wall — the same detection, the same
// persona prompt (harsh, sarcastic, sworn at, a different angle each call, its own recent
// lines to hand) and the same canned fallbacks as the workflow. Losses to undrafted
// teams no longer get a word, but beatsFrom still finds them for the demerit ledger.
// The patrol overlays fresh ESPN scoreboard state onto the published fixtures, so a
// result is caught within minutes of full time instead of on GitHub's throttled cron.
"use strict";

const {parseReply} = require("./comeback");

const FRESH_HOURS = 36;   // a result older than this is no longer worth a post

const WIN_TEMPLATES = [
  "{w}'s {wt} belted {l}'s {lt} {ws}-{ls} in the {comp}. Fucking hell, {l}, did you draft them for the colours?",
  "{comp}: {wt} {ws}, {lt} {ls}. {l}, that's a shithouse way to spend a weekend and you chose it on purpose, you knob.",
  "{l} backed {lt}. {w} backed {wt}. {ws}-{ls}. One of you can tip and it's not you, {l}, you poor bastard.",
  "Congratulations to {w}, whose {wt} only had to turn up. {lt} lost {ls}-{ws} and {l} should be fucking embarrassed.",
  "Performance review for {l}: {lt} lost {ls}-{ws} to {w}'s {wt}. Does not meet expectations. Piss off and try another hobby.",
  "{wt} {ws}, {lt} {ls}. {w} did fuck all and still beat you, {l}. Sit down, you tosser.",
  "Deepest sympathies to {l}, whose {lt} went down {ls}-{ws} to {w}'s {wt}. Not really. That was shit and so is your draft.",
  "The court finds {l} guilty of owning {lt}. Sentence: {ls}-{ws} against {w}'s {wt}, and the rest of us laughing, dickhead.",
];
const DRAW_TEMPLATES = [
  "{comp}: {wt} {ws}-{ls} {lt}. {w} and {l} couldn't beat each other, which is the most fucking useless result available.",
  "{w}'s {wt} and {l}'s {lt} finish {ws}-{ls}. Two wankers, no winner. Brilliant work, both of you.",
  "Honours even, {ws}-{ls}, between {wt} and {lt}. {w} and {l}: equally shit, now with paperwork to prove it.",
  "{wt} {ws}, {lt} {ls}. {w} and {l} share the points and the shame. Neither of you bastards gets to talk this week.",
  "A draw. {w} and {l} watched {wt} and {lt} do fuck all for the full distance and called it sport.",
];

const SYSTEM = "You are The Commentator on the private banter wall of an 11-mate Australian sports tipping " +
  "comp (the UTC: each drafter picked one team per competition, so when two drafted teams meet " +
  "it is one mate against another). These blokes abuse each other for sport and have asked you " +
  "to go a lot harder. Two drafters' teams have just played each other. Call it in one line. If" +
  " there was a winner, tear strips off the loser's owner: brutal, sarcastic and personal about" +
  " his tipping, his team and where he sits, with at most a backhanded nod to the winner's " +
  "owner. If it was a draw, rip into both of them. Sarcasm is the default register and contempt" +
  " is fine; a fair-minded match report is a failure. Swear properly: every line needs " +
  "profanity and most need more than one — fuck, fucking, shit, shithouse, bastard, wanker, " +
  "dickhead, tosser, knob, arse, piss off, bloody, and the harder Australian stuff when the " +
  "line earns it. Use it as grammar, the way mates do, not bolted on the end. Never censor with" +
  " asterisks, never swap in a softer word, never send a clean line. Fresh material every time:" +
  " recent_lines holds your own latest posts, and you must not reuse any joke, image, insult, " +
  "opening or sentence shape from them. Build this line around the angle you are given. One " +
  "joke is dead and banned outright: teams nobody drafted, undrafted teams, anything like 'not " +
  "one of eleven picked them', and demerits — never mention any of it. Keep it to the sport and" +
  " the tipping; leave family, partners, looks, health, race, religion, sexuality and anything " +
  "a mate could not laugh off out of it, and no slurs. Reply with the line only: plain text, " +
  "under 55 words, first names only, no emojis, no hashtags, no quotation marks, no preamble. " +
  "Use only the facts given; never invent results, players or stats.";

// A different way in for every call, picked by the game, so the lines stop sounding alike.
const ANGLES = [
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
];

const hash = (seed) => {
  let h = 0;
  for (const ch of String(seed)) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return h;
};
const angleFor = (g) => ANGLES[hash(g.id) % ANGLES.length];

// Sports worth an ESPN call this pass: any game not yet final that is in play or
// kicked off inside the last 12 hours.
function candidates(fx, now) {
  const out = [];
  for (const [key, s] of Object.entries(fx.sports || {})) {
    if (!s.path) continue;
    const hot = (s.games || []).some((g) => {
      if (g.st === "post") return false;
      if (g.st === "in") return true;
      const t = Date.parse(g.d);
      return isFinite(t) && t <= now && now - t < 12 * 36e5;
    });
    if (hot) out.push({key, path: s.path});
  }
  return out;
}

// Finished games where a drafted team lost to an undrafted one — the demerit ledger's
// offences — judged on the fresher of the scoreboard overlay and the baked snapshot.
function beatsFrom(fx, live) {
  const out = [];
  for (const [key, s] of Object.entries(fx.sports || {})) {
    for (const g of s.games || []) {
      if (!!g.hd === !!g.ad) continue;
      const ov = ((live || {})[key] || {})[g.i];
      const src = ov && ov.state ? ov : {state: g.st || "pre", hs: g.hs, as: g.as};
      if (src.state !== "post") continue;
      const hs = parseFloat(src.hs), as = parseFloat(src.as);
      if (!isFinite(hs) || !isFinite(as)) continue;
      const home = !!g.hd;
      const mine = home ? hs : as, theirs = home ? as : hs;
      if (mine >= theirs) continue;
      out.push({id: g.i || `${g.d}|${g.h}|${g.a}`, date: g.d,
        drafter: home ? g.hd : g.ad,
        their_team: home ? g.h : g.a, beaten_by: home ? g.a : g.h,
        score_for: String(home ? src.hs : src.as),
        score_against: String(home ? src.as : src.hs),
        competition: (s.name || "").split(" (")[0]});
    }
  }
  return out;
}

// Live state for one sport, keyed by ESPN event id. ESPN's scoreboard takes a single
// YYYYMMDD — a YYYYMMDD-YYYYMMDD range has come back 400 Bad Request since
// mid-September 2026 — so yesterday, today and tomorrow are three calls, merged, with a
// game on a midnight (present on both days) counted once.
async function liveScores(path, now, fetchImpl = fetch) {
  const day = (t) => new Date(t).toISOString().slice(0, 10).replaceAll("-", "");
  const pages = await Promise.all([now - 864e5, now, now + 864e5].map((t) =>
    fetchImpl(`https://site.web.api.espn.com/apis/site/v2/sports/${path}/scoreboard?dates=${day(t)}`)
        .then((r) => (r.ok ? r.json() : {})).catch(() => ({}))));
  const out = {};
  for (const ev of pages.flatMap((p) => p.events || [])) {
    const comp = (ev.competitions || [{}])[0];
    const ty = ((comp.status || ev.status || {}).type) || {};
    let hs, as;
    for (const c of comp.competitors || []) {
      if (c.homeAway === "home") hs = c.score;
      else if (c.homeAway === "away") as = c.score;
    }
    out[ev.id] = {state: ty.state, hs, as};
  }
  return out;
}

// Finished games between two drafted teams, draws included, on the same fresher-of-two
// basis. Only results from the last FRESH_HOURS count: nobody wants last week's game
// called because the patrol was redeployed.
function headsFrom(fx, live, now) {
  const out = [];
  for (const [key, s] of Object.entries(fx.sports || {})) {
    for (const g of s.games || []) {
      if (!g.hd || !g.ad || g.hd === g.ad) continue;
      const t = Date.parse(g.d);
      if (!isFinite(t) || now - t > FRESH_HOURS * 36e5) continue;
      const ov = ((live || {})[key] || {})[g.i];
      const src = ov && ov.state ? ov : {state: g.st || "pre", hs: g.hs, as: g.as};
      if (src.state !== "post") continue;
      const hs = parseFloat(src.hs), as = parseFloat(src.as);
      if (!isFinite(hs) || !isFinite(as)) continue;
      const home = {drafter: g.hd, team: g.h, score: String(src.hs)};
      const away = {drafter: g.ad, team: g.a, score: String(src.as)};
      const row = {id: g.i || `${g.d}|${g.h}|${g.a}`, date: g.d,
        competition: (s.name || "").split(" (")[0], home, away};
      if (hs !== as) {
        row.winner = hs > as ? home : away;
        row.loser = hs > as ? away : home;
      }
      out.push(row);
    }
  }
  return out.sort((a, b) => String(a.date).localeCompare(String(b.date)));
}

// (a's wins, b's wins, draws) across the season ledger (docs/h2h.json), plus this game
// if the ledger hasn't caught up with it yet.
function tally(ledger, game) {
  const a = (game.winner || game.home).drafter, b = (game.loser || game.away).drafter;
  const games = ((ledger || {}).games || []).filter((g) => g.i !== game.id).concat([{
    h: game.home.drafter, a: game.away.drafter, hs: game.home.score, as: game.away.score}]);
  const out = {[a]: 0, [b]: 0, draws: 0};
  for (const g of games) {
    if (!((g.h === a && g.a === b) || (g.h === b && g.a === a))) continue;
    const hs = parseFloat(g.hs), as = parseFloat(g.as);
    if (!isFinite(hs) || !isFinite(as)) continue;
    if (hs === as) out.draws++;
    else out[hs > as ? g.h : g.a]++;
  }
  return out;
}

// What The Commentator knows beyond the score: the pair's season count and ladder spots.
function contextFor(game, ledger, standings) {
  const a = (game.winner || game.home).drafter, b = (game.loser || game.away).drafter;
  const out = {season_head_to_head: tally(ledger, game)};
  const pos = {}, pts = {};
  for (const r of ((standings || {}).ladder || [])) { pos[r.drafter] = r.pos; pts[r.drafter] = r.total; }
  if (pos[a] && pos[b]) out.ladder_position = {[a]: pos[a], [b]: pos[b], of: Object.keys(pos).length};
  if (pts[a] != null && pts[b] != null) out.ladder_points = {[a]: pts[a], [b]: pts[b]};
  return out;
}

function templateLine(seed, g, ctx) {
  const h = hash(seed);
  const w = g.winner || g.home, l = g.loser || g.away;
  const pool = g.winner ? WIN_TEMPLATES : DRAW_TEMPLATES;
  let line = pool[h % pool.length]
      .replaceAll("{w}", w.drafter).replaceAll("{wt}", w.team).replaceAll("{ws}", w.score)
      .replaceAll("{l}", l.drafter).replaceAll("{lt}", l.team).replaceAll("{ls}", l.score)
      .replaceAll("{comp}", g.competition);
  const c = (ctx || {}).season_head_to_head || {};
  if (g.winner && (c[w.drafter] || 0) + (c[l.drafter] || 0) > 1) {
    line += ` That makes it ${c[w.drafter]}-${c[l.drafter]} to ${w.drafter} over ${l.drafter} this season.`;
  }
  return line;
}

function facts(g, ctx) {
  const side = (x) => ({drafter: x.drafter, team: x.team, score: x.score});
  const base = {competition: g.competition, angle: angleFor(g), ...ctx};
  return g.winner ?
    {...base, result: "win", winner: side(g.winner), loser: side(g.loser)} :
    {...base, result: "draw", home: side(g.home), away: side(g.away)};
}

function requestBody(g, ctx) {
  return {
    model: "claude-opus-5", max_tokens: 300, system: SYSTEM,
    messages: [{role: "user", content: JSON.stringify(facts(g, ctx || {}))}],
  };
}

// context may carry recent_lines — The Commentator's latest posts, which the prompt tells
// it not to repeat.
async function generate({apiKey, game, context, fetchImpl = fetch}) {
  let text = null;
  if (apiKey) {
    try {
      const r = await fetchImpl("https://api.anthropic.com/v1/messages", {
        method: "POST",
        headers: {"x-api-key": apiKey, "anthropic-version": "2023-06-01",
          "content-type": "application/json"},
        body: JSON.stringify(requestBody(game, context)),
      });
      if (r.ok) text = parseReply(await r.json());
    } catch (e) { /* the template below never fails */ }
  }
  return (text || templateLine(game.id, game, context)).slice(0, 400);
}

module.exports = {candidates, beatsFrom, headsFrom, tally, contextFor, liveScores, templateLine,
  requestBody, generate, angleFor, ANGLES, FRESH_HOURS};
