"""職棒野球魂 2026 進階數據分析主介面 (CustomTkinter + ttk.Treeview)。"""

from __future__ import annotations

import threading
import tkinter as tk
from tkinter import filedialog, ttk
from typing import Any, Callable, Optional

import customtkinter as ctk

from core.classifier import format_batter_position_zh, format_pitcher_category_zh
from core.constants import (
    BATTING_STYLE_NAMES,
    DEFAULT_SEASON_YEAR,
    FIELDING_POSITIONS,
    GROWTH_CURVE_ORDER,
    GROWTH_STAGE_ORDER,
    RED_TRAIT_LABELS,
    TEAM_NAMES,
    format_grade_value,
)
from core.depth_chart import PositionDepth, build_team_depth_chart
from core.models import LeagueContext, Player, PlayerCategory
from core.roster_exporter import write_roster_txt
from core.sabermetrics import (
    compute_batter_metrics,
    compute_league_context,
    compute_pitcher_metrics,
)
from data_source.memory_loader import (
    LoadResult,
    MemoryLoadError,
    ProspiMemoryLoader,
    generate_sample_players,
    save_last_team_id,
)
from ui.components import (
    ACCENT,
    BG_CARD,
    BG_DARK,
    BG_PANEL,
    BG_ROW_EVEN,
    BG_ROW_ODD,
    BG_SELECT,
    BG_SIDEBAR,
    BORDER_SUBTLE,
    FG_MUTED,
    FG_TEXT,
    RankBadge,
    ResizableSplitPane,
    attach_adaptive_treeview_columns,
    bind_treeview_horizontal_scroll,
)
from ui.offseason_views import ScoutingRadarView, TeamManagementView
from ui.war_room import WarRoomView

# 條件式列著色文字前景色
FG_ELITE = "#34d399"
FG_UNLUCKY = "#60a5fa"
FG_WARN = "#f87171"
ROW_TIER_COLORS: dict[str, str] = {
    "normal": FG_TEXT,
    "elite": FG_ELITE,
    "unlucky": FG_UNLUCKY,
    "warn": FG_WARN,
}


def _fmt_float(val: Optional[float], decimals: int = 2, suffix: str = "") -> str:
    if val is None:
        return "-"
    return f"{val:.{decimals}f}{suffix}"


def _fmt_rate3(val: Optional[float]) -> str:
    if val is None:
        return "-"
    return f"{val:.3f}"


def _fmt_signed(val: Optional[float], decimals: int = 2) -> str:
    if val is None:
        return "-"
    if abs(val) < 1e-9:
        val = 0.0
    return f"{val:+.{decimals}f}"


def _fmt_int(val: Optional[float]) -> str:
    if val is None:
        return "-"
    return f"{val:.0f}"


def _fmt_red_traits(keys: list[str]) -> str:
    if not keys:
        return "-"
    return " / ".join(RED_TRAIT_LABELS.get(k, k) for k in keys)


def _fmt_blue_traits(traits: list[str]) -> str:
    if not traits:
        return "-"
    return " / ".join(traits)


def _fmt_batting_style(player: Player) -> str:
    if player.category == PlayerCategory.PITCHER:
        return ""
    if 0 <= player.batting_style < len(BATTING_STYLE_NAMES):
        return BATTING_STYLE_NAMES[player.batting_style]
    return ""


def _fmt_player_traits_summary(
    tags: list[str],
    blue_traits: list[str],
    red_traits: list[str],
) -> str:
    """整合分項狀態標籤、所有青特與所有紅特（不含狀態改變類綠特）。"""
    sections: list[str] = []
    if tags:
        sections.append(" / ".join(tags))
    if blue_traits:
        sections.append("青:" + "/".join(blue_traits))
    if red_traits:
        sections.append("紅:" + "/".join(RED_TRAIT_LABELS.get(k, k) for k in red_traits))
    return " | ".join(sections) if sections else "-"


def _fmt_batter_status_and_traits(
    tags: list[str],
    red_traits: list[str],
    blue_traits: Optional[list[str]] = None,
) -> str:
    return _fmt_player_traits_summary(tags, blue_traits or [], red_traits)


def _classify_pitcher_row_tier(outs: int, m: Any) -> str:
    """依達標樣本與優先順序 (elite > unlucky > warn > normal) 判定投手列等級。"""
    if outs < 30:
        return "normal"
    if (m.fip is not None and m.fip <= 2.50) or (
        m.era is not None and m.era <= 2.20 and m.whip is not None and m.whip <= 1.05
    ):
        return "elite"
    if "運氣差" in m.split_tags:
        return "unlucky"
    if (m.fip is not None and m.fip >= 4.50) or (m.era is not None and m.era >= 4.80):
        return "warn"
    return "normal"


def _classify_batter_row_tier(m: Any) -> str:
    """依達標樣本與優先順序 (elite > unlucky > warn > normal) 判定野手列等級。"""
    if m.pa < 30:
        return "normal"
    if (m.wrc_plus is not None and m.wrc_plus >= 135) or (
        m.ops is not None and m.ops >= 0.820
    ):
        return "elite"
    if "衰運" in m.tags:
        return "unlucky"
    if (m.wrc_plus is not None and m.wrc_plus <= 70) or (
        m.ops is not None and m.ops <= 0.580
    ):
        return "warn"
    return "normal"


