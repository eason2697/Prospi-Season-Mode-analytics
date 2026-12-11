"""Sabermetrics 進階數據公式單元測試。"""

from __future__ import annotations

import unittest

from core.constants import FIP_CONSTANT
from core.models import BatterStats, PitcherStats, PitchSlot, Player, PlayerCategory
from core.sabermetrics import (
    compute_batter_metrics,
    compute_league_context,
    compute_pitcher_metrics,
    compute_player_overall,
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

    def test_compute_player_overall_matches_player_rs(self) -> None:
        """驗證 2026 版原生總評計算器與 player.rs 的純投手、純野手、二刀流及哥吉拉實機邏輯一致。"""
        # 1. 純野手 (捕手，含捕手引導加成 + 廣角打法 + 威壓感 + 負數截斷除法三振 -30/4 = -7)
        abil_batter = bytearray(14)
        # a[6] = 0x06 (n12: 威壓感[野手] bit1=0x02 -> v=2 -> +100/4=25; 廣角打法 bit2=0x04 -> signed_bits=+1 -> +100/4=25)
        # n13: 三振 bit1 -> a[6] |= 0x20 -> signed_bits(a[6],4,2) = -2 -> Wait: bit5 = 1, bit4 = 0 => 0b10 = -2 -> 0;
        # bit4=1, bit5=1 => 0b11 = -1 -> special_raw(0x15, -1) = -30 -> trunc_div(-30, 4) = -7
        abil_batter[6] = 0x02 | 0x04 | 0x30
        catcher = Player(
            name="測試 捕手",
            team_id=0,
            main_position="C",
            contact_r=80,
            contact_l=75,
            power=85,
            speed=60,
            arm=82,
            throwing=78,
            catching=80,
            recovery=65,
            catcher_lead="A",  # idx=6 -> call_bonus=17
            fielding={"C": 80, "1B": 40, "2B": 0, "3B": 0, "SS": 0, "LF": 0, "CF": 0, "RF": 0},
            batting_style=2,  # != 1 -> +3
        )
        # 手算對照 player.rs:
        # common = rating(65)*40/100 = 60*40/100 = 24
        # cr=83, cl=75, power=92, speed=53, arm=86, throw=79, catch=83
        # field_sum = rating(80) + rating(40)/10 = 83 + 30/10 = 86
        # fielder = (75+83)*140/200 (=110) + 92*160/100 (=147) + 53*50/100 (=26)
        #         + 86*50/100 (=43) + 79*40/100 (=31) + 83*40/100 (=33) + 86*40/100 (=34) = 424
        # catcher_fit=80 -> catcher_mul=4, call_bonus=17 -> (86/3)*80/100 (=28*80/100=22) + 17*4 (=68) = +90 -> 514
        # batting_style != 1 -> +3 -> 517
        # specials: 0x0f (v=2 -> 100/4=25) + 0x12 (v=1 -> 100/4=25) + 0x15 (v=-1 -> -30/4=-7) = +43 -> 560
        # total = 24 + 560 = 584
        ov_catcher = compute_player_overall(catcher, raw_abil=bytes(abil_batter))
        self.assertEqual(ov_catcher, 584)

        # 2. 哥吉拉 (id == 0x40, a[13] bit7 = 0x80) 對總評貢獻必須為 0
        abil_godzilla = bytearray(abil_batter)
        abil_godzilla[13] |= 0x80
        self.assertEqual(
            compute_player_overall(catcher, raw_abil=bytes(abil_godzilla)),
            ov_catcher,
        )
        # 離線模式 (raw_abil=None) 加入「哥吉拉」也不影響總評
        catcher_offline = Player(
            name="測試 捕手離線",
            team_id=0,
            main_position="C",
            contact_r=80,
            contact_l=75,
            power=85,
            speed=60,
            arm=82,
            throwing=78,
            catching=80,
            recovery=65,
            catcher_lead="A",
            fielding={"C": 80, "1B": 40, "2B": 0, "3B": 0, "SS": 0, "LF": 0, "CF": 0, "RF": 0},
            batting_style=2,
            blue_traits=["廣角打法"],
            red_traits=["strikeout"],
        )
        ov_off_base = compute_player_overall(catcher_offline, raw_abil=None)
        catcher_offline.blue_traits.append("哥吉拉")
        self.assertEqual(compute_player_overall(catcher_offline, raw_abil=None), ov_off_base)

        # 3. 純投手（驗證 slot.power >> 3 與 slot.power & 7 拆分、slot 5 1.5x、pitch_traits 與負數截斷除法）
        # a[10] = 0x03 (n20: 四壞球 bit0+bit1 -> signed_bits(0x03,0,2)=-1 -> special_raw(0x2a)=-25 -> int(-25/4)=-6)
        abil_pitcher = bytearray(14)
        abil_pitcher[10] = 0x03
        pitcher = Player(
            name="測試 投手",
            team_id=1,
            main_position="P",
            velocity=155,
            stamina=70,
            recovery=60,
            contact_r=20,
            contact_l=20,
            power=20,
            speed=50,
            arm=70,
            throwing=65,
            catching=60,
            fielding={"C": 0, "1B": 0, "2B": 0, "3B": 0, "SS": 0, "LF": 0, "CF": 0, "RF": 0},
            pitcher_defense=60,
            pitch_traits=(7, 4, 2),  # 4 + 2 + 1 = 7
            pitch_slots=[
                # slot 5: 直球 (id=0), power_lv=6, move=0 -> pw=48, control=6 -> 60*150/100 + 12 = 102
                PitchSlot(pitch_id=0, power=(6 << 3) | 0, control=6, slot_index=5),
                # slot 0: 滑球 (id=4), power_lv=5, move=5 -> pw=45, control=5 -> 30 + 18 + 9 = 57
                PitchSlot(pitch_id=4, power=(5 << 3) | 5, control=5, slot_index=0),
                # slot 2: 指叉球 (id=14), power_lv=5, move=4 -> pw=44, control=4 -> 30 + 12 + 6 = 48
                PitchSlot(pitch_id=14, power=(5 << 3) | 4, control=4, slot_index=2),
            ],
        )
        # 手算對照 player.rs:
        # common = rating(60)*40/100 = 53*40/100 = 21
        # speed_rating(155) = 91; traits = 7; stamina = rating(70)*50/100 = 67*50/100 = 33; def = rating(60)*30/100 = 15
        # pitcher_base = 91 + 7 + 33 + 15 = 146
        # pitch_total = 102 + 57 + 48 = 207
        # pitcher = 146 + 207 - 4 + (-6) = 343
        # throw=60*20/100=12, catch=53*20/100=10, arm=67*20/100=13 -> +35
        # overall = 21 + 343 + 35 = 399
        self.assertEqual(compute_player_overall(pitcher, raw_abil=bytes(abil_pitcher)), 399)

        # 4. 二刀流球員（best_field >= 20 且 batting_sum >= 150 觸發混合加權公式）
        two_way = Player(
            name="測試 二刀流",
            team_id=11,
            main_position="P",
            velocity=160,
            stamina=80,
            recovery=70,
            contact_r=82,
            contact_l=78,
            power=95,
            speed=85,
            arm=88,
            throwing=80,
            catching=68,
            fielding={"C": 0, "1B": 35, "2B": 0, "3B": 0, "SS": 0, "LF": 55, "CF": 40, "RF": 65},
            pitcher_defense=65,
            pitch_traits=(6, 5, 4),
            batting_style=5,
            pitch_slots=[
                PitchSlot(pitch_id=0, power=(7 << 3) | 0, control=6, slot_index=5),
                PitchSlot(pitch_id=4, power=(6 << 3) | 6, control=5, slot_index=0),
                PitchSlot(pitch_id=14, power=(6 << 3) | 5, control=5, slot_index=2),
            ],
        )
        ov_two_way = compute_player_overall(two_way, raw_abil=bytes(14))
        # 純投版本（把打擊壓低使 batting_sum < 150）應顯著低於二刀流混合加權總評
        pitcher_only = Player(
            name="測試 純投對照",
            team_id=11,
            main_position="P",
            velocity=160,
            stamina=80,
            recovery=70,
            contact_r=20,
            contact_l=20,
            power=20,
            speed=85,
            arm=88,
            throwing=80,
            catching=68,
            fielding={"C": 0, "1B": 0, "2B": 0, "3B": 0, "SS": 0, "LF": 0, "CF": 0, "RF": 0},
            pitcher_defense=65,
            pitch_traits=(6, 5, 4),
            batting_style=5,
            pitch_slots=two_way.pitch_slots,
        )
        ov_pitcher_only = compute_player_overall(pitcher_only, raw_abil=bytes(14))
        self.assertGreater(ov_two_way, ov_pitcher_only)
        self.assertTrue(0 <= ov_two_way <= 999)


if __name__ == "__main__":
    unittest.main()
