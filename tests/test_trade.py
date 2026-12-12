"""The trade-window referee, against the real December 2026 window file. No network."""
import copy, json, unittest
from unittest import mock

from utc import engine, trade

P0 = json.load(open("data/picks.json"))
T0 = json.load(open("data/trade.json"))


def fresh():
    P, t = copy.deepcopy(P0), copy.deepcopy(T0)
    t["picks"] = []
    t.pop("closed", None)
    trade.apply(P, t)
    return P, t


CLOCK = [0]


def doc(n, s, k):
    """A slot document as live_picks() returns it; each one is stamped a second later than
    the last, the way the server would stamp them as they are made."""
    CLOCK[0] += 1
    return {"n": n, "s": s, "k": k, "by": n, "t": "2026-12-12T05:00:00Z",
            "c": f"2026-12-12T05:{CLOCK[0] // 60:02d}:{CLOCK[0] % 60:02d}.123456Z"}


class Names(unittest.TestCase):
    def test_clash(self):
        yes = [("Lakers", "Los Angeles Lakers"), ("Man City", "Manchester City"), ("Inter Milan", "Internazionale"),
               ("Atletico Madrid", "Atlético Madrid"), ("Brighton", "Brighton & Hove Albion"),
               ("marc marquez", "Marc Marquez"), ("Marquez", "Alex Marquez")]
        no = [("Alex Marquez", "Marc Marquez"), ("Real Madrid", "Atletico Madrid"), ("New York Jets", "New York Giants"),
              ("LA Clippers", "Los Angeles Lakers"), ("Inter Milan", "Inter Miami"), ("", "Arsenal")]
        for a, b in yes:
            self.assertTrue(trade.clash(a, b) and trade.clash(b, a), (a, b))
        for a, b in no:
            self.assertFalse(trade.clash(a, b) or trade.clash(b, a), (a, b))


