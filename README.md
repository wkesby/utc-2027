# UTC 2027 — live standings

Scores the Ultimate Tipping Comp automatically: feeds → competition order → UTC points (11 down to 1, +2 for a win), split into **in play** and **confirmed**. Publishes an installable phone app (ladder, per-drafter stats, competition browser, banter wall) and a weekly report.

## Setup (15 minutes, once)
1. Create a **public** GitHub repository called `utc-2027` and upload everything in this folder (or push it with git / Claude Code).
2. **Settings → Pages → Source: Deploy from a branch → main / docs**. Your link is `https://<username>.github.io/utc-2027/` — share that with the group.
3. **Settings → Secrets and variables → Actions**:
   - Variables: `SITE_URL` = the link above.
   - Secrets (for the weekly email): `SMTP_USER` (a Gmail address), `SMTP_PASS` (a Gmail *app password*, not your login), `REPORT_TO` (where the update goes — you).
4. **Actions → UTC standings → Run workflow** once to prove it. The first run creates `docs/standings.json` and the fixtures. A plain manual run is always a quiet refresh — tick the *report* box to also build and send the weekly report (that's what emails and pings phones, so leave it unticked unless you mean it). The *resend* box emails the newest wrap again exactly as it stands — no rebuild, no phone push — for when the email went astray.

## How the week works
- Hourly: standings, fixtures and results refresh from the live feeds, so the ladder follows the games through the day. (The app also overlays live in-game scores itself while you watch the Fixtures tab.)
- Any time two drafted teams play each other, "The Commentator" calls the result on the banter wall — credit for the winner's owner, a sledge aimed at the loser's, a serve for both after a draw — written by Claude when `ANTHROPIC_API_KEY` is set, canned otherwise, and armed with where the pair sit on the ladder and their running head-to-head count for the season (kept in `docs/h2h.json`). It goes out as a push like any other wall post. One line per game, never repeated, and nothing for a result more than a day and a half old. The voice is the group's own request: harsh, sarcastic and sworn at, kept to the sport and the tipping. To stop it sounding the same every week, each call is built around a different angle (picked by the game) and is handed The Commentator's own last dozen posts with the instruction not to reuse them. The Commentator posts for two things only — head-to-heads and replies to its own posts — and the old joke about teams nobody drafted is banned from both, demerits included (the demerit ledger itself is unchanged).
- Every defeat of a drafted team by a team nobody drafted earns one **demerit** on the ledger — a shame table on its own page in the app, entirely separate from the real scoring. These used to be sledged on the wall as well; now they are booked quietly. With the instant upgrade below deployed, a *sledge patrol* in the Cloud Function checks ESPN's scoreboards every 10 minutes and calls head-to-heads and books demerits within minutes of full time; the hourly workflow then mirrors the offences onto the committed ledger (`docs/demerits.json`) and acts as the safety net for anything the patrol missed. After changing anything under `functions/`, redeploy it (`npx firebase-tools deploy --only functions`) — until then the deployed copy keeps doing what it did before.
- Reply to a Commentator post and it replies back — within seconds once the instant upgrade below carries the `ANTHROPIC_API_KEY` secret, otherwise whenever the banter workflow next runs — armed with your ladder position and points, and told the same things as above: don't repeat yourself, and leave demerits and undrafted teams out of it. Each round of the same thread steps the sledging up a level, to a cap of five, after which The Commentator rests. Nobody has ever won an argument with a scoreboard; now the scoreboard confirms it in writing.
- Every 5 minutes: new banter-wall posts go out as phone notifications (once the section below is set up) — GitHub's scheduler adds a little jitter, so a sledge typically lands within a few minutes, or in ~2 seconds with the instant upgrade below.
- 14:00 Melbourne Tuesday (or the first scheduled run after it — GitHub runs schedules late): report built, ladder image rendered, **pushed as a notification to every phone that opted in** (tap it to read the wrap in the app — it also sits at the top of the Ladder tab), and emailed to you with a **one-tap WhatsApp share link** for anyone still on the old channel — tap, choose the group, send. WhatsApp has no official way for software to post into a group, so that tap stays human; notifications from the app itself don't need it.

## Switch on banter & notifications (10 minutes, once, free, optional)
The app's **Banter** tab is a wall where the group comments on each other's performance under their own names (plus a Sledge button on every drafter profile), and the app can send **proper phone notifications** — new banter and the Tuesday wrap land in the app instead of via WhatsApp. GitHub Pages can't store messages, so this one feature needs a free database:

1. [console.firebase.google.com](https://console.firebase.google.com) → **Add project** (any name, Google Analytics off). The free Spark plan is far more than 11 drafters will ever use; no card needed.
2. **Build → Firestore Database → Create database** → production mode → location `australia-southeast1`.
3. **Rules** tab → paste the contents of `firestore.rules` from this repo → **Publish**. (These rules are the security: size-capped posts, no edits or deletes.)
4. **Project settings (⚙) → General → Your apps → Web (`</>`)** → register an app (skip hosting) → copy its `projectId` and `apiKey` into `docs/config.json` — the pencil icon on github.com edits it right in the browser. That key is a public identifier, not a secret; the rules do the guarding. (`vapidPublicKey` is already filled in.)
5. **Settings → Secrets and variables → Actions → New repository secret**: name `VAPID_PRIVATE_KEY`, value = the private key that pairs with the committed public one (handed to the commissioner when this was set up). To use your own pair instead: `pip install pywebpush && python -m utc.vapid`, then update the secret **and** `vapidPublicKey` together — whoever holds the private key can notify every subscribed phone, so re-run that any time you want to rotate it.
6. **Actions → UTC banter check → Run workflow.** Every line prints PASS or FAIL with the fix. All PASS = the Banter tab is live and each drafter flicks notifications on inside the app — iPhone needs the app installed to the Home Screen (iOS 16.4+); Android works installed or in Chrome. Run it again with the *test notification* box ticked once your phone has opted in, and it should buzz.

Posting names are an honour system, same as the tipping. If the wall ever needs moderating, delete documents in the Firebase console (the app can't).

### Instant sledging (optional upgrade)
Out of the box a GitHub workflow pushes new banter every 5 minutes. For ~2-second delivery, deploy the included Cloud Function (`functions/`): it fires the moment a message lands and pushes immediately, and it advances the same marker the workflow uses — so the workflow becomes a safety net that only sends what the function missed, and nothing is ever sent twice.

1. Firebase console → ⚙ → **Usage and billing** → upgrade to the **Blaze** plan. A card is required, but this function sits comfortably inside the free quota (and `maxInstances` in `functions/index.js` caps any runaway), so the bill stays $0.
2. On your Mac, from the repo folder (needs Node.js — `brew install node` if you don't have it):
   ```
   npx firebase-tools login
   npx firebase-tools functions:secrets:set VAPID_PRIVATE_KEY   # paste the same key as the GitHub secret
   npx firebase-tools functions:secrets:set ANTHROPIC_API_KEY   # same key as the GitHub secret — powers instant comebacks
   npx firebase-tools deploy --only functions
   ```
   The first deploy switches on several Google Cloud APIs and can take a few minutes.
3. Post on the wall from one phone with another phone opted in — the buzz should arrive within a couple of seconds.

If the deploy stops at `User code failed to load. Cannot determine backend specification. Timeout after 10000`, that message names a symptom, not a cause. `firebase-tools` loads `functions/` on your own machine to work out what to deploy: it starts the code as a small local server and gives it 10 seconds to answer. You get the same timeout whether the code crashed on load or was merely slow to load, and the real error is swallowed either way. Two environment variables open it up, in this order:

```
# same discovery, no local server, and it prints the actual error if the code is at fault
FIREBASE_FUNCTIONS_DISCOVERY_OUTPUT_PATH=true npx firebase-tools deploy --only functions

# the code is fine, the machine is just slow to load it (seconds, not milliseconds)
FUNCTIONS_DISCOVERY_TIMEOUT=120 npx firebase-tools deploy --only functions
```

Check too that `functions/node_modules` exists — `firebase.json`'s predeploy hook installs it, or run `npm --prefix functions install` — and that `node -v` is 18 or newer. `npx firebase-tools` takes the newest CLI every time, so if it worked last month and nothing here changed, pin the CLI back a major (`npx firebase-tools@14 deploy --only functions`) to rule out a CLI regression. The `outdated version of firebase-functions` warning is cosmetic: the CLI's hard minimum is 3.20.0 and this repo is on 6.x. Upgrading to 7.x is a breaking change — don't do it to chase this error.

If the deploy complains about the trigger location, the database isn't in `australia-southeast1`: change `region` in `functions/index.js` to the location shown at the top of the Firestore Data page and deploy again. Once instant delivery is confirmed, relax the schedule in `.github/workflows/banter.yml` from every 5 minutes to hourly — that's its safety-net cadence.

## Feeds
| Automatic (ESPN / Squiggle) | Manual for now (edit `data/overrides.json`) |
|---|---|
| NFL, EPL, Bundesliga, Champions League, NBA, NHL, MLB, NCAA, F1, NASCAR, AFL | NRL, cycling, MotoGP, V8 Supercars, ATP Race, women's tennis, golf, WSL, Champions Cup |

College football follows the comp's rules rather than a league table: once the playoff field is set, the twelve playoff teams lead in order of how far they have gone and then seed, and everyone else follows on the AP poll, its "others receiving votes", then record. Before the field is set the playoff committee's ranking leads from its first week in November, and the AP poll before that.

The ESPN adapter was written without live network access — the first Actions run is its first real test. If a feed misbehaves the page says so and shows nothing for that sport rather than rubbish; add the positions by hand in `overrides.json` and it takes precedence.

## The commissioner's file: `data/overrides.json`
- `positions`: `{"nrl": {"Penrith Panthers": 1, ...}}` — current order for sports with no feed (or a broken one).
- `confirmed`: `{"ncaa": {"Ohio State": 1, ...}}` — **final** order once a competition is over, applying the comp's own tie-breaks. Locks the points.
- `bonus`: `{"nfl": ["LA Rams"], "golf": ["Scottie Scheffler", "Rory McIlroy"]}` — winners; one entry per competition, major or slam won.

## Trade windows
A window is one file, `data/trade.json`: who dropped what (`drops`), who picks in each slot (`order`), and which sports are closed to trading (`locked`). Commit it and the next hourly run opens the window:

- Every dropped pick leaves its slot **vacant** — it scores nothing until it is refilled — and goes back in the pool for anyone with a gap in that sport, the drafter who dropped it included.
- **The order only binds where it matters.** `order` is the reverse-ladder queue, one slot per pick. A drafter can pick in a sport as soon as nobody with an empty slot ahead of them still needs that sport — so a sport only one drafter dropped is open to them from the first minute, and nobody waits a turn for a pick that can't affect them. Where two or more drafters dropped in the same sport, they pick it in queue order. A pick is filed in the latest of the drafter's empty slots where that still holds, which keeps their earlier slots for the sports they have to compete for; spending an early slot on one sport gives up that place in line for the others. Whatever order the picks arrive in, the result is one the strict one-at-a-time draft could have produced.
- The app grows a **Trade** page (card at the top of the Ladder and Comps tabs): who can pick right now and in what, the full order, what was dropped, and what is available in each sport, best placed first. Pick a sport, tap a team (or type a name that isn't listed) and tap twice to lock it in. Sports that are still waiting on someone are greyed out with that drafter's name. Anyone can enter a pick for another drafter who can pick — tap their name; it is recorded who entered it.
- Each pick is posted to the banter wall by the "Trade Desk", so it reaches every phone with notifications on and names anyone whose pick it has just opened. **Undo** on the newest pick takes it back.
- Picks land in Firestore the moment they are made (one `meta/trade-<window>-<NN>` document per slot, so a slot can't be filled twice). The scheduled run referees them (`utc/trade.py`), replaying them in the order they were made: right drafter, a sport they dropped in, nobody ahead still needing that sport, nobody else holding the pick. The good ones go into `data/picks.json`, so the ladder follows at the next run. A pick that breaks a rule is left out — the rest still count — and shows on the Trade page in red with a button to remove it.
- When the last slot is filled the run stamps `closed` on the file and the page turns into a record of who moved where. Set `"closed"` by hand to shut a window early.

Sports with a live table list every team nobody holds. For the rest, put suggestions under `pool` in `data/trade.json`; any other name can still be typed in. Golf and women's tennis picks traded mid-season keep the points already banked from completed majors and slams — work that into the order you enter in `overrides.json`.

Tests: `python -m unittest discover -s tests -t .` (no network needed).

## Files
`utc/sports.py` the 20 competitions · `utc/scoring.py` the points rules · `utc/engine.py` builds `docs/standings.json` · `utc/trade.py` referees trade windows · `utc/report.py` weekly text + PNG · `utc/send.py` email · `utc/notify.py` push notifications · `utc/vapid.py` one-off push keygen · `firestore.rules` banter-wall security · `feeds/` adapters · `docs/index.html` the phone app (installable PWA: Share → Add to Home Screen) · `docs/config.json` banter/notification config.
