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


def doc(n, s, k):
    return {"n": n, "s": s, "k": k, "by": n, "t": "2026-12-12T05:00:00Z"}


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
        self.assertIsNone(ok(0, "Will", "epl", "Leeds United"))
        self.assertIn("belongs to Will", ok(0, "Sam", "bund", "Mainz"))            # not his turn
        self.assertIn("in order", ok(1, "Sam", "bund", "Mainz"))                   # slot skipped
        self.assertIn("no vacancy", ok(0, "Will", "nba", "Los Angeles Lakers"))    # didn't drop there
        self.assertIn("already belongs to Wayne", ok(0, "Will", "epl", "Liverpool"))
        self.assertIn("already belongs to Ben Callow", ok(0, "Will", "epl", "Manchester City"))
        self.assertIn("already belongs to Max", ok(0, "Will", "epl", "Brighton & Hove Albion"))
        self.assertIsNone(ok(0, "Will", "epl", "Aston Villa"))                     # may take his own drop back
        self.assertIn("name", ok(0, "Will", "epl", "  "))
        self.assertIn("name", ok(0, "Will", "epl", "x" * 61))
        t["locked"].append("epl")
        self.assertIn("locked", ok(0, "Will", "epl", "Leeds United"))
        t["closed"] = "2026-12-14"
        self.assertIn("closed", ok(0, "Will", "nhl", "Boston Bruins"))

    def test_dropped_team_can_be_picked_up_by_someone_else(self):
        P, t = fresh()
        live = {0: doc("Will", "bund", "Hoffenheim"),               # Mike's drop
                1: doc("Sam", "bund", "VfB Stuttgart"),             # Will's drop
                2: doc("Dan", "ucl", "Internazionale"),             # Ben Cav's drop, ESPN spelling
                3: doc("Ben Cav", "ucl", "Inter Milan")}            # ...which is now Dan's
        changed, problem = trade.sync(P, t, live)
        self.assertTrue(changed)
        self.assertEqual(len(t["picks"]), 3)
        self.assertEqual(problem["slot"], 3)
        self.assertIn("already belongs to Dan", problem["why"])
        self.assertEqual(P["picks"]["Will"]["bund"], "Hoffenheim")
        self.assertEqual(P["traded"]["bund"]["Will"], {"out": "VfB Stuttgart", "window": "2026-12"})
        self.assertIsNone(P["picks"]["Mike"]["bund"])               # Mike's slot is still open

    def test_full_window_then_close(self):
        P, t = fresh()
        names = iter(f"Team {i}" for i in range(40))
        live, made = {}, {}
        for i, n in enumerate(t["order"]):
            s = [g for g in T0["drops"][n] if (n, g) not in made][0]
            made[(n, s)] = True
            live[i] = doc(n, s, next(names))
        changed, problem = trade.sync(P, t, live)
        self.assertIsNone(problem)
        self.assertEqual(len(t["picks"]), 17)
        self.assertTrue(t["closed"])
        self.assertFalse(trade.is_open(t))
        self.assertTrue(all(P["picks"][d][s] for d in P["drafters"] for s in P["picks"][d]))
        # nothing moves once closed, even if a document disappears
        self.assertEqual(trade.check(P, t, 17, "Wayne", "nba", "X"), "the trade window is closed")

    def test_undo_and_bad_reads(self):
        P, t = fresh()
        live = {0: doc("Will", "epl", "Leeds United"), 1: doc("Sam", "nfl", "Chicago Bears")}
        trade.sync(P, t, live)
        self.assertEqual(len(t["picks"]), 2)
        # an empty read with two picks on the books is treated as a bad read
        changed, _ = trade.sync(P, t, {})
        self.assertFalse(changed)
        self.assertEqual(len(t["picks"]), 2)
        # Sam's pick undone in the app: its document is gone, Will's remains
        changed, _ = trade.sync(P, t, {0: live[0]})
        self.assertTrue(changed)
        self.assertEqual(len(t["picks"]), 1)
        self.assertIsNone(P["picks"]["Sam"]["nfl"])
        self.assertEqual(P["picks"]["Will"]["epl"], "Leeds United")
        # and re-made differently
        trade.sync(P, t, {0: live[0], 1: doc("Sam", "bund", "Mainz")})
        self.assertEqual(P["picks"]["Sam"]["bund"], "Mainz")
        self.assertEqual(trade.gaps(t, "Sam"), ["nfl"])

    def test_taking_your_own_drop_back_is_not_a_trade(self):
        P, t = fresh()
        trade.sync(P, t, {0: doc("Will", "epl", "Aston Villa")})
        self.assertEqual(P["picks"]["Will"]["epl"], "Aston Villa")
        self.assertNotIn("epl", P.get("traded", {}))

    def test_live_picks_reads_only_this_window(self):
        f = lambda **kw: {k: ({"timestampValue": v} if k == "t" else {"stringValue": v}) for k, v in kw.items()}
        pages = [{"documents": [
            {"name": "projects/x/databases/(default)/documents/meta/notify", "fields": f(t="2026-12-12T00:00:00Z")},
            {"name": "projects/x/databases/(default)/documents/meta/trade-2026-12-02", "fields": f(n="Sam", s="nfl", k=" Chicago Bears ", by="Mike", t="2026-12-12T05:01:00Z")},
            {"name": "projects/x/databases/(default)/documents/meta/trade-2026-12-01", "fields": f(n="Will", s="epl", k="Leeds United", by="Will", t="2026-12-12T05:00:00Z")},
            {"name": "projects/x/databases/(default)/documents/meta/trade-2026-06-01", "fields": f(n="Dan", s="afl", k="Sydney", by="Dan", t="2026-06-01T00:00:00Z")},
            {"name": "projects/x/databases/(default)/documents/meta/trade-2026-12-xx", "fields": {}}],
            "nextPageToken": "abc"}, {}]
        with mock.patch("utc.notify.fs", side_effect=pages) as fs:
            live = trade.live_picks({"firebase": {}}, T0)
        self.assertEqual(sorted(live), [0, 1])
        self.assertEqual(live[1]["k"], "Chicago Bears")
        self.assertEqual(live[1]["by"], "Mike")
        self.assertIn("pageToken=abc", fs.call_args_list[1].kwargs["extra"])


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
        live = {i: doc(n, {"Will": "epl", "Sam": "bund", "Dan": "ucl", "Ben Cav": "nba", "Max": "v8", "Yestin": "nfl",
                           "Wayne": "nba"}[n], k)
                for i, (n, k) in enumerate([("Will", "Leeds United"), ("Sam", "Mainz"), ("Dan", "Sporting CP"),
                                            ("Ben Cav", "Los Angeles Lakers"), ("Max", "Andre Heimgartner"),
                                            ("Yestin", "Chicago Bears"), ("Wayne", "Denver Nuggets")])}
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