class Window(unittest.TestCase):
    def test_file_is_consistent(self):
        from collections import Counter
        c = Counter(T0["order"])
        self.assertEqual(len(T0["order"]), 17)
        for d, drops in T0["drops"].items():
            self.assertEqual(c[d], len(drops), d)
            self.assertIn(d, P0["drafters"])
        self.assertNotIn("ncaa", {s for d in T0["drops"].values() for s in d})

    def test_drops_leave_vacancies(self):
        P, t = fresh()
        self.assertIsNone(P["picks"]["Wayne"]["nba"])
        self.assertIsNone(P["picks"]["Will"]["epl"])
        self.assertEqual(P["picks"]["Wayne"]["nfl"], "San Francisco 49ers")
        self.assertEqual(trade.gaps(t, "Wayne"), ["nba", "motogp", "nascar", "tennisW"])
        self.assertFalse(trade.apply(P, t))                      # idempotent

    def test_rules(self):
        P, t = fresh()
        ok = lambda *a: trade.check(P, t, *a)
        self.assertIsNone(ok(0, "Will", "bund", "Mainz"))
        self.assertIn("belongs to Will", ok(0, "Sam", "bund", "Mainz"))            # not his slot
        self.assertIn("no vacancy", ok(0, "Will", "nba", "Los Angeles Lakers"))    # didn't drop there
        self.assertIn("already belongs to Wayne", ok(0, "Will", "epl", "Liverpool"))
        self.assertIn("already belongs to Ben Callow", ok(0, "Will", "epl", "Manchester City"))
        self.assertIn("already belongs to Max", ok(0, "Will", "epl", "Brighton & Hove Albion"))
        self.assertIsNone(ok(0, "Will", "epl", "Aston Villa"))                     # may take his own drop back
        self.assertIn("name", ok(0, "Will", "epl", "  "))
        self.assertIn("name", ok(0, "Will", "epl", "x" * 61))
        self.assertIn("no such slot", ok(17, "Wayne", "motogp", "Alex Marquez"))
        t["locked"].append("epl")
        self.assertIn("locked", ok(0, "Will", "epl", "Leeds United"))
        t["closed"] = "2026-12-14"
        self.assertIn("closed", ok(0, "Will", "nhl", "Boston Bruins"))

    def test_what_is_open_from_the_first_minute(self):
        """Nobody has picked. A pick is open when no drafter ahead in the order still needs
        the same sport, and it goes into the latest slot where that holds."""
        P, t = fresh()
        slots = {d: {s: trade.slot_for(t, d, s) for s in trade.gaps(t, d)} for d in t["drops"]}
        self.assertEqual(slots, {
            "Will":    {"epl": 14, "bund": 0, "nhl": 0},     # EPL is his alone: last slot; first in line for the other two
            "Sam":     {"bund": None, "nfl": 1},             # Bundesliga waits on Will; first in line for the NFL
            "Dan":     {"ucl": 2},                           # first in line for the Champions League
            "Ben Cav": {"ucl": None, "nba": 3},              # waits on Dan; first in line for the NBA
            "Max":     {"v8": 4},
            "Yestin":  {"nfl": None, "nhl": None},           # waits on Sam, and on Will
            "Wayne":   {"nba": None, "motogp": 16, "nascar": 16, "tennisW": 16},
            "Mike":    {"bund": None, "nfl": None}})
        self.assertEqual(trade.waiting_on(t, 6, "nba"), "Ben Cav")
        self.assertEqual(trade.waiting_on(t, 5, "nhl"), "Will")
        self.assertIsNone(trade.waiting_on(t, 6, "motogp"))
        # the referee agrees, slot by slot
        self.assertIsNone(trade.check(P, t, 16, "Wayne", "motogp", "Alex Marquez"))
        self.assertIsNone(trade.check(P, t, 6, "Wayne", "motogp", "Alex Marquez"))    # an earlier slot of his is legal too
        self.assertIn("has to wait for Ben Cav", trade.check(P, t, 6, "Wayne", "nba", "Miami Heat"))
        self.assertIn("has to wait for Sam", trade.check(P, t, 5, "Yestin", "nfl", "Chicago Bears"))
        self.assertIsNone(trade.check(P, t, 1, "Sam", "nfl", "Chicago Bears"))
        self.assertIn("has to wait for Yestin", trade.check(P, t, 9, "Sam", "nfl", "Chicago Bears"))  # not from his later slot

    def test_out_of_turn_picks_keep_the_early_slots(self):
        P, t = fresh()
        live = {16: doc("Wayne", "motogp", "Alex Marquez"), 15: doc("Wayne", "nascar", "William Byron"),
                12: doc("Wayne", "tennisW", "Elina Svitolina"), 4: doc("Max", "v8", "Andre Heimgartner")}
        changed, problem = trade.sync(P, t, live)
        self.assertTrue(changed)
        self.assertIsNone(problem)
        self.assertEqual([p["i"] for p in t["picks"]], [16, 15, 12, 4])          # in the order they were made
        self.assertEqual(P["picks"]["Wayne"]["motogp"], "Alex Marquez")
        self.assertEqual(trade.gaps(t, "Wayne"), ["nba"])
        self.assertIsNone(trade.slot_for(t, "Wayne", "nba"))                     # still behind Ben Cav...
        # ...until Ben Cav takes his NBA team, or spends pick 4 on something else
        t2, P2 = copy.deepcopy(t), copy.deepcopy(P)
        trade.sync(P2, t2, {**live, 3: doc("Ben Cav", "nba", "Los Angeles Lakers")})
        self.assertEqual(trade.slot_for(t2, "Wayne", "nba"), 6)
        self.assertIn("already belongs to Ben Cav", trade.check(P2, t2, 6, "Wayne", "nba", "Lakers"))
        self.assertIsNone(trade.check(P2, t2, 6, "Wayne", "nba", "Miami Heat"))
        t3, P3 = copy.deepcopy(t), copy.deepcopy(P)
        trade.sync(P3, t3, {**live, 2: doc("Dan", "ucl", "Sporting CP"), 3: doc("Ben Cav", "ucl", "Como")})
        self.assertEqual(trade.slot_for(t3, "Wayne", "nba"), 6)                  # Ben Cav's next slot is 11, behind Wayne's 7
        self.assertIsNone(trade.check(P3, t3, 6, "Wayne", "nba", "Los Angeles Lakers"))
        self.assertIsNone(trade.slot_for(t3, "Ben Cav", "nba"))                  # and now he waits on Wayne

    def test_spending_an_early_slot_gives_up_the_place_in_line(self):
        P, t = fresh()
        trade.sync(P, t, {0: doc("Will", "nhl", "New Jersey Devils")})
        self.assertIsNone(trade.slot_for(t, "Will", "bund"))                     # Sam is now ahead of him there
        self.assertEqual(trade.waiting_on(t, 8, "bund"), "Sam")
        self.assertEqual(trade.slot_for(t, "Yestin", "nhl"), 11)                 # nobody ahead needs the NHL any more
        self.assertEqual(trade.slot_for(t, "Will", "epl"), 14)

    def test_dropped_team_can_be_picked_up_by_someone_else(self):
        P, t = fresh()
        live = {0: doc("Will", "bund", "Hoffenheim"),               # Mike's drop
                1: doc("Sam", "bund", "VfB Stuttgart"),             # Will's drop
                2: doc("Dan", "ucl", "Internazionale"),             # Ben Cav's drop, ESPN spelling
                3: doc("Ben Cav", "ucl", "Inter Milan")}            # ...which is now Dan's
        changed, problem = trade.sync(P, t, live)
        self.assertTrue(changed)
        self.assertEqual([p["i"] for p in t["picks"]], [0, 1, 2])
        self.assertEqual(problem["slot"], 3)
        self.assertIn("already belongs to Dan", problem["why"])
        self.assertEqual(P["picks"]["Will"]["bund"], "Hoffenheim")
        self.assertEqual(P["traded"]["bund"]["Will"], {"out": "VfB Stuttgart", "window": "2026-12"})
        self.assertIsNone(P["picks"]["Mike"]["bund"])               # Mike's slot is still open

    def test_a_knocked_back_pick_does_not_hold_up_the_rest(self):
        P, t = fresh()
        live = {6: doc("Wayne", "nba", "Los Angeles Lakers"),       # jumps Ben Cav: knocked back
                16: doc("Wayne", "motogp", "Alex Marquez"), 0: doc("Will", "nhl", "Boston Bruins")}
        _, problem = trade.sync(P, t, live)
        self.assertEqual((problem["slot"], problem["n"]), (6, "Wayne"))
        self.assertIn("has to wait for Ben Cav", problem["why"])
        self.assertEqual(sorted(p["i"] for p in t["picks"]), [0, 16])
        self.assertIsNone(P["picks"]["Wayne"]["nba"])

    def test_replay_follows_the_order_picks_were_made_not_slot_order(self):
        P, t = fresh()
        wayne = doc("Wayne", "nba", "Miami Heat")                   # made first, while Ben Cav still needed one
        cav = doc("Ben Cav", "nba", "Los Angeles Lakers")
        _, problem = trade.sync(P, t, {3: cav, 6: wayne})
        self.assertEqual(problem["slot"], 6)                        # it jumped the queue when it was made
        self.assertEqual([p["i"] for p in t["picks"]], [3])

    def test_full_window_then_close(self):
        P, t = fresh()
        names = iter(f"Team {i}" for i in range(40))
        live, made = {}, set()
        for i, n in enumerate(t["order"]):
            s = [g for g in T0["drops"][n] if (n, g) not in made][0]
            made.add((n, s))
            live[i] = doc(n, s, next(names))
        changed, problem = trade.sync(P, t, live)
        self.assertIsNone(problem)
        self.assertEqual(len(t["picks"]), 17)
        self.assertTrue(t["closed"])
        self.assertFalse(trade.is_open(t))
        self.assertTrue(all(P["picks"][d][s] for d in P["drafters"] for s in P["picks"][d]))
        self.assertEqual(trade.check(P, t, 16, "Wayne", "nba", "X"), "the trade window is closed")

    def test_window_fills_in_any_legal_order(self):
        """Everyone takes whatever is open to them, over and over: it always completes, and
        replaying the result in slot order is a legal one-at-a-time draft."""
        P, t = fresh()
        live, n = {}, 0
        while trade.is_open(t):
            moved = False
            for d in reversed(list(t["drops"])):                    # latest pickers first, to stress it
                for s in trade.gaps(t, d):
                    slot = trade.slot_for(t, d, s)
                    if slot is None:
                        continue
                    n += 1
                    live[slot] = doc(d, s, f"Pick {n}")
                    _, problem = trade.sync(P, t, live)
                    self.assertIsNone(problem)
                    moved = True
            self.assertTrue(moved, "nobody could pick but the window is still open")
        self.assertEqual(sorted(p["i"] for p in t["picks"]), list(range(17)))
        P2, t2 = fresh()
        for p in sorted(t["picks"], key=lambda p: p["i"]):          # one at a time, in posted order
            self.assertIsNone(trade.check(P2, t2, p["i"], p["n"], p["s"], p["k"]), p)
            t2["picks"].append(p)
            trade.apply(P2, t2)

    def test_undo_and_bad_reads(self):
        P, t = fresh()
        live = {0: doc("Will", "epl", "Leeds United"), 1: doc("Sam", "nfl", "Chicago Bears")}
        trade.sync(P, t, live)
        self.assertEqual(len(t["picks"]), 2)
        # an empty read with two picks on the books is treated as a bad read
        changed, _ = trade.sync(P, t, {})
        self.assertFalse(changed)
        self.assertEqual(len(t["picks"]), 2)
        # nothing new: nothing changes
        self.assertEqual(trade.sync(P, t, live), (False, None))
        # Sam's pick undone in the app: its document is gone, Will's remains
        changed, _ = trade.sync(P, t, {0: live[0]})
        self.assertTrue(changed)
        self.assertEqual(len(t["picks"]), 1)
        self.assertIsNone(P["picks"]["Sam"]["nfl"])
        self.assertEqual(P["picks"]["Will"]["epl"], "Leeds United")
        # the last pick on the books undone too
        changed, _ = trade.sync(P, t, {})
        self.assertTrue(changed)
        self.assertEqual(t["picks"], [])
        self.assertIsNone(P["picks"]["Will"]["epl"])

    def test_taking_your_own_drop_back_is_not_a_trade(self):
        P, t = fresh()
        trade.sync(P, t, {14: doc("Will", "epl", "Aston Villa")})
        self.assertEqual(P["picks"]["Will"]["epl"], "Aston Villa")
        self.assertNotIn("epl", P.get("traded", {}))

    def test_live_picks_reads_only_this_window(self):
        f = lambda **kw: {k: ({"timestampValue": v} if k == "t" else {"stringValue": v}) for k, v in kw.items()}
        pages = [{"documents": [
            {"name": "projects/x/databases/(default)/documents/meta/notify", "fields": f(t="2026-12-12T00:00:00Z")},
            {"name": "projects/x/databases/(default)/documents/meta/h2h", "fields": {}},
            {"name": "projects/x/databases/(default)/documents/meta/trade-2026-12-17", "createTime": "2026-12-12T05:01:00.5Z",
             "fields": f(n="Wayne", s="motogp", k=" Alex Marquez ", by="Mike", t="2026-12-12T05:01:00Z")},
            {"name": "projects/x/databases/(default)/documents/meta/trade-2026-12-01", "createTime": "2026-12-12T05:02:00Z",
             "fields": f(n="Will", s="epl", k="Leeds United", by="Will", t="2026-12-12T05:00:00Z")},
            {"name": "projects/x/databases/(default)/documents/meta/trade-2026-06-01", "fields": f(n="Dan", s="afl", k="Sydney", by="Dan", t="2026-06-01T00:00:00Z")},
            {"name": "projects/x/databases/(default)/documents/meta/trade-2026-12-xx", "fields": {}}],
            "nextPageToken": "abc"}, {}]
        with mock.patch("utc.notify.fs", side_effect=pages) as fs:
            live = trade.live_picks({"firebase": {}}, T0)
        self.assertEqual(sorted(live), [0, 16])
        self.assertEqual((live[16]["k"], live[16]["by"], live[16]["c"]), ("Alex Marquez", "Mike", "2026-12-12T05:01:00.5Z"))
        self.assertIn("pageToken=abc", fs.call_args_list[1].kwargs["extra"])
        self.assertLess(trade._made(live[16]), trade._made(live[0]))                # the server's stamp, not the phone's
        self.assertLess(trade._made({"c": "2026-12-12T05:01:00Z"}), trade._made({"c": "2026-12-12T05:01:00.000001Z"}))
        self.assertLess(trade._made({"c": "2026-12-12T05:01:00.9Z"}), trade._made({"c": "2026-12-12T05:01:01Z"}))


