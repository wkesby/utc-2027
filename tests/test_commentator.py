"""The Commentator calls head-to-heads only; losses to undrafted teams still go on the
demerit ledger but get no post. No network — the wall and the clock are faked."""
import datetime, json, os, tempfile, unittest
from unittest import mock

from utc import trashtalk as tt

NOW = datetime.datetime(2026, 12, 12, 6, 0, tzinfo=datetime.timezone.utc)


def game(i, h, hd, a, ad, hs, as_, d="2026-12-12T01:00Z", st="post"):
    g = {"d": d, "h": h, "a": a, "i": i, "st": st, "hs": str(hs), "as": str(as_)}
    if hd: g["hd"] = hd
    if ad: g["ad"] = ad
    return g


FX = {"sports": {
    "nba": {"name": "NBA", "games": [
        game("1", "San Antonio Spurs", "Mike", "Oklahoma City Thunder", "Dan", 120, 101),      # h2h, home win
        game("2", "Boston Celtics", "DT", "Sacramento Kings", None, 99, 104),                 # loss to undrafted
        game("3", "Utah Jazz", None, "Detroit Pistons", "Will", 90, 110),                     # beat an undrafted side
        game("4", "New York Knicks", "Max", "Houston Rockets", "Sam", 0, 0, st="pre"),        # not played yet
        game("5", "Houston Rockets", "Sam", "Philadelphia 76ers", "Yestin", 98, 111,
             d="2026-12-08T01:00Z")]},                                                       # h2h, away win, days old
    "epl": {"name": "EPL (Premier League)", "games": [
        game("6", "Brentford", "Dan", "Manchester City", "Ben Callow", 1, 1)]},               # h2h draw
}}
LADDER = {"ladder": [{"drafter": d, "pos": i + 1} for i, d in enumerate(
    ["Mike", "Wayne", "Ben Cav", "Yestin", "Max", "Dan", "Sam", "DT", "Ben Callow", "Will", "Paps"])]}


