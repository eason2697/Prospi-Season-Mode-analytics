"""UI 渲染效能重構回歸測試：Dirty-Flag 延遲刷新、Treeview 原地排序、元件複用與 Depth Chart 快取。"""

from __future__ import annotations

import tkinter as tk
import unittest
from unittest.mock import patch

from core.depth_chart import build_team_depth_chart
from core.models import LeagueContext
from core.offseason_engine import (
    detect_team_gaps,
    diagnose_team_needs,
    evaluate_fa_targets,
    evaluate_free_agent_pool,
)
from data_source.memory_loader import generate_sample_players
from ui.app import PlayerDetailPopup, ProspiAnalyticsApp
from ui.components import BG_PANEL, RankBadge


class TestDepthChartCaching(unittest.TestCase):
    """確認核心休賽季分析函式傳入 depth_chart 時不再重複呼叫 build_team_depth_chart。"""

    def test_reuses_passed_depth_chart(self) -> None:
        players = generate_sample_players()
        team_ps = [p for p in players if p.team_id == 0]
        rivals = [p for p in players if p.team_id != 0]
        ctx = LeagueContext()
        dc = build_team_depth_chart(team_ps)

        with patch("core.offseason_engine.build_team_depth_chart") as mock_build:
            gaps = detect_team_gaps(team_ps, depth_chart=dc)
            needs = diagnose_team_needs(team_ps, league_ctx=ctx, depth_chart=dc)
            fa_evals = evaluate_fa_targets(team_ps, rivals[:5], ctx, depth_chart=dc)
            free_report = evaluate_free_agent_pool(team_ps, rivals[:5], depth_chart=dc)

            mock_build.assert_not_called()
            self.assertTrue(len(gaps) > 0)
            self.assertTrue(len(needs.gaps) > 0)
            self.assertEqual(len(fa_evals), 5)
            self.assertEqual(len(free_report.decisions), 5)


