"""College football ordering: playoff depth > seed, then AP, then others receiving votes,
then record. Feeds are faked — nothing here touches the network."""
import unittest
from unittest import mock

from feeds import espn

TEAMS = {  # id: (display name, location, W-L)
    "61": ("Georgia Bulldogs", "Georgia", "12-1"), "254": ("Utah Utes", "Utah", "13-0"),
    "87": ("Notre Dame Fighting Irish", "Notre Dame", "11-1"), "154": ("Wake Forest Demon Deacons", "Wake Forest", "12-1"),
    "251": ("Texas Longhorns", "Texas", "10-3"), "2633": ("Tennessee Volunteers", "Tennessee", "10-2"),
    "2390": ("Miami Hurricanes", "Miami", "11-2"), "252": ("BYU Cougars", "BYU", "10-2"),
    "84": ("Indiana Hoosiers", "Indiana", "11-2"), "2641": ("Texas Tech Red Raiders", "Texas Tech", "11-2"),
    "2294": ("Iowa Hawkeyes", "Iowa", "10-2"), "68": ("Boise State Broncos", "Boise State", "11-2"),
    "30": ("USC Trojans", "USC", "9-3"), "333": ("Alabama Crimson Tide", "Alabama", "9-3"),
    "201": ("Oklahoma Sooners", "Oklahoma", "8-4"), "2483": ("Oregon Ducks", "Oregon", "8-4"),
    "194": ("Ohio State Buckeyes", "Ohio State", "8-4"), "96": ("Kentucky Wildcats", "Kentucky", "8-4"),
    "99": ("LSU Tigers", "LSU", "7-5"), "245": ("Texas A&M Aggies", "Texas A&M", "5-7"),
    "2": ("Auburn Tigers", "Auburn", "8-4"),
}
SEEDS = ["61", "254", "87", "154", "251", "2633", "2390", "252", "84", "2641", "2294", "68"]
CFP = SEEDS[:11] + ["30", "333", "201"]            # Boise State is seeded 12 from outside the top 14
AP = SEEDS[:11] + ["333", "30", "201", "2483", "68", "194", "2"]


def team(tid):
    name, loc, _ = TEAMS[tid]
    return {"id": tid, "displayName": name, "location": loc}


def rank(tid, cur, **extra):
    return {"current": cur, "team": team(tid), **extra}


def rankings(seeded=True, committee=True):
    out = []
    if committee:
        # as ESPN serves it: a seed on the playoff teams the committee ranks, nothing for
        # Boise State (unranked by the committee), and firstRoundBye false across the board
        ranks = [rank(t, i + 1, **({"seed": SEEDS.index(t) + 1, "firstRoundBye": False}
                                   if seeded and t in SEEDS else {})) for i, t in enumerate(CFP)]
        out.append({"name": "Playoff Committee Rankings", "shortName": "CFP Rankings", "type": "cfp", "ranks": ranks})
    if seeded:
        out.append({"name": "College Football Playoff Seedings", "shortName": "CFP Seedings", "type": "tournament",
                    "ranks": [rank(t, i + 1, firstRoundBye=False) for i, t in enumerate(SEEDS)]})
    out.append({"name": "AP Top 25", "shortName": "AP Poll", "type": "ap",
                "ranks": [rank(t, i + 1) for i, t in enumerate(AP)],
                "others": [{"current": 0, "points": 117.0, "team": team("96")}]})
    out.append({"name": "AFCA Coaches Poll", "type": "usa", "ranks": [rank("245", 1)]})
    return {"rankings": out}


def standings_payload():
    entries = []
    for tid, (name, loc, rec) in TEAMS.items():
        w, l = (int(x) for x in rec.split("-"))
        entries.append({"team": team(tid), "stats": [
            {"name": "overall", "displayValue": rec}, {"name": "wins", "value": w},
            {"name": "losses", "value": l}, {"name": "gamesPlayed", "value": w + l},
            {"name": "playoffSeed", "value": 3}]})
    return {"season": {"year": 2026}, "children": [{"standings": {"entries": entries}}]}


def game(rnd, winner, loser, done=True, where="event"):
    label = {1: "College Football Playoff First Round Game",
             2: "College Football Playoff Quarterfinal at the Rose Bowl Game",
             3: "College Football Playoff Semifinal at the Fiesta Bowl",
             4: "College Football Playoff National Championship"}[rnd]
    notes = [{"type": "event", "headline": label}]
    comp = {"status": {"type": {"completed": done}},
            "competitors": [{"team": team(winner), "winner": done, "score": "31"},
                            {"team": team(loser), "winner": False, "score": "17"}]}
    ev = {"id": f"{rnd}-{winner}-{loser}", "competitions": [comp]}
    (ev if where == "event" else comp)["notes"] = notes
    return ev


