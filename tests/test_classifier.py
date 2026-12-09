"""球員分類規則單元測試 (PITCHER / BATTER / TWO_WAY & SP / RP / CL)。"""

from __future__ import annotations

import unittest

from core.classifier import (
    classify_player,
    format_batter_position_zh,
    format_pitcher_category_zh,
)
from core.models import (
    BatterStats,
    PitcherRole,
    PitcherStats,
    PitchSlot,
    Player,
    PlayerCategory,
)


class TestClassifier(unittest.TestCase):
    def test_pure_pitcher_sp_by_stamina(self) -> None:
        p = Player(
            name="先發A",
            team_id=0,
            main_position="P",
            velocity=150,
            stamina=68,
            pitch_slots=[PitchSlot(0, 50, 5), PitchSlot(4, 45, 4)],
            contact_r=20,
            contact_l=20,
            power=25,
        )
        cat, role = classify_player(p)
        self.assertEqual(cat, PlayerCategory.PITCHER)
        self.assertEqual(role, PitcherRole.SP)
        self.assertEqual(format_pitcher_category_zh(p), "先發")

    def test_pure_pitcher_sp_by_gs_ratio(self) -> None:
        p = Player(
            name="先發B",
            team_id=0,
            main_position="P",
            velocity=146,
            stamina=52,
            pitch_slots=[PitchSlot(0, 48, 4), PitchSlot(6, 44, 4)],
            pitcher_stats=PitcherStats(games=10, games_started=6, outs=150),
        )
        cat, role = classify_player(p)
        self.assertEqual(cat, PlayerCategory.PITCHER)
        self.assertEqual(role, PitcherRole.SP)

    def test_pure_pitcher_cl_by_saves(self) -> None:
        p = Player(
            name="守護神A",
            team_id=0,
            main_position="P",
            velocity=148,
            stamina=40,
            pitch_slots=[PitchSlot(0, 50, 2), PitchSlot(12, 46, 2)],
            pitcher_stats=PitcherStats(games=30, games_started=0, outs=90, saves=12),
        )
        cat, role = classify_player(p)
        self.assertEqual(cat, PlayerCategory.PITCHER)
        self.assertEqual(role, PitcherRole.CL)
        self.assertEqual(format_pitcher_category_zh(p), "終結")

    def test_pure_pitcher_cl_by_velocity_and_control(self) -> None:
        # control=3 -> GS_TO_SCORE[3]=48, control=4 -> 62 => avg_control=55 >= 48
        p = Player(
            name="火球守護神",
            team_id=0,
            main_position="P",
            velocity=154,
            stamina=45,
            pitch_slots=[PitchSlot(0, 55, 4), PitchSlot(4, 50, 3)],
        )
        cat, role = classify_player(p)
        self.assertEqual(cat, PlayerCategory.PITCHER)
        self.assertEqual(role, PitcherRole.CL)

    def test_pure_pitcher_rp(self) -> None:
        p = Player(
            name="中繼A",
            team_id=0,
            main_position="P",
            velocity=149,
            stamina=44,
            pitch_slots=[PitchSlot(0, 46, 4), PitchSlot(4, 42, 3)],
            pitcher_stats=PitcherStats(games=40, games_started=0, outs=120, saves=1),
        )
        cat, role = classify_player(p)
        self.assertEqual(cat, PlayerCategory.PITCHER)
        self.assertEqual(role, PitcherRole.RP)
        self.assertEqual(format_pitcher_category_zh(p), "中繼")

    def test_pure_batter(self) -> None:
        p = Player(
            name="強打者",
            team_id=1,
            main_position="SS",
            velocity=128,
            stamina=20,
            pitch_slots=[],
            contact_r=75,
            contact_l=70,
            power=80,
        )
        cat, role = classify_player(p)
        self.assertEqual(cat, PlayerCategory.BATTER)
        self.assertEqual(role, PitcherRole.NONE)
        self.assertEqual(format_batter_position_zh(p), "SS")

    def test_two_way_pitcher_with_power(self) -> None:
        p = Player(
            name="二刀流投手",
            team_id=11,
            main_position="P",
            velocity=160,
            stamina=80,
            pitch_slots=[PitchSlot(0, 60, 6), PitchSlot(4, 56, 5)],
            contact_r=40,
            contact_l=40,
            power=65,
        )
        cat, role = classify_player(p)
        self.assertEqual(cat, PlayerCategory.TWO_WAY)
        self.assertEqual(role, PitcherRole.SP)
        self.assertEqual(format_pitcher_category_zh(p), "二刀流/先發")
        self.assertEqual(format_batter_position_zh(p), "P(二刀流)")

    def test_pitcher_with_pa_only_stays_pitcher(self) -> None:
        p = Player(
            name="純投手打席",
            team_id=11,
            main_position="P",
            velocity=145,
            stamina=50,
            pitch_slots=[PitchSlot(0, 46, 3), PitchSlot(6, 42, 3)],
            contact_r=25,
            contact_l=25,
            power=30,
            batter_stats=BatterStats(pa=15),
        )
        cat, role = classify_player(p)
        self.assertEqual(cat, PlayerCategory.PITCHER)
        self.assertEqual(role, PitcherRole.RP)

    def test_two_way_position_player_with_pitching_ratings(self) -> None:
        p = Player(
            name="野手兼登板",
            team_id=2,
            main_position="RF",
            velocity=142,
            stamina=35,
            pitch_slots=[PitchSlot(0, 44, 3), PitchSlot(4, 40, 3)],
            contact_r=70,
            contact_l=68,
            power=75,
        )
        cat, role = classify_player(p)
        self.assertEqual(cat, PlayerCategory.TWO_WAY)
        self.assertEqual(role, PitcherRole.RP)

    def test_position_player_guest_pitching_stays_batter(self) -> None:
        # 野手客串 1 局不應誤判為二刀流
        p = Player(
            name="客串投球野手",
            team_id=3,
            main_position="1B",
            velocity=125,
            stamina=20,
            pitch_slots=[],
            pitcher_stats=PitcherStats(games=1, outs=3),
        )
        cat, role = classify_player(p)
        self.assertEqual(cat, PlayerCategory.BATTER)
        self.assertEqual(role, PitcherRole.NONE)

    def test_pitcher_role_leans_sp_by_high_stamina_and_rp_by_high_recovery(self) -> None:
        # 高體力低回復力 -> 即使中繼適性較佳，仍偏向先發
        high_sta = Player(
            name="高體力先發胚",
            team_id=57,
            main_position="P",
            velocity=148,
            stamina=74,
            recovery=38,
            pitch_slots=[PitchSlot(0, 45, 4), PitchSlot(4, 40, 3)],
            pitcher_aptitude={"SP": "△", "MR": "○", "CL": "-"},
        )
        _, role_sp = classify_player(high_sta)
        self.assertEqual(role_sp, PitcherRole.SP)

        # 高回復力中體力 -> 偏向後援
        high_rec = Player(
            name="高回復鐵腕",
            team_id=57,
            main_position="P",
            velocity=148,
            stamina=58,
            recovery=74,
            pitch_slots=[PitchSlot(0, 45, 4), PitchSlot(4, 40, 3)],
            pitcher_aptitude={"SP": "○", "MR": "○", "CL": "-"},
        )
        _, role_rp = classify_player(high_rec)
        self.assertEqual(role_rp, PitcherRole.RP)


if __name__ == "__main__":
    unittest.main()
