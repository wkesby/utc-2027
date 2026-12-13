// node --test tests/sledge.test.js — the Cloud Function patrol's brain, no network.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const s = require("../functions/sledge.js");

const NOW = Date.parse("2026-12-12T06:00Z");
const g = (i, h, hd, a, ad, hs, as, d = "2026-12-12T01:00Z", st = "post") =>
  ({d, h, a, i, st, hs: String(hs), as: String(as), ...(hd ? {hd} : {}), ...(ad ? {ad} : {})});
const FX = {sports: {
  nba: {name: "NBA", path: "basketball/nba", games: [
    g("1", "San Antonio Spurs", "Mike", "Oklahoma City Thunder", "Dan", 120, 101),
    g("2", "Boston Celtics", "DT", "Sacramento Kings", null, 99, 104),
    g("4", "New York Knicks", "Max", "Houston Rockets", "Sam", 0, 0, "2026-12-12T03:00Z", "in"),
    g("5", "Houston Rockets", "Sam", "Philadelphia 76ers", "Yestin", 98, 111, "2026-12-08T01:00Z")]},
  epl: {name: "EPL (Premier League)", path: "soccer/eng.1", games: [
    g("6", "Brentford", "Dan", "Manchester City", "Ben Callow", 1, 1)]},
}};

test("heads: two drafted teams, finished, recent — draws included", () => {
  const h = s.headsFrom(FX, {}, NOW);
  assert.deepStrictEqual(h.map((x) => x.id).sort(), ["1", "6"]);          // 5 is four days old, 4 still going
  const win = h.find((x) => x.id === "1");
  assert.strictEqual(win.winner.drafter, "Mike");
  assert.strictEqual(win.loser.drafter, "Dan");
  assert.strictEqual(h.find((x) => x.id === "6").winner, undefined);
});

test("heads: the live scoreboard beats the baked snapshot", () => {
  const live = {nba: {"4": {state: "post", hs: "101", as: "115"}}};
  const h = s.headsFrom(FX, live, NOW).find((x) => x.id === "4");
  assert.strictEqual(h.winner.drafter, "Sam");
  assert.strictEqual(h.winner.score, "115");
});

test("demerits are still found for the ledger", () => {
  assert.deepStrictEqual(s.beatsFrom(FX, {}).map((b) => [b.id, b.drafter]), [["2", "DT"]]);
});

test("tally counts the season and this game exactly once", () => {
  const led = {games: [
    {i: "a", h: "Mike", a: "Dan", hs: "3", as: "1"}, {i: "b", h: "Dan", a: "Mike", hs: "2", as: "0"},
    {i: "c", h: "Dan", a: "Mike", hs: "1", as: "1"}, {i: "1", h: "Mike", a: "Dan", hs: "120", as: "101"},
    {i: "z", h: "Mike", a: "Sam", hs: "9", as: "0"}]};
  const game = s.headsFrom(FX, {}, NOW).find((x) => x.id === "1");
  assert.deepStrictEqual(s.tally(led, game), {Mike: 2, Dan: 1, draws: 1});
  assert.deepStrictEqual(s.tally({}, game), {Mike: 1, Dan: 0, draws: 0});
  const ctx = s.contextFor(game, led, {ladder: [{drafter: "Mike", pos: 1}, {drafter: "Dan", pos: 6}]});
  assert.deepStrictEqual(ctx.ladder_position, {Mike: 1, Dan: 6, of: 2});
  assert.strictEqual(ctx.ladder_points, undefined);
  const pts = s.contextFor(game, led, {ladder: [{drafter: "Mike", pos: 1, total: 59}, {drafter: "Dan", pos: 3, total: 49}]});
  assert.deepStrictEqual(pts.ladder_points, {Mike: 59, Dan: 49});
});