class PlayerDetailPopup(ctk.CTkToplevel):
    """點擊球員開啟的詳情視窗：守位適性、球種庫與完整特殊能力（青特/紅特/彈道）。"""

    def __init__(
        self,
        master: tk.Misc,
        player: Player,
        season_year: int = DEFAULT_SEASON_YEAR,
    ) -> None:
        super().__init__(master)
        self.title(f"球員詳情 — {player.name}")
        self.geometry("640x620")
        self.configure(fg_color=BG_DARK)
        self.transient(master)
        self.grab_set()

        scroll = ctk.CTkScrollableFrame(self, fg_color=BG_DARK)
        scroll.pack(fill="both", expand=True, padx=14, pady=14)

        # 標頭資訊
        if player.market_type == "OVERSEAS_RETURN":
            team_name = "無所屬"
            squad = "旅外歸國"
        elif player.market_type == "DOMESTIC_FA":
            origin_tid = player.origin_team_id if player.origin_team_id is not None else player.team_id
            team_name = TEAM_NAMES.get(origin_tid, "無所屬")
            squad = "國內FA"
        else:
            team_name = TEAM_NAMES.get(player.team_id, f"球團#{player.team_id}")
            squad = "一軍" if player.is_first_team else "二軍"
        hand = f"{'左投' if player.throws_left else '右投'}{'左打' if player.bats_left else '右打'}"
        foreign_tag = " [洋將]" if player.is_foreign else ""

        header = ctk.CTkFrame(scroll, fg_color=BG_PANEL, corner_radius=8)
        header.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(
            header,
            text=f"{player.name}{foreign_tag}   ({team_name} / {squad})",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=FG_TEXT,
        ).pack(anchor="w", padx=12, pady=(10, 4))

        star_text = (
            f"實際★ {player.actual_star} (估算 {player.estimated_star})"
            if player.actual_star is not None
            else f"估算★ {player.estimated_star} (無實際★)"
        )
        type_text = player.player_type or "-"
        growth_text = (
            f"{player.growth_stage or '-'} / {player.growth_curve or '-'}"
            if (player.growth_stage or player.growth_curve)
            else "-"
        )
        meta_line = (
            f"主守位: {player.main_position}  |  類型: {type_text}  |  "
            f"分類: {player.category.value} ({player.pitcher_role.value})  |  "
            f"年齡: {player.age(season_year)}歲  |  {hand}\n"
            f"{star_text}  |  成長: {growth_text}"
        )
        ctk.CTkLabel(
            header,
            text=meta_line,
            justify="left",
            text_color=FG_MUTED,
        ).pack(anchor="w", padx=12, pady=(0, 6))

        badge_strip = ctk.CTkFrame(header, fg_color="transparent")
        badge_strip.pack(fill="x", padx=12, pady=(0, 10))
        RankBadge(
            badge_strip,
            value=player.growth_ceiling,
            label="潛力上限",
        ).pack(side="left", padx=(0, 14))
        RankBadge(
            badge_strip,
            grade=player.catcher_lead,
            show_value=False,
            label="捕手引導",
        ).pack(side="left")

        # 基礎能力摘要（全面改以 RankBadge 呈現）
        attr_frame = ctk.CTkFrame(scroll, fg_color=BG_PANEL, corner_radius=8)
        attr_frame.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(
            attr_frame,
            text="基礎能力（S～G 等第）",
            font=ctk.CTkFont(size=14, weight="bold"),
        ).pack(anchor="w", padx=12, pady=(8, 6))

        pitch_attr_row = ctk.CTkFrame(attr_frame, fg_color="transparent")
        pitch_attr_row.pack(fill="x", padx=12, pady=(0, 6))
        ctk.CTkLabel(
            pitch_attr_row,
            text=f"球速: {player.velocity} km/h",
            text_color=FG_TEXT,
            font=ctk.CTkFont(size=12, weight="bold"),
        ).pack(side="left", padx=(0, 16))
        RankBadge(pitch_attr_row, value=player.stamina, label="體力").pack(side="left", padx=(0, 16))
        RankBadge(pitch_attr_row, value=player.recovery, label="回復").pack(side="left", padx=(0, 16))
        RankBadge(pitch_attr_row, value=player.avg_control, label="均控球").pack(side="left")

        bat_attr_grid = ctk.CTkFrame(attr_frame, fg_color="transparent")
        bat_attr_grid.pack(fill="x", padx=12, pady=(0, 10))
        bat_attrs = (
            ("右巧打", player.contact_r),
            ("左巧打", player.contact_l),
            ("長打", player.power),
            ("走力", player.speed),
            ("肩力", player.arm),
            ("傳球", player.throwing),
            ("捕球", player.catching),
        )
        for idx, (lbl, val) in enumerate(bat_attrs):
            r, c = divmod(idx, 4)
            RankBadge(bat_attr_grid, value=val, label=lbl).grid(
                row=r, column=c, sticky="w", padx=(0, 14), pady=3
            )

        # 全守位適性
        field_frame = ctk.CTkFrame(scroll, fg_color=BG_PANEL, corner_radius=8)
        field_frame.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(
            field_frame,
            text="守備適性 (C ~ RF)",
            font=ctk.CTkFont(size=14, weight="bold"),
        ).pack(anchor="w", padx=12, pady=(8, 6))
        grid = ctk.CTkFrame(field_frame, fg_color="transparent")
        grid.pack(fill="x", padx=12, pady=(0, 10))
        for idx, pos in enumerate(FIELDING_POSITIONS):
            val = player.fielding.get(pos, 0)
            cell = ctk.CTkFrame(grid, fg_color=BG_ROW_ODD, corner_radius=6)
            cell.grid(row=0, column=idx, padx=3, pady=2, sticky="ew")
            grid.columnconfigure(idx, weight=1)
            ctk.CTkLabel(
                cell, text=pos, text_color=FG_MUTED, font=ctk.CTkFont(size=11)
            ).pack(pady=(4, 2))
            RankBadge(
                cell,
                value=val,
                compact=True,
                fg_color="transparent",
            ).pack(pady=(0, 5))

        # 球種庫
        pitch_frame = ctk.CTkFrame(scroll, fg_color=BG_PANEL, corner_radius=8)
        pitch_frame.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(
            pitch_frame,
            text=f"球種庫 ({len(player.pitch_slots)} 種)",
            font=ctk.CTkFont(size=14, weight="bold"),
        ).pack(anchor="w", padx=12, pady=(8, 6))
        if player.pitch_slots:
            for slot in player.pitch_slots:
                row_f = ctk.CTkFrame(pitch_frame, fg_color="transparent")
                row_f.pack(fill="x", padx=16, pady=2)
                ctk.CTkLabel(
                    row_f,
                    text=f"• {slot.name:<10s}  (ID:{slot.pitch_id:>2d})",
                    anchor="w",
                    text_color=FG_TEXT,
                    width=165,
                ).pack(side="left", padx=(0, 8))
                RankBadge(
                    row_f,
                    value=slot.power,
                    grade=slot.power_grade,
                    label="球威",
                    compact=True,
                ).pack(side="left", padx=(0, 10))
                RankBadge(
                    row_f,
                    value=slot.control_score,
                    grade=slot.control_grade,
                    label="控球",
                    compact=True,
                ).pack(side="left")
            ctk.CTkLabel(pitch_frame, text="", height=4).pack()
        else:
            ctk.CTkLabel(
                pitch_frame, text="無有效球種資料", text_color=FG_MUTED
            ).pack(anchor="w", padx=16, pady=(0, 10))

        # 特殊能力（青特 / 紅特 / 彈道，不含狀態改變類綠特）
        trait_frame = ctk.CTkFrame(scroll, fg_color=BG_PANEL, corner_radius=8)
        trait_frame.pack(fill="x", pady=(0, 6))
        ctk.CTkLabel(
            trait_frame,
            text="特殊能力（全部青特・紅特，不含狀態改變類）",
            font=ctk.CTkFont(size=14, weight="bold"),
        ).pack(anchor="w", padx=12, pady=(8, 6))

        style_name = _fmt_batting_style(player)
        if style_name:
            style_row = ctk.CTkFrame(trait_frame, fg_color="transparent")
            style_row.pack(fill="x", padx=16, pady=(0, 4))
            ctk.CTkLabel(
                style_row,
                text="彈道／風格：",
                text_color=FG_MUTED,
                font=ctk.CTkFont(size=12, weight="bold"),
            ).pack(side="left")
            ctk.CTkLabel(
                style_row,
                text=style_name,
                text_color="#c084fc",
                font=ctk.CTkFont(size=12, weight="bold"),
            ).pack(side="left")

        ctk.CTkLabel(
            trait_frame,
            text=f"青特 ({len(player.blue_traits)})",
            text_color="#38bdf8" if player.blue_traits else FG_MUTED,
            font=ctk.CTkFont(size=12, weight="bold"),
        ).pack(anchor="w", padx=16, pady=(2, 2))
        ctk.CTkLabel(
            trait_frame,
            text=_fmt_blue_traits(player.blue_traits),
            text_color="#7dd3fc" if player.blue_traits else FG_MUTED,
            wraplength=550,
            justify="left",
        ).pack(anchor="w", padx=24, pady=(0, 6))

        ctk.CTkLabel(
            trait_frame,
            text=f"紅特 ({len(player.red_traits)})",
            text_color="#f87171" if player.red_traits else FG_MUTED,
            font=ctk.CTkFont(size=12, weight="bold"),
        ).pack(anchor="w", padx=16, pady=(2, 2))
        ctk.CTkLabel(
            trait_frame,
            text=_fmt_red_traits(player.red_traits),
            text_color="#fca5a5" if player.red_traits else FG_MUTED,
            wraplength=550,
            justify="left",
        ).pack(anchor="w", padx=24, pady=(0, 10))