class Pool(unittest.TestCase):
    def test_pool(self):
        P, t = fresh()
        nba = {"San Antonio Spurs": 1, "Los Angeles Lakers": 3, "Denver Nuggets": 12, "Toronto Raptors": 20,
               "Miami Heat": 6, "Boston Celtics": 5}
        teams = {"nba": [(n, n.rsplit(" ", 1)[0]) for n in nba]}
        pool = trade.pool(P, t, {"nba": nba}, teams)
        self.assertEqual([r["k"] for r in pool["nba"]],
                         ["Los Angeles Lakers", "Miami Heat", "Denver Nuggets", "Toronto Raptors"])   # held teams gone
        self.assertEqual(pool["nba"][2], {"k": "Denver Nuggets", "r": 12, "by": "Wayne"})
        self.assertEqual(pool["nba"][3]["by"], "Ben Cav")
        # no feed: suggestions, then the dropped pick, none of them held
        self.assertEqual(pool["motogp"][0]["k"], "Alex Marquez")
        self.assertEqual(pool["motogp"][-1], {"k": "Marc Marquez", "r": None, "by": "Wayne"})
        held = set(trade.holders(P, "motogp").values())
        self.assertFalse(held & {r["k"] for r in pool["motogp"]})
        self.assertEqual(set(pool), {"epl", "bund", "nfl", "ucl", "nhl", "nba", "nascar", "v8", "motogp", "tennisW"})
        # no team list for a feed sport: at least the dropped teams are on offer
        self.assertEqual({r["k"] for r in pool["nfl"]}, {"Philadelphia Eagles", "Baltimore Ravens", "New England Patriots"})
        # a suggestion that somebody already holds is never offered
        t["pool"]["v8"].append("Brodie Kostecki")
        self.assertNotIn("Brodie Kostecki", [r["k"] for r in trade.pool(P, t)["v8"]])

    def test_pool_drops_a_team_once_it_is_picked(self):
        P, t = fresh()
        trade.sync(P, t, {0: doc("Will", "nhl", "Tampa Bay Lightning")})
        nhl = [r["k"] for r in trade.pool(P, t)["nhl"]]
        self.assertEqual(nhl, ["Buffalo Sabres"])