class Detect(unittest.TestCase):
    def test_heads_are_only_games_between_two_drafters(self):
        h = tt.heads(FX)
        self.assertEqual([g["id"] for g in h], ["5", "1", "6"])
        g = h[1]
        self.assertEqual((g["winner"]["drafter"], g["loser"]["drafter"], g["competition"]), ("Mike", "Dan", "NBA"))
        self.assertEqual((h[0]["winner"]["drafter"], h[0]["winner"]["score"]), ("Yestin", "111"))
        self.assertNotIn("winner", h[2])                                   # the draw
        self.assertEqual(h[2]["competition"], "EPL")

    def test_demerits_still_found(self):
        self.assertEqual([(b["id"], b["drafter"]) for b in tt.beats(FX)], [("2", "DT")])

    def test_tally_and_context(self):
        led = {"games": [
            {"i": "a", "h": "Mike", "a": "Dan", "hs": "3", "as": "1"}, {"i": "b", "h": "Dan", "a": "Mike", "hs": "2", "as": "0"},
            {"i": "c", "h": "Dan", "a": "Mike", "hs": "1", "as": "1"}, {"i": "d", "h": "Mike", "a": "Sam", "hs": "9", "as": "0"},
            {"i": "1", "h": "Mike", "a": "Dan", "hs": "120", "as": "101"}]}
        self.assertEqual(tt.tally(led, "Mike", "Dan"), (2, 1, 1))
        self.assertEqual(tt.tally(led, "Dan", "Mike"), (1, 2, 1))
        ctx = tt.context(tt.heads(FX)[1], led, LADDER)
        self.assertEqual(ctx, {"season_head_to_head": {"Mike": 2, "Dan": 1, "draws": 1},
                               "ladder_position": {"Mike": 1, "Dan": 6, "of": 11}})

    def test_lines(self):
        h = tt.heads(FX)
        win = tt.call(h[1], {"season_head_to_head": {"Mike": 2, "Dan": 1, "draws": 0}})
        for word in ("Mike", "Dan", "120", "101"):
            self.assertIn(word, win)
        self.assertIn("2-1 to Mike over Dan this season", win)
        self.assertNotIn("this season", tt.call(h[1], {"season_head_to_head": {"Mike": 1, "Dan": 0, "draws": 0}}))
        draw = tt.call(h[2], {})
        self.assertTrue("Dan" in draw and "Ben Callow" in draw and "1" in draw)
        self.assertLessEqual(len(win), 400)
        self.assertNotIn("undrafted", (win + draw).lower())
        facts = tt._facts(h[1], {"ladder_position": {"Mike": 1, "Dan": 6, "of": 11}})
        self.assertEqual(facts["result"], "win")
        self.assertEqual(facts["loser"], {"drafter": "Dan", "team": "Oklahoma City Thunder", "score": "101"})
        self.assertEqual(tt._facts(h[2], {})["result"], "draw")
        # every call gets an angle (the same one for the same game) and is told what it said lately
        self.assertIn(facts["angle"], tt.ANGLES)
        self.assertEqual(facts["angle"], tt._facts(h[1], {})["angle"])
        self.assertEqual(tt._facts(h[1], {"recent_lines": ["old line"]})["recent_lines"], ["old line"])

    def test_persona(self):
        for word in ("fuck", "Sarcasm", "recent_lines", "angle", "dead and banned", "demerits", "no slurs"):
            self.assertIn(word, tt.SYSTEM)
        self.assertNotIn(" PG", tt.SYSTEM)
        h = tt.heads(FX)
        lines = set()
        for i in range(200):
            import random
            lines.add(tt._template(h[1], {}, random.Random(i)))
            lines.add(tt._template(h[2], {}, random.Random(i)))
        self.assertEqual(len(lines), len(tt.WIN_LINES) + len(tt.DRAW_LINES))
        for line in lines:
            self.assertRegex(line.lower(), r"fuck|shit|bastard|wanker|dickhead|tosser|knob|piss off")
            self.assertNotRegex(line.lower(), r"undrafted|nobody|eleven|demerit|\{")

    def test_points_gap_is_ammunition(self):
        S = {"ladder": [{"drafter": "Mike", "pos": 1, "total": 59}, {"drafter": "Dan", "pos": 3, "total": 49}]}
        self.assertEqual(tt.context(tt.heads(FX)[1], {"games": []}, S)["ladder_points"], {"Mike": 59, "Dan": 49})

    def test_recent_lines_come_off_the_wall(self):
        doc = lambda n, x: {"document": {"fields": {"n": {"stringValue": n}, "x": {"stringValue": x}}}}
        wall = [doc("The Commentator", "newest"), doc("Dan", "get stuffed"), doc("Trade Desk", "a pick"),
                doc("The Commentator", "older"), {"readTime": "x"}]
        with mock.patch.object(tt, "fs", return_value=wall):
            self.assertEqual(tt.recent_lines({}), ["newest", "older"])
        with mock.patch.object(tt, "fs", side_effect=OSError):
            self.assertEqual(tt.recent_lines({}), [])


class Comeback(unittest.TestCase):
    def test_dossier_and_recent_lines(self):
        from utc import comeback as cb
        with tempfile.TemporaryDirectory() as d:
            old = os.getcwd()
            os.chdir(d)
            try:
                os.mkdir("docs")
                with open("docs/standings.json", "w") as f:
                    json.dump({"ladder": [{"drafter": "Dan", "pos": 3, "total": 49}, {"drafter": "Mike", "pos": 1, "total": 59}]}, f)
                with open("docs/demerits.json", "w") as f:
                    json.dump({"losses": [{"i": "2", "dr": "Dan"}]}, f)
                self.assertEqual(cb.dossier("Dan"), {"ladder_position": "3 of 2", "points": 49})   # no demerits in the ammo
            finally:
                os.chdir(old)
        t = lambda m: f"2026-12-12T0{m}:00:00Z"
        msgs = [{"id": "c1", "n": cb.NAME, "x": "first call", "re": "Dan", "p": "", "t": t(1)},
                {"id": "r1", "n": "Dan", "x": "get stuffed", "re": "", "p": "c1", "t": t(2)},
                {"id": "c0", "n": cb.NAME, "x": "an older call", "re": "", "p": "", "t": t(0)}]
        item = cb.pending(msgs, now=NOW)[0]
        self.assertEqual((item["msg"]["id"], item["level"]), ("r1", 1))
        self.assertEqual(item["recent"], ["first call", "an older call"])
        for level, lines in cb.TEMPLATES.items():
            for line in lines:
                self.assertNotRegex(line.lower(), r"demerit|undrafted")