class SortableDataTable(ctk.CTkFrame):
    """可點擊欄位排序、雙擊檢視詳情的深色 ttk.Treeview 封裝。"""

    def __init__(
        self,
        master: tk.Misc,
        columns: list[tuple[str, str, int, str]],
        on_inspect: Callable[[Player], None],
    ) -> None:
        super().__init__(master, fg_color=BG_DARK)
        self._columns = columns  # (col_id, header_text, width, anchor)
        self._col_ids = [c[0] for c in columns]
        self._on_inspect = on_inspect
        self._sort_col: Optional[str] = None
        self._sort_desc: bool = True
        self._row_cache: dict[str, tuple[str, Player, list[str], dict[str, Any], str]] = {}
        self._row_order: list[str] = []
        self._item_tags: dict[str, str] = {}
        self._item_to_player: dict[str, Player] = {}

        self.tree = ttk.Treeview(
            self,
            columns=self._col_ids,
            show="headings",
            selectmode="browse",
        )

        for col_id, header, width, anchor in columns:
            self.tree.heading(
                col_id,
                text=header,
                command=lambda cid=col_id: self._toggle_sort(cid),
            )
            self.tree.column(
                col_id,
                width=width,
                minwidth=min(width, 40),
                anchor=anchor,
                stretch=False,
            )

        for parity, bg in (("even", BG_ROW_EVEN), ("odd", BG_ROW_ODD)):
            for tier, fg in ROW_TIER_COLORS.items():
                self.tree.tag_configure(f"{parity}_{tier}", background=bg, foreground=fg)

        y_scroll = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        x_scroll = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        self.tree.bind("<Double-1>", self._handle_double_click)
        self.tree.bind("<Return>", self._handle_double_click)
        bind_treeview_horizontal_scroll(self.tree)
        attach_adaptive_treeview_columns(self.tree, columns)

    def _update_sort_headings(self) -> None:
        for col_id, header, _, _ in self._columns:
            suffix = ""
            if col_id == self._sort_col:
                suffix = " ▼" if self._sort_desc else " ▲"
            self.tree.heading(col_id, text=f"{header}{suffix}")

    def set_rows(
        self,
        rows: list[
            tuple[Player, dict[str, str], dict[str, Any]]
            | tuple[Player, dict[str, str], dict[str, Any], str]
        ],
    ) -> None:
        normalized: list[tuple[Player, dict[str, str], dict[str, Any], str]] = [
            (r[0], r[1], r[2], r[3] if len(r) >= 4 else "normal")
            for r in rows
        ]
        if self._sort_col is not None:
            col = self._sort_col
            non_null = [r for r in normalized if r[2].get(col) is not None]
            nulls = [r for r in normalized if r[2].get(col) is None]
            non_null.sort(key=lambda r: r[2][col], reverse=self._sort_desc)
            normalized = non_null + nulls

        self._update_sort_headings()

        existing = self.tree.get_children()
        if existing:
            self.tree.delete(*existing)
        self._row_cache.clear()
        self._row_order.clear()
        self._item_tags.clear()
        self._item_to_player.clear()

        col_ids = self._col_ids
        tree_insert = self.tree.insert
        for idx, (player, display_map, sort_keys, row_tier) in enumerate(normalized):
            values = [display_map[cid] for cid in col_ids]
            parity = "even" if idx % 2 == 0 else "odd"
            tier = row_tier if row_tier in ROW_TIER_COLORS else "normal"
            tag = f"{parity}_{tier}"
            iid = tree_insert("", "end", values=values, tags=(tag,))
            self._row_cache[iid] = (iid, player, values, sort_keys, tier)
            self._row_order.append(iid)
            self._item_tags[iid] = tag
            self._item_to_player[iid] = player

    def get_selected_player(self) -> Optional[Player]:
        sel = self.tree.selection()
        if not sel:
            return None
        return self._item_to_player.get(sel[0])

    def _handle_double_click(self, _event: tk.Event) -> None:
        player = self.get_selected_player()
        if player is not None:
            self._on_inspect(player)

    def _toggle_sort(self, col_id: str) -> None:
        if self._sort_col == col_id:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_col = col_id
            # ERA / FIP / WHIP / BB/9 / K% 預設升冪較直覺，其餘降冪
            self._sort_desc = col_id not in {"era", "fip", "whip", "bb9", "k_pct", "age", "name"}
        self._apply_sort_in_place()

    def _apply_sort_in_place(self) -> None:
        """以 tree.move() 原地調整列順序並批次更新奇偶列標籤，嚴禁 delete/insert 重建。"""
        self._update_sort_headings()
        if self._sort_col is None or not self._row_order:
            return

        col = self._sort_col
        row_cache = self._row_cache
        non_null: list[tuple[Any, str]] = []
        nulls: list[str] = []
        for iid in self._row_order:
            key = row_cache[iid][3].get(col)
            if key is None:
                nulls.append(iid)
            else:
                non_null.append((key, iid))

        non_null.sort(key=lambda pair: pair[0], reverse=self._sort_desc)
        new_order = [pair[1] for pair in non_null] + nulls

        tree_move = self.tree.move
        tree_item = self.tree.item
        item_tags = self._item_tags
        for idx, iid in enumerate(new_order):
            tree_move(iid, "", idx)
            tier = row_cache[iid][4]
            parity = "even" if idx % 2 == 0 else "odd"
            tag = f"{parity}_{tier}"
            if item_tags.get(iid) != tag:
                tree_item(iid, tags=(tag,))
                item_tags[iid] = tag

        self._row_order = new_order


