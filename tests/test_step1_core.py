"""Step 1 單元測試：球員類型對照與推斷、S～G 等第系統、鑽石球場深度引擎。"""

from __future__ import annotations

import unittest

from core.classifier import classify_player, classify_player_type
from core.constants import (
    BATTER_PLAYER_TYPES,
    GRADE_COLORS,
    PITCHER_PLAYER_TYPES,
    format_grade_value,
    grade_colors,
    rating_to_grade,
)
from core.depth_chart import ALL_DEPTH_SLOTS, PITCHER_SLOT_LIMITS, build_team_depth_chart
from core.models import PitcherStats, PitchSlot, Player
from data_source.memory_loader import generate_sample_players


class TestGradeSystem(unittest.TestCase):
    def test_rating_to_grade_boundaries(self) -> None:
        cases = [
            (99, "S"),
            (90, "S"),
            (89, "A"),
            (80, "A"),
            (79, "B"),
            (70, "B"),
            (69, "C"),
            (60, "C"),
            (59, "D"),
            (50, "D"),
            (49, "E"),
            (40, "E"),
            (39, "F"),
            (20, "F"),
            (19, "G"),
            (0, "G"),
            (None, "-"),
        ]
        for val, expected in cases:
            self.assertEqual(rating_to_grade(val), expected, f"val={val}")

    def test_pitch_power_grade_boundaries(self) -> None:
        cases = [
            (63, "S"),
            (56, "S"),
            (55, "A"),
            (48, "A"),
            (47, "B"),
            (40, "B"),
            (39, "C"),
            (32, "C"),
            (31, "D"),
            (24, "D"),
            (23, "E"),
            (16, "E"),
            (15, "F"),
            (8, "F"),
            (7, "G"),
            (0, "G"),
            (-1, "-"),
            (64, "-"),
        ]
        for pwr, expected in cases:
            self.assertEqual(PitchSlot(0, pwr, 4).power_grade, expected, f"pwr={pwr}")

    def test_grade_colors_and_format(self) -> None:
        for grade in ("S", "A", "B", "C", "D", "E", "F", "G", "-"):
            self.assertIn(grade, GRADE_COLORS)
            bg, fg = grade_colors(grade)
            self.assertTrue(bg.startswith("#"))
            self.assertTrue(fg.startswith("#"))
        self.assertEqual(format_grade_value(85), "A85")
        self.assertEqual(format_grade_value(85, show_value=False), "A")
        self.assertEqual(format_grade_value(None), "-")


class TestPlayerTypeClassification(unittest.TestCase):
    def test_explicit_player_type_id_lookup(self) -> None:
        p = Player(name="測試投手", team_id=0, main_position="P", player_type_id=4)
        classify_player(p)
        self.assertEqual(p.player_type, PITCHER_PLAYER_TYPES[4])

        b = Player(name="測試野手", team_id=0, main_position="SS", player_type_id=5)
        classify_player(b)
        self.assertEqual(b.player_type, BATTER_PLAYER_TYPES[5])

    def test_inferred_pitcher_types(self) -> None:
        fireballer = Player(
            name="速球王",
            team_id=0,
            main_position="P",
            velocity=158,
            stamina=45,
            pitch_slots=[PitchSlot(0, 50, 3), PitchSlot(4, 40, 3)],
        )
        classify_player(fireballer)
        self.assertEqual(fireballer.player_type, "速球派")

        ace = Player(
            name="王牌本格",
            team_id=0,
            main_position="P",
            velocity=153,
            stamina=80,
            pitch_slots=[PitchSlot(0, 55, 6), PitchSlot(4, 50, 5)],
        )
        classify_player(ace)
        self.assertEqual(ace.player_type, "本格派")

    def test_inferred_batter_types(self) -> None:
        slugger = Player(
            name="大砲手",
            team_id=0,
            main_position="1B",
            contact_r=60,
            contact_l=58,
            power=92,
            speed=50,
            fielding={"1B": 55},
        )
        classify_player(slugger)
        self.assertEqual(slugger.player_type, "重砲型")

        speedster = Player(
            name="快腿俠",
            team_id=0,
            main_position="CF",
            contact_r=66,
            contact_l=64,
            power=52,
            speed=88,
            fielding={"CF": 68},
        )
        classify_player(speedster)
        self.assertEqual(speedster.player_type, "俊足型")


