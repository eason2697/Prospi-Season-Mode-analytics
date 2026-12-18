"""Phase 2 休賽季 GM 決策引擎單元測試。"""

from __future__ import annotations

import unittest

from core.classifier import classify_player
from core.models import BatterStats, LeagueContext, PitcherStats, PitchSlot, Player
from core.offseason_engine import (
    build_draft_board,
    build_protection_list,
    evaluate_contracts,
    evaluate_fa_targets,
    format_salary_jp,
    recommend_compensation_steals,
)


class TestOffseasonEngine(unittest.TestCase):
    def _make_batter(
        self,
        name: str,
        *,
        team_id: int = 1,
        pos: str = "3B",
        birth_year: int = 2002,
        entry_year: int = 2022,
        is_first: bool = True,
        is_foreign: bool = False,
        star: int = 380,
        salary: int = 3000,
        prev_salary: int = 2500,
        ceilings: list[int] | None = None,
        pa: int = 400,
        hr: int = 20,
        hits: int = 110,
        bb: int = 45,
        field_val: int = 65,
    ) -> Player:
        p = Player(
            name=name,
            team_id=team_id,
            main_position=pos,
            is_first_team=is_first,
            is_foreign=is_foreign,
            birth_year=birth_year,
            entry_year=entry_year,
            contact_r=70,
            contact_l=68,
            power=75,
            speed=62,
            fielding={pos: field_val},
            actual_star=star,
            salary=salary,
            prev_salary=prev_salary,
            growth_ceilings=ceilings if ceilings is not None else [75] * 8,
            batter_stats=BatterStats(
                games=110, pa=pa, bb=bb, hr=hr, singles=max(0, hits - hr - 18), doubles=16, triples=2
            ),
        )
        classify_player(p)
        return p

    def test_contract_flags_and_payroll(self) -> None:
        ctx = LeagueContext(woba=0.310, fip=3.50)
        breakout = self._make_batter(
            "爆發新星", birth_year=2006, salary=1800, star=460, pa=450, hr=28, hits=135, bb=60
        )
        veteran = self._make_batter(
            "衰退老將", birth_year=1995, salary=25000, prev_salary=32000, star=310, pa=200, hr=3, hits=38, bb=10
        )
        cut_guy = self._make_batter(
            "二軍邊緣人", birth_year=2001, is_first=False, salary=700, star=210, ceilings=[52] * 8, pa=10, hr=0, hits=2, bb=0
        )
        report = evaluate_contracts([breakout, veteran, cut_guy], ctx, season_year=2030, budget_cap=40000)
        self.assertEqual(report.total_payroll, 27500)
        self.assertEqual(report.cap_space, 12500)
        self.assertEqual(report.underpaid_count, 1)
        self.assertEqual(report.declining_count, 1)
        self.assertEqual(report.cut_count, 1)
        self.assertEqual(report.cut_savings, 700)
        self.assertEqual(format_salary_jp(54000), "5.40億")
        self.assertEqual(format_salary_jp(700), "700萬")

    def test_contract_older_rookie_tenure_protection(self) -> None:
        ctx = LeagueContext(woba=0.310, fip=3.50)
        # 25 歲社會人新秀（入隊第 1 年，二軍低星低潛力）-> 不應判定為滯留二軍/戰力外
        rookie_y1 = self._make_batter(
            "社會人新秀", birth_year=2005, entry_year=2030, is_first=False, salary=1000, star=230, ceilings=[55] * 8, pa=10, hr=0, hits=2, bb=0
        )
        # 25 歲大齡二年級生（入隊第 2 年，二軍具基本星等）-> 歸類重點育成
        rookie_y2 = self._make_batter(
            "大齡二年級", birth_year=2005, entry_year=2029, is_first=False, salary=1200, star=270, ceilings=[60] * 8, pa=15, hr=0, hits=3, bb=1
        )
        # 26 歲入隊第 3 年仍滯留二軍 -> 判定為戰力外候補
        stalled_y3 = self._make_batter(
            "三年滯留二軍", birth_year=2004, entry_year=2028, is_first=False, salary=800, star=220, ceilings=[55] * 8, pa=10, hr=0, hits=2, bb=0
        )
        # 28 歲洋將入隊第 1 年即滯留二軍低表現 -> 不享本土新秀保護期，仍為戰力外候補
        foreign_bust = self._make_batter(
            "低迷洋砲", birth_year=2002, entry_year=2030, is_first=False, is_foreign=True, salary=8000, star=250, ceilings=[55] * 8, pa=10, hr=0, hits=1, bb=0
        )

        report = evaluate_contracts(
            [rookie_y1, rookie_y2, stalled_y3, foreign_bust],
            ctx,
            season_year=2030,
        )
        by_name = {e.player.name: e for e in report.evaluations}

        self.assertEqual(by_name["社會人新秀"].years_in_pro, 1)
        self.assertEqual(by_name["社會人新秀"].flag, "STANDARD")
        self.assertIn("入隊第1年", by_name["社會人新秀"].reason)

        self.assertEqual(by_name["大齡二年級"].years_in_pro, 2)
        self.assertEqual(by_name["大齡二年級"].flag, "DEVELOP")
        self.assertIn("入隊第2年", by_name["大齡二年級"].reason)

        self.assertEqual(by_name["三年滯留二軍"].years_in_pro, 3)
        self.assertEqual(by_name["三年滯留二軍"].flag, "CUT_CANDIDATE")
        self.assertIn("入隊第3年", by_name["三年滯留二軍"].reason)
        self.assertIn("滯留二軍", by_name["三年滯留二軍"].reason)

        self.assertEqual(by_name["低迷洋砲"].years_in_pro, 1)
        self.assertEqual(by_name["低迷洋砲"].flag, "CUT_CANDIDATE")
        self.assertEqual(report.cut_count, 2)

    def test_draft_board_urgent_fit_detection(self) -> None:
        # 3B 主力 35 歲、無 <=24 歲接班人 -> 應判定 3B 為 Urgent Gap
        old_3b = self._make_batter("老三壘", pos="3B", birth_year=1995, star=360)
        prospect_3b = self._make_batter("選秀三壘", team_id=2, pos="3B", birth_year=2010, star=340, ceilings=[84] * 8)
        board = build_draft_board([old_3b], season_year=2030, prospect_pool=[prospect_3b])
        self.assertIn("3B", board.urgent_positions)
        self.assertTrue(board.prospects[0].is_urgent_fit)
        self.assertEqual(board.prospects[0].tag, "[Urgent Fit]")

    def test_fa_target_upgrade_evaluation(self) -> None:
        ctx = LeagueContext(woba=0.310, fip=3.50)
        our_rp = Player(
            name="本隊中繼", team_id=1, main_position="P", is_first_team=True,
            velocity=148, stamina=42, actual_star=340, salary=4000,
            pitch_slots=[PitchSlot(0, 45, 4), PitchSlot(4, 42, 4)],
            pitcher_stats=PitcherStats(games=40, outs=120, so=32, bb=16, hr=5, er=18),
        )
        fa_star = Player(
            name="藤平 尚真", team_id=9, main_position="P", is_first_team=True,
            velocity=156, stamina=45, actual_star=470, salary=15000,
            pitch_slots=[PitchSlot(0, 56, 5), PitchSlot(12, 54, 5), PitchSlot(4, 48, 4)],
            pitcher_stats=PitcherStats(games=55, outs=165, so=78, bb=12, hr=2, er=9),
        )
        classify_player(our_rp)
        classify_player(fa_star)
        evals = evaluate_fa_targets([our_rp], [fa_star], ctx, season_year=2030)
        self.assertEqual(len(evals), 1)
        self.assertGreater(evals[0].net_star_upgrade, 100)
        self.assertEqual(evals[0].verdict, "強烈推薦網羅")

    def test_protection_list_exemptions_and_steal_recommendation(self) -> None:
        roster: list[Player] = [
            self._make_batter("洋砲", is_foreign=True, star=520),
            self._make_batter("本季新秀", entry_year=2030, birth_year=2008, star=350),
        ]
        for i in range(32):
            roster.append(
                self._make_batter(
                    f"本土選手{i}",
                    pos="SS" if i < 2 else "LF",
                    birth_year=2000 + (i % 8),
                    entry_year=2024,
                    star=480 - i * 8,
                    is_first=(i < 20),
                )
            )
        report = build_protection_list(roster, season_year=2030, limit=28)
        self.assertEqual(len(report.exempt), 2)
        self.assertEqual(len(report.protected), 28)
        self.assertEqual(len(report.exposed), 4)

        # 模擬從對手未保護名單搶人
        steals = recommend_compensation_steals(roster, [self._make_batter("我方老外野", pos="LF", birth_year=1994)], season_year=2030)
        self.assertEqual(len(steals), 4)
        self.assertTrue(steals[0].rival_rank >= 29)

    def test_table_numeric_sort_keys(self) -> None:
        from ui.offseason_views import parse_table_sort_key

        self.assertEqual(parse_table_sort_key("sal", "5.40億"), 54000.0)
        self.assertEqual(parse_table_sort_key("sal", "850萬"), 850.0)
        self.assertEqual(parse_table_sort_key("fair", "1,200萬"), 1200.0)
        self.assertIsNone(parse_table_sort_key("sal", "-"))
        self.assertEqual(parse_table_sort_key("ceil", "A85"), 85)
        self.assertIsNone(parse_table_sort_key("ceil", "-"))
        self.assertEqual(parse_table_sort_key("star", "~810"), 810)
        self.assertEqual(parse_table_sort_key("age", "26"), 26)
        self.assertEqual(parse_table_sort_key("perf", "wRC+ 142 (450PA)"), 142.0)
        self.assertEqual(parse_table_sort_key("perf", "FIP 2.65 (150IP)"), 2.65)
        self.assertIsNone(parse_table_sort_key("perf", "-"))
        self.assertEqual(parse_table_sort_key("squad", "一軍"), 1)
        self.assertEqual(parse_table_sort_key("squad", "二軍"), 2)

    def test_unified_market_overseas_and_domestic_fa_badges_and_two_way(self) -> None:
        ctx = LeagueContext(woba=0.310, fip=3.50)
        our_sp = Player(
            name="本隊先發", team_id=1, main_position="P", is_first_team=True,
            velocity=148, stamina=72, actual_star=390, salary=8000,
            pitch_slots=[PitchSlot(0, 46, 4), PitchSlot(4, 42, 4)],
        )
        our_rf = self._make_batter("本隊右外", team_id=1, pos="RF", star=370, salary=5000)
        classify_player(our_sp)

        # 模擬 12 人母隊薪資名單以驗證 FA A/B/C 級判定
        origin_roster = [
            self._make_batter(f"樂天選手{i}", team_id=9, pos="LF", salary=30000 - i * 2000, star=350)
            for i in range(12)
        ]

        ohtani = Player(
            name="大谷 翔平", team_id=57, origin_team_id=None, main_position="P",
            birth_year=1994, velocity=162, stamina=81, recovery=57,
            contact_r=30, contact_l=47, power=62, speed=75,
            fielding={"RF": 48}, actual_star=536, salary=32000,
            pitch_slots=[PitchSlot(0, 48, 2), PitchSlot(19, 53, 3)],
            red_traits=["strikeout"], market_type="OVERSEAS_RETURN", market_status_raw=4,
        )
        fa_fujihira = Player(
            name="藤平 尚真", team_id=6, origin_team_id=6, main_position="P",
            birth_year=1998, velocity=158, stamina=45, recovery=75,
            actual_star=446, salary=10000,
            pitch_slots=[PitchSlot(0, 56, 5), PitchSlot(12, 54, 5)],
            market_type="DOMESTIC_FA", market_status_raw=1,
        )
        fa_a = self._make_batter(
            "A級強打", team_id=9, pos="SS", birth_year=2002, star=460, salary=28000
        )
        fa_a.market_type = "DOMESTIC_FA"
        fa_a.market_status_raw = 1
        fa_a.origin_team_id = 9

        fa_c = self._make_batter(
            "C級外野", team_id=9, pos="RF", birth_year=1999, star=360, salary=2000
        )
        fa_c.market_type = "DOMESTIC_FA"
        fa_c.market_status_raw = 1
        fa_c.origin_team_id = 9

        # 現役名單球員（無市場狀態碼）在 require_market_status=True 時不得滲漏進入市場評估
        active_roster_leak = self._make_batter("現役主力", team_id=0, pos="3B", star=520, salary=30000)

        classify_player(ohtani)
        classify_player(fa_fujihira)

        evals = evaluate_fa_targets(
            [our_sp, our_rf],
            [ohtani, fa_fujihira, fa_a, fa_c, active_roster_leak],
            ctx,
            season_year=2030,
            all_league_players=origin_roster,
            budget_cap=450_000,
            require_market_status=True,
        )
        by_name = {e.player.name: e for e in evals}
        self.assertNotIn("現役主力", by_name)

        ev_o = by_name["大谷 翔平"]
        self.assertEqual(ev_o.origin_team, "旅外歸國 (無所屬)")
        self.assertEqual(ev_o.market_badge, "[旅外歸國 - 無補償]")
        self.assertTrue(ev_o.is_two_way)
        self.assertGreater(ev_o.two_way_bonus, 0.0)
        self.assertIn("投:", ev_o.pitch_mix_summary)
        self.assertIn("打:", ev_o.pitch_mix_summary)
        self.assertIn("3.20億", ev_o.payroll_impact_text)

        ev_f = by_name["藤平 尚真"]
        self.assertEqual(ev_f.origin_team, "樂天")

        ev_a = by_name["A級強打"]
        self.assertEqual(ev_a.origin_team, "歐力士")
        self.assertEqual(ev_a.fa_rank, "A")
        self.assertEqual(ev_a.market_badge, "[FA - A級 (需補償)]")

        ev_c = by_name["C級外野"]
        self.assertEqual(ev_c.fa_rank, "C")
        self.assertEqual(ev_c.market_badge, "[FA - C級 (無補償)]")

    def test_free_agent_binary_decision_domestic_cp_and_roster_cap(self) -> None:
        from core.offseason_engine import evaluate_free_agent_pool

        our_sp = Player(
            name="本隊先發", team_id=1, main_position="P", is_first_team=True,
            velocity=146, stamina=68, actual_star=340, salary=5000,
            pitch_slots=[PitchSlot(0, 44, 4), PitchSlot(4, 40, 4)],
        )
        classify_player(our_sp)

        morishita = Player(
            name="森下 暢仁", team_id=11, origin_team_id=11, main_position="P",
            birth_year=1997, velocity=151, stamina=72, actual_star=363,
            salary=14000, ask_salary=8400, is_foreign=False,
            pitch_slots=[PitchSlot(0, 50, 5), PitchSlot(6, 46, 5)],
            market_type="FREE_AGENT", market_status_raw=2,
        )
        espinosa = Player(
            name="エスピノーザ", team_id=9, origin_team_id=9, main_position="P",
            birth_year=1998, velocity=157, stamina=75, actual_star=425,
            salary=8400, ask_salary=22000, is_foreign=True,
            pitch_slots=[PitchSlot(0, 54, 4), PitchSlot(10, 48, 4)],
            market_type="FREE_AGENT", market_status_raw=3,
        )
        weak_filler = Player(
            name="邊緣老將", team_id=0, origin_team_id=0, main_position="P",
            birth_year=1990, velocity=138, stamina=40, actual_star=210,
            salary=2000, ask_salary=1500, is_foreign=False,
            pitch_slots=[PitchSlot(0, 35, 3)],
            market_type="FREE_AGENT", market_status_raw=2,
        )
        for p in (morishita, espinosa, weak_filler):
            classify_player(p)

        report = evaluate_free_agent_pool(
            [our_sp],
            [espinosa, weak_filler, morishita],
            season_year=2031,
            roster_cap=70,
            foreign_limit=4,
        )
        by_name = {d.player.name: d for d in report.decisions}

        # 本土高CP值應排在 [簽約] 首位且使用固定 Ask 年俸（無加價倍率）
        self.assertEqual(report.decisions[0].player.name, "森下 暢仁")
        self.assertEqual(by_name["森下 暢仁"].decision, "[簽約]")
        self.assertEqual(by_name["森下 暢仁"].tag, "[本土高CP值]")
        self.assertEqual(by_name["森下 暢仁"].ask_salary, 8400)

        self.assertEqual(by_name["エスピノーザ"].decision, "[簽約]")
        self.assertEqual(by_name["エスピノーザ"].tag, "[洋將補洞]")
        self.assertEqual(by_name["エスピノーザ"].ask_salary, 22000)

        self.assertEqual(by_name["邊緣老將"].decision, "[不簽]")

        # 支配下已滿 (70/70) 時所有目標皆應輸出 [不簽]
        full_roster = [our_sp] * 70
        full_report = evaluate_free_agent_pool(
            full_roster,
            [morishita, espinosa],
            season_year=2031,
            roster_cap=70,
        )
        self.assertEqual(full_report.roster_slots_left, 0)
        self.assertTrue(all(d.decision == "[不簽]" for d in full_report.decisions))

    def test_diagnose_team_needs_and_foreign_quota(self) -> None:
        from core.offseason_engine import diagnose_team_needs

        ctx = LeagueContext(woba=0.310, fip=3.50)
        # 3 名一軍洋投 (觸發投洋上限 3) + 1 名二軍洋砲 (不佔一軍格)
        foreign_p1 = Player(
            name="洋投A", team_id=1, main_position="P", is_first_team=True, is_foreign=True,
            birth_year=1998, velocity=154, stamina=72, actual_star=410,
            pitch_slots=[PitchSlot(0, 50, 5), PitchSlot(4, 48, 5)],
            pitcher_stats=PitcherStats(games=22, games_started=22, outs=390, so=130, bb=30, hr=8, er=42),
        )
        foreign_p2 = Player(
            name="洋投B", team_id=1, main_position="P", is_first_team=True, is_foreign=True,
            birth_year=1999, velocity=155, stamina=45, actual_star=395,
            pitch_slots=[PitchSlot(0, 52, 4), PitchSlot(12, 48, 4)],
            pitcher_stats=PitcherStats(games=50, outs=150, so=60, bb=18, hr=4, er=14),
        )
        foreign_p3 = Player(
            name="洋投C", team_id=1, main_position="P", is_first_team=True, is_foreign=True,
            birth_year=2000, velocity=156, stamina=40, actual_star=390,
            pitch_slots=[PitchSlot(0, 52, 5), PitchSlot(4, 46, 5)],
            pitcher_stats=PitcherStats(games=45, outs=135, saves=25, so=55, bb=12, hr=3, er=12),
        )
        # 一壘主力 35 歲、★320、低 wRC+，且無 <=23 歲高潛力新星 -> 應同時觸發即戰力與潛力空缺
        weak_1b = self._make_batter(
            "老一壘", pos="1B", birth_year=1995, star=320, pa=300, hr=4, hits=62, bb=15, ceilings=[55] * 8
        )
        # 游擊有 21 歲潛力 A (82) 新秀 -> 游擊不應為潛力空缺
        young_ss = self._make_batter(
            "潛力游擊", pos="SS", birth_year=2009, is_first=False, star=290, ceilings=[82] * 8, field_val=68
        )
        for p in (foreign_p1, foreign_p2, foreign_p3):
            classify_player(p)

        report = diagnose_team_needs([foreign_p1, foreign_p2, foreign_p3, weak_1b, young_ss], ctx, season_year=2030)
        self.assertEqual(report.quota.first_team_foreign, 3)
        self.assertEqual(report.quota.first_team_pitchers, 3)
        self.assertFalse(report.quota.can_add_pitcher_1gun)
        self.assertTrue(report.quota.can_add_batter_1gun)

        gap_map = {g.position: g for g in report.gaps}
        self.assertTrue(gap_map["1B"].is_immediate_gap)
        self.assertTrue(gap_map["1B"].is_farm_gap)
        self.assertIn("極度缺乏即戰力", gap_map["1B"].gap_tags)
        self.assertIn("可培養潛力空缺", gap_map["1B"].gap_tags)
        self.assertFalse(gap_map["SS"].is_farm_gap)

    def test_dual_track_foreign_scout_modes_and_penalties(self) -> None:
        from core.offseason_engine import (
            FOREIGN_SCOUT_MODE_FARM,
            FOREIGN_SCOUT_MODE_IMMEDIATE,
            evaluate_foreign_scout_pool,
        )

        ctx = LeagueContext(woba=0.310, fip=3.50)
        weak_1b = self._make_batter("弱一壘", pos="1B", birth_year=1994, star=310, pa=250, hr=3, hits=50, bb=10)

        clean_1b = self._make_batter(
            "CleanSlugger", team_id=57, pos="1B", birth_year=2002, is_foreign=True,
            star=415, ceilings=[78] * 8, field_val=62,
        )
        clean_1b.blue_traits = ["パワーヒッター"]

        dirty_1b = self._make_batter(
            "RedTraitSlugger", team_id=57, pos="1B", birth_year=2002, is_foreign=True,
            star=425, ceilings=[78] * 8, field_val=62,
        )
        dirty_1b.red_traits = ["strikeout", "chance_x"]

        young_gem = self._make_batter(
            "YoungGem", team_id=57, pos="1B", birth_year=2009, is_foreign=True,
            star=255, ceilings=[84] * 8, field_val=60,
        )
        old_low_headroom = self._make_batter(
            "OldLowHeadroom", team_id=57, pos="1B", birth_year=2003, is_foreign=True,
            star=360, ceilings=[70] * 8, field_val=60,
        )

        # Mode A: 乾淨洋砲應反超帶致命紅特的洋砲並獲得 [極缺即戰力補洞]
        rep_a = evaluate_foreign_scout_pool(
            [weak_1b],
            [dirty_1b, clean_1b, young_gem],
            ctx,
            mode=FOREIGN_SCOUT_MODE_IMMEDIATE,
            position_filter="1B",
            season_year=2030,
        )
        self.assertEqual(rep_a.candidates[0].player.name, "CleanSlugger")
        self.assertEqual(rep_a.candidates[0].tag, "[極缺即戰力補洞]")
        self.assertGreater(rep_a.candidates[0].scout_score, rep_a.candidates[1].scout_score)

        # Mode B: 僅保留 Age <= 23 且 Potential - Star >= 80
        rep_b = evaluate_foreign_scout_pool(
            [weak_1b],
            [clean_1b, young_gem, old_low_headroom],
            ctx,
            mode=FOREIGN_SCOUT_MODE_FARM,
            season_year=2030,
        )
        self.assertEqual(len(rep_b.candidates), 1)
        self.assertEqual(rep_b.candidates[0].player.name, "YoungGem")
        self.assertEqual(rep_b.candidates[0].tag, "[二軍養成潛力股]")
        self.assertGreaterEqual(rep_b.candidates[0].growth_headroom, 80)

        # Mode B (0xE90 精簡洋將表無 growth_ceiling): 23 歲新洋將應以推估門檻保留，34 歲老將仍被排除
        compact_young = self._make_batter(
            "CompactYoung23", team_id=57, pos="2B", birth_year=2007, is_foreign=True,
            star=289, ceilings=[], field_val=60,
        )
        compact_old = self._make_batter(
            "CompactVet34", team_id=57, pos="2B", birth_year=1996, is_foreign=True,
            star=335, ceilings=[], field_val=62,
        )
        rep_b_compact = evaluate_foreign_scout_pool(
            [weak_1b],
            [compact_young, compact_old],
            ctx,
            mode=FOREIGN_SCOUT_MODE_FARM,
            season_year=2030,
        )
        self.assertEqual([c.player.name for c in rep_b_compact.candidates], ["CompactYoung23"])
        self.assertIn("潛力推估", rep_b_compact.candidates[0].reason)

    def test_spring_camp_planner_conversion_trait_fix_and_stat_focus(self) -> None:
        from core.offseason_engine import generate_spring_camp_plans
        from ui.offseason_views import parse_table_sort_key

        # 1. 高打擊低守備游擊手 -> コンバート (SS -> 3B/OF)
        bat_first_ss = self._make_batter(
            "強打弱守游擊", pos="SS", birth_year=2004, star=370, field_val=45
        )
        bat_first_ss.arm = 68

        # 2. 低體力先發 (Stamina <= D) -> コンバート (SP -> RP)
        low_sta_sp = Player(
            name="低體力先發", team_id=1, main_position="P", is_first_team=True,
            birth_year=2003, velocity=152, stamina=54, actual_star=355,
            assigned_role="SP",
            pitch_slots=[PitchSlot(0, 50, 4), PitchSlot(4, 46, 4)],
            pitcher_stats=PitcherStats(games=15, games_started=15, outs=210),
        )
        classify_player(low_sta_sp)

        # 3. 一軍終結者帶致命紅特 (一發/四球) -> 特能習得・赤特消去 (P1)
        closer_red = Player(
            name="紅特守護神", team_id=1, main_position="P", is_first_team=True,
            birth_year=2000, velocity=156, stamina=42, actual_star=430,
            assigned_role="CL", red_traits=["hr_prone", "walks"],
            pitch_slots=[PitchSlot(0, 56, 5), PitchSlot(12, 52, 5)],
        )
        classify_player(closer_red)

        # 4. <=24 歲高潛力新星 (Headroom >= 80) -> 基礎能力強化
        prospect = self._make_batter(
            "高潛新星", pos="CF", birth_year=2008, is_first=False, star=240,
            ceilings=[82] * 8, field_val=64,
        )

        # 5. 資深主力無紅特 -> 狀態維持
        vet = self._make_batter(
            "老牌主力", pos="LF", birth_year=1996, is_first=True, star=410,
            ceilings=[74] * 8, field_val=60,
        )

        report = generate_spring_camp_plans(
            [bat_first_ss, low_sta_sp, closer_red, prospect, vet],
            season_year=2030,
        )
        self.assertEqual(len(report.plans), 5)
        by_name = {pl.player.name: pl for pl in report.plans}

        self.assertEqual(by_name["強打弱守游擊"].category, "CONVERSION")
        self.assertIn("SS →", by_name["強打弱守游擊"].recommendation)

        self.assertEqual(by_name["低體力先發"].category, "CONVERSION")
        self.assertIn("SP → RP", by_name["低體力先發"].recommendation)

        self.assertEqual(by_name["紅特守護神"].category, "TRAIT_FIX")
        self.assertEqual(by_name["紅特守護神"].priority, 1)

        self.assertEqual(by_name["高潛新星"].category, "STAT_FOCUS")
        self.assertGreaterEqual(by_name["高潛新星"].growth_headroom, 80)

        self.assertEqual(by_name["老牌主力"].category, "MAINTENANCE")

        # 驗證新表格欄位的數值排序解析
        self.assertEqual(parse_table_sort_key("prio", "P1"), 1)
        self.assertEqual(parse_table_sort_key("headroom", "+152★"), 152)
        self.assertEqual(parse_table_sort_key("ceil", "B75 (★413)"), 75)
        self.assertEqual(parse_table_sort_key("vel", "154"), 154)
        self.assertEqual(parse_table_sort_key("sta", "B72"), 72)
        self.assertEqual(parse_table_sort_key("rec", "C62"), 62)
        self.assertEqual(parse_table_sort_key("pitches", "5"), 5)
        self.assertEqual(parse_table_sort_key("con", "A81"), 81)
        self.assertEqual(parse_table_sort_key("pwr", "S90"), 90)
        self.assertEqual(parse_table_sort_key("spd", "D58"), 58)
        self.assertEqual(parse_table_sort_key("arm", "B74"), 74)
        self.assertEqual(parse_table_sort_key("fld", "C66"), 66)
        self.assertIsNone(parse_table_sort_key("vel", "-"))

    def test_filter_drafted_prospects_removes_signed_and_marked_rookies(self) -> None:
        from core.constants import DRAFT_POOL_TEAM_ID
        from core.offseason_engine import filter_drafted_prospects

        p_taken_name = Player(name="三浦 龍生", team_id=DRAFT_POOL_TEAM_ID, birth_year=2010, player_uid=26643)
        p_taken_uid = Player(name="芹田 琉希", team_id=DRAFT_POOL_TEAM_ID, birth_year=2005, player_uid=25582)
        p_manual = Player(name="高松 健琉", team_id=DRAFT_POOL_TEAM_ID, birth_year=2009, player_uid=24918)
        p_left = Player(name="沼尻 凜太朗", team_id=DRAFT_POOL_TEAM_ID, birth_year=2013, player_uid=25661)

        roster = [
            Player(name="三浦 龍生", team_id=5, birth_year=2010, player_uid=101777),
            Player(name="改名 測試", team_id=1, birth_year=2005, player_uid=25582),
        ]

        remaining, removed = filter_drafted_prospects(
            [p_taken_name, p_taken_uid, p_manual, p_left],
            roster,
            drafted_keys={("高松 健琉", 2009)},
        )
        self.assertEqual([p.name for p in remaining], ["沼尻 凜太朗"])
        self.assertEqual([p.name for p in removed], ["三浦 龍生", "芹田 琉希", "高松 健琉"])

    def test_match_draft_position_group_filters(self) -> None:
        from core.models import PitcherRole, PlayerCategory
        from core.offseason_engine import match_draft_position_group

        sp = Player(
            name="先發新秀", team_id=57, main_position="P",
            category=PlayerCategory.PITCHER, pitcher_role=PitcherRole.SP,
            stamina=72, pitcher_aptitude={"SP": "◎", "MR": "-", "CL": "-"},
        )
        rp = Player(
            name="後援新秀", team_id=57, main_position="P",
            category=PlayerCategory.PITCHER, pitcher_role=PitcherRole.RP,
            stamina=40, pitcher_aptitude={"SP": "-", "MR": "◎", "CL": "○"},
        )
        catcher = Player(name="捕手新秀", team_id=57, main_position="C", category=PlayerCategory.BATTER, fielding={"C": 60})
        corner = Player(name="三壘新秀", team_id=57, main_position="3B", category=PlayerCategory.BATTER, fielding={"3B": 62})
        middle = Player(name="游擊新秀", team_id=57, main_position="SS", category=PlayerCategory.BATTER, fielding={"SS": 65})
        outfield = Player(name="中外新秀", team_id=57, main_position="CF", category=PlayerCategory.BATTER, fielding={"CF": 68})

        self.assertTrue(match_draft_position_group(sp, "先發", "SP"))
        self.assertFalse(match_draft_position_group(sp, "後援", "SP"))
        self.assertTrue(match_draft_position_group(rp, "後援", "RP"))
        self.assertFalse(match_draft_position_group(rp, "先發", "RP"))
        self.assertTrue(match_draft_position_group(catcher, "捕手", "C"))
        self.assertTrue(match_draft_position_group(corner, "角落內野", "3B"))
        self.assertFalse(match_draft_position_group(corner, "中線內野", "3B"))
        self.assertTrue(match_draft_position_group(middle, "中線內野", "SS"))
        self.assertTrue(match_draft_position_group(outfield, "外野", "CF"))
        self.assertFalse(match_draft_position_group(outfield, "捕手", "CF"))

    def test_draft_salary_tier_classification_and_sort(self) -> None:
        from core.offseason_engine import classify_draft_salary_tier
        from ui.offseason_views import parse_table_sort_key

        # 實機 4 錨點驗證：寺山(1億, 有關注) / 西田(5千萬, 無關注) / 横須賀(<=250) / 香取(3千萬, 即使未來★高)
        self.assertEqual(classify_draft_salary_tier(281, 66, future_star=374, has_attention=True), ("1億級", 10_000))
        self.assertEqual(classify_draft_salary_tier(325, 72, future_star=445, has_attention=False), ("1億級", 10_000))
        self.assertEqual(classify_draft_salary_tier(312, 66, future_star=386, has_attention=False), ("5千萬級", 5_000))
        self.assertEqual(classify_draft_salary_tier(205, 68, future_star=452, has_attention=False), ("3千萬級", 3_000))

        self.assertEqual(parse_table_sort_key("bonus", "1億級"), 10_000.0)
        self.assertEqual(parse_table_sort_key("bonus", "5千萬級"), 5_000.0)
        self.assertEqual(parse_table_sort_key("bonus", "3千萬級"), 3_000.0)

    def test_drafted_picks_update_urgent_needs_single_slot_and_pitchers(self) -> None:
        from core.offseason_engine import DraftPick, detect_team_gaps

        old_3b = self._make_batter("老三壘", pos="3B", birth_year=1995, star=310, field_val=50)
        old_ss = self._make_batter("老游擊", pos="SS", birth_year=1995, star=340, field_val=60)
        old_sp = Player(
            name="老王牌", team_id=1, main_position="P", is_first_team=True,
            birth_year=1995, velocity=146, stamina=72, actual_star=310,
            pitch_slots=[PitchSlot(0, 45, 4), PitchSlot(4, 42, 4)],
            pitcher_aptitude={"SP": "◎", "MR": "-", "CL": "-"},
        )
        classify_player(old_sp)
        roster = [old_3b, old_ss, old_sp]

        pick_3b = self._make_batter("一巡三壘", team_id=57, pos="3B", birth_year=2011, star=240, ceilings=[])
        other_3b = self._make_batter("重複三壘", team_id=57, pos="3B", birth_year=2010, star=260, ceilings=[])
        util_3b_ss = self._make_batter("內野工具", team_id=57, pos="3B", birth_year=2010, star=255, ceilings=[])
        util_3b_ss.fielding = {"3B": 62, "SS": 58}

        # 未選秀前：3B 與 SS 皆為急迫缺口
        before = build_draft_board(roster, season_year=2030, prospect_pool=[other_3b, util_3b_ss])
        self.assertIn("3B", before.urgent_positions)
        self.assertIn("SS", before.urgent_positions)
        before_by_name = {f.player.name: f for f in before.prospects}
        self.assertTrue(before_by_name["重複三壘"].is_urgent_fit)
        self.assertEqual(before_by_name["重複三壘"].tag, "[Urgent Fit]")

        # 本隊選入 1 名 3B 後：3B 立即解除急迫、另一名純 3B 改標「本屆已補」、工具人改配對至仍急迫的 SS
        after = build_draft_board(
            roster,
            season_year=2030,
            prospect_pool=[other_3b, util_3b_ss],
            drafted_picks=[DraftPick(player=pick_3b, position="3B", round_num=1)],
        )
        self.assertNotIn("3B", after.urgent_positions)
        self.assertIn("SS", after.urgent_positions)
        gap_3b = next(g for g in after.gaps if g.position == "3B")
        self.assertEqual(gap_3b.drafted_count, 1)
        self.assertEqual(gap_3b.drafted_names, ["一巡三壘"])
        self.assertEqual(gap_3b.young_successor_count, 1)
        self.assertIn("本屆已選1人(一巡三壘)", gap_3b.reason)
        self.assertFalse(gap_3b.is_urgent)

        after_by_name = {f.player.name: f for f in after.prospects}
        self.assertFalse(after_by_name["重複三壘"].is_urgent_fit)
        self.assertEqual(after_by_name["重複三壘"].tag, "本屆已補")
        self.assertEqual(after_by_name["內野工具"].matched_position, "SS")
        self.assertTrue(after_by_name["內野工具"].is_urgent_fit)

        # 多槽位 SP：選 1 人降低急迫度，選滿 2 人必解除急迫
        sp_before = next(g for g in detect_team_gaps(roster, season_year=2030) if g.position == "SP")
        sp_pick1 = Player(name="先發一巡", team_id=57, main_position="P", birth_year=2011, stamina=70, actual_star=250)
        sp_pick2 = Player(name="先發二巡", team_id=57, main_position="P", birth_year=2010, stamina=68, actual_star=245)
        classify_player(sp_pick1)
        classify_player(sp_pick2)
        sp_after1 = next(
            g for g in detect_team_gaps(roster, season_year=2030, drafted_picks=[DraftPick(sp_pick1, "SP", 1)])
            if g.position == "SP"
        )
        sp_after2 = next(
            g for g in detect_team_gaps(
                roster,
                season_year=2030,
                drafted_picks=[DraftPick(sp_pick1, "SP", 1), DraftPick(sp_pick2, "SP", 2)],
            )
            if g.position == "SP"
        )
        self.assertLess(sp_after1.urgency_score, sp_before.urgency_score)
        self.assertFalse(sp_after2.is_urgent)
        self.assertEqual(sp_after2.drafted_count, 2)

        # 若該球員已入隊於 team_players，不可重複計算
        joined = self._make_batter("一巡三壘", team_id=1, pos="3B", birth_year=2011, star=260, ceilings=[75] * 8)
        dedup_gap = next(
            g for g in detect_team_gaps(
                roster + [joined],
                season_year=2030,
                drafted_picks=[DraftPick(player=pick_3b, position="3B", round_num=1)],
            )
            if g.position == "3B"
        )
        self.assertEqual(dedup_gap.drafted_count, 0)

    def test_scouting_view_draft_picks_ui_workflow(self) -> None:
        import tkinter as tk
        from ui.offseason_views import ScoutingRadarView

        root = tk.Tk()
        root.withdraw()
        try:
            view = ScoutingRadarView(root, on_inspect_player=lambda _p: None)
            old_3b = self._make_batter("老三壘", team_id=1, pos="3B", birth_year=1995, star=310, field_val=50)
            old_ss = self._make_batter("老游擊", team_id=1, pos="SS", birth_year=1995, star=340, field_val=60)
            p1 = self._make_batter("指名三壘", team_id=57, pos="3B", birth_year=2011, star=270, ceilings=[])
            p1.fielding = {"3B": 65, "SS": 55}
            p2 = self._make_batter("他隊選走", team_id=57, pos="CF", birth_year=2011, star=265, ceilings=[])
            p2.draft_picked_round = 1
            p3 = self._make_batter("剩餘三壘", team_id=57, pos="3B", birth_year=2010, star=260, ceilings=[])

            view.update_data(
                [old_3b, old_ss],
                selected_team_id=1,
                season_year=2030,
                league_ctx=LeagueContext(),
            )
            view.set_draft_pool([p1, p2, p3])
            self.assertEqual(len(view._picked_tree.tree.get_children()), 0)
            self.assertEqual(len(view._draft_tree.tree.get_children()), 3)

            # 選入本隊 -> 移出候選池、加入已選名單、3B 急迫度更新
            view._add_my_draft_pick(p1, preferred_pos="3B")
            self.assertEqual(len(view._my_draft_picks), 1)
            self.assertEqual(len(view._picked_tree.tree.get_children()), 1)
            self.assertEqual(len(view._draft_tree.tree.get_children()), 2)
            self.assertIn("3B×1", view._picked_header_lbl.cget("text"))

            # 切換培養守位 3B -> SS
            view._change_my_draft_pick_position(p1, "SS")
            self.assertEqual(view._my_draft_picks[0].position, "SS")
            self.assertIn("SS×1", view._picked_header_lbl.cget("text"))

            # 背景同步移出 p2 -> 自動記錄到可認領清單
            view.apply_draft_sync([p1, p3], [p2])
            self.assertEqual([p.name for p in view._removed_draft_prospects], ["他隊選走"])

            # 撤銷指名 p1 -> 回到候選池
            view._remove_my_draft_pick(p1)
            self.assertEqual(len(view._my_draft_picks), 0)
            self.assertEqual(len(view._picked_tree.tree.get_children()), 0)
            self.assertEqual(len(view._draft_tree.tree.get_children()), 2)
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