class ProspiAnalyticsApp(ctk.CTk):
    """主應用程式視窗。"""

    PITCHER_COLUMNS: list[tuple[str, str, int, str]] = [
        ("squad", "軍別", 52, "center"),
        ("name", "球員", 108, "w"),
        ("role", "分類", 82, "center"),
        ("ptype", "球員類型", 74, "center"),
        ("age", "年齡", 48, "center"),
        ("growth_stage", "階段", 54, "center"),
        ("growth_curve", "曲線", 54, "center"),
        ("star", "實際★", 62, "e"),
        ("ceiling", "潛力上限", 72, "center"),
        ("vel_sta", "球速/體力", 92, "center"),
        ("ip", "局數(IP)", 66, "e"),
        ("era", "ERA", 58, "e"),
        ("fip", "FIP", 58, "e"),
        ("era_fip", "ERA-FIP", 66, "e"),
        ("whip", "WHIP", 58, "e"),
        ("k9", "K/9", 54, "e"),
        ("bb9", "BB/9", 54, "e"),
        ("k_bb", "K/BB", 54, "e"),
        ("k_bb_pct", "K-BB%", 62, "e"),
        ("babip", "BABIP", 62, "e"),
        ("qs_pct", "QS%", 58, "e"),
        ("tags", "標籤/特殊能力", 200, "w"),
    ]

    BATTER_COLUMNS: list[tuple[str, str, int, str]] = [
        ("squad", "軍別", 52, "center"),
        ("name", "球員", 108, "w"),
        ("pos", "守位", 82, "center"),
        ("ptype", "球員類型", 74, "center"),
        ("age", "年齡", 48, "center"),
        ("growth_stage", "階段", 54, "center"),
        ("growth_curve", "曲線", 54, "center"),
        ("star", "實際★", 62, "e"),
        ("ceiling", "潛力上限", 72, "center"),
        ("ratings", "打/長/速(等第)", 112, "center"),
        ("pa", "打席(PA)", 64, "e"),
        ("avg", "AVG", 58, "e"),
        ("obp", "OBP", 58, "e"),
        ("slg", "SLG", 58, "e"),
        ("ops", "OPS", 60, "e"),
        ("iso", "ISO", 56, "e"),
        ("bb_pct", "BB%", 56, "e"),
        ("k_pct", "K%", 56, "e"),
        ("babip", "BABIP", 62, "e"),
        ("woba", "wOBA", 60, "e"),
        ("wrc_plus", "wRC+", 54, "e"),
        ("traits", "狀態/特殊能力", 200, "w"),
    ]

    NAV_ITEMS: tuple[tuple[str, str, str], ...] = (
        ("war_room", "戰情室總覽", "鑽石球場與全守位深度"),
        ("analytics", "數據分析室", "Phase 1 進階數據表"),
        ("team_mgmt", "球隊內部管理", "陣容體檢與升降建議"),
        ("scouting", "全聯盟球探雷達", "12 球團挖寶與交易目標"),
    )

    def __init__(self) -> None:
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title("Prospi Analytics — 職棒野球魂 2026 GM 戰情與進階數據分析")
        self.geometry("1520x860")
        self.minsize(1240, 700)
        self.configure(fg_color=BG_DARK)

        self._players: list[Player] = []
        self._season_year: int = DEFAULT_SEASON_YEAR
        self._league_ctx: LeagueContext = LeagueContext()
        self._loader = ProspiMemoryLoader()
        self._active_page: str = "war_room"
        self._dirty_pages: dict[str, bool] = {
            "war_room": False,
            "analytics": False,
            "team_mgmt": False,
            "scouting": False,
        }
        self._analytics_dirty_tabs: dict[str, bool] = {
            "投手進階數據表": False,
            "野手進階數據表": False,
        }
        self._cached_depth_chart: Optional[dict[str, PositionDepth]] = None
        self._nav_buttons: dict[str, ctk.CTkButton] = {}
        self._pages: dict[str, ctk.CTkFrame] = {}

        self._configure_treeview_style()
        self._build_layout()
        self._select_page("war_room")

        # 視窗建立後自動掃描全聯盟記憶體並偵測玩家球團
        self.after(200, lambda: self._start_memory_load(auto=True))

    def _configure_treeview_style(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(
            "Treeview",
            background=BG_ROW_EVEN,
            foreground=FG_TEXT,
            fieldbackground=BG_DARK,
            borderwidth=0,
            rowheight=28,
            font=("Microsoft JhengHei UI", 10),
        )
        style.configure(
            "Treeview.Heading",
            background=BG_PANEL,
            foreground=FG_TEXT,
            relief="flat",
            font=("Microsoft JhengHei UI", 10, "bold"),
            padding=(4, 6),
        )
        style.map(
            "Treeview",
            background=[("selected", BG_SELECT)],
            foreground=[("selected", "#ffffff")],
        )
        style.map(
            "Treeview.Heading",
            background=[("active", "#283145")],
        )
        style.configure(
            "TScrollbar",
            background="#3b475e",
            troughcolor=BG_PANEL,
            bordercolor=BG_DARK,
            arrowcolor=FG_TEXT,
            relief="flat",
            width=14,
        )
        style.map(
            "TScrollbar",
            background=[("active", "#526382"), ("pressed", ACCENT)],
        )

    def _build_layout(self) -> None:
        root_shell = ResizableSplitPane(
            self,
            orient="horizontal",
            initial_first_size=206,
        )
        root_shell.pack(fill="both", expand=True)

        # 左側 Sidebar 導航列（可拖曳調整寬度）
        sidebar = self._build_sidebar(root_shell)
        root_shell.add(sidebar, minsize=140, stretch="never")

        # 右側主工作區（共用 Top Bar + 4 分頁切換區）
        self._main_area = ctk.CTkFrame(root_shell, fg_color=BG_DARK)
        root_shell.add(self._main_area, minsize=600, stretch="always")

        self._build_top_bar(self._main_area)

        self._page_container = ctk.CTkFrame(self._main_area, fg_color=BG_DARK)
        self._page_container.pack(fill="both", expand=True)
        self._page_container.grid_rowconfigure(0, weight=1)
        self._page_container.grid_columnconfigure(0, weight=1)

        # 分頁 1：戰情室總覽（新版鑽石球場圖）
        self.war_room_view = WarRoomView(
            self._page_container,
            on_inspect_player=self._open_detail,
        )
        self.war_room_view.grid(row=0, column=0, sticky="nsew")
        self._pages["war_room"] = self.war_room_view

        # 分頁 2：數據分析室（Phase 1 完整功能）
        analytics_page = ctk.CTkFrame(self._page_container, fg_color=BG_DARK)
        analytics_page.grid(row=0, column=0, sticky="nsew")
        self._build_filter_bar(analytics_page)
        self._build_league_banner(analytics_page)
        self._build_tabs(analytics_page)
        self._pages["analytics"] = analytics_page

        # 分頁 3：球隊內部管理（契約更改/戰力外 + FA 28人保護名單與搶人）
        self.team_mgmt_view = TeamManagementView(
            self._page_container,
            on_inspect_player=self._open_detail,
        )
        self.team_mgmt_view.grid(row=0, column=0, sticky="nsew")
        self._pages["team_mgmt"] = self.team_mgmt_view

        # 分頁 4：全聯盟球探雷達（選秀會議 + 海外歸國/FA + 自由合約 + 新外国人選手獲得）
        self.scouting_view = ScoutingRadarView(
            self._page_container,
            on_inspect_player=self._open_detail,
            on_scan_draft_pool=self._start_draft_pool_load,
            on_sync_draft_pool=self._start_draft_pool_sync,
            on_scan_market_pool=self._start_market_pool_load,
            on_scan_free_agents=self._start_free_agent_pool_load,
            on_scan_foreign_pool=self._start_foreign_pool_load,
        )
        self._draft_sync_busy: bool = False
        self.scouting_view.grid(row=0, column=0, sticky="nsew")
        self._pages["scouting"] = self.scouting_view

    def _build_sidebar(self, parent: tk.Misc) -> ctk.CTkFrame:
        sidebar = ctk.CTkFrame(
            parent,
            fg_color=BG_SIDEBAR,
            corner_radius=0,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )

        brand = ctk.CTkFrame(sidebar, fg_color="transparent")
        brand.pack(fill="x", padx=14, pady=(16, 14))
        ctk.CTkLabel(
            brand,
            text="PROSPI ANALYTICS",
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=FG_TEXT,
            anchor="w",
        ).pack(fill="x")
        ctk.CTkLabel(
            brand,
            text="GM 戰情與球探系統",
            font=ctk.CTkFont(size=11),
            text_color=FG_MUTED,
            anchor="w",
        ).pack(fill="x", pady=(2, 0))

        ctk.CTkFrame(sidebar, height=1, fg_color=BORDER_SUBTLE).pack(
            fill="x", padx=12, pady=(0, 12)
        )

        for key, title, desc in self.NAV_ITEMS:
            btn = ctk.CTkButton(
                sidebar,
                text=f"{title}\n{desc}",
                anchor="w",
                height=52,
                corner_radius=8,
                fg_color="transparent",
                hover_color="#222a3d",
                text_color=FG_TEXT,
                font=ctk.CTkFont(size=12, weight="bold"),
                command=lambda k=key: self._select_page(k),
            )
            btn.pack(fill="x", padx=10, pady=4)
            self._nav_buttons[key] = btn

        # Sidebar 底部狀態摘要
        footer = ctk.CTkFrame(sidebar, fg_color=BG_PANEL, corner_radius=8)
        footer.pack(side="bottom", fill="x", padx=10, pady=12)
        self._sidebar_footer_lbl = ctk.CTkLabel(
            footer,
            text="球季: -\n已載入: 0 名球員",
            font=ctk.CTkFont(size=11),
            text_color=FG_MUTED,
            justify="left",
            anchor="w",
        )
        self._sidebar_footer_lbl.pack(fill="x", padx=10, pady=8)
        return sidebar

    def _build_placeholder_page(
        self,
        parent: tk.Misc,
        *,
        title: str,
        subtitle: str,
        bullets: tuple[str, ...],
    ) -> ctk.CTkFrame:
        page = ctk.CTkFrame(parent, fg_color=BG_DARK)
        card = ctk.CTkFrame(
            page,
            fg_color=BG_PANEL,
            corner_radius=12,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        card.pack(fill="both", expand=True, padx=24, pady=24)

        ctk.CTkLabel(
            card,
            text=title,
            font=ctk.CTkFont(size=20, weight="bold"),
            text_color=FG_TEXT,
            anchor="w",
        ).pack(fill="x", padx=24, pady=(24, 6))

        ctk.CTkLabel(
            card,
            text=subtitle,
            font=ctk.CTkFont(size=13),
            text_color=FG_MUTED,
            anchor="w",
            justify="left",
        ).pack(fill="x", padx=24, pady=(0, 18))

        box = ctk.CTkFrame(card, fg_color=BG_CARD, corner_radius=8)
        box.pack(fill="x", padx=24, pady=(0, 16))
        for line in bullets:
            ctk.CTkLabel(
                box,
                text=line,
                font=ctk.CTkFont(size=13),
                text_color=FG_TEXT,
                anchor="w",
            ).pack(fill="x", padx=16, pady=6)

        return page

    def _select_page(self, key: str) -> None:
        if key not in self._pages:
            return
        self._active_page = key
        self._pages[key].tkraise()
        for nav_key, btn in self._nav_buttons.items():
            if nav_key == key:
                btn.configure(fg_color=ACCENT, hover_color="#2563eb", text_color="#ffffff")
            else:
                btn.configure(fg_color="transparent", hover_color="#222a3d", text_color=FG_TEXT)
        self._refresh_page_if_dirty(key)

    def _get_team_depth_chart(self) -> dict[str, PositionDepth]:
        if self._cached_depth_chart is None:
            tid = self._selected_team_id()
            scoped = (
                [p for p in self._players if p.team_id == tid]
                if tid is not None
                else list(self._players)
            )
            self._cached_depth_chart = build_team_depth_chart(scoped)
        return self._cached_depth_chart

    def _refresh_page_if_dirty(self, key: str) -> None:
        if not self._dirty_pages.get(key, False):
            return
        self._dirty_pages[key] = False
        tid = self._selected_team_id()
        if key == "war_room":
            self.war_room_view.update_data(
                self._players,
                selected_team_id=tid,
                season_year=self._season_year,
                depth_chart=self._get_team_depth_chart(),
            )
        elif key == "analytics":
            self._refresh_tables()
        elif key == "team_mgmt":
            self.team_mgmt_view.update_data(
                self._players,
                selected_team_id=tid,
                season_year=self._season_year,
                league_ctx=self._league_ctx,
                depth_chart=self._get_team_depth_chart(),
            )
        elif key == "scouting":
            self.scouting_view.update_data(
                self._players,
                selected_team_id=tid,
                season_year=self._season_year,
                league_ctx=self._league_ctx,
                depth_chart=self._get_team_depth_chart(),
            )

    def _build_top_bar(self, parent: tk.Misc) -> None:
        bar = ctk.CTkFrame(parent, fg_color=BG_PANEL, corner_radius=8)
        bar.pack(fill="x", padx=12, pady=(10, 8))

        ctk.CTkLabel(
            bar,
            text="球團:",
            text_color=FG_MUTED,
        ).pack(side="left", padx=(12, 4), pady=8)

        team_options = ["全部球團"] + [f"{tid}: {name}" for tid, name in TEAM_NAMES.items()]
        self.team_var = ctk.StringVar(value="全部球團")
        self.team_menu = ctk.CTkOptionMenu(
            bar,
            variable=self.team_var,
            values=team_options,
            width=130,
            command=self._on_team_selected,
        )
        self.team_menu.pack(side="left", padx=(0, 10), pady=8)

        self.read_btn = ctk.CTkButton(
            bar,
            text="讀取遊戲記憶體",
            width=130,
            command=self._start_memory_load,
        )
        self.read_btn.pack(side="left", padx=(0, 8), pady=8)

        ctk.CTkButton(
            bar,
            text="載入範例資料",
            width=110,
            fg_color="#334155",
            hover_color="#475569",
            command=self._load_sample_data,
        ).pack(side="left", padx=(0, 8), pady=8)

        ctk.CTkButton(
            bar,
            text="檢視選取詳情",
            width=110,
            fg_color="#334155",
            hover_color="#475569",
            command=self._inspect_selected,
        ).pack(side="left", padx=(0, 8), pady=8)

        ctk.CTkButton(
            bar,
            text="輸出陣容 (.txt)",
            width=120,
            fg_color="#0f766e",
            hover_color="#115e59",
            command=self._export_roster_txt,
        ).pack(side="left", padx=(0, 12), pady=8)

        self.status_label = ctk.CTkLabel(
            bar,
            text="就緒",
            text_color=FG_MUTED,
            anchor="e",
        )
        self.status_label.pack(side="right", padx=14, pady=8)

    def _build_filter_bar(self, parent: tk.Misc) -> None:
        bar = ctk.CTkFrame(parent, fg_color=BG_PANEL, corner_radius=8)
        bar.pack(fill="x", padx=12, pady=(0, 8))

        # 軍別篩選
        ctk.CTkLabel(bar, text="軍別:", text_color=FG_MUTED).pack(side="left", padx=(12, 4), pady=6)
        self.squad_var = ctk.StringVar(value="全部")
        ctk.CTkSegmentedButton(
            bar,
            values=["全部", "一軍", "二軍"],
            variable=self.squad_var,
            command=lambda _: self._refresh_tables(),
        ).pack(side="left", padx=(0, 14), pady=6)

        # 世代年齡篩選
        ctk.CTkLabel(bar, text="世代年齡:", text_color=FG_MUTED).pack(side="left", padx=(0, 4), pady=6)
        self.age_var = ctk.StringVar(value="全部")
        ctk.CTkOptionMenu(
            bar,
            variable=self.age_var,
            values=["全部", "22歲以下", "23-27歲", "28-32歲", "33歲以上"],
            width=110,
            command=lambda _: self._refresh_tables(),
        ).pack(side="left", padx=(0, 14), pady=6)

        # 左投/左打
        self.left_only_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            bar,
            text="僅看左投/左打",
            variable=self.left_only_var,
            command=self._refresh_tables,
        ).pack(side="left", padx=(0, 14), pady=6)

        # 二刀流
        self.two_way_only_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            bar,
            text="僅看二刀流",
            variable=self.two_way_only_var,
            command=self._refresh_tables,
        ).pack(side="left", padx=(0, 14), pady=6)

        # 達標出賽樣本 (投手 IP>=10.0 / 野手 PA>=30)
        self.qualified_only_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            bar,
            text="僅看達標出賽",
            variable=self.qualified_only_var,
            command=self._refresh_tables,
        ).pack(side="left", padx=(0, 14), pady=6)

        # 姓名關鍵字
        ctk.CTkLabel(bar, text="搜尋:", text_color=FG_MUTED).pack(side="left", padx=(0, 4), pady=6)
        self.search_var = ctk.StringVar(value="")
        self.search_var.trace_add("write", lambda *_: self._refresh_tables())
        ctk.CTkEntry(
            bar,
            textvariable=self.search_var,
            placeholder_text="輸入球員姓名...",
            width=160,
        ).pack(side="left", padx=(0, 12), pady=6)

    def _build_league_banner(self, parent: tk.Misc) -> None:
        banner = ctk.CTkFrame(parent, fg_color=BG_PANEL, corner_radius=8)
        banner.pack(fill="x", padx=12, pady=(0, 8))

        self.league_banner_label = ctk.CTkLabel(
            banner,
            text="",
            text_color=FG_MUTED,
            anchor="w",
        )
        self.league_banner_label.pack(side="left", fill="x", expand=True, padx=(12, 8), pady=6)

        legend = ctk.CTkFrame(banner, fg_color="transparent")
        legend.pack(side="right", padx=(0, 12), pady=6)
        legend_font = ctk.CTkFont(size=11)
        self._legend_labels: dict[str, ctk.CTkLabel] = {}
        for key, color, pad_r in (
            ("elite", FG_ELITE, 10),
            ("unlucky", FG_UNLUCKY, 10),
            ("warn", FG_WARN, 6),
            ("note", FG_MUTED, 0),
        ):
            lbl = ctk.CTkLabel(
                legend,
                text="",
                text_color=color,
                font=legend_font,
            )
            lbl.pack(side="left", padx=(0, pad_r))
            self._legend_labels[key] = lbl

        self._update_legend("投手進階數據表")
        self._update_league_banner()

    def _update_legend(self, active_tab: Optional[str] = None) -> None:
        if active_tab is None and hasattr(self, "tabs"):
            active_tab = self.tabs.get()
        if active_tab == "野手進階數據表":
            texts = {
                "elite": "● 菁英 (wRC+≥135 / OPS≥.820)",
                "unlucky": "● 衰運低估 (BABIP≤.245, PA≥50)",
                "warn": "● 警戒 (wRC+≤70 / OPS≤.580)",
                "note": "（PA≥30著色）",
            }
        else:
            texts = {
                "elite": "● 菁英 (FIP≤2.50 / ERA≤2.20&WHIP≤1.05)",
                "unlucky": "● 衰運低估 (ERA-FIP≥0.80 / BABIP≥.335)",
                "warn": "● 警戒 (FIP≥4.50 / ERA≥4.80)",
                "note": "（IP≥10著色）",
            }
        for key, text in texts.items():
            self._legend_labels[key].configure(text=text)

    def _update_league_banner(self) -> None:
        ctx = self._league_ctx
        text = (
            f"聯盟基準 ({self._season_year}) | "
            f"投手: ERA {_fmt_float(ctx.era, 2)} / FIP {_fmt_float(ctx.fip, 2)} / WHIP {_fmt_float(ctx.whip, 2)}"
            f"   |   "
            f"野手: AVG {_fmt_rate3(ctx.avg)} / OBP {_fmt_rate3(ctx.obp)} / "
            f"SLG {_fmt_rate3(ctx.slg)} / OPS {_fmt_rate3(ctx.ops)} / wOBA {_fmt_rate3(ctx.woba)}"
        )
        self.league_banner_label.configure(text=text)

    def _build_tabs(self, parent: tk.Misc) -> None:
        self.tabs = ctk.CTkTabview(parent, fg_color=BG_DARK, command=self._on_analytics_tab_changed)
        self.tabs.pack(fill="both", expand=True, padx=12, pady=(0, 10))

        p_tab = self.tabs.add("投手進階數據表")
        b_tab = self.tabs.add("野手進階數據表")

        self.pitcher_table = SortableDataTable(
            p_tab,
            columns=self.PITCHER_COLUMNS,
            on_inspect=self._open_detail,
        )
        self.pitcher_table.pack(fill="both", expand=True)

        self.batter_table = SortableDataTable(
            b_tab,
            columns=self.BATTER_COLUMNS,
            on_inspect=self._open_detail,
        )
        self.batter_table.pack(fill="both", expand=True)

    def _on_analytics_tab_changed(self) -> None:
        active_tab = self.tabs.get()
        self._update_legend(active_tab)
        self._refresh_analytics_tab_if_dirty(active_tab)

    def _selected_team_id(self) -> Optional[int]:
        val = self.team_var.get()
        if val == "全部球團":
            return None
        try:
            return int(val.split(":", 1)[0])
        except ValueError:
            return None

    def _on_team_selected(self, _: str) -> None:
        tid = self._selected_team_id()
        if tid is not None:
            save_last_team_id(tid)
        self._refresh_all_views()

    def _start_memory_load(self, auto: bool = False) -> None:
        self.read_btn.configure(state="disabled", text="讀取中...")
        self.status_label.configure(text="正在掃描遊戲記憶體...", text_color="#60a5fa")
        team_id = None if auto else self._selected_team_id()
        target_ids = [team_id] if team_id is not None else None

        def worker() -> None:
            try:
                result = self._loader.load_teams_with_detection(target_ids)
                self.after(0, lambda: self._on_memory_loaded(result))
            except MemoryLoadError:
                self.after(0, self._on_game_not_found)
            except Exception as exc:
                msg = f"未預期錯誤: {exc}"
                self.after(0, lambda: self._on_memory_error(msg))

        threading.Thread(target=worker, daemon=True).start()

    def _start_draft_pool_load(self) -> None:
        self.scouting_view.scan_draft_btn.configure(state="disabled", text="掃描選秀池中...")
        self.status_label.configure(text="正在掃描選秀會議候選池 (team_id=57)...", text_color="#60a5fa")
        season_year = self._season_year

        def worker() -> None:
            try:
                prospects = self._loader.load_draft_pool(season_year=season_year)
                self.after(0, lambda: self._on_draft_pool_loaded(prospects))
            except MemoryLoadError:
                self.after(0, self._on_draft_pool_not_found)
            except Exception as exc:
                msg = f"選秀池掃描錯誤: {exc}"
                self.after(0, lambda: self._on_draft_pool_error(msg))

        threading.Thread(target=worker, daemon=True).start()

    def _on_draft_pool_loaded(self, prospects: list[Player]) -> None:
        self.scouting_view.scan_draft_btn.configure(state="normal", text="掃描選秀會議池 (Live)")
        if prospects:
            self.scouting_view.set_draft_pool(prospects)
            self.status_label.configure(
                text=f"選秀池掃描完成：共鎖定 {len(prospects)} 名候選新秀（已繞過球探迷霧）",
                text_color="#4ade80",
            )
        else:
            self.scouting_view.set_draft_pool(
                [],
                status_text="未偵測到選秀池（請先進入遊戲內選秀會議畫面再按掃描）",
            )
            self.status_label.configure(text="目前記憶體中未發現選秀候選池", text_color="#fb923c")

    def _on_draft_pool_not_found(self) -> None:
        self.scouting_view.scan_draft_btn.configure(state="normal", text="掃描選秀會議池 (Live)")
        self.status_label.configure(text="未偵測到遊戲程序", text_color="#fb923c")

    def _on_draft_pool_error(self, msg: str) -> None:
        self.scouting_view.scan_draft_btn.configure(state="normal", text="掃描選秀會議池 (Live)")
        self.status_label.configure(text=msg, text_color="#f87171")

    def _start_draft_pool_sync(self, current_prospects: list[Player]) -> None:
        if self._draft_sync_busy or not current_prospects:
            return
        self._draft_sync_busy = True
        season_year = self._season_year

        def worker() -> None:
            try:
                remaining, removed = self._loader.sync_draft_pool(
                    current_prospects,
                    season_year=season_year,
                )
                self.after(0, lambda: self._on_draft_pool_synced(remaining, removed))
            except Exception:
                self.after(0, self._on_draft_sync_done)

        threading.Thread(target=worker, daemon=True).start()

    def _on_draft_sync_done(self) -> None:
        self._draft_sync_busy = False

    def _on_draft_pool_synced(self, remaining: list[Player], removed: list[Player]) -> None:
        self._draft_sync_busy = False
        if not removed:
            return
        self.scouting_view.apply_draft_sync(remaining, removed)
        preview = "、".join(p.name for p in removed[:4])
        suffix = f" 等 {len(removed)} 人" if len(removed) > 4 else ""
        self.status_label.configure(
            text=f"選秀即時同步：已自動刪去已被挑走新秀（{preview}{suffix}），剩餘 {len(remaining)} 名",
            text_color="#34d399",
        )

    def _start_market_pool_load(self) -> None:
        self.scouting_view.scan_market_btn.configure(state="disabled", text="掃描市場池中...")
        self.status_label.configure(
            text="正在掃描休賽季市場池 (旅外歸國 + 國內 FA)...",
            text_color="#60a5fa",
        )

        def worker() -> None:
            try:
                targets = self._loader.load_market_pool()
                self.after(0, lambda: self._on_market_pool_loaded(targets))
            except MemoryLoadError:
                self.after(0, self._on_market_pool_not_found)
            except Exception as exc:
                msg = f"市場池掃描錯誤: {exc}"
                self.after(0, lambda: self._on_market_pool_error(msg))

        threading.Thread(target=worker, daemon=True).start()

    def _on_market_pool_loaded(self, targets: list[Player]) -> None:
        self.scouting_view.scan_market_btn.configure(state="normal", text="掃描市場池 (Live)")
        if targets:
            ov_cnt = sum(1 for p in targets if p.market_type == "OVERSEAS_RETURN")
            fa_cnt = sum(1 for p in targets if p.market_type == "DOMESTIC_FA")
            self.scouting_view.set_market_pool(targets)
            self.status_label.configure(
                text=f"市場池掃描完成：旅外歸國 {ov_cnt} 人 · 國內 FA {fa_cnt} 人",
                text_color="#4ade80",
            )
        else:
            self.scouting_view.set_market_pool(
                [],
                status_text="未偵測到休賽季市場池（請先進入海外歸國或 FA 交涉畫面再按掃描）",
            )
            self.status_label.configure(text="目前記憶體中未發現海外歸國 / FA 市場池", text_color="#fb923c")

    def _on_market_pool_not_found(self) -> None:
        self.scouting_view.scan_market_btn.configure(state="normal", text="掃描市場池 (Live)")
        self.status_label.configure(text="未偵測到遊戲程序", text_color="#fb923c")

    def _on_market_pool_error(self, msg: str) -> None:
        self.scouting_view.scan_market_btn.configure(state="normal", text="掃描市場池 (Live)")
        self.status_label.configure(text=msg, text_color="#f87171")

    def _start_free_agent_pool_load(self) -> None:
        self.scouting_view.scan_free_btn.configure(state="disabled", text="掃描自由合約中...")
        self.status_label.configure(
            text="正在掃描自由合約談約池與固定 Ask 年俸...",
            text_color="#60a5fa",
        )

        def worker() -> None:
            try:
                free_agents = self._loader.load_free_agent_pool()
                self.after(0, lambda: self._on_free_agent_pool_loaded(free_agents))
            except MemoryLoadError:
                self.after(0, self._on_free_agent_pool_not_found)
            except Exception as exc:
                msg = f"自由合約池掃描錯誤: {exc}"
                self.after(0, lambda: self._on_free_agent_pool_error(msg))

        threading.Thread(target=worker, daemon=True).start()

    def _on_free_agent_pool_loaded(self, free_agents: list[Player]) -> None:
        self.scouting_view.scan_free_btn.configure(state="normal", text="掃描自由合約池 (Live)")
        if free_agents:
            dom_cnt = sum(1 for p in free_agents if not p.is_foreign)
            for_cnt = len(free_agents) - dom_cnt
            self.scouting_view.set_free_agent_pool(free_agents)
            self.status_label.configure(
                text=f"自由合約池掃描完成：本土 {dom_cnt} 人 · 洋將 [助] {for_cnt} 人（已萃取固定 Ask 年俸）",
                text_color="#4ade80",
            )
        else:
            self.scouting_view.set_free_agent_pool(
                [],
                status_text="未偵測到自由合約談約池（請先進入「和自由合約選手談約」畫面再按掃描）",
            )
            self.status_label.configure(text="目前記憶體中未發現自由合約池", text_color="#fb923c")

    def _on_free_agent_pool_not_found(self) -> None:
        self.scouting_view.scan_free_btn.configure(state="normal", text="掃描自由合約池 (Live)")
        self.status_label.configure(text="未偵測到遊戲程序", text_color="#fb923c")

    def _on_free_agent_pool_error(self, msg: str) -> None:
        self.scouting_view.scan_free_btn.configure(state="normal", text="掃描自由合約池 (Live)")
        self.status_label.configure(text=msg, text_color="#f87171")

    def _start_foreign_pool_load(self) -> None:
        self.scouting_view.scan_foreign_btn.configure(state="disabled", text="掃描新洋將池中...")
        self.status_label.configure(
            text="正在掃描休賽季「新外国人選手獲得」候選池（繞過球探迷霧）...",
            text_color="#60a5fa",
        )
        season_year = self._season_year

        def worker() -> None:
            try:
                foreigners = self._loader.load_foreign_scout_pool(season_year=season_year)
                self.after(0, lambda: self._on_foreign_pool_loaded(foreigners))
            except MemoryLoadError:
                self.after(0, self._on_foreign_pool_not_found)
            except Exception as exc:
                msg = f"新洋將池掃描錯誤: {exc}"
                self.after(0, lambda: self._on_foreign_pool_error(msg))

        threading.Thread(target=worker, daemon=True).start()

    def _on_foreign_pool_loaded(self, foreigners: list[Player]) -> None:
        self.scouting_view.scan_foreign_btn.configure(state="normal", text="掃描新洋將池 (Live)")
        if foreigners:
            self.scouting_view.set_foreign_pool(foreigners)
            self.status_label.configure(
                text=f"新洋將池掃描完成：共鎖定 {len(foreigners)} 名候選洋將（已繞過球探迷霧）",
                text_color="#4ade80",
            )
        else:
            self.scouting_view.set_foreign_pool(
                [],
                status_text="球探候補名單目前為空（請先在遊戲內派出球探，待回報候選人進入「補強新外籍選手 候補名單」後再按掃描）",
            )
            self.status_label.configure(text="目前球探候補名單為空（尚無回報候選洋將）", text_color="#fb923c")

    def _on_foreign_pool_not_found(self) -> None:
        self.scouting_view.scan_foreign_btn.configure(state="normal", text="掃描新洋將池 (Live)")
        self.status_label.configure(text="未偵測到遊戲程序", text_color="#fb923c")

    def _on_foreign_pool_error(self, msg: str) -> None:
        self.scouting_view.scan_foreign_btn.configure(state="normal", text="掃描新洋將池 (Live)")
        self.status_label.configure(text=msg, text_color="#f87171")

    def _on_memory_loaded(self, result: LoadResult) -> None:
        self.read_btn.configure(state="normal", text="讀取遊戲記憶體")
        self._players = result.players
        self._season_year = result.detected_season_year
        self._league_ctx = compute_league_context(self._players)
        self._update_league_banner()
        detected = result.detected_team_id
        if detected is not None and detected in TEAM_NAMES:
            team_name = TEAM_NAMES[detected]
            self.team_var.set(f"{detected}: {team_name}")
            self.status_label.configure(
                text=f"自動偵測球團：{team_name}（全聯盟共 {len(self._players)} 名球員，球季 {self._season_year}）",
                text_color="#4ade80",
            )
        else:
            self.status_label.configure(
                text=f"記憶體讀取完成：共 {len(self._players)} 名球員（球季 {self._season_year}，雙擊列檢視詳情）",
                text_color="#4ade80",
            )
        self._refresh_all_views()

    def _on_game_not_found(self) -> None:
        self.read_btn.configure(state="normal", text="讀取遊戲記憶體")
        self.status_label.configure(
            text="未偵測到遊戲，可點擊「載入範例資料」或開啟遊戲後按「讀取遊戲記憶體」",
            text_color="#fb923c",
        )

    def _on_memory_error(self, msg: str) -> None:
        self.read_btn.configure(state="normal", text="讀取遊戲記憶體")
        self.status_label.configure(text=msg, text_color="#f87171")

    def _load_sample_data(self) -> None:
        self._players = generate_sample_players()
        self._season_year = DEFAULT_SEASON_YEAR
        self._league_ctx = compute_league_context(self._players)
        self._update_league_banner()
        self.status_label.configure(
            text=f"已載入範例資料：{len(self._players)} 名球員（雙擊列檢視詳情）",
            text_color=FG_MUTED,
        )
        self._refresh_all_views()

    def _refresh_all_views(self) -> None:
        self._cached_depth_chart = None
        for key in self._dirty_pages:
            self._dirty_pages[key] = True
        self._sidebar_footer_lbl.configure(
            text=f"球季: {self._season_year}\n已載入: {len(self._players)} 名球員"
        )
        self._refresh_page_if_dirty(self._active_page)

    def _matches_common_filters(self, player: Player) -> bool:
        team_id = self._selected_team_id()
        if team_id is not None and player.team_id != team_id:
            return False

        squad = self.squad_var.get()
        if squad == "一軍" and not player.is_first_team:
            return False
        if squad == "二軍" and player.is_first_team:
            return False

        age = player.age(self._season_year)
        age_bucket = self.age_var.get()
        if age_bucket == "22歲以下" and not (0 < age <= 22):
            return False
        if age_bucket == "23-27歲" and not (23 <= age <= 27):
            return False
        if age_bucket == "28-32歲" and not (28 <= age <= 32):
            return False
        if age_bucket == "33歲以上" and not (age >= 33):
            return False

        if self.two_way_only_var.get() and player.category != PlayerCategory.TWO_WAY:
            return False

        keyword = self.search_var.get().strip().lower()
        if keyword and keyword not in player.name.lower():
            return False

        return True

    def _refresh_tables(self) -> None:
        for tab_name in self._analytics_dirty_tabs:
            self._analytics_dirty_tabs[tab_name] = True
        self._refresh_analytics_tab_if_dirty(self.tabs.get())

    def _refresh_analytics_tab_if_dirty(self, tab_name: str) -> None:
        if not self._analytics_dirty_tabs.get(tab_name, False):
            return
        self._analytics_dirty_tabs[tab_name] = False
        if tab_name == "投手進階數據表":
            self._refresh_pitcher_table()
        elif tab_name == "野手進階數據表":
            self._refresh_batter_table()

    def _refresh_pitcher_table(self) -> None:
        left_only = self.left_only_var.get()
        qualified_only = self.qualified_only_var.get()
        pitcher_rows: list[tuple[Player, dict[str, str], dict[str, Any], str]] = []

        for p in self._players:
            if p.category not in (PlayerCategory.PITCHER, PlayerCategory.TWO_WAY):
                continue
            if (left_only and not p.throws_left) or (
                qualified_only and p.pitcher_stats.outs < 30
            ):
                continue
            if not self._matches_common_filters(p):
                continue

            squad_text = "一軍" if p.is_first_team else "二軍"
            squad_sort = 1 if p.is_first_team else 2
            age = p.age(self._season_year)
            ceiling = p.growth_ceiling
            ceiling_text = format_grade_value(ceiling) if ceiling is not None else "-"
            ptype_text = p.player_type or "-"

            m = compute_pitcher_metrics(p.pitcher_stats)
            role_text = format_pitcher_category_zh(p)
            tags_text = _fmt_player_traits_summary(m.split_tags, p.blue_traits, p.red_traits)
            display = {
                "squad": squad_text,
                "name": p.name,
                "role": role_text,
                "ptype": ptype_text,
                "age": str(age) if age > 0 else "-",
                "growth_stage": p.growth_stage or "-",
                "growth_curve": p.growth_curve or "-",
                "star": p.display_star,
                "ceiling": ceiling_text,
                "vel_sta": f"{p.velocity}/{format_grade_value(p.stamina)}",
                "ip": m.ip_display,
                "era": _fmt_float(m.era, 2),
                "fip": _fmt_float(m.fip, 2),
                "era_fip": _fmt_signed(m.era_minus_fip, 2),
                "whip": _fmt_float(m.whip, 2),
                "k9": _fmt_float(m.k_per_9, 2),
                "bb9": _fmt_float(m.bb_per_9, 2),
                "k_bb": _fmt_float(m.k_bb, 2),
                "k_bb_pct": _fmt_float(m.k_bb_pct, 1, "%"),
                "babip": _fmt_rate3(m.babip),
                "qs_pct": _fmt_float(m.qs_pct, 1, "%"),
                "tags": tags_text,
            }
            sort_vals = {
                "squad": squad_sort,
                "name": p.name,
                "role": role_text,
                "ptype": ptype_text,
                "age": age if age > 0 else None,
                "growth_stage": GROWTH_STAGE_ORDER.get(p.growth_stage),
                "growth_curve": GROWTH_CURVE_ORDER.get(p.growth_curve),
                "star": p.sort_star,
                "ceiling": ceiling,
                "vel_sta": (p.velocity, p.stamina),
                "ip": m.ip,
                "era": m.era,
                "fip": m.fip,
                "era_fip": m.era_minus_fip,
                "whip": m.whip,
                "k9": m.k_per_9,
                "bb9": m.bb_per_9,
                "k_bb": m.k_bb,
                "k_bb_pct": m.k_bb_pct,
                "babip": m.babip,
                "qs_pct": m.qs_pct,
                "tags": tags_text,
            }
            row_tier = _classify_pitcher_row_tier(p.pitcher_stats.outs, m)
            pitcher_rows.append((p, display, sort_vals, row_tier))

        self.pitcher_table.set_rows(pitcher_rows)

    def _refresh_batter_table(self) -> None:
        left_only = self.left_only_var.get()
        qualified_only = self.qualified_only_var.get()
        batter_rows: list[tuple[Player, dict[str, str], dict[str, Any], str]] = []

        for p in self._players:
            if p.category not in (PlayerCategory.BATTER, PlayerCategory.TWO_WAY):
                continue
            if (left_only and not p.bats_left) or (
                qualified_only and p.batter_stats.pa < 30
            ):
                continue
            if not self._matches_common_filters(p):
                continue

            squad_text = "一軍" if p.is_first_team else "二軍"
            squad_sort = 1 if p.is_first_team else 2
            age = p.age(self._season_year)
            ceiling = p.growth_ceiling
            ceiling_text = format_grade_value(ceiling) if ceiling is not None else "-"
            ptype_text = p.player_type or "-"

            m = compute_batter_metrics(
                p.batter_stats,
                league_woba=self._league_ctx.woba,
            )
            pos_text = format_batter_position_zh(p)
            avg_con = int(round((p.contact_r + p.contact_l) / 2.0))
            traits_text = _fmt_batter_status_and_traits(m.tags, p.red_traits, p.blue_traits)
            display = {
                "squad": squad_text,
                "name": p.name,
                "pos": pos_text,
                "ptype": ptype_text,
                "age": str(age) if age > 0 else "-",
                "growth_stage": p.growth_stage or "-",
                "growth_curve": p.growth_curve or "-",
                "star": p.display_star,
                "ceiling": ceiling_text,
                "ratings": (
                    f"{format_grade_value(avg_con)}/"
                    f"{format_grade_value(p.power)}/"
                    f"{format_grade_value(p.speed)}"
                ),
                "pa": str(m.pa),
                "avg": _fmt_rate3(m.avg),
                "obp": _fmt_rate3(m.obp),
                "slg": _fmt_rate3(m.slg),
                "ops": _fmt_rate3(m.ops),
                "iso": _fmt_rate3(m.iso),
                "bb_pct": _fmt_float(m.bb_pct, 1, "%"),
                "k_pct": _fmt_float(m.k_pct, 1, "%"),
                "babip": _fmt_rate3(m.babip),
                "woba": _fmt_rate3(m.woba),
                "wrc_plus": _fmt_int(m.wrc_plus),
                "traits": traits_text,
            }
            sort_vals = {
                "squad": squad_sort,
                "name": p.name,
                "pos": pos_text,
                "ptype": ptype_text,
                "age": age if age > 0 else None,
                "growth_stage": GROWTH_STAGE_ORDER.get(p.growth_stage),
                "growth_curve": GROWTH_CURVE_ORDER.get(p.growth_curve),
                "star": p.sort_star,
                "ceiling": ceiling,
                "ratings": (avg_con, p.power, p.speed),
                "pa": m.pa,
                "avg": m.avg,
                "obp": m.obp,
                "slg": m.slg,
                "ops": m.ops,
                "iso": m.iso,
                "bb_pct": m.bb_pct,
                "k_pct": m.k_pct,
                "babip": m.babip,
                "woba": m.woba,
                "wrc_plus": m.wrc_plus,
                "traits": len(m.tags) + len(p.blue_traits) + len(p.red_traits),
            }
            row_tier = _classify_batter_row_tier(m)
            batter_rows.append((p, display, sort_vals, row_tier))

        self.batter_table.set_rows(batter_rows)

    def _inspect_selected(self) -> None:
        active_tab = self.tabs.get()
        table = self.pitcher_table if active_tab == "投手進階數據表" else self.batter_table
        player = table.get_selected_player()
        if player is not None:
            self._open_detail(player)

    def _open_detail(self, player: Player) -> None:
        PlayerDetailPopup(self, player, season_year=self._season_year)

    def _export_roster_txt(self) -> None:
        if not self._players:
            self.status_label.configure(
                text="尚未載入球員資料，請先讀取遊戲記憶體或載入範例資料",
                text_color="#fb923c",
            )
            return

        tid = self._selected_team_id()
        team_name = (
            TEAM_NAMES.get(tid, f"球團{tid}") if tid is not None else "全聯盟"
        )
        default_name = f"prospi_roster_{team_name}_{self._season_year}.txt"
        filepath = filedialog.asksaveasfilename(
            parent=self,
            title="輸出球隊陣容 (.txt)",
            defaultextension=".txt",
            initialfile=default_name,
            filetypes=[("純文字檔 (*.txt)", "*.txt"), ("所有檔案 (*.*)", "*.*")],
        )
        if not filepath:
            return

        try:
            count = write_roster_txt(
                filepath,
                self._players,
                team_id=tid,
                season_year=self._season_year,
                league_ctx=self._league_ctx,
            )
        except OSError as exc:
            self.status_label.configure(
                text=f"輸出陣容失敗: {exc}",
                text_color="#f87171",
            )
            return

        self.status_label.configure(
            text=f"已輸出 {team_name} 陣容（{count} 名球員）至 {filepath}",
            text_color="#4ade80",
        )


def run_app() -> None:
    app = ProspiAnalyticsApp()
    app.mainloop()