class Run(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.old = os.getcwd()
        os.chdir(self.dir.name)
        os.mkdir("docs")
        json.dump(FX, open("docs/fixtures.json", "w"))
        json.dump(LADDER, open("docs/standings.json", "w"))
        json.dump({"done": ["old-1"]}, open("docs/trashtalk.json", "w"))
        json.dump({"losses": []}, open("docs/demerits.json", "w"))
        self.posts = []

    def tearDown(self):
        os.chdir(self.old)
        self.dir.cleanup()

    def run_once(self, patrol=()):
        def fs(c, path, method="GET", body=None, extra=""):
            if path == "/messages":
                self.posts.append(body["fields"])
                return {}
            if path == "/meta/h2h":
                return {"fields": {"done": {"arrayValue": {"values": [{"stringValue": i} for i in patrol]}}}}
            return []                                    # no /demerits from the patrol
        clock = mock.Mock(wraps=datetime.datetime)
        clock.now.return_value = NOW
        with mock.patch.object(tt, "fs", side_effect=fs), mock.patch.object(tt, "config", return_value={"firebase": {}}), \
             mock.patch.object(tt.datetime, "datetime", clock), mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}), \
             mock.patch("builtins.print"):
            tt.main()

    def test_first_run_calls_nothing(self):
        self.run_once()
        self.assertEqual(self.posts, [])
        seen = json.load(open("docs/trashtalk.json"))
        self.assertEqual(seen, {"done": ["old-1"], "h2h": ["5", "1", "6"]})
        self.assertEqual(len(json.load(open("docs/h2h.json"))["games"]), 3)        # the tally starts counting at once
        self.assertEqual([l["i"] for l in json.load(open("docs/demerits.json"))["losses"]], ["2"])   # ledger unchanged

    def test_new_results_are_called_once(self):
        json.dump({"done": ["old-1"], "h2h": []}, open("docs/trashtalk.json", "w"))
        self.run_once()
        # the win is aimed at the loser, the draw at nobody, the four-day-old game is skipped,
        # and the loss to an undrafted side gets no post at all
        self.assertEqual(len(self.posts), 2)
        win, draw = self.posts
        self.assertEqual((win["n"]["stringValue"], win["re"]["stringValue"]), ("The Commentator", "Dan"))
        self.assertIn("Mike", win["x"]["stringValue"])
        self.assertNotIn("re", draw)
        self.assertFalse(any("Celtics" in p["x"]["stringValue"] or "Kings" in p["x"]["stringValue"] for p in self.posts))
        self.assertEqual(sorted(json.load(open("docs/trashtalk.json"))["h2h"]), ["1", "5", "6"])
        self.assertEqual([l["dr"] for l in json.load(open("docs/demerits.json"))["losses"]], ["DT"])
        self.run_once()
        self.assertEqual(len(self.posts), 2)                                         # nothing twice

    def test_patrol_already_called_it(self):
        json.dump({"done": [], "h2h": []}, open("docs/trashtalk.json", "w"))
        self.run_once(patrol=["1"])
        self.assertEqual(len(self.posts), 1)
        self.assertNotIn("re", self.posts[0])                                        # only the draw was left

    def test_three_a_run(self):
        fx = {"sports": {"nba": {"name": "NBA", "games": [
            game(str(i), "San Antonio Spurs", "Mike", "Oklahoma City Thunder", "Dan", 100 + i, 90) for i in range(5)]}}}
        json.dump(fx, open("docs/fixtures.json", "w"))
        json.dump({"h2h": []}, open("docs/trashtalk.json", "w"))
        self.run_once()
        self.assertEqual(len(self.posts), 3)
        self.run_once()
        self.assertEqual(len(self.posts), 5)


if __name__ == "__main__":
    unittest.main()