class College(unittest.TestCase):
    def table(self, events=(), **kw):
        def fake(url):
            if "/rankings" in url:
                return rankings(**kw)
            if "/standings" in url:
                return standings_payload()
            if "/scoreboard" in url:
                return {"events": list(events) + [{"id": "bowl", "notes": [{"headline": "Gasparilla Bowl"}],
                        "competitions": [{"status": {"type": {"completed": True}}, "competitors": [
                            {"team": team("99"), "winner": True}, {"team": team("2"), "winner": False}]}]}]}
            if "/powerindex" in url:
                return {"teams": []}
            raise AssertionError(url)
        with mock.patch.object(espn, "_get", side_effect=fake):
            return espn.standings("football/college-football@2026")

    def order(self, t):
        names = [n for n in t if n in {v[0] for v in TEAMS.values()}]
        return sorted(names, key=lambda n: t[n])

    def test_field_set_orders_by_seed_then_ap(self):
        t = self.table()
        o = self.order(t)
        self.assertEqual(o[:12], [TEAMS[i][0] for i in SEEDS])
        # Boise State is in the field as the 12 seed although the committee didn't rank it
        self.assertEqual(t["Boise State Broncos"], 12)
        # outside the field it is the AP order (Alabama ahead of USC there), not the committee's
        self.assertEqual(o[12:17], ["Alabama Crimson Tide", "USC Trojans", "Oklahoma Sooners",
                                    "Oregon Ducks", "Ohio State Buckeyes"])
        # then AP others receiving votes, then record
        self.assertLess(t["Auburn Tigers"], t["Kentucky Wildcats"])
        self.assertLess(t["Kentucky Wildcats"], t["LSU Tigers"])
        self.assertLess(t["LSU Tigers"], t["Texas A&M Aggies"])
        # the draft-board names still resolve, and Texas is not Texas A&M or Texas Tech
        self.assertEqual(t["Texas"], 5)
        self.assertEqual(t["Texas A&M"], t["Texas A&M Aggies"])
        self.assertEqual(t["Georgia"], 1)

    def test_depth_beats_seed(self):
        # first round: 12 beats 5, 11 beats 6; quarter-final: 12 beats 4
        ev = [game(1, "68", "251"), game(1, "2294", "2633", where="comp"), game(1, "2390", "2641"),
              game(1, "252", "84"), game(2, "68", "154"), game(2, "61", "252", done=False)]
        t = self.table(ev)
        o = self.order(t)
        # Boise State has reached the semi-final: clear of everyone still in or out at the quarters
        self.assertEqual(o[0], "Boise State Broncos")
        # quarter-final teams (alive or beaten there) in seed order
        self.assertEqual(o[1:8], [TEAMS[i][0] for i in ["61", "254", "87", "154", "2390", "252", "2294"]])
        # first-round losers in seed order: Texas (5), Tennessee (6), Indiana (9), Texas Tech (10)
        self.assertEqual(o[8:12], [TEAMS[i][0] for i in ["251", "2633", "84", "2641"]])
        self.assertEqual(o[12], "Alabama Crimson Tide")

    def test_champion_and_runner_up(self):
        ev = [game(1, "251", "68"), game(1, "2633", "2294"), game(1, "2390", "2641"), game(1, "252", "84"),
              game(2, "61", "252"), game(2, "254", "2390"), game(2, "87", "2633"), game(2, "251", "154"),
              game(3, "61", "251"), game(3, "87", "254"), game(4, "87", "61")]
        o = self.order(self.table(ev))
        self.assertEqual(o[:4], [TEAMS[i][0] for i in ["87", "61", "254", "251"]])   # semi losers by seed

    def test_byes_follow_the_field_size(self):
        for size, top in ((12, 4), (16, 0), (14, 2), (8, 0)):
            seeds = {str(i): i for i in range(1, size + 1)}
            with mock.patch.object(espn, "_postseason_events", return_value=[]):
                r = espn.playoff_reached("football/college-football", "2026", seeds)
            self.assertEqual(sum(1 for v in r.values() if v == 2), top, size)

    def test_committee_ranking_leads_before_the_field_is_set(self):
        t = self.table(seeded=False)
        o = self.order(t)
        self.assertEqual(o[:14], [TEAMS[i][0] for i in CFP])      # USC ahead of Alabama, as the committee has it
        self.assertEqual(o[14:17], ["Oregon Ducks", "Boise State Broncos", "Ohio State Buckeyes"])   # then AP

    def test_ap_alone_before_the_committee_ranks(self):
        o = self.order(self.table(seeded=False, committee=False))
        self.assertEqual(o[:18], [TEAMS[i][0] for i in AP])

    def test_no_polls_falls_back(self):
        def fake(url):
            if "/standings" in url:
                return standings_payload()
            raise OSError("down")
        with mock.patch.object(espn, "_get", side_effect=fake):
            t = espn.standings("football/college-football@2026")
        self.assertTrue(t)                                   # generic win% ordering still comes back
        self.assertEqual(t["Utah Utes"], 1)

    def test_results_unreadable_keeps_seed_order(self):
        def fake(url):
            if "/rankings" in url:
                return rankings()
            if "/standings" in url:
                return standings_payload()
            raise OSError("down")
        with mock.patch.object(espn, "_get", side_effect=fake), \
             mock.patch.object(espn.datetime, "date", wraps=espn.datetime.date) as d:
            d.today.return_value = espn.datetime.date(2026, 12, 20)
            t = espn.standings("football/college-football@2026")
        self.assertEqual(self.order(t)[:12], [TEAMS[i][0] for i in SEEDS])


if __name__ == "__main__":
    unittest.main()
