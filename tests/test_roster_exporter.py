"""測試球隊陣容純文字 (.txt) 輸出引擎。"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from core.classifier import classify_player
from core.models import (
    BatterStats,
    LeagueContext,
    PitcherStats,
    PitchSlot,
    Player,
    PlayerCategory,
)
from core.roster_exporter import (
    POSITION_GROUP_ORDER,
    export_team_roster_text,
    group_players_by_position,
    write_roster_txt,
)
from data_source.memory_loader import generate_sample_players


def _make_pitcher(
    name: str,
    *,
    team_id: int = 1,
    is_first_team: bool = True,
    assigned_role: str = "SP",
    star: int = 410,
    velocity: int = 154,
    stamina: int = 78,
    recovery: int = 62,
    salary: int = 18000,
    is_foreign: bool = False,
) -> Player:
    p = Player(
        name=name,
        team_id=team_id,
        main_position="P",
        is_first_team=is_first_team,
        is_foreign=is_foreign,
        birth_year=1999,
        throws_left=False,
        bats_left=False,
        velocity=velocity,
        stamina=stamina,
        recovery=recovery,
        pitch_slots=[
            PitchSlot(pitch_id=0, power=56, control=5),
            PitchSlot(pitch_id=4, power=45, control=4),
            PitchSlot(pitch_id=12, power=52, control=6),
        ],
        contact_r=22,
        contact_l=20,
        power=25,
        speed=48,
        arm=72,
        throwing=60,
        catching=55,
        catcher_lead="G",
        fielding={"C": 0, "1B": 0, "2B": 0, "3B": 0, "SS": 0, "LF": 0, "CF": 0, "RF": 0},
        actual_star=star,
        salary=salary,
        growth_ceilings=[82, 80, 84],
        red_traits=["hr_prone"],
        blue_traits=["奪三振"],
        assigned_role=assigned_role,
        pitcher_aptitude={"SP": "◎", "MR": "○", "CL": "-"},
        pitcher_stats=PitcherStats(
            games=22,
            games_started=22,
            outs=420,
            wins=11,
            losses=5,
            so=148,
            bb=34,
            hr=9,
            hits=110,
            er=35,
            bf=550,
        ),
    )
    classify_player(p)
    return p


def _make_batter(
    name: str,
    *,
    main_position: str = "SS",
    team_id: int = 1,
    is_first_team: bool = True,
    star: int = 385,
    salary: int = 12000,
) -> Player:
    p = Player(
        name=name,
        team_id=team_id,
        main_position=main_position,
        is_first_team=is_first_team,
        birth_year=2001,
        throws_left=False,
        bats_left=True,
        contact_r=76,
        contact_l=71,
        power=68,
        speed=82,
        arm=74,
        throwing=70,
        catching=69,
        catcher_lead="D" if main_position == "C" else "F",
        fielding={
            "C": 78 if main_position == "C" else 0,
            "1B": 40,
            "2B": 65,
            "3B": 52,
            "SS": 81 if main_position == "SS" else 30,
            "LF": 0,
            "CF": 0,
            "RF": 0,
        },
        actual_star=star,
        salary=salary,
        growth_ceilings=[86, 84],
        red_traits=["strikeout"],
        batter_stats=BatterStats(
            games=110,
            pa=460,
            bb=48,
            hr=14,
            hbp=4,
            rbi=58,
            so=72,
            singles=88,
            doubles=24,
            triples=4,
            sb=19,
        ),
    )
    classify_player(p)
    return p


class TestRosterExporter(unittest.TestCase):
    def test_group_players_by_position_order_and_squad_sorting(self) -> None:
        sp_farm = _make_pitcher("二軍先發", is_first_team=False, assigned_role="SP", star=310)
        sp_ace = _make_pitcher("王牌先發", is_first_team=True, assigned_role="SP", star=450)
        cl_ace = _make_pitcher(
            "守護神",
            is_first_team=True,
            assigned_role="CL",
            star=420,
            stamina=45,
            recovery=78,
        )
        ss_farm = _make_batter("潛力游擊", main_position="SS", is_first_team=False, star=290)
        ss_main = _make_batter("主力游擊", main_position="SS", is_first_team=True, star=395)
        catcher = _make_batter("主戰捕手", main_position="C", is_first_team=True, star=360)

        groups = group_players_by_position([sp_farm, sp_ace, cl_ace, ss_farm, ss_main, catcher])
        self.assertEqual(tuple(groups.keys()), POSITION_GROUP_ORDER)
        self.assertEqual([p.name for p in groups["SP"]], ["王牌先發", "二軍先發"])
        self.assertEqual([p.name for p in groups["CL"]], ["守護神"])
        self.assertEqual([p.name for p in groups["SS"]], ["主力游擊", "潛力游擊"])
        self.assertEqual([p.name for p in groups["C"]], ["主戰捕手"])
        self.assertEqual(groups["LF"], [])

    def test_export_includes_every_ability_for_pitcher_batter_and_two_way(self) -> None:
        ace = _make_pitcher("高橋宏斗", team_id=1, assigned_role="SP", star=460)
        ss = _make_batter("村松開人", main_position="SS", team_id=1, star=375)
        two_way = _make_pitcher("大谷翔平", team_id=1, assigned_role="SP", star=600)
        two_way.contact_r = 88
        two_way.contact_l = 84
        two_way.power = 96
        two_way.speed = 85
        two_way.fielding = {"C": 0, "1B": 0, "2B": 0, "3B": 0, "SS": 0, "LF": 55, "CF": 0, "RF": 62}
        classify_player(two_way)
        self.assertEqual(two_way.category, PlayerCategory.TWO_WAY)

        other_team = _make_batter("他隊打者", main_position="1B", team_id=0, star=400)

        ctx = LeagueContext(
            era=3.12, fip=3.20, whip=1.18, avg=0.252, obp=0.315, slg=0.382, ops=0.697, woba=0.308
        )
        txt = export_team_roster_text(
            [ace, ss, two_way, other_team],
            team_id=1,
            season_year=2026,
            league_ctx=ctx,
            exported_at=datetime(2026, 6, 15, 12, 30),
        )

        # 球團過濾生效，不含他隊球員
        self.assertIn("中日", txt)
        self.assertNotIn("他隊打者", txt)

        # 守位標題與聯盟基準
        self.assertIn("【投手群 | SP 先發投手】", txt)
        self.assertIn("【野手群 | SS 游擊手】", txt)
        self.assertIn("聯盟基準(2026)", txt)

        # 投手完整能力值與球種庫
        self.assertIn("高橋宏斗", txt)
        self.assertIn("球速 154km/h", txt)
        self.assertIn("體力 B78", txt)
        self.assertIn("回復 C62", txt)
        self.assertIn("均控球", txt)
        self.assertIn("適性 SP:◎ / MR:○ / CL:-", txt)
        self.assertIn("直球(球威56/控球B75)", txt)
        self.assertIn("指叉球(球威52/控球A85)", txt)
        self.assertIn("紅特(一發)", txt)
        self.assertIn("藍特(奪三振)", txt)
        self.assertIn("投球成績:", txt)

        # 野手完整能力值與全守位適性
        self.assertIn("村松開人", txt)
        self.assertIn("右巧打 B76", txt)
        self.assertIn("左巧打 B71", txt)
        self.assertIn("長打 C68", txt)
        self.assertIn("走力 A82", txt)
        self.assertIn("肩力 B74", txt)
        self.assertIn("傳球 B70", txt)
        self.assertIn("捕球 C69", txt)
        self.assertIn("捕手引導 F", txt)
        self.assertIn("SS*:A81", txt)
        self.assertIn("2B:C65", txt)
        self.assertIn("打擊成績:", txt)

        # 二刀流同時具備投球能力與打擊/守位適性
        self.assertIn("大谷翔平 [二刀流]", txt)
        self.assertIn("長打 S96", txt)
        self.assertIn("RF:C62", txt)

    def test_write_roster_txt_creates_utf8_file_with_sample_data(self) -> None:
        sample = generate_sample_players()
        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = Path(tmpdir) / "roster_export.txt"
            count = write_roster_txt(out_file, sample, team_id=0, season_year=2026)
            self.assertGreater(count, 0)
            self.assertTrue(out_file.exists())
            content = out_file.read_text(encoding="utf-8")
            self.assertIn("職棒野球魂 2026 球隊陣容完整能力報告", content)
            self.assertIn("【球團總覽】巨人", content)

            all_file = Path(tmpdir) / "roster_all.txt"
            all_count = write_roster_txt(all_file, sample, team_id=None, season_year=2026)
            self.assertEqual(all_count, len(sample))
            all_content = all_file.read_text(encoding="utf-8")
            self.assertIn("全聯盟 (12 球團)", all_content)

    def test_empty_roster_safe(self) -> None:
        txt = export_team_roster_text([], team_id=1, season_year=2026)
        self.assertIn("無可輸出之球員資料", txt)


if __name__ == "__main__":
    unittest.main()