test("canned lines: every one swears, names both owners, and leaves the dead joke alone", () => {
  const h = s.headsFrom(FX, {}, NOW);
  const win = h.find((x) => x.id === "1"), draw = h.find((x) => x.id === "6");
  const lines = new Set();
  for (let i = 0; i < 200; i++) {
    lines.add(s.templateLine("seed" + i, win, {}));
    lines.add(s.templateLine("seed" + i, draw, {}));
  }
  assert.strictEqual(lines.size, 13);                                                 // 8 for a win, 5 for a draw
  for (const line of lines) {
    assert.ok(/fuck|shit|bastard|wanker|dickhead|tosser|knob|piss off/i.test(line), line);
    assert.ok(!/undrafted|nobody|eleven|demerit|\{/.test(line), line);
    assert.ok(line.length <= 400);
  }
});

test("comebacks: same register, recent lines passed on, demerits kept out", () => {
  const cb = require("../functions/comeback.js");
  const body = cb.requestBody([{n: cb.NAME, x: "a"}, {n: "Dan", x: "b"}], {id: "m", n: "Dan", x: "b"},
      {ladder_position: "3 of 11", points: 49}, 2, ["earlier line"]);
  const sent = JSON.parse(body.messages[0].content);
  assert.deepStrictEqual(sent.recent_lines, ["earlier line"]);
  assert.deepStrictEqual(sent.dossier_on_them, {ladder_position: "3 of 11", points: 49});
  for (const w of ["recent_lines", "dead and banned", "level 2 of 5", "no slurs"]) assert.ok(body.system.includes(w), w);
  for (let lvl = 1; lvl <= 5; lvl++) {
    for (const seed of ["a", "b", "c", "d"]) assert.ok(!/demerit|undrafted/.test(cb.templateLine(seed, lvl, "Dan")));
  }
});

test("lines and the request", async () => {
  const h = s.headsFrom(FX, {}, NOW);
  const win = h.find((x) => x.id === "1"), draw = h.find((x) => x.id === "6");
  const line = s.templateLine(win.id, win, {season_head_to_head: {Mike: 2, Dan: 1, draws: 0}});
  for (const w of ["Mike", "Dan", "120", "101", "2-1 to Mike over Dan this season"]) assert.ok(line.includes(w), line);
  const even = s.templateLine(draw.id, draw, {});
  assert.ok(even.includes("Dan") && even.includes("Ben Callow") && !even.includes("this season"), even);
  const body = s.requestBody(win, {ladder_position: {Mike: 1, Dan: 6, of: 11}});
  const facts = JSON.parse(body.messages[0].content);
  assert.strictEqual(facts.result, "win");
  assert.deepStrictEqual(facts.loser, {drafter: "Dan", team: "Oklahoma City Thunder", score: "101"});
  // the persona: sworn at, sarcastic, told what not to repeat, and the old joke banned by name
  for (const w of ["fuck", "Sarcasm", "recent_lines", "angle", "dead and banned", "demerits", "no slurs"]) {
    assert.ok(body.system.includes(w), w);
  }
  assert.ok(!/\bPG\b|nobody bothered to draft/.test(body.system));
  assert.ok(s.ANGLES.includes(facts.angle));
  assert.strictEqual(facts.angle, s.angleFor(win));                                   // same game, same angle
  const told = JSON.parse(s.requestBody(win, {recent_lines: ["old line"]}).messages[0].content);
  assert.deepStrictEqual(told.recent_lines, ["old line"]);
  assert.strictEqual(JSON.parse(s.requestBody(draw).messages[0].content).result, "draw");
  // no key: the template; a key and a reply: Claude's line, trimmed to the wall's cap
  assert.strictEqual(await s.generate({apiKey: "", game: win, context: {}}), s.templateLine(win.id, win, {}));
  const fake = async () => ({ok: true, json: async () => ({content: [{type: "text", text: "x".repeat(500)}]})});
  assert.strictEqual((await s.generate({apiKey: "k", game: win, context: {}, fetchImpl: fake})).length, 400);
});
