// The sledge patrol's brain, kept pure so it can be unit-tested with plain node.
// Mirrors utc/trashtalk.py. The Commentator calls head-to-heads only: a finished game
// between two drafted teams gets one line on the wall — the same detection, the same
// persona prompt and the same canned fallbacks as the workflow. Losses to undrafted
// teams no longer get a word, but beatsFrom still finds them for the demerit ledger.
// The patrol overlays fresh ESPN scoreboard state onto the published fixtures, so a
// result is caught within minutes of full time instead of on GitHub's throttled cron.
"use strict";

const {parseReply} = require("./comeback");

const FRESH_HOURS = 36;   // a result older than this is no longer worth a post

const WIN_TEMPLATES = [
  "Head to head in the {comp}: {w}'s {wt} beat {l}'s {lt} {ws}-{ls}. {l} can explain himself on the wall.",
  "{l} had {lt}. {w} had {wt}. {ws}-{ls} says {w} had the better draft night.",
  "{comp}: {wt} {ws}, {lt} {ls}. Bragging rights to {w}; {l} gets the bill.",
  "{w} over {l}, {ws}-{ls}, courtesy of {wt}. {lt} were there too, apparently.",
];
const DRAW_TEMPLATES = [
  "{comp}: {wt} {ws}, {lt} {ls}. {w} and {l} split it, and neither gets to talk.",
  "{w}'s {wt} and {l}'s {lt} finish level at {ws}-{ls}. A head to head with no winner — the group is the loser.",
  "Honours even in the {comp}: {wt} {ws}-{ls} {lt}. {w} and {l} can both say they didn't lose, which is about all they can say.",
];

const SYSTEM = "You are The Commentator on the banter wall of an 11-mate Australian sports tipping " +
  "comp (the UTC: each drafter picked one team per competition, so when two drafted " +
  "teams meet it is one mate against another). Two drafters' teams have just played " +
  "each other. Call it in one line: if there was a winner, give their owner his due " +
  "and sledge the loser's owner about it; if it was a draw, have a go at both. You " +
  "may lean on the ladder positions or the season head-to-head count when they make " +
  "the line better. Reply with the line only: plain text, under 50 words, PG, Aussie " +
  "tone, first names only, no emojis, no hashtags, no quotes, no preamble. Use only " +
  "the facts given; never invent details.";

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
  const pos = {};
  for (const r of ((standings || {}).ladder || [])) pos[r.drafter] = r.pos;
  if (pos[a] && pos[b]) out.ladder_position = {[a]: pos[a], [b]: pos[b], of: Object.keys(pos).length};
  return out;
}

function templateLine(seed, g, ctx) {
  let h = 0;
  for (const ch of String(seed)) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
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
  return g.winner ?
    {competition: g.competition, ...ctx, result: "win", winner: side(g.winner), loser: side(g.loser)} :
    {competition: g.competition, ...ctx, result: "draw", home: side(g.home), away: side(g.away)};
}

function requestBody(g, ctx) {
  return {
    model: "claude-opus-5", max_tokens: 300, system: SYSTEM,
    messages: [{role: "user", content: JSON.stringify(facts(g, ctx || {}))}],
  };
}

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
  requestBody, generate, FRESH_HOURS};