class TestDepthChart(unittest.TestCase):
    def test_depth_chart_splits_starter_bench_and_farm_with_secondary_positions(self) -> None:
        players = generate_sample_players()
        # 額外補入一名一軍洋將外野手以驗證板凳與洋將標記
        foreign_of = Player(
            name="J. Smith",
            team_id=8,
            main_position="RF",
            is_first_team=True,
            is_foreign=True,
            contact_r=75,
            contact_l=72,
            power=86,
            speed=64,
            fielding={"LF": 62, "RF": 70},
            actual_star=740,
        )
        classify_player(foreign_of)
        players.append(foreign_of)

        chart = build_team_depth_chart(players)
        for slot in ALL_DEPTH_SLOTS:
            self.assertIn(slot, chart)

        # LF 應包含：近藤健介(一軍主力)、J. Smith(一軍板凳，副守LF=62)、度會隆輝(二軍名單，副守LF=56)
        lf = chart["LF"]
        self.assertIsNotNone(lf.starter)
        assert lf.starter is not None
        self.assertEqual(lf.starter.player.name, "近藤 健介")
        self.assertEqual(lf.starter.suitability_grade, "B")
        self.assertTrue(any(c.player.name == "J. Smith" and c.player.is_foreign for c in lf.first_team_bench))
        self.assertTrue(any(c.player.name == "度會 隆輝" for c in lf.second_team_farm))

        # DH 應列出所有野手並區分一/二軍
        dh = chart["DH"]
        self.assertGreaterEqual(dh.first_team_count, 2)
        self.assertGreaterEqual(dh.second_team_count, 1)

        # 投手群 SP / CL 皆應有球員且具適性符號
        self.assertIsNotNone(chart["SP"].starter)
        self.assertIsNotNone(chart["CL"].starter)
        assert chart["SP"].starter is not None
        self.assertIn(chart["SP"].starter.aptitude_symbol, ("◎", "○", "△", "-"))

    def test_pitcher_assigned_role_not_overridden_by_aptitude_and_respects_limits(self) -> None:
        # 杉山實際任 CL (assigned_role="CL", 星等較低)，マルティネス實際任 SU (星等與 CL 適性皆更高)
        sugiyama = Player(
            name="杉山 一樹",
            team_id=8,
            main_position="P",
            is_first_team=True,
            velocity=155,
            stamina=42,
            pitch_slots=[PitchSlot(0, 50, 4), PitchSlot(12, 46, 4)],
            actual_star=680,
            assigned_role="CL",
            pitcher_aptitude={"SP": "-", "MR": "◎", "CL": "○"},
            pitcher_stats=PitcherStats(games=35, saves=18, holds=4, outs=105),
        )
        martinez = Player(
            name="R. Martinez",
            team_id=8,
            main_position="P",
            is_first_team=True,
            is_foreign=True,
            velocity=158,
            stamina=44,
            pitch_slots=[PitchSlot(0, 58, 6), PitchSlot(12, 54, 6)],
            actual_star=890,
            assigned_role="SU",
            pitcher_aptitude={"SP": "-", "MR": "◎", "CL": "◎"},
            pitcher_stats=PitcherStats(games=40, saves=2, holds=28, outs=120),
        )
        farm_cl = Player(
            name="二軍守護神候補",
            team_id=8,
            main_position="P",
            is_first_team=False,
            velocity=154,
            stamina=40,
            pitch_slots=[PitchSlot(0, 50, 5), PitchSlot(4, 46, 4)],
            actual_star=560,
            pitcher_aptitude={"SP": "-", "MR": "○", "CL": "◎"},
        )
        roster = [sugiyama, martinez, farm_cl]
        for p in roster:
            classify_player(p)

        chart = build_team_depth_chart(roster)
        self.assertEqual(chart["CL"].slot_limit, PITCHER_SLOT_LIMITS["CL"])
        self.assertEqual(chart["SU"].slot_limit, PITCHER_SLOT_LIMITS["SU"])
        self.assertEqual(chart["SP"].slot_limit, 6)
        self.assertEqual(chart["RP"].slot_limit, 6)

        # CL 主卡必須是杉山，不被高星等的 Martinez 覆蓋
        self.assertEqual([c.player.name for c in chart["CL"].active_slots], ["杉山 一樹"])
        # SU 主卡是 Martinez
        self.assertEqual([c.player.name for c in chart["SU"].active_slots], ["R. Martinez"])
        # CL 右側抽屜一軍候補應依 CL 適性 (◎/○/△) 出現 Martinez，二軍出現 farm_cl
        self.assertEqual(chart["CL"].first_team_bench[0].player.name, "R. Martinez")
        self.assertEqual(chart["CL"].first_team_bench[0].aptitude_symbol, "◎")
        self.assertEqual(chart["CL"].second_team_farm[0].player.name, "二軍守護神候補")
        self.assertEqual(chart["CL"].second_team_farm[0].aptitude_symbol, "◎")

    def test_pitcher_reg_flag_0x139c_and_roster_index_0x13a5_mapping(self) -> None:
        # 驗證 0x139C (0=先發, 1=後援) + 0x13A5 順序，以及高救援/高中繼的マルティネス不會掉到 RP
        sp1 = Player(
            name="モイネロ", team_id=1, main_position="P", is_first_team=True,
            velocity=155, stamina=74, pitcher_reg_flag=0, roster_index=0,
            pitcher_stats=PitcherStats(games=22, games_started=22, outs=420),
            actual_star=552,
        )
        sp2 = Player(
            name="金丸", team_id=1, main_position="P", is_first_team=True,
            velocity=157, stamina=70, pitcher_reg_flag=0, roster_index=1,
            pitcher_stats=PitcherStats(games=25, games_started=25, outs=450),
            actual_star=476,
        )
        cl = Player(
            name="杉山", team_id=1, main_position="P", is_first_team=True,
            velocity=161, stamina=52, pitcher_reg_flag=1, roster_index=8,
            pitcher_stats=PitcherStats(games=45, saves=19, holds=6, outs=135),
            actual_star=485,
        )
        su1 = Player(
            name="石井 大智", team_id=1, main_position="P", is_first_team=True,
            velocity=154, stamina=54, pitcher_reg_flag=1, roster_index=12,
            pitcher_stats=PitcherStats(games=65, saves=0, holds=42, outs=195),
            actual_star=405,
        )
        su2 = Player(
            name="マルティネス", team_id=1, main_position="P", is_first_team=True,
            velocity=160, stamina=42, pitcher_reg_flag=1, roster_index=14,
            pitcher_stats=PitcherStats(games=71, saves=10, holds=37, outs=213),
            actual_star=488,
        )
        rp = Player(
            name="松本 裕樹", team_id=1, main_position="P", is_first_team=True,
            velocity=158, stamina=48, pitcher_reg_flag=1, roster_index=7,
            pitcher_stats=PitcherStats(games=57, saves=0, holds=14, outs=171),
            actual_star=439,
        )
        roster = [sp2, sp1, rp, cl, su2, su1]
        for p in roster:
            classify_player(p)

        chart = build_team_depth_chart(roster)
        self.assertEqual([c.player.name for c in chart["SP"].active_slots], ["モイネロ", "金丸"])
        self.assertEqual([c.player.name for c in chart["CL"].active_slots], ["杉山"])
        self.assertEqual([c.player.name for c in chart["SU"].active_slots], ["石井 大智", "マルティネス"])
        self.assertEqual([c.player.name for c in chart["RP"].active_slots], ["松本 裕樹"])


if __name__ == "__main__":
    unittest.main()
