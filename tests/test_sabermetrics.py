"""Sabermetrics 進階數據公式單元測試。"""

from __future__ import annotations

import unittest

from core.constants import FIP_CONSTANT
from core.models import BatterStats, PitcherStats, Player, PlayerCategory
from core.sabermetrics import (
    compute_batter_metrics,
    compute_league_context,
    compute_pitcher_metrics,
)


class TestSabermetrics(unittest.TestCase):
    def test_pitcher_metrics_accuracy(self) -> None:
        # 100.0 IP (300 outs), 30 ER, 10 HR, 25 BB, 5 HBP, 110 SO, 80 H, 400 BF
        stats = PitcherStats(
            games=16,
            games_started=15,
            outs=300,
            qs=12,
            so=110,
            bb=25,
            hbp=5,
            bf=400,
            hits=80,
            hr=10,
            er=30,
            sb_att=8,
            sb_allowed=6,  # 75% -> 防盜弱
            vs_r_ab=200,
            vs_r_h=38,     # .190 -> 對右專武
            risp_ab=50,
            risp_h=8,      # .160 -> 抗壓
        )
        m = compute_pitcher_metrics(stats)
        self.assertAlmostEqual(m.ip, 100.0, places=6)
        self.assertEqual(m.ip_display, "100.0")
        self.assertAlmostEqual(m.era or 0.0, 2.70, places=4)
        expected_fip = ((13 * 10 + 3 * (25 + 5) - 2 * 110) / 100.0) + FIP_CONSTANT
        self.assertAlmostEqual(m.fip or 0.0, expected_fip, places=4)
        self.assertAlmostEqual(m.whip or 0.0, 1.05, places=4)
        self.assertAlmostEqual(m.k_per_9 or 0.0, 9.90, places=4)
        self.assertAlmostEqual(m.bb_per_9 or 0.0, 2.25, places=4)
        self.assertAlmostEqual(m.k_bb or 0.0, 4.40, places=4)
        self.assertAlmostEqual(m.k_bb_pct or 0.0, 21.25, places=4)
        # AB = 400 - 25 - 5 = 370; BABIP = (80 - 10) / (370 - 110 - 10) = 70 / 250 = 0.280
        self.assertAlmostEqual(m.babip or 0.0, 0.280, places=4)
        self.assertAlmostEqual(m.qs_pct or 0.0, 80.0, places=4)

        # vs_l_ab = 370 - 200 = 170, vs_l_h = 80 - 38 = 42 -> .247 vs .190 (diff .057 >= .050) -> 怕左打
        self.assertIn("抗壓", m.split_tags)
        self.assertIn("對右專武", m.split_tags)
        self.assertIn("怕左打", m.split_tags)
        self.assertIn("防盜弱", m.split_tags)

    def test_pitcher_metrics_zero_denominator_safety(self) -> None:
        m = compute_pitcher_metrics(PitcherStats())
        self.assertEqual(m.ip, 0.0)
        self.assertEqual(m.ip_display, "0.0")
        self.assertIsNone(m.era)
        self.assertIsNone(m.fip)
        self.assertIsNone(m.era_minus_fip)
        self.assertIsNone(m.whip)
        self.assertIsNone(m.k_per_9)
        self.assertIsNone(m.bb_per_9)
        self.assertIsNone(m.k_bb)
        self.assertIsNone(m.k_bb_pct)
        self.assertIsNone(m.babip)
        self.assertIsNone(m.qs_pct)
        self.assertEqual(m.split_tags, [])

    def test_batter_metrics_accuracy(self) -> None:
        # PA=500, BB=50, HBP=10, SH=4, SF=6 -> AB=430, OBP/wOBA 分母=496 (排除 SH)
        # 1B=82, 2B=25, 3B=5, HR=20 -> H=132, TB = 82 + 50 + 15 + 80 = 227, SO=100
        stats = BatterStats(
            games=120,
            pa=500,
            bb=50,
            hbp=10,
            sh=4,
            sf=6,
            singles=82,
            doubles=25,
            triples=5,
            hr=20,
            so=100,
        )
        m = compute_batter_metrics(stats)
        self.assertEqual(stats.hits, 132)
        self.assertEqual(m.ab, 430)
        obp_den = 430 + 50 + 10 + 6  # 496
        self.assertAlmostEqual(m.avg or 0.0, 132 / 430, places=5)
        self.assertAlmostEqual(m.obp or 0.0, (132 + 50 + 10) / obp_den, places=5)
        self.assertAlmostEqual(m.slg or 0.0, 227 / 430, places=5)
        self.assertAlmostEqual(m.ops or 0.0, (192 / obp_den) + (227 / 430), places=5)
        self.assertAlmostEqual(m.iso or 0.0, (227 - 132) / 430, places=5)
        self.assertAlmostEqual(m.bb_pct or 0.0, 10.0, places=4)
        self.assertAlmostEqual(m.k_pct or 0.0, 20.0, places=4)
        # BABIP = (132 - 20) / (430 - 100 - 20) = 112 / 310
        self.assertAlmostEqual(m.babip or 0.0, 112 / 310, places=5)
        expected_woba = (
            0.69 * 50 + 0.72 * 10 + 0.89 * 82 + 1.27 * 25 + 1.62 * 5 + 2.10 * 20
        ) / obp_den
        self.assertAlmostEqual(m.woba or 0.0, expected_woba, places=5)

    def test_batter_metrics_zero_denominator_safety(self) -> None:
        m = compute_batter_metrics(BatterStats())
        self.assertEqual(m.pa, 0)
        self.assertEqual(m.ab, 0)
        self.assertIsNone(m.avg)
        self.assertIsNone(m.obp)
        self.assertIsNone(m.slg)
        self.assertIsNone(m.ops)
        self.assertIsNone(m.iso)
        self.assertIsNone(m.bb_pct)
        self.assertIsNone(m.k_pct)
        self.assertIsNone(m.babip)
        self.assertIsNone(m.woba)
        self.assertIsNone(m.wrc_plus)
        self.assertEqual(m.tags, [])

    def test_league_context_aggregation_and_category_filter(self) -> None:
        # 兩名投手不同局數，驗證為累加加權而非簡單平均
        p1 = Player(
            name="先發A",
            team_id=1,
            category=PlayerCategory.PITCHER,
            pitcher_stats=PitcherStats(
                outs=300, er=20, hr=5, bb=20, hbp=2, so=100, hits=70
            ),  # 100 IP
            # 投手的糟糕打擊數據應被野手池排除
            batter_stats=BatterStats(pa=50, hits=2, so=30),
        )
        p2 = Player(
            name="中繼B",
            team_id=1,
            category=PlayerCategory.PITCHER,
            pitcher_stats=PitcherStats(
                outs=30, er=10, hr=5, bb=10, hbp=1, so=10, hits=20
            ),  # 10 IP
        )
        b1 = Player(
            name="強打C",
            team_id=1,
            category=PlayerCategory.BATTER,
            batter_stats=BatterStats(
                pa=200, bb=20, hbp=4, hits=56, doubles=12, triples=2, hr=10, so=35
            ),  # AB=176, 1B=32, TB=102
        )
        two_way = Player(
            name="二刀流D",
            team_id=2,
            category=PlayerCategory.TWO_WAY,
            pitcher_stats=PitcherStats(
                outs=60, er=6, hr=2, bb=6, hbp=1, so=22, hits=16
            ),  # 20 IP
            batter_stats=BatterStats(
                pa=100, bb=10, hbp=2, hits=24, doubles=4, triples=0, hr=4, so=20
            ),  # AB=88, 1B=16, TB=40
        )

        ctx = compute_league_context([p1, p2, b1, two_way])

        # 投手總計: 390 outs = 130 IP, ER=36, HR=12, BB=36, HBP=4, SO=132, H=106
        sum_ip = 390 / 3.0
        expected_era = (36 * 9.0) / sum_ip
        expected_fip = ((13 * 12 + 3 * (36 + 4) - 2 * 132) / sum_ip) + FIP_CONSTANT
        expected_whip = (36 + 106) / sum_ip
        self.assertAlmostEqual(ctx.era or 0.0, expected_era, places=5)
        self.assertAlmostEqual(ctx.fip or 0.0, expected_fip, places=5)
        self.assertAlmostEqual(ctx.whip or 0.0, expected_whip, places=5)

        # 野手總計(僅 b1 + two_way): PA=300, AB=264, H=80, BB=30, HBP=6, 1B=48, 2B=16, 3B=2, HR=14, TB=142
        expected_avg = 80 / 264
        expected_obp = (80 + 30 + 6) / 300
        expected_slg = 142 / 264
        expected_ops = expected_obp + expected_slg
        expected_woba = (
            0.69 * 30 + 0.72 * 6 + 0.89 * 48 + 1.27 * 16 + 1.62 * 2 + 2.10 * 14
        ) / 300
        self.assertAlmostEqual(ctx.avg or 0.0, expected_avg, places=5)
        self.assertAlmostEqual(ctx.obp or 0.0, expected_obp, places=5)
        self.assertAlmostEqual(ctx.slg or 0.0, expected_slg, places=5)
        self.assertAlmostEqual(ctx.ops or 0.0, expected_ops, places=5)
        self.assertAlmostEqual(ctx.woba or 0.0, expected_woba, places=5)

    def test_league_context_empty_safety(self) -> None:
        ctx = compute_league_context([])
        self.assertIsNone(ctx.era)
        self.assertIsNone(ctx.fip)
        self.assertIsNone(ctx.whip)
        self.assertIsNone(ctx.avg)
        self.assertIsNone(ctx.obp)
        self.assertIsNone(ctx.slg)
        self.assertIsNone(ctx.ops)
        self.assertIsNone(ctx.woba)

    def test_pitcher_era_minus_fip_and_luck_tags(self) -> None:
        # 達 10 局且 ERA - FIP >= 0.80 -> 運氣差
        unlucky_era_fip = PitcherStats(
            outs=60, er=12, hr=1, bb=5, hbp=0, so=25, bf=85, hits=18
        )  # IP=20, ERA=5.40, FIP=(13+15-50)/20+3.10=2.00, diff=+3.40
        m1 = compute_pitcher_metrics(unlucky_era_fip)
        self.assertAlmostEqual(m1.era_minus_fip or 0.0, (m1.era or 0.0) - (m1.fip or 0.0), places=5)
        self.assertGreaterEqual(m1.era_minus_fip or 0.0, 0.80)
        self.assertIn("運氣差", m1.split_tags)
        self.assertNotIn("帳面偏運", m1.split_tags)

        # 達 10 局且僅因 BABIP >= 0.335 -> 運氣差
        # IP=20, ERA=3.15, FIP=3.10 (diff=0.05), BABIP=(24-1)/(80-12-1)=23/67=0.343
        unlucky_babip = PitcherStats(
            outs=60, er=7, hr=1, bb=3, hbp=2, so=14, bf=85, hits=24
        )
        m2 = compute_pitcher_metrics(unlucky_babip)
        self.assertGreaterEqual(m2.babip or 0.0, 0.335)
        self.assertIn("運氣差", m2.split_tags)

        # 達 10 局且 FIP - ERA >= 0.80 -> 帳面偏運
        # IP=20, ERA=1.80, FIP=(13*5+3*10-2*8)/20+3.10=7.05 -> fip-era=5.25
        lucky = PitcherStats(
            outs=60, er=4, hr=5, bb=10, hbp=0, so=8, bf=80, hits=12
        )
        m3 = compute_pitcher_metrics(lucky)
        self.assertLessEqual(m3.era_minus_fip or 0.0, -0.80)
        self.assertIn("帳面偏運", m3.split_tags)
        self.assertNotIn("運氣差", m3.split_tags)

        # 未達 10 局 (outs=27 -> 9.0 IP) 不觸發運氣標籤
        small_sample = PitcherStats(
            outs=27, er=9, hr=0, bb=1, hbp=0, so=12, bf=40, hits=15
        )
        m4 = compute_pitcher_metrics(small_sample)
        self.assertNotIn("運氣差", m4.split_tags)
        self.assertNotIn("帳面偏運", m4.split_tags)

    def test_batter_wrc_plus_and_unlucky_tag(self) -> None:
        # PA=100, BB=10, HBP=0 -> AB=90, SO=20, HR=2, H=18 -> BABIP=(18-2)/(90-20-2)=16/68=0.235 <= 0.245 -> 衰運
        stats = BatterStats(
            pa=100, bb=10, hbp=0, hits=18, doubles=2, triples=0, hr=2, so=20
        )
        m = compute_batter_metrics(stats, league_woba=0.320)
        self.assertIsNotNone(m.woba)
        self.assertAlmostEqual(m.wrc_plus or 0.0, ((m.woba or 0.0) / 0.320) * 100.0, places=5)
        self.assertIn("衰運", m.tags)

        # league_woba 為 None 或 <= 0 時 wrc_plus 為 None
        self.assertIsNone(compute_batter_metrics(stats, league_woba=None).wrc_plus)
        self.assertIsNone(compute_batter_metrics(stats, league_woba=0.0).wrc_plus)

        # 未達 50 PA (PA=49) 不觸發衰運
        small_pa = BatterStats(
            pa=49, bb=4, hbp=0, hits=6, doubles=0, triples=0, hr=0, so=10
        )  # AB=45, BABIP=6/35=0.171
        m_small = compute_batter_metrics(small_pa, league_woba=0.320)
        self.assertNotIn("衰運", m_small.tags)


if __name__ == "__main__":
    unittest.main()
