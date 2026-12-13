// Instant banter pushes: fires the moment a message document lands on the wall and
// web-pushes every subscribed phone (~2s door to door), then advances the same
// meta/notify marker the GitHub "UTC banter pings" workflow uses — so the workflow
// stays on as a safety net that only ever sends what this function missed.
//
// Deploy (one-off, from the repo root, needs the Blaze plan — see README):
//   npx firebase-tools login
//   npx firebase-tools functions:secrets:set VAPID_PRIVATE_KEY
//   npx firebase-tools deploy --only functions
// firebase-tools loads this file on the deploying machine to work out what to deploy,
// giving it 10 seconds. Any failure of that step — a crash on load, a slow load, missing
// node_modules — surfaces as the same "User code failed to load. Cannot determine backend
// specification" timeout, which names none of them; see the README for the two env vars
// that prise it open. This file must stay cheap to require: no network calls, no heavy
// work outside the handlers.
"use strict";
const {onDocumentCreated} = require("firebase-functions/v2/firestore");
const {onSchedule} = require("firebase-functions/v2/scheduler");
const {defineSecret} = require("firebase-functions/params");
const admin = require("firebase-admin");
const webpush = require("web-push");
const cb = require("./comeback");
const sledge = require("./sledge");

// Keep these in step with docs/config.json (vapidPublicKey) and the site URL.
// If the VAPID pair is ever rotated: update here AND docs/config.json AND both
// secrets (GitHub Actions + firebase functions:secrets:set), then redeploy.
const VAPID_PUBLIC_KEY = "BAoJ_fc_noeOSlpQ0MJVKKBGWR2ls6dOaqLidUHx04nyfiMuzkL6lqhBzcQem3jd_zFCIcvrkRiGlU0cCBtM610";
const SITE = "https://wkesby.github.io/utc-2027/";
const VAPID_SUB = "mailto:utc-bot@users.noreply.github.com";

const VAPID_PRIVATE_KEY = defineSecret("VAPID_PRIVATE_KEY");
const ANTHROPIC_API_KEY = defineSecret("ANTHROPIC_API_KEY");

admin.initializeApp();

exports.pushOnMessage = onDocumentCreated({
  document: "messages/{id}",
  region: "australia-southeast1",   // must match the Firestore database's region
  secrets: [VAPID_PRIVATE_KEY, ANTHROPIC_API_KEY],
  maxInstances: 2,                  // the wall is 11 mates; cap any runaway cost
  timeoutSeconds: 120,              // pushes finish in seconds; a comeback waits on Claude
  retry: false,
}, async (event) => {
  const snap = event.data;
  if (!snap) return;
  const m = snap.data();
  const db = admin.firestore();
  webpush.setVapidDetails(VAPID_SUB, VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY.value());

  const title = m.re ? `💬 ${m.n} → ${m.re}` : `💬 ${m.n}`;
  const payload = JSON.stringify({
    title,
    body: String(m.x || "").slice(0, 180),
    url: SITE + "#banter",
    tag: "utc-banter",
  });

  const subs = await db.collection("subs").get();
  let sent = 0, dead = 0, skipped = 0;
  await Promise.all(subs.docs.map(async (d) => {
    if (m.n && d.get("n") === m.n) { skipped++; return; }  // your own sledge isn't news
    let sub;
    try { sub = JSON.parse(d.get("sub")); } catch (e) { return; }
    try {
      await webpush.sendNotification(sub, payload);
      sent++;
    } catch (e) {
      if (e.statusCode === 404 || e.statusCode === 410) {   // phone unsubscribed
        dead++;
        await d.ref.delete().catch(() => {});
      } else {
        console.warn("push failed:", e.statusCode || e.message);
      }
    }
  }));

  // Move the fallback marker forward (never backward, in case events arrive out of
  // order) so the workflow doesn't re-send this message.
  const marker = db.doc("meta/notify");
  await db.runTransaction(async (tx) => {
    const cur = (await tx.get(marker)).get("last");
    if (m.t && (!cur || !cur.toMillis || m.t.toMillis() > cur.toMillis())) {
      tx.set(marker, {last: m.t}, {merge: true});
    }
  }).catch((e) => console.warn("marker update failed:", e.message));

  console.log(`pushed "${title}" to ${sent} phone(s), ${dead} dead subscription(s) removed, ` +
      `${skipped} skipped (sender's own)`);

  // The Commentator talks back: a drafter reply to one of its posts gets an instant,
  // escalating comeback. Writing it re-triggers this function, which pushes it like any
  // other post; the author check in talkBack stops any loop, and the workflow's comeback
  // step stays as the safety net — both sides skip replies that already have an answer.
  try {
    await talkBack(db, event.params.id, m);
  } catch (e) {
    console.warn("comeback failed:", e.message);
  }
});

// The Commentator's own latest posts, newest first — handed to every prompt so it knows
// what not to repeat. (Ordered on t alone and filtered here: no composite index needed.)
async function recentLines(db, n = 12) {
  try {
    const snap = await db.collection("messages").orderBy("t", "desc").limit(80).get();
    return snap.docs.filter((d) => d.get("n") === cb.NAME && d.get("x"))
        .map((d) => d.get("x")).slice(0, n);
  } catch (e) {
    return [];
  }
}