class Engine(unittest.TestCase):
    def build(self, P, t):
        tables = {"nba": {"San Antonio Spurs": 1, "Houston Rockets": 2, "Minnesota Timberwolves": 3, "Philadelphia 76ers": 4,
                          "Boston Celtics": 5, "Detroit Pistons": 6, "New York Knicks": 7, "Los Angeles Lakers": 8,
                          "Denver Nuggets": 9, "Oklahoma City Thunder": 10, "Cleveland Cavaliers": 11, "Toronto Raptors": 12}}
        files = {"data/picks.json": P, "data/overrides.json": {}, "data/trade.json": t}
        order = lambda sport, feed, O: (tables.get(sport, {}), [], "override" if sport in tables else "awaiting feed")
        with mock.patch.object(engine, "load", side_effect=lambda p: files[p]), \
             mock.patch.object(engine, "comp_order", side_effect=order):
            out = {}
            return engine.build(tables_out=out), out

    def test_vacant_slot_scores_nothing(self):
        P, t = fresh()
        S, tables = self.build(P, t)
        rows = {r["drafter"]: r for r in S["sports"]["nba"]["rows"]}
        self.assertEqual(rows["Wayne"], {"drafter": "Wayne", "pick": "Vacant", "rank": None, "points": None,
                                         "bonus": 0, "drafted": 8, "vacant": True, "was": "Denver Nuggets"})
        self.assertEqual(rows["Mike"]["points"], 11)                     # Spurs
        self.assertEqual(rows["Dan"]["points"], 4)                       # Thunder: 8th of the nine still held
        self.assertEqual(S["sports"]["nba"]["rows"][-1]["points"], None)  # vacancies sort last
        self.assertIn("nba", tables)
        self.assertEqual(len(S["ladder"]), 11)

    def test_replacement_scores_and_remembers_what_it_replaced(self):
        P, t = fresh()
        live = {i: doc(n, s, k) for i, n, s, k in [
            (14, "Will", "epl", "Leeds United"), (1, "Sam", "nfl", "Chicago Bears"), (2, "Dan", "ucl", "Sporting CP"),
            (3, "Ben Cav", "nba", "Los Angeles Lakers"), (4, "Max", "v8", "Andre Heimgartner"),
            (6, "Wayne", "nba", "Denver Nuggets")]}
        _, problem = trade.sync(P, t, live)
        self.assertIsNone(problem)
        S, _ = self.build(P, t)
        rows = {r["drafter"]: r for r in S["sports"]["nba"]["rows"]}
        self.assertEqual((rows["Ben Cav"]["pick"], rows["Ben Cav"]["was"], rows["Ben Cav"]["points"]),
                         ("Los Angeles Lakers", "Toronto Raptors", 4))
        self.assertEqual(rows["Wayne"]["pick"], "Denver Nuggets")       # took his own drop back
        self.assertNotIn("was", rows["Wayne"])
        self.assertNotIn("vacant", rows["Wayne"])


if __name__ == "__main__":
    unittest.main()