class TestUIPerformanceRefactor(unittest.TestCase):
    """端對端驗證主視窗載入範例資料、切換球團、原地排序、主/子分頁延遲渲染與詳情彈窗。"""

    def setUp(self) -> None:
        # 禁止建構時自動啟動背景記憶體掃描執行緒
        self._after_patch = patch.object(ProspiAnalyticsApp, "_start_memory_load", lambda *a, **kw: None)
        self._after_patch.start()
        self.app = ProspiAnalyticsApp()
        self.app.withdraw()
        self.app.update_idletasks()

    def tearDown(self) -> None:
        try:
            self.app.destroy()
        except tk.TclError:
            pass
        self._after_patch.stop()

    def test_dirty_flag_lazy_pages_and_subtabs(self) -> None:
        self.app._load_sample_data()
        # 預設在 war_room：僅 war_room 刷新，其餘 3 個主分頁保持 dirty
        self.assertFalse(self.app._dirty_pages["war_room"])
        self.assertTrue(self.app._dirty_pages["analytics"])
        self.assertTrue(self.app._dirty_pages["team_mgmt"])
        self.assertTrue(self.app._dirty_pages["scouting"])
        self.assertEqual(len(self.app.pitcher_table.tree.get_children()), 0)

        # 切換至 analytics：僅刷新當前作用中的投手子分頁，野手子分頁仍為 dirty
        self.app._select_page("analytics")
        self.assertFalse(self.app._dirty_pages["analytics"])
        self.assertFalse(self.app._analytics_dirty_tabs["投手進階數據表"])
        self.assertTrue(self.app._analytics_dirty_tabs["野手進階數據表"])
        self.assertGreater(len(self.app.pitcher_table.tree.get_children()), 0)
        self.assertEqual(len(self.app.batter_table.tree.get_children()), 0)

        # 切換至野手子分頁後才渲染野手表格
        self.app.tabs.set("野手進階數據表")
        self.app._on_analytics_tab_changed()
        self.assertFalse(self.app._analytics_dirty_tabs["野手進階數據表"])
        self.assertGreater(len(self.app.batter_table.tree.get_children()), 0)

        # 切換至 team_mgmt：僅刷新當前作用中的第一個子分頁
        self.app._select_page("team_mgmt")
        self.assertFalse(self.app._dirty_pages["team_mgmt"])
        tm = self.app.team_mgmt_view
        self.assertFalse(tm._dirty_tabs[tm.TAB_CONTRACT])
        self.assertTrue(tm._dirty_tabs[tm.TAB_PROTECT])
        self.assertTrue(tm._dirty_tabs[tm.TAB_CAMP])
        for tab_name in (tm.TAB_PROTECT, tm.TAB_CAMP):
            tm.tabs.set(tab_name)
            tm._on_tab_changed()
            self.assertFalse(tm._dirty_tabs[tab_name])

        # 切換至 scouting：僅刷新第一個子分頁，其餘 3 個延遲
        self.app._select_page("scouting")
        self.assertFalse(self.app._dirty_pages["scouting"])
        sc = self.app.scouting_view
        self.assertFalse(sc._dirty_tabs[sc.TAB_DRAFT])
        self.assertTrue(sc._dirty_tabs[sc.TAB_FA])
        self.assertTrue(sc._dirty_tabs[sc.TAB_FREE])
        self.assertTrue(sc._dirty_tabs[sc.TAB_FOREIGN])
        for tab_name in (sc.TAB_FA, sc.TAB_FREE, sc.TAB_FOREIGN):
            sc.tabs.set(tab_name)
            sc._on_tab_changed()
            self.assertFalse(sc._dirty_tabs[tab_name])

    def test_treeview_in_place_sort_no_delete_insert(self) -> None:
        self.app._load_sample_data()
        self.app._select_page("analytics")

        pt = self.app.pitcher_table
        initial_iids = list(pt.tree.get_children())
        self.assertGreater(len(initial_iids), 1)

        with patch.object(pt.tree, "delete", side_effect=AssertionError("delete must not be called")) as _, \
             patch.object(pt.tree, "insert", side_effect=AssertionError("insert must not be called")) as _:
            pt._toggle_sort("star")
            after_desc = list(pt.tree.get_children())
            pt._toggle_sort("star")
            after_asc = list(pt.tree.get_children())

        self.assertEqual(set(initial_iids), set(after_desc))
        self.assertEqual(set(initial_iids), set(after_asc))
        self.assertNotEqual(after_desc, after_asc)

        # 確認奇偶列 tag 正確更新
        for idx, iid in enumerate(after_asc):
            tags = pt.tree.item(iid, "tags")
            expected_prefix = "even_" if idx % 2 == 0 else "odd_"
            self.assertTrue(tags and tags[0].startswith(expected_prefix))

        # 驗證 _SimplePlayerTree 同樣原地排序不呼叫 delete/insert
        self.app._select_page("team_mgmt")
        ct = self.app.team_mgmt_view._contract_tree
        c_init = list(ct.tree.get_children())
        self.assertGreater(len(c_init), 1)

        with patch.object(ct.tree, "delete", side_effect=AssertionError("delete must not be called")) as _, \
             patch.object(ct.tree, "insert", side_effect=AssertionError("insert must not be called")) as _:
            ct._toggle_sort("star")
            c_desc = list(ct.tree.get_children())
            ct._toggle_sort("star")
            c_asc = list(ct.tree.get_children())

        self.assertEqual(set(c_init), set(c_desc))
        self.assertEqual(set(c_init), set(c_asc))

    def test_rank_badge_lightweight_and_war_room_widget_pooling(self) -> None:
        self.app._load_sample_data()
        wr = self.app.war_room_view

        # 確認 RankBadge 使用原生 tk.Frame
        cf_card = wr._cards["CF"]
        self.assertIsInstance(cf_card._starter_badge, tk.Frame)
        self.assertIsInstance(cf_card._starter_badge, RankBadge)

        # 記錄初次渲染後的元件參考，切換球團後必須複用相同元件實例（零 destroy）
        starter_name_widget = cf_card._starter_name_lbl
        starter_badge_widget = cf_card._starter_badge
        mound_first_row = wr._mound_card._row_pool[0][0]

        self.app.team_var.set("0: 巨人")
        self.app._on_team_selected("0: 巨人")
        wr._mound_card._handle_tab_change("RP")
        wr._mound_card._handle_tab_change("SP")

        self.assertTrue(starter_name_widget.winfo_exists())
        self.assertTrue(starter_badge_widget.winfo_exists())
        self.assertTrue(mound_first_row.winfo_exists())
        self.assertIs(cf_card._starter_name_lbl, starter_name_widget)
        self.assertIs(cf_card._starter_badge, starter_badge_widget)
        self.assertIs(wr._mound_card._row_pool[0][0], mound_first_row)

        # 確認 PlayerDetailPopup 可正常開啟且 RankBadge 背景與父層一致
        sample_player = self.app._players[0]
        popup = PlayerDetailPopup(self.app, sample_player, season_year=self.app._season_year)
        popup.update_idletasks()
        popup.destroy()

        # 確認 RankBadge 獨立實例化與 set_rating 運作正常
        badge = RankBadge(self.app, value=82, label="測試", fg_color=BG_PANEL)
        self.assertIsInstance(badge, tk.Frame)
        badge.set_rating(value=95)
        self.assertEqual(badge._pill.cget("text"), "S")
        self.assertEqual(badge._val_lbl.cget("text"), "95")
        badge.destroy()


if __name__ == "__main__":
    unittest.main()