async function talkBack(db, id, m) {
  if (m.n === cb.NAME || !m.p) return;
  const parent = await db.doc("messages/" + m.p).get();
  if (!parent.exists || parent.get("n") !== cb.NAME) return;
  const done = await db.collection("messages")
      .where("p", "==", id).where("n", "==", cb.NAME).limit(1).get();
  if (!done.empty) return;                         // the workflow got there first
  const chain = [];
  let cur = {id, n: m.n, x: m.x, p: m.p};
  const seen = new Set();
  while (cur && !seen.has(cur.id) && chain.length < 12) {
    seen.add(cur.id);
    chain.push(cur);
    if (!cur.p) break;
    const d = await db.doc("messages/" + cur.p).get();
    cur = d.exists ? {id: d.id, n: d.get("n"), x: d.get("x"), p: d.get("p") || ""} : null;
  }
  chain.reverse();
  const level = cb.escalation(chain);
  if (level > cb.MAX_LEVEL) return;                // The Commentator rests
  const text = await cb.generate({
    apiKey: ANTHROPIC_API_KEY.value(), thread: chain,
    msg: {id, n: m.n, x: m.x}, dossier: await dossierFor(m.n), level,
    recent: await recentLines(db),
  });
  await db.collection("messages").add({
    n: cb.NAME, x: text, re: String(m.n).slice(0, 40), p: id,
    t: admin.firestore.Timestamp.now(),
  });
  console.log(`level ${level} comeback to ${m.n}`);
}

// Ammunition from the published site: where they sit and what they're on. Demerits stay
// on their own ledger and out of the commentary.
async function dossierFor(name) {
  const out = {};
  try {
    const S = await (await fetch(SITE + "standings.json")).json();
    for (const r of S.ladder || []) {
      if (r.drafter === name) {
        out.ladder_position = `${r.pos} of ${S.ladder.length}`;
        out.points = r.total;
      }
    }
  } catch (e) { /* sledge without it */ }
  return out;
}

// The sledge patrol: every 10 minutes, overlay ESPN's live scoreboards onto the
// published fixtures and act on what has just finished, within minutes of full time
// instead of waiting on GitHub's throttled cron:
//   - two drafted teams met: The Commentator calls it on the wall (which the push
//     function above delivers), with the pair's ladder spots and season count to hand;
//   - a drafted team lost to an undrafted one: a demerit goes into /demerits (the app
//     reads it instantly). No sledge — The Commentator only calls head-to-heads now.
// The workflow's trashtalk step stays on as the mirror and safety net: it copies
// /demerits onto the committed ledger and only calls what this patrol somehow missed —
// each side checks the other's record (meta/h2h here, docs/trashtalk.json there)
// before acting, so nothing is ever booked or called twice.
exports.sledgePatrol = onSchedule({
  schedule: "every 10 minutes",
  region: "australia-southeast1",
  secrets: [ANTHROPIC_API_KEY],
  timeoutSeconds: 120,
  maxInstances: 1,
}, async () => {
  const db = admin.firestore();
  const now = Date.now();
  const site = async (file, fallback) => {
    try { return await (await fetch(SITE + file)).json(); } catch (e) { return fallback; }
  };
  const fx = await (await fetch(SITE + "fixtures.json")).json();
  const need = sledge.candidates(fx, now);
  if (!need.length) {
    console.log("no games near full time");
    return;
  }
  const live = {};
  for (const {key, path} of need) {
    live[key] = await sledge.liveScores(path, now);   // a sport that fails just waits for the next pass
  }

  // demerits: booked, not announced
  const beats = sledge.beatsFrom(fx, live);
  if (beats.length) {
    const published = ((await site("demerits.json", {})).losses || []).map((l) => l.i);
    for (const b of beats.slice(0, 10)) {
      const ref = db.doc("demerits/" + b.id.replaceAll("/", "_"));
      if (published.includes(b.id) || (await ref.get()).exists) continue;
      await ref.set({i: b.id, d: b.date, dr: b.drafter, team: b.their_team, by: b.beaten_by,
        sf: b.score_for, sa: b.score_against, comp: b.competition,
        t: admin.firestore.Timestamp.now()});
      console.log(`demerit for ${b.drafter}: ${b.their_team} lost to undrafted ${b.beaten_by}`);
    }
  }

  // head-to-heads: called on the wall
  const games = sledge.headsFrom(fx, live, now);
  if (!games.length) {
    console.log("no head-to-head results on the boards");
    return;
  }
  const marker = db.doc("meta/h2h");
  const snap = await marker.get();
  let mine = (snap.exists && snap.get("done")) || [];
  const theirs = (await site("trashtalk.json", {})).h2h || [];
  const fresh = games.filter((g) => !mine.includes(g.id) && !theirs.includes(g.id)).slice(0, 3);
  if (!fresh.length) {
    console.log("every head-to-head on the boards has been called");
    return;
  }
  const [ledger, standings] = await Promise.all([site("h2h.json", {}), site("standings.json", {})]);
  let recent = await recentLines(db);
  for (const g of fresh) {
    mine = mine.concat([g.id]).slice(-600);
    await marker.set({done: mine});            // marked first: a crash costs a line, never a double
    const text = await sledge.generate({apiKey: ANTHROPIC_API_KEY.value(), game: g,
      context: {...sledge.contextFor(g, ledger, standings), recent_lines: recent}});
    recent = [text].concat(recent);
    const msg = {n: cb.NAME, x: text.slice(0, 400), t: admin.firestore.Timestamp.now()};
    if (g.loser) msg.re = String(g.loser.drafter).slice(0, 40);
    await db.collection("messages").add(msg);
    console.log(`called ${g.home.drafter} v ${g.away.drafter}: ${g.home.team} ` +
        `${g.home.score}-${g.away.score} ${g.away.team}`);
  }
});
