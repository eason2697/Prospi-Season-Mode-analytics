"""休賽季 GM 決策套件 UI：球隊內部管理（契約更改/戰力外、28人保護名單）與全聯盟球探雷達（選秀需求、FA/海外升級評估）。"""

from __future__ import annotations

import re
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Optional

import customtkinter as ctk

from core.constants import DEFAULT_SEASON_YEAR, TEAM_NAMES, format_grade_value
from core.depth_chart import PositionDepth, build_team_depth_chart
from core.models import LeagueContext, Player, PlayerCategory
from core.offseason_engine import (
    DEFAULT_BUDGET_CAP,
    DRAFT_POSITION_GROUPS,
    DRAFT_SALARY_TIERS,
    FOREIGN_SCOUT_MODE_FARM,
    FOREIGN_SCOUT_MODE_IMMEDIATE,
    DraftPick,
    build_draft_board,
    build_protection_list,
    compute_draft_potential,
    compute_draft_true_star,
    evaluate_contracts,
    evaluate_fa_targets,
    evaluate_foreign_scout_pool,
    evaluate_free_agent_pool,
    filter_drafted_prospects,
    format_salary_jp,
    generate_spring_camp_plans,
    get_draft_pick_candidate_positions,
    infer_draft_pick_position,
    match_draft_position_group,
    recommend_compensation_steals,
)
from ui.components import (
    ACCENT,
    BG_CARD,
    BG_DARK,
    BG_PANEL,
    BG_ROW_EVEN,
    BG_ROW_ODD,
    BORDER_SUBTLE,
    FG_MUTED,
    FG_TEXT,
    ResizableSplitPane,
    attach_adaptive_treeview_columns,
    bind_treeview_horizontal_scroll,
)

TIER_FG: dict[str, str] = {
    "normal": FG_TEXT,
    "good": "#34d399",
    "info": "#60a5fa",
    "warn": "#fbbf24",
    "danger": "#f87171",
    "muted": FG_MUTED,
}


_RE_OKU = re.compile(r"([+-]?\d[\d,]*(?:\.\d+)?)\s*億")
_RE_SENMAN = re.compile(r"([+-]?\d[\d,]*(?:\.\d+)?)\s*千萬")
_RE_MAN = re.compile(r"([+-]?\d[\d,]*(?:\.\d+)?)\s*萬")
_RE_METRIC = re.compile(r"(?:wRC\+|FIP|球速|長打)\s*([+-]?\d+(?:\.\d+)?)")
_RE_GRADE_NUM = re.compile(r"^[SABCDEFG]\s*(\d+)")
_RE_NUM = re.compile(r"^[~★#P]?([+-]?\d[\d,]*(?:\.\d+)?)")

_ASC_DEFAULT_COLS = frozenset({"squad", "name", "role", "pos", "age", "tenure", "rank", "rk", "prio", "pick"})


def parse_table_sort_key(col_id: str, text: str) -> Optional[Any]:
    """將表格顯示字串轉為正確數值/文字排序鍵（'-' 回傳 None 以置底）。"""
    s = text.strip()
    if not s or s == "-":
        return None

    if col_id == "squad":
        return 1 if s == "一軍" else 2 if s == "二軍" else 3

    # 年俸 / 估值：億 (*10000)、千萬 (*1000) 與 萬 (*1) 統一轉 萬元 float
    m = _RE_OKU.search(s)
    if m:
        return float(m.group(1).replace(",", "")) * 10_000.0
    m = _RE_SENMAN.search(s)
    if m:
        return float(m.group(1).replace(",", "")) * 1_000.0
    m = _RE_MAN.search(s)
    if m:
        return float(m.group(1).replace(",", ""))

    # 本季產出：提取 wRC+ / FIP 數值
    m = _RE_METRIC.search(s)
    if m:
        return float(m.group(1))

    # 潛力等第+數值 (如 A85 / S92)
    m = _RE_GRADE_NUM.match(s)
    if m:
        return int(m.group(1))

    # 年齡 / 星等 / 順位 / 分數 / 淨升級 / 選秀個別能力等數值欄
    if col_id in {
        "age", "tenure", "star", "ceil", "rank", "rk", "score", "urg", "succ", "fit",
        "delta", "headroom", "prio", "pick", "picked",
        "vel", "sta", "rec", "pitches", "con", "pwr", "spd", "arm", "fld",
    }:
        m = _RE_NUM.match(s)
        if m:
            val = float(m.group(1).replace(",", ""))
            return int(val) if val.is_integer() else val
        return None

    return s.lower()


class _SimplePlayerTree(ctk.CTkFrame):
    """深色 Treeview 封裝，支援表頭點擊排序 (▲/▼)、雙擊檢視詳情與列分級著色。"""

    def __init__(
        self,
        master: tk.Misc,
        columns: list[tuple[str, str, int, str]],
        on_inspect: Optional[Callable[[Player], None]] = None,
    ) -> None:
        super().__init__(master, fg_color=BG_DARK)
        self._columns = columns
        self._col_ids = [c[0] for c in columns]
        self._col_index = {cid: idx for idx, cid in enumerate(self._col_ids)}
        self._on_inspect = on_inspect
        self._item_player: dict[str, Player] = {}
        self._row_cache: dict[str, tuple[str, Optional[Player], list[str], dict[str, Any], str]] = {}
        self._row_order: list[str] = []
        self._item_tags: dict[str, str] = {}
        self._sort_col: Optional[str] = None
        self._sort_desc: bool = True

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
            for tier, fg in TIER_FG.items():
                self.tree.tag_configure(f"{parity}_{tier}", background=bg, foreground=fg)

        ys = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        xs = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        if on_inspect is not None:
            self.tree.bind("<Double-1>", self._on_dbl)
            self.tree.bind("<Return>", self._on_dbl)
        bind_treeview_horizontal_scroll(self.tree)
        attach_adaptive_treeview_columns(self.tree, columns)

    def _on_dbl(self, _e: tk.Event) -> None:
        if self._on_inspect is None:
            return
        sel = self.tree.selection()
        if sel and sel[0] in self._item_player:
            self._on_inspect(self._item_player[sel[0]])

    def _update_sort_headings(self) -> None:
        for col_id, header, _, _ in self._columns:
            suffix = ""
            if col_id == self._sort_col:
                suffix = " ▼" if self._sort_desc else " ▲"
            self.tree.heading(col_id, text=f"{header}{suffix}")

    def _toggle_sort(self, col_id: str) -> None:
        if self._sort_col == col_id:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_col = col_id
            self._sort_desc = col_id not in _ASC_DEFAULT_COLS
        self._apply_sort_in_place()

    def set_rows(self, rows: list[tuple[Optional[Player], list[str], str]]) -> None:
        prepared: list[tuple[Optional[Player], list[str], dict[str, Any], str]] = [
            (player, values, {}, tier if tier in TIER_FG else "normal")
            for player, values, tier in rows
        ]
        if self._sort_col is not None and self._sort_col in self._col_index:
            cidx = self._col_index[self._sort_col]
            cid = self._sort_col
            non_null: list[tuple[Any, tuple[Optional[Player], list[str], dict[str, Any], str]]] = []
            nulls: list[tuple[Optional[Player], list[str], dict[str, Any], str]] = []
            for item in prepared:
                k = parse_table_sort_key(cid, item[1][cidx])
                item[2][cid] = k
                if k is None:
                    nulls.append(item)
                else:
                    non_null.append((k, item))
            non_null.sort(key=lambda pair: pair[0], reverse=self._sort_desc)
            prepared = [pair[1] for pair in non_null] + nulls

        self._update_sort_headings()

        existing = self.tree.get_children()
        if existing:
            self.tree.delete(*existing)
        self._row_cache.clear()
        self._row_order.clear()
        self._item_tags.clear()
        self._item_player.clear()

        tree_insert = self.tree.insert
        for idx, (player, values, sort_keys, tier) in enumerate(prepared):
            parity = "even" if idx % 2 == 0 else "odd"
            tag = f"{parity}_{tier}"
            iid = tree_insert("", "end", values=values, tags=(tag,))
            self._row_cache[iid] = (iid, player, values, sort_keys, tier)
            self._row_order.append(iid)
            self._item_tags[iid] = tag
            if player is not None:
                self._item_player[iid] = player

    def _apply_sort_in_place(self) -> None:
        """以 tree.move() 原地調整列順序並批次更新奇偶列標籤，嚴禁 delete/insert 重建。"""
        self._update_sort_headings()
        if self._sort_col is None or self._sort_col not in self._col_index or not self._row_order:
            return

        cid = self._sort_col
        cidx = self._col_index[cid]
        row_cache = self._row_cache
        non_null: list[tuple[Any, str]] = []
        nulls: list[str] = []
        for iid in self._row_order:
            entry = row_cache[iid]
            sort_keys = entry[3]
            if cid not in sort_keys:
                sort_keys[cid] = parse_table_sort_key(cid, entry[2][cidx])
            k = sort_keys[cid]
            if k is None:
                nulls.append(iid)
            else:
                non_null.append((k, iid))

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


def _fmt_growth_compact(player: Player) -> str:
    """將成長階段與成長曲線壓縮為精簡文字（如 成長/晚成、全盛/普通、衰退/早熟）。"""
    stage_short = player.growth_stage.replace("期", "") if player.growth_stage else ""
    curve = player.growth_curve or ""
    if stage_short and curve:
        return f"{stage_short}/{curve}"
    return stage_short or curve or "-"


class TeamManagementView(ctk.CTkFrame):
    """球隊內部管理頁：契約更改/戰力外診斷 + FA 人的補償 28 人保護名單。"""

    TAB_CONTRACT = "契約更改 / 戰力外"
    TAB_PROTECT = "FA 28人保護名單與搶人"
    TAB_CAMP = "春季キャンプ育成方針"

    def __init__(
        self,
        master: tk.Misc,
        on_inspect_player: Callable[[Player], None],
    ) -> None:
        super().__init__(master, fg_color=BG_DARK)
        self._on_inspect = on_inspect_player
        self._all_players: list[Player] = []
        self._selected_team_id: Optional[int] = None
        self._season_year: int = DEFAULT_SEASON_YEAR
        self._league_ctx: LeagueContext = LeagueContext()
        self._cached_depth_chart: Optional[dict[str, PositionDepth]] = None
        self._dirty_tabs: dict[str, bool] = {
            self.TAB_CONTRACT: False,
            self.TAB_PROTECT: False,
            self.TAB_CAMP: False,
        }

        self.tabs = ctk.CTkTabview(self, fg_color=BG_DARK, command=self._on_tab_changed)
        self.tabs.pack(fill="both", expand=True, padx=12, pady=(0, 10))

        t_contract = self.tabs.add(self.TAB_CONTRACT)
        t_protect = self.tabs.add(self.TAB_PROTECT)
        t_camp = self.tabs.add(self.TAB_CAMP)

        self._build_contract_tab(t_contract)
        self._build_protection_tab(t_protect)
        self._build_spring_camp_tab(t_camp)

    def _on_tab_changed(self) -> None:
        self._refresh_tab_if_dirty(self.tabs.get())

    def _refresh_tab_if_dirty(self, tab_name: str) -> None:
        if not self._dirty_tabs.get(tab_name, False):
            return
        self._dirty_tabs[tab_name] = False
        if tab_name == self.TAB_CONTRACT:
            self._refresh_contracts()
        elif tab_name == self.TAB_PROTECT:
            self._refresh_protection()
            self._refresh_steals()
        elif tab_name == self.TAB_CAMP:
            self._refresh_spring_camp()

    def _get_depth_chart(self) -> dict[str, PositionDepth]:
        if self._cached_depth_chart is None:
            self._cached_depth_chart = build_team_depth_chart(self._scoped_team_players())
        return self._cached_depth_chart

    def _build_contract_tab(self, parent: tk.Misc) -> None:
        top = ctk.CTkFrame(parent, fg_color=BG_PANEL, corner_radius=8)
        top.pack(fill="x", pady=(0, 8))

        self._payroll_lbl = ctk.CTkLabel(
            top,
            text="薪資總額: -  |  預算上限: 45.00億  |  空間: -",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=FG_TEXT,
            anchor="w",
        )
        self._payroll_lbl.pack(side="left", padx=12, pady=8)

        ctrl = ctk.CTkFrame(top, fg_color="transparent")
        ctrl.pack(side="right", padx=10, pady=6)

        ctk.CTkLabel(ctrl, text="預算上限(億):", text_color=FG_MUTED).pack(side="left", padx=(0, 4))
        self._budget_var = ctk.StringVar(value=f"{DEFAULT_BUDGET_CAP / 10_000:.0f}")
        ctk.CTkEntry(ctrl, textvariable=self._budget_var, width=56).pack(side="left", padx=(0, 6))
        ctk.CTkButton(
            ctrl, text="套用", width=54, command=self._refresh_contracts
        ).pack(side="left", padx=(0, 12))

        self._contract_filter_var = ctk.StringVar(value="全部")
        ctk.CTkSegmentedButton(
            ctrl,
            values=["全部", "低薪爆發", "老化衰退", "戰力外候補"],
            variable=self._contract_filter_var,
            command=lambda _: self._refresh_contracts(),
        ).pack(side="left")

        cols = [
            ("squad", "軍別", 50, "center"),
            ("name", "球員", 118, "w"),
            ("role", "守位", 54, "center"),
            ("age", "年齡", 48, "center"),
            ("growth_stage", "階段", 52, "center"),
            ("growth_curve", "曲線", 52, "center"),
            ("tenure", "年資", 50, "center"),
            ("star", "星等", 60, "e"),
            ("ceil", "潛力", 60, "center"),
            ("sal", "現年俸", 78, "e"),
            ("fair", "估值", 78, "e"),
            ("perf", "本季產出", 96, "center"),
            ("flag", "GM 建議標籤", 140, "w"),
            ("reason", "診斷依據", 240, "w"),
        ]
        self._contract_tree = _SimplePlayerTree(parent, cols, on_inspect=self._on_inspect)
        self._contract_tree.pack(fill="both", expand=True)

    def _build_protection_tab(self, parent: tk.Misc) -> None:
        # 上半：本隊 28 人保護名單
        top = ctk.CTkFrame(parent, fg_color=BG_PANEL, corner_radius=8)
        top.pack(fill="x", pady=(0, 6))

        self._protect_summary = ctk.CTkLabel(
            top,
            text="FA 人的補償 28 人保護名單（自動排除 [助] 洋將與 [新人]）",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=FG_TEXT,
            anchor="w",
        )
        self._protect_summary.pack(side="left", padx=12, pady=8)

        self._protect_filter_var = ctk.StringVar(value="保護 Top 28")
        ctk.CTkSegmentedButton(
            top,
            values=["保護 Top 28", "未保護曝險", "自動免保護", "全部"],
            variable=self._protect_filter_var,
            command=lambda _: self._refresh_protection(),
        ).pack(side="right", padx=10, pady=6)

        split = ResizableSplitPane(parent, orient="horizontal", initial_ratio=0.60)
        split.pack(fill="both", expand=True)

        p_cols = [
            ("rank", "順位", 54, "center"),
            ("status", "保護狀態", 96, "center"),
            ("name", "球員", 112, "w"),
            ("role", "守位", 50, "center"),
            ("age", "年齡", 46, "center"),
            ("growth", "成長", 76, "center"),
            ("star", "星等", 56, "e"),
            ("ceil", "潛力", 56, "center"),
            ("score", "保護分", 62, "e"),
            ("reason", "優先理由", 180, "w"),
        ]
        self._protect_tree = _SimplePlayerTree(split, p_cols, on_inspect=self._on_inspect)
        split.add(self._protect_tree, minsize=260, stretch="always")

        # 右側：對手未保護搶人模擬
        rival_box = ctk.CTkFrame(split, fg_color=BG_PANEL, corner_radius=8)
        split.add(rival_box, minsize=220, stretch="always")

        r_hdr = ctk.CTkFrame(rival_box, fg_color="transparent")
        r_hdr.pack(fill="x", padx=10, pady=8)
        ctk.CTkLabel(
            r_hdr,
            text="對手未保護搶人推薦:",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=FG_TEXT,
        ).pack(side="left")

        team_opts = [f"{tid}: {name}" for tid, name in TEAM_NAMES.items()]
        self._rival_var = ctk.StringVar(value=team_opts[0])
        ctk.CTkOptionMenu(
            r_hdr,
            variable=self._rival_var,
            values=team_opts,
            width=120,
            command=lambda _: self._refresh_steals(),
        ).pack(side="right")

        s_cols = [
            ("rk", "對手順位", 62, "center"),
            ("name", "目標球員", 104, "w"),
            ("role", "守位", 48, "center"),
            ("age", "年齡", 44, "center"),
            ("growth", "成長", 74, "center"),
            ("star", "星等", 54, "e"),
            ("note", "推薦理由", 150, "w"),
        ]
        self._steal_tree = _SimplePlayerTree(rival_box, s_cols, on_inspect=self._on_inspect)
        self._steal_tree.pack(fill="both", expand=True, padx=8, pady=(0, 8))

    def update_data(
        self,
        players: list[Player],
        *,
        selected_team_id: Optional[int],
        season_year: int,
        league_ctx: LeagueContext,
        depth_chart: Optional[dict[str, PositionDepth]] = None,
    ) -> None:
        self._all_players = players
        self._selected_team_id = selected_team_id
        self._season_year = season_year
        self._league_ctx = league_ctx
        self._cached_depth_chart = depth_chart

        # 預設挑選一個非本隊的對手供補償搶人模擬
        if selected_team_id is not None:
            rival_tid = (selected_team_id + 1) % len(TEAM_NAMES)
            self._rival_var.set(f"{rival_tid}: {TEAM_NAMES[rival_tid]}")

        for tab_name in self._dirty_tabs:
            self._dirty_tabs[tab_name] = True
        self._refresh_tab_if_dirty(self.tabs.get())

    def _scoped_team_players(self) -> list[Player]:
        if self._selected_team_id is not None:
            return [p for p in self._all_players if p.team_id == self._selected_team_id]
        return list(self._all_players)

    def _refresh_contracts(self) -> None:
        team_ps = self._scoped_team_players()
        try:
            cap_man = int(float(self._budget_var.get()) * 10_000)
        except ValueError:
            cap_man = DEFAULT_BUDGET_CAP

        report = evaluate_contracts(
            team_ps,
            self._league_ctx,
            season_year=self._season_year,
            budget_cap=cap_man,
        )
        space_txt = f"+{format_salary_jp(report.cap_space)}" if report.cap_space >= 0 else f"-{format_salary_jp(-report.cap_space)}"
        self._payroll_lbl.configure(
            text=(
                f"總年俸: {format_salary_jp(report.total_payroll)}  |  "
                f"空間: {space_txt}  |  "
                f"低薪爆發 {report.underpaid_count} / 衰退 {report.declining_count} / "
                f"戰力外 {report.cut_count} (可省 {format_salary_jp(report.cut_savings)})"
            )
        )

        flt = self._contract_filter_var.get()
        rows: list[tuple[Optional[Player], list[str], str]] = []
        for e in report.evaluations:
            if flt == "低薪爆發" and e.flag != "UNDERPAID_BREAKOUT":
                continue
            if flt == "老化衰退" and e.flag != "DECLINING_VETERAN":
                continue
            if flt == "戰力外候補" and e.flag != "CUT_CANDIDATE":
                continue

            perf_str = "-"
            if e.wrc_plus is not None and e.pa >= 30:
                perf_str = f"wRC+ {e.wrc_plus:.0f} ({e.pa}PA)"
            elif e.fip is not None and e.ip >= 10.0:
                perf_str = f"FIP {e.fip:.2f} ({e.ip:.0f}IP)"

            tier = {
                "UNDERPAID_BREAKOUT": "good",
                "DECLINING_VETERAN": "warn",
                "CUT_CANDIDATE": "danger",
                "CORE_KEEP": "info",
            }.get(e.flag, "normal")

            rows.append(
                (
                    e.player,
                    [
                        "一軍" if e.player.is_first_team else "二軍",
                        e.player.name + (" [洋]" if e.player.is_foreign else ""),
                        e.role_key,
                        str(e.age) if e.age > 0 else "-",
                        e.player.growth_stage or "-",
                        e.player.growth_curve or "-",
                        f"{e.years_in_pro}年" if e.years_in_pro is not None else "-",
                        e.player.display_star,
                        format_grade_value(e.ceiling) if e.ceiling is not None else "-",
                        format_salary_jp(e.salary),
                        format_salary_jp(e.est_fair_salary),
                        perf_str,
                        e.flag_zh,
                        e.reason,
                    ],
                    tier,
                )
            )
        self._contract_tree.set_rows(rows)

    def _refresh_protection(self) -> None:
        team_ps = self._scoped_team_players()
        report = build_protection_list(team_ps, season_year=self._season_year)
        self._protect_summary.configure(
            text=(
                f"保護名單 {len(report.protected)}/28 人  |  "
                f"自動免保護 {len(report.exempt)} 人 ([助]/[新人])  |  "
                f"未保護曝險 {len(report.exposed)} 人"
            )
        )

        flt = self._protect_filter_var.get()
        if flt == "保護 Top 28":
            entries = report.protected
        elif flt == "未保護曝險":
            entries = report.exposed
        elif flt == "自動免保護":
            entries = report.exempt
        else:
            entries = report.protected + report.exempt + report.exposed

        rows: list[tuple[Optional[Player], list[str], str]] = []
        for e in entries:
            tier = (
                "good" if e.status == "PROTECTED" else
                "info" if e.status.startswith("EXEMPT") else
                "warn" if e.rank <= 34 else "muted"
            )
            rows.append(
                (
                    e.player,
                    [
                        f"#{e.rank}" if e.rank > 0 else "免",
                        e.status_zh,
                        e.player.name,
                        e.role_key,
                        str(e.age) if e.age > 0 else "-",
                        _fmt_growth_compact(e.player),
                        e.player.display_star,
                        format_grade_value(e.ceiling) if e.ceiling is not None else "-",
                        f"{e.score:.1f}" if e.score > 0 else "-",
                        e.reason,
                    ],
                    tier,
                )
            )
        self._protect_tree.set_rows(rows)

    def _refresh_steals(self) -> None:
        try:
            rival_tid = int(self._rival_var.get().split(":", 1)[0])
        except ValueError:
            return
        rival_ps = [p for p in self._all_players if p.team_id == rival_tid]
        our_ps = self._scoped_team_players()
        steals = recommend_compensation_steals(
            rival_ps,
            our_ps,
            season_year=self._season_year,
            depth_chart=self._get_depth_chart(),
        )
        rows: list[tuple[Optional[Player], list[str], str]] = []
        for s in steals[:25]:
            tier = "good" if s.fits_urgent_gap else "normal"
            rows.append(
                (
                    s.player,
                    [
                        f"#{s.rival_rank}",
                        s.player.name,
                        s.role_key,
                        str(s.age) if s.age > 0 else "-",
                        _fmt_growth_compact(s.player),
                        s.player.display_star,
                        s.note,
                    ],
                    tier,
                )
            )
        self._steal_tree.set_rows(rows)

    def _build_spring_camp_tab(self, parent: tk.Misc) -> None:
        top = ctk.CTkFrame(parent, fg_color=BG_PANEL, corner_radius=8)
        top.pack(fill="x", pady=(0, 8))

        self._camp_summary_lbl = ctk.CTkLabel(
            top,
            text="春季キャンプ育成方針（自動掃描全隊 70 人：守位轉換 / 紅特消去 / 天花板強化）",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=FG_TEXT,
            anchor="w",
        )
        self._camp_summary_lbl.pack(side="left", padx=12, pady=8)

        ctrl = ctk.CTkFrame(top, fg_color="transparent")
        ctrl.pack(side="right", padx=10, pady=6)

        self._camp_squad_var = ctk.StringVar(value="全部")
        ctk.CTkSegmentedButton(
            ctrl,
            values=["全部", "一軍", "二軍"],
            variable=self._camp_squad_var,
            command=lambda _: self._refresh_spring_camp(),
        ).pack(side="right", padx=(8, 0))

        self._camp_cat_var = ctk.StringVar(value="全部")
        ctk.CTkSegmentedButton(
            ctrl,
            values=["全部", "守位轉換", "紅特消去", "基礎強化", "狀態維持"],
            variable=self._camp_cat_var,
            command=lambda _: self._refresh_spring_camp(),
        ).pack(side="right")

        cols = [
            ("prio", "優先", 48, "center"),
            ("squad", "軍別", 48, "center"),
            ("name", "球員", 116, "w"),
            ("role", "守位", 50, "center"),
            ("age", "年齡", 44, "center"),
            ("growth_stage", "階段", 52, "center"),
            ("growth_curve", "曲線", 52, "center"),
            ("star", "星等", 56, "e"),
            ("ceil", "潛力", 56, "center"),
            ("headroom", "成長空間", 68, "e"),
            ("cat", "育成方針", 132, "center"),
            ("rec", "春訓具體建議", 178, "w"),
            ("reason", "診斷依據", 240, "w"),
        ]
        self._camp_tree = _SimplePlayerTree(parent, cols, on_inspect=self._on_inspect)
        self._camp_tree.pack(fill="both", expand=True)

    def _refresh_spring_camp(self) -> None:
        team_ps = self._scoped_team_players()
        report = generate_spring_camp_plans(team_ps, season_year=self._season_year)
        self._camp_summary_lbl.configure(
            text=(
                f"春訓全隊 {len(report.plans)} 人  |  "
                f"コンバート {report.conversion_count}  ·  "
                f"紅特消去 {report.trait_fix_count}  ·  "
                f"基礎強化 {report.stat_focus_count}  ·  "
                f"狀態維持 {report.maintenance_count}"
            )
        )

        cat_flt = self._camp_cat_var.get()
        sq_flt = self._camp_squad_var.get()
        cat_map = {
            "守位轉換": "CONVERSION",
            "紅特消去": "TRAIT_FIX",
            "基礎強化": "STAT_FOCUS",
            "狀態維持": "MAINTENANCE",
        }
        rows: list[tuple[Optional[Player], list[str], str]] = []
        for pl in report.plans:
            if cat_flt in cat_map and pl.category != cat_map[cat_flt]:
                continue
            if sq_flt == "一軍" and not pl.player.is_first_team:
                continue
            if sq_flt == "二軍" and pl.player.is_first_team:
                continue

            tier = (
                "danger" if (pl.category == "TRAIT_FIX" and pl.priority == 1) else
                "warn" if pl.category in ("CONVERSION", "TRAIT_FIX") else
                "good" if pl.category == "STAT_FOCUS" else "muted"
            )
            rows.append(
                (
                    pl.player,
                    [
                        f"P{pl.priority}",
                        "一軍" if pl.player.is_first_team else "二軍",
                        pl.player.name + (" [助]" if pl.player.is_foreign else ""),
                        pl.role_key,
                        str(pl.age) if pl.age > 0 else "-",
                        pl.player.growth_stage or "-",
                        pl.player.growth_curve or "-",
                        pl.player.display_star,
                        format_grade_value(pl.potential_score),
                        f"{pl.growth_headroom:+d}★",
                        pl.category_zh,
                        pl.recommendation,
                        pl.reason,
                    ],
                    tier,
                )
            )
        self._camp_tree.set_rows(rows)


class ScoutingRadarView(ctk.CTkFrame):
    """全聯盟球探雷達頁：選秀會議 (140人 Live Draft Board) + 海外歸國/FA 戰力升級評估。"""

    TAB_DRAFT = "選秀會議 (Draft Board)"
    TAB_FA = "海外歸國 / FA 補強評估"
    TAB_FREE = "自由合約談約 (Free Agents)"
    TAB_FOREIGN = "新外国人選手獲得 (洋將球探)"

    def __init__(
        self,
        master: tk.Misc,
        on_inspect_player: Callable[[Player], None],
        on_scan_draft_pool: Optional[Callable[[], None]] = None,
        on_sync_draft_pool: Optional[Callable[[list[Player]], None]] = None,
        on_scan_market_pool: Optional[Callable[[], None]] = None,
        on_scan_free_agents: Optional[Callable[[], None]] = None,
        on_scan_foreign_pool: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(master, fg_color=BG_DARK)
        self._on_inspect = on_inspect_player
        self._on_scan_draft_pool = on_scan_draft_pool
        self._on_sync_draft_pool = on_sync_draft_pool
        self._on_scan_market_pool = on_scan_market_pool
        self._on_scan_free_agents = on_scan_free_agents
        self._on_scan_foreign_pool = on_scan_foreign_pool
        self._all_players: list[Player] = []
        self._draft_pool: list[Player] = []
        self._draft_removed_count: int = 0
        self._manual_drafted_keys: set[tuple[str, int]] = set()
        self._my_draft_picks: list[DraftPick] = []
        self._removed_draft_prospects: list[Player] = []
        self._draft_fit_pos_map: dict[tuple[str, int], str] = {}
        self._draft_sync_after_id: Optional[str] = None
        self._market_pool: list[Player] = []
        self._free_agent_pool: list[Player] = []
        self._foreign_pool: list[Player] = []
        self._selected_team_id: Optional[int] = None
        self._season_year: int = DEFAULT_SEASON_YEAR
        self._league_ctx: LeagueContext = LeagueContext()
        self._cached_depth_chart: Optional[dict[str, PositionDepth]] = None
        self._dirty_tabs: dict[str, bool] = {
            self.TAB_DRAFT: False,
            self.TAB_FA: False,
            self.TAB_FREE: False,
            self.TAB_FOREIGN: False,
        }

        self.tabs = ctk.CTkTabview(self, fg_color=BG_DARK, command=self._on_tab_changed)
        self.tabs.pack(fill="both", expand=True, padx=12, pady=(0, 10))

        t_draft = self.tabs.add(self.TAB_DRAFT)
        t_fa = self.tabs.add(self.TAB_FA)
        t_free = self.tabs.add(self.TAB_FREE)
        t_foreign = self.tabs.add(self.TAB_FOREIGN)

        self._build_draft_tab(t_draft)
        self._build_fa_tab(t_fa)
        self._build_free_agent_tab(t_free)
        self._build_foreign_scout_tab(t_foreign)

    def _on_tab_changed(self) -> None:
        self._refresh_tab_if_dirty(self.tabs.get())

    def _refresh_tab_if_dirty(self, tab_name: str) -> None:
        if not self._dirty_tabs.get(tab_name, False):
            return
        self._dirty_tabs[tab_name] = False
        if tab_name == self.TAB_DRAFT:
            self._refresh_draft()
        elif tab_name == self.TAB_FA:
            self._refresh_fa()
        elif tab_name == self.TAB_FREE:
            self._refresh_free_agents()
        elif tab_name == self.TAB_FOREIGN:
            self._refresh_foreign_scout()

    def _get_depth_chart(self) -> dict[str, PositionDepth]:
        if self._cached_depth_chart is None:
            ours, _ = self._our_and_rival_players()
            self._cached_depth_chart = build_team_depth_chart(ours)
        return self._cached_depth_chart

    def _build_draft_tab(self, parent: tk.Misc) -> None:
        # 頂部選秀掃描與即時狀態列
        bar = ctk.CTkFrame(parent, fg_color=BG_PANEL, corner_radius=8)
        bar.pack(fill="x", pady=(0, 6))

        self.scan_draft_btn = ctk.CTkButton(
            bar,
            text="掃描選秀會議池 (Live)",
            width=165,
            fg_color=ACCENT,
            command=self._handle_scan_draft,
        )
        self.scan_draft_btn.pack(side="left", padx=(10, 10), pady=7)

        self._draft_auto_sync_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            bar,
            text="自動刪去已挑走",
            variable=self._draft_auto_sync_var,
            command=self._on_toggle_draft_auto_sync,
            width=126,
        ).pack(side="left", padx=(0, 10), pady=7)

        self._draft_status_lbl = ctk.CTkLabel(
            bar,
            text="尚未掃描選秀池（目前以聯盟新秀預覽）",
            font=ctk.CTkFont(size=12),
            text_color=FG_MUTED,
        )
        self._draft_status_lbl.pack(side="left", padx=(0, 14), pady=7)

        # 次列：守位分組、出身與 Urgent Fit 篩選
        flt_bar = ctk.CTkFrame(parent, fg_color=BG_PANEL, corner_radius=8)
        flt_bar.pack(fill="x", pady=(0, 8))

        ctk.CTkLabel(flt_bar, text="守位:", text_color=FG_MUTED).pack(side="left", padx=(12, 4), pady=7)
        self._draft_cat_var = ctk.StringVar(value="全部")
        ctk.CTkSegmentedButton(
            flt_bar,
            values=list(DRAFT_POSITION_GROUPS),
            variable=self._draft_cat_var,
            command=lambda _: self._refresh_draft(),
        ).pack(side="left", padx=(0, 12), pady=7)

        self._draft_tier_var = ctk.StringVar(value="全部等級")
        ctk.CTkOptionMenu(
            flt_bar,
            variable=self._draft_tier_var,
            values=list(DRAFT_SALARY_TIERS),
            width=102,
            command=lambda _: self._refresh_draft(),
        ).pack(side="right", padx=(0, 10), pady=7)

        self._draft_origin_var = ctk.StringVar(value="全部出身")
        ctk.CTkOptionMenu(
            flt_bar,
            variable=self._draft_origin_var,
            values=["全部出身", "高中生", "大學生", "社會人士", "獨立聯盟"],
            width=105,
            command=lambda _: self._refresh_draft(),
        ).pack(side="right", padx=(0, 8), pady=7)

        self._draft_urgent_only = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            flt_bar,
            text="僅看 [Urgent Fit]",
            variable=self._draft_urgent_only,
            command=self._refresh_draft,
        ).pack(side="right", padx=(0, 10), pady=7)

        split = ResizableSplitPane(parent, orient="horizontal", initial_ratio=0.31)
        split.pack(fill="both", expand=True)

        # 左側上下分割：上「本屆已選名單」、下「本隊 Depth Chart 斷層急迫度」
        left_split = ResizableSplitPane(split, orient="vertical", initial_ratio=0.38)
        split.add(left_split, minsize=220, stretch="always")

        # 左上：本屆已選名單（避免重複選位、即時回扣急迫度）
        picked_box = ctk.CTkFrame(left_split, fg_color=BG_PANEL, corner_radius=8)
        left_split.add(picked_box, minsize=120, stretch="always")

        picked_hdr = ctk.CTkFrame(picked_box, fg_color="transparent")
        picked_hdr.pack(fill="x", padx=10, pady=(7, 4))

        self._picked_header_lbl = ctk.CTkLabel(
            picked_hdr,
            text="本屆已選名單 (0 人)",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color="#34d399",
            anchor="w",
        )
        self._picked_header_lbl.pack(side="left", fill="x", expand=True)

        self._clear_picks_btn = ctk.CTkButton(
            picked_hdr,
            text="清空",
            width=44,
            height=24,
            fg_color=BG_CARD,
            hover_color="#334155",
            font=ctk.CTkFont(size=11),
            command=self._clear_my_draft_picks,
        )
        self._clear_picks_btn.pack(side="right", padx=(4, 0))

        self._claim_removed_btn = ctk.CTkButton(
            picked_hdr,
            text="認領已挑走",
            width=76,
            height=24,
            fg_color=BG_CARD,
            hover_color="#334155",
            font=ctk.CTkFont(size=11),
            command=self._open_claim_removed_menu,
        )
        self._claim_removed_btn.pack(side="right")

        p_cols = [
            ("pick", "順位", 42, "center"),
            ("pos", "守位", 44, "center"),
            ("name", "已選球員", 96, "w"),
            ("age", "齡", 34, "center"),
            ("star", "真實★", 48, "e"),
            ("ceil", "未來★", 50, "e"),
        ]
        self._picked_tree = _SimplePlayerTree(picked_box, p_cols, on_inspect=self._on_inspect)
        self._picked_tree.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self._picked_tree.tree.bind("<Button-3>", self._on_picked_right_click)

        # 左下：本隊守位斷層診斷（自動計入本屆已選名單）
        left = ctk.CTkFrame(left_split, fg_color=BG_PANEL, corner_radius=8)
        left_split.add(left, minsize=160, stretch="always")
        self._gap_header_lbl = ctk.CTkLabel(
            left,
            text="本隊 Depth Chart 斷層急迫度",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=FG_TEXT,
            anchor="w",
        )
        self._gap_header_lbl.pack(fill="x", padx=10, pady=(7, 4))

        g_cols = [
            ("pos", "守位", 54, "center"),
            ("urg", "急迫", 44, "center"),
            ("picked", "已選", 38, "center"),
            ("starter", "現主力", 80, "w"),
            ("age", "齡", 36, "center"),
            ("succ", "≤24", 42, "center"),
            ("reason", "斷層診斷", 136, "w"),
        ]
        self._gap_tree = _SimplePlayerTree(left, g_cols)
        self._gap_tree.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        # 右側：140人選秀會議總覽表（支援點擊表頭排序）
        right = ctk.CTkFrame(split, fg_color=BG_PANEL, corner_radius=8)
        split.add(right, minsize=300, stretch="always")

        right_hdr = ctk.CTkFrame(right, fg_color="transparent")
        right_hdr.pack(fill="x", padx=10, pady=(7, 4))
        ctk.CTkLabel(
            right_hdr,
            text="選秀候選池（雙擊檢視 · 右鍵或按「選入本隊」自動更新急迫度）",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=FG_TEXT,
            anchor="w",
        ).pack(side="left", fill="x", expand=True)

        self._draft_pick_btn = ctk.CTkButton(
            right_hdr,
            text="選入本隊 (+)",
            width=92,
            height=26,
            fg_color="#059669",
            hover_color="#047857",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._draft_selected_prospect,
        )
        self._draft_pick_btn.pack(side="right")

        d_cols = [
            ("tag", "適配", 84, "center"),
            ("name", "球員", 100, "w"),
            ("age", "年齡", 42, "center"),
            ("origin", "出身", 60, "center"),
            ("bonus", "推定等級", 64, "center"),
            ("pos", "守位", 44, "center"),
            ("apt", "守位/投手適性", 104, "w"),
            ("ptype", "類型", 60, "center"),
            ("star", "真實★", 52, "e"),
            ("ceil", "未來★", 56, "e"),
            ("vel", "球速", 48, "e"),
            ("sta", "體力", 50, "center"),
            ("rec", "回復", 50, "center"),
            ("pitches", "球種", 44, "center"),
            ("con", "巧打", 50, "center"),
            ("pwr", "長打", 50, "center"),
            ("spd", "走力", 50, "center"),
            ("arm", "肩力", 50, "center"),
            ("fld", "守備", 50, "center"),
            ("traits", "特殊能力", 140, "w"),
            ("fit", "Value分", 58, "e"),
        ]
        self._draft_tree = _SimplePlayerTree(right, d_cols, on_inspect=self._on_inspect)
        self._draft_tree.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self._draft_tree.tree.bind("<Button-3>", self._on_draft_right_click)

    def _handle_scan_draft(self) -> None:
        if self._on_scan_draft_pool is not None:
            self._on_scan_draft_pool()

    def _on_toggle_draft_auto_sync(self) -> None:
        if self._draft_auto_sync_var.get():
            self._schedule_draft_sync()
        else:
            self._cancel_draft_sync()

    def _cancel_draft_sync(self) -> None:
        if self._draft_sync_after_id is not None:
            try:
                self.after_cancel(self._draft_sync_after_id)
            except Exception:
                pass
            self._draft_sync_after_id = None

    def _schedule_draft_sync(self) -> None:
        self._cancel_draft_sync()
        if not self._draft_auto_sync_var.get() or not self._draft_pool or self._on_sync_draft_pool is None:
            return
        self._draft_sync_after_id = self.after(4000, self._tick_draft_sync)

    def _tick_draft_sync(self) -> None:
        self._draft_sync_after_id = None
        if not self._draft_auto_sync_var.get() or not self._draft_pool or self._on_sync_draft_pool is None:
            return
        self._on_sync_draft_pool(list(self._draft_pool))
        self._schedule_draft_sync()

    def _my_draft_pick_keys(self) -> set[tuple[str, int]]:
        return {(pk.player.name, pk.player.birth_year) for pk in self._my_draft_picks}

    def _record_removed_prospect(self, player: Player) -> None:
        key = (player.name, player.birth_year)
        if key in self._my_draft_pick_keys():
            return
        self._removed_draft_prospects = [
            p for p in self._removed_draft_prospects if (p.name, p.birth_year) != key
        ]
        self._removed_draft_prospects.insert(0, player)
        if len(self._removed_draft_prospects) > 60:
            self._removed_draft_prospects = self._removed_draft_prospects[:60]

    def _draft_selected_prospect(self) -> None:
        sel = self._draft_tree.tree.selection()
        if not sel:
            return
        player = self._draft_tree._item_player.get(sel[0])
        if player is None:
            return
        pref_pos = self._draft_fit_pos_map.get((player.name, player.birth_year))
        self._add_my_draft_pick(player, preferred_pos=pref_pos)

    def _add_my_draft_pick(
        self,
        player: Player,
        preferred_pos: Optional[str] = None,
    ) -> None:
        key = (player.name, player.birth_year)
        if key in self._my_draft_pick_keys():
            return
        pos = infer_draft_pick_position(player, preferred_pos=preferred_pos)
        round_num = (
            player.draft_picked_round
            if player.draft_picked_round is not None
            else len(self._my_draft_picks) + 1
        )
        self._my_draft_picks.append(DraftPick(player=player, position=pos, round_num=round_num))
        self._manual_drafted_keys.discard(key)
        self._removed_draft_prospects = [
            p for p in self._removed_draft_prospects if (p.name, p.birth_year) != key
        ]
        self._update_draft_status_label()
        self._refresh_draft()

    def _remove_my_draft_pick(self, player: Player) -> None:
        key = (player.name, player.birth_year)
        kept: list[DraftPick] = []
        removed_pick: Optional[DraftPick] = None
        for pk in self._my_draft_picks:
            if (pk.player.name, pk.player.birth_year) == key and removed_pick is None:
                removed_pick = pk
            else:
                kept.append(pk)
        if removed_pick is None:
            return
        self._my_draft_picks = kept
        # 若該新秀已被遊戲自動同步移除出候選池，保留於可認領清單以便誤刪復原
        in_pool = any((p.name, p.birth_year) == key for p in self._draft_pool)
        if self._draft_pool and not in_pool:
            self._record_removed_prospect(removed_pick.player)
        self._update_draft_status_label()
        self._refresh_draft()

    def _change_my_draft_pick_position(self, player: Player, new_pos: str) -> None:
        key = (player.name, player.birth_year)
        changed = False
        for pk in self._my_draft_picks:
            if (pk.player.name, pk.player.birth_year) == key:
                if pk.position != new_pos:
                    pk.position = new_pos
                    changed = True
                break
        if changed:
            self._refresh_draft()

    def _clear_my_draft_picks(self) -> None:
        if not self._my_draft_picks:
            return
        pool_keys = {(p.name, p.birth_year) for p in self._draft_pool}
        for pk in self._my_draft_picks:
            key = (pk.player.name, pk.player.birth_year)
            if self._draft_pool and key not in pool_keys:
                self._removed_draft_prospects.insert(0, pk.player)
        self._my_draft_picks.clear()
        self._update_draft_status_label()
        self._refresh_draft()

    def _open_claim_removed_menu(self) -> None:
        menu = tk.Menu(self, tearoff=0)
        if not self._removed_draft_prospects:
            menu.add_command(
                label="尚無剛被挑走的新秀（可先於右側右鍵「選入本隊」）",
                state="disabled",
            )
        else:
            for p in self._removed_draft_prospects[:20]:
                pos = infer_draft_pick_position(p)
                rd = f"第{p.draft_picked_round}輪 " if p.draft_picked_round is not None else ""
                star = compute_draft_true_star(p)
                menu.add_command(
                    label=f"{rd}{p.name} ({pos} · ★{star})",
                    command=lambda player=p, position=pos: self._add_my_draft_pick(player, preferred_pos=position),
                )
        try:
            x = self._claim_removed_btn.winfo_rootx()
            y = self._claim_removed_btn.winfo_rooty() + self._claim_removed_btn.winfo_height()
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def _on_picked_right_click(self, event: tk.Event) -> None:
        iid = self._picked_tree.tree.identify_row(event.y)
        menu = tk.Menu(self, tearoff=0)
        if iid and iid in self._picked_tree._item_player:
            player = self._picked_tree._item_player[iid]
            self._picked_tree.tree.selection_set(iid)
            key = (player.name, player.birth_year)
            cur_pick = next(
                (pk for pk in self._my_draft_picks if (pk.player.name, pk.player.birth_year) == key),
                None,
            )
            cands = get_draft_pick_candidate_positions(player)
            if cur_pick is not None and len(cands) > 1:
                pos_menu = tk.Menu(menu, tearoff=0)
                for pos in cands:
                    mark = "✓ " if pos == cur_pick.position else "   "
                    pos_menu.add_command(
                        label=f"{mark}{pos}",
                        command=lambda p=player, np=pos: self._change_my_draft_pick_position(p, np),
                    )
                menu.add_cascade(label=f"切換培養守位（目前：{cur_pick.position}）", menu=pos_menu)
                menu.add_separator()
            menu.add_command(
                label=f"撤銷指名「{player.name}」",
                command=lambda p=player: self._remove_my_draft_pick(p),
            )
        if self._my_draft_picks:
            if menu.index("end") is not None:
                menu.add_separator()
            menu.add_command(
                label=f"清空本屆已選名單 ({len(self._my_draft_picks)} 人)",
                command=self._clear_my_draft_picks,
            )
        if menu.index("end") is not None:
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()

    def _on_draft_right_click(self, event: tk.Event) -> None:
        iid = self._draft_tree.tree.identify_row(event.y)
        menu = tk.Menu(self, tearoff=0)
        if iid and iid in self._draft_tree._item_player:
            player = self._draft_tree._item_player[iid]
            self._draft_tree.tree.selection_set(iid)
            pref_pos = self._draft_fit_pos_map.get((player.name, player.birth_year))
            disp_pos = infer_draft_pick_position(player, preferred_pos=pref_pos)
            menu.add_command(
                label=f"選入本隊：「{player.name}」({disp_pos})（自動更新急迫度）",
                command=lambda p=player, pos=disp_pos: self._add_my_draft_pick(p, preferred_pos=pos),
            )
            menu.add_command(
                label=f"標記「{player.name}」為他隊挑走（刪去）",
                command=lambda p=player: self._mark_prospect_drafted(p),
            )
        if self._manual_drafted_keys:
            if menu.index("end") is not None:
                menu.add_separator()
            menu.add_command(
                label=f"恢復手動刪去的 {len(self._manual_drafted_keys)} 名新秀",
                command=self._restore_manual_drafted,
            )
        if menu.index("end") is not None:
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()

    def _mark_prospect_drafted(self, player: Player) -> None:
        self._manual_drafted_keys.add((player.name, player.birth_year))
        self._record_removed_prospect(player)
        self._update_draft_status_label()
        self._refresh_draft()

    def _restore_manual_drafted(self) -> None:
        restored = set(self._manual_drafted_keys)
        self._manual_drafted_keys.clear()
        self._removed_draft_prospects = [
            p for p in self._removed_draft_prospects if (p.name, p.birth_year) not in restored
        ]
        self._update_draft_status_label()
        self._refresh_draft()

    def _update_draft_status_label(self) -> None:
        my_count = len(self._my_draft_picks)
        my_note = f"  ·  本隊已選 {my_count} 名" if my_count > 0 else ""
        if not self._draft_pool:
            if my_count > 0:
                self._draft_status_lbl.configure(
                    text=f"預覽模式{my_note}（急迫度已即時更新）",
                    text_color="#34d399",
                )
            else:
                self._draft_status_lbl.configure(
                    text="尚未掃描選秀池（目前以聯盟新秀預覽）",
                    text_color=FG_MUTED,
                )
            return
        excluded_keys = self._manual_drafted_keys | self._my_draft_pick_keys()
        remaining, removed_by_roster = filter_drafted_prospects(
            self._draft_pool,
            self._all_players,
            excluded_keys,
        )
        total_removed = self._draft_removed_count + len(removed_by_roster)
        if total_removed > 0:
            self._draft_status_lbl.configure(
                text=f"選秀池剩餘 {len(remaining)} 名（已刪去 {total_removed} 名已被挑走{my_note}）",
                text_color="#34d399",
            )
        else:
            self._draft_status_lbl.configure(
                text=f"已鎖定實機選秀池：共 {len(remaining)} 名候選新秀（已繞過球探迷霧{my_note}）",
                text_color="#34d399",
            )

    def set_draft_pool(self, prospects: list[Player], status_text: Optional[str] = None) -> None:
        self._draft_pool = list(prospects)
        self._draft_removed_count = 0
        self._manual_drafted_keys.clear()
        self._removed_draft_prospects.clear()
        if status_text:
            self._draft_status_lbl.configure(text=status_text, text_color="#34d399")
        elif self._draft_pool:
            self._update_draft_status_label()
        if self.tabs.get() == self.TAB_DRAFT:
            self._dirty_tabs[self.TAB_DRAFT] = False
            self._refresh_draft()
        else:
            self._dirty_tabs[self.TAB_DRAFT] = True
        if self._draft_pool:
            self._schedule_draft_sync()
        else:
            self._cancel_draft_sync()

    def apply_draft_sync(self, remaining: list[Player], removed: list[Player]) -> None:
        """接收背景同步結果，自動刪去已離開選秀池的新秀並即時更新清單。"""
        if not removed:
            return
        self._draft_pool = list(remaining)
        self._draft_removed_count += len(removed)
        picks_by_key = {(pk.player.name, pk.player.birth_year): pk for pk in self._my_draft_picks}
        for p in removed:
            key = (p.name, p.birth_year)
            if key in picks_by_key:
                if p.draft_picked_round is not None:
                    picks_by_key[key].round_num = p.draft_picked_round
            else:
                self._record_removed_prospect(p)
        self._update_draft_status_label()
        if self.tabs.get() == self.TAB_DRAFT:
            self._dirty_tabs[self.TAB_DRAFT] = False
            self._refresh_draft()
        else:
            self._dirty_tabs[self.TAB_DRAFT] = True

    def _build_fa_tab(self, parent: tk.Misc) -> None:
        # 頂部實機市場掃描與來源篩選列
        top_bar = ctk.CTkFrame(parent, fg_color=BG_PANEL, corner_radius=8)
        top_bar.pack(fill="x", pady=(0, 6))

        self.scan_market_btn = ctk.CTkButton(
            top_bar,
            text="掃描市場池 (Live)",
            width=155,
            fg_color=ACCENT,
            command=self._handle_scan_market,
        )
        self.scan_market_btn.pack(side="left", padx=(10, 10), pady=7)

        self._market_status_lbl = ctk.CTkLabel(
            top_bar,
            text="尚未掃描實機市場池（請進入海外歸國 / FA 畫面後點擊「掃描市場池 (Live)」，已隔離現役名單避免誤入）",
            font=ctk.CTkFont(size=12),
            text_color=FG_MUTED,
        )
        self._market_status_lbl.pack(side="left", padx=(0, 12), pady=7)

        self._fa_source_var = ctk.StringVar(value="全部來源")
        ctk.CTkSegmentedButton(
            top_bar,
            values=["全部來源", "旅外歸國", "國內 FA"],
            variable=self._fa_source_var,
            command=lambda _: self._refresh_fa(),
        ).pack(side="right", padx=(0, 10), pady=7)

        # 次列：類別、高升級門檻與搜尋
        bar = ctk.CTkFrame(parent, fg_color=BG_PANEL, corner_radius=8)
        bar.pack(fill="x", pady=(0, 8))

        ctk.CTkLabel(bar, text="類別:", text_color=FG_MUTED).pack(side="left", padx=(12, 4), pady=7)
        self._fa_cat_var = ctk.StringVar(value="全部")
        ctk.CTkSegmentedButton(
            bar,
            values=["全部", "投手", "野手", "二刀流"],
            variable=self._fa_cat_var,
            command=lambda _: self._refresh_fa(),
        ).pack(side="left", padx=(0, 14), pady=7)

        ctk.CTkLabel(bar, text="僅看高升級(≥+20★):", text_color=FG_MUTED).pack(side="left", padx=(0, 4))
        self._fa_upgrade_only = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            bar, text="", width=24, variable=self._fa_upgrade_only, command=self._refresh_fa
        ).pack(side="left", padx=(0, 14))

        ctk.CTkLabel(bar, text="搜尋目標:", text_color=FG_MUTED).pack(side="left", padx=(0, 4))
        self._fa_search_var = ctk.StringVar(value="")
        self._fa_search_var.trace_add("write", lambda *_: self._refresh_fa())
        ctk.CTkEntry(
            bar,
            textvariable=self._fa_search_var,
            placeholder_text="輸入球員姓名（如 大谷 / 藤平 / 紅林）...",
            width=210,
        ).pack(side="left", padx=(0, 12), pady=7)

        cols = [
            ("badge", "市場規則標籤", 142, "center"),
            ("verdict", "GM 評價", 92, "center"),
            ("name", "目標球員", 112, "w"),
            ("team", "原隊/來源", 86, "center"),
            ("role", "定位", 86, "center"),
            ("age", "年齡", 44, "center"),
            ("star", "星等", 54, "e"),
            ("sal", "年俸 / 薪資影響", 136, "e"),
            ("top3", "我隊同位前三", 168, "w"),
            ("delta", "淨戰力升級", 122, "center"),
            ("mix", "投打結構 (二刀流雙顯)", 172, "w"),
            ("risk", "年齡曲線 / 紅特 / 補償", 176, "w"),
        ]
        self._fa_tree = _SimplePlayerTree(parent, cols, on_inspect=self._on_inspect)
        self._fa_tree.pack(fill="both", expand=True)

    def _handle_scan_market(self) -> None:
        if self._on_scan_market_pool is not None:
            self._on_scan_market_pool()

    def set_market_pool(
        self,
        market_players: list[Player],
        status_text: Optional[str] = None,
    ) -> None:
        self._market_pool = list(market_players)
        if status_text:
            self._market_status_lbl.configure(text=status_text, text_color="#fbbf24")
        elif self._market_pool:
            ov_cnt = sum(1 for p in self._market_pool if p.market_type == "OVERSEAS_RETURN")
            fa_cnt = sum(1 for p in self._market_pool if p.market_type == "DOMESTIC_FA")
            self._market_status_lbl.configure(
                text=f"已鎖定實機市場池：旅外歸國 {ov_cnt} 人 · 國內 FA {fa_cnt} 人（共 {len(self._market_pool)} 人）",
                text_color="#34d399",
            )
        if self.tabs.get() == self.TAB_FA:
            self._dirty_tabs[self.TAB_FA] = False
            self._refresh_fa()
        else:
            self._dirty_tabs[self.TAB_FA] = True

    def update_data(
        self,
        players: list[Player],
        *,
        selected_team_id: Optional[int],
        season_year: int,
        league_ctx: LeagueContext,
        depth_chart: Optional[dict[str, PositionDepth]] = None,
    ) -> None:
        team_changed = (
            self._selected_team_id is not None
            and selected_team_id != self._selected_team_id
        )
        year_changed = (
            bool(self._all_players)
            and season_year != self._season_year
        )
        if team_changed or year_changed:
            self._my_draft_picks.clear()
            self._removed_draft_prospects.clear()
        self._all_players = players
        self._selected_team_id = selected_team_id
        self._season_year = season_year
        self._league_ctx = league_ctx
        self._cached_depth_chart = depth_chart
        for tab_name in self._dirty_tabs:
            self._dirty_tabs[tab_name] = True
        self._refresh_tab_if_dirty(self.tabs.get())

    def _our_and_rival_players(self) -> tuple[list[Player], list[Player]]:
        if self._selected_team_id is not None:
            ours = [p for p in self._all_players if p.team_id == self._selected_team_id]
            rivals = [p for p in self._all_players if p.team_id != self._selected_team_id]
        else:
            ours = list(self._all_players)
            rivals = list(self._all_players)
        return ours, rivals

    def _refresh_picked_panel(self) -> None:
        picks = self._my_draft_picks
        if not picks:
            self._picked_header_lbl.configure(text="本屆已選名單 (0 人)", text_color=FG_MUTED)
            self._picked_tree.set_rows([])
            return

        pos_counts: dict[str, int] = {}
        for pk in picks:
            pos_counts[pk.position] = pos_counts.get(pk.position, 0) + 1
        summary = " / ".join(f"{pos}×{cnt}" for pos, cnt in pos_counts.items())
        self._picked_header_lbl.configure(
            text=f"本屆已選 {len(picks)} 人 · {summary}",
            text_color="#34d399",
        )

        picked_rows: list[tuple[Optional[Player], list[str], str]] = []
        for idx, pk in enumerate(picks, start=1):
            p = pk.player
            rd = pk.round_num if pk.round_num is not None else idx
            age = p.age(self._season_year)
            true_star = compute_draft_true_star(p)
            pot = compute_draft_potential(p, self._season_year, true_star)
            future_txt = (
                str(p.draft_future_star)
                if p.draft_future_star is not None
                else format_grade_value(pot)
            )
            is_dup = pos_counts.get(pk.position, 0) > (2 if pk.position in ("SP", "RP") else 1)
            tier = "warn" if is_dup else "good"
            picked_rows.append(
                (
                    p,
                    [
                        f"#{rd}",
                        pk.position,
                        p.name,
                        str(age) if age > 0 else "-",
                        str(true_star),
                        future_txt,
                    ],
                    tier,
                )
            )
        self._picked_tree.set_rows(picked_rows)

    def _refresh_draft(self) -> None:
        ours, rivals = self._our_and_rival_players()
        my_pick_keys = self._my_draft_pick_keys()
        excluded_keys = self._manual_drafted_keys | my_pick_keys

        # 優先顯示實機掃描到的選秀會議池 (140人)，並自動過濾已入團/已標記挑走/本隊已選的新秀；
        # 尚未掃描時以他隊 <=23 歲新秀預覽。
        if self._draft_pool:
            pool, _ = filter_drafted_prospects(
                self._draft_pool,
                self._all_players,
                excluded_keys,
            )
            self._update_draft_status_label()
        else:
            pool = [
                p
                for p in rivals
                if 0 < p.age(self._season_year) <= 23
                and (p.name, p.birth_year) not in excluded_keys
            ]
            self._update_draft_status_label()

        report = build_draft_board(
            ours,
            season_year=self._season_year,
            prospect_pool=pool,
            depth_chart=self._get_depth_chart(),
            drafted_picks=self._my_draft_picks,
        )

        self._refresh_picked_panel()

        urgent_cnt = len(report.urgent_positions)
        if self._my_draft_picks:
            self._gap_header_lbl.configure(
                text=f"本隊斷層急迫度（已計入本屆指名 · 餘 {urgent_cnt} 急迫）"
            )
        else:
            self._gap_header_lbl.configure(
                text=f"本隊 Depth Chart 斷層急迫度（{urgent_cnt} 個急迫）"
            )

        gap_rows: list[tuple[Optional[Player], list[str], str]] = []
        for g in report.gaps:
            if g.urgency_score >= 75:
                tier = "danger"
            elif g.is_urgent:
                tier = "warn"
            elif g.drafted_count > 0:
                tier = "info"
            else:
                tier = "good"
            gap_rows.append(
                (
                    None,
                    [
                        f"{g.position} {g.label_zh}",
                        f"{g.urgency_score}",
                        f"+{g.drafted_count}" if g.drafted_count > 0 else "-",
                        g.starter_name,
                        str(g.starter_age) if g.starter_age > 0 else "-",
                        f"{g.young_successor_count}人",
                        g.reason,
                    ],
                    tier,
                )
            )
        self._gap_tree.set_rows(gap_rows)

        self._draft_fit_pos_map = {
            (f.player.name, f.player.birth_year): f.matched_position
            for f in report.prospects
        }

        cat_flt = self._draft_cat_var.get()
        orig_flt = self._draft_origin_var.get()
        tier_flt = self._draft_tier_var.get()
        urgent_only = self._draft_urgent_only.get()

        fit_rows: list[tuple[Optional[Player], list[str], str]] = []
        for f in report.prospects:
            if urgent_only and not f.is_urgent_fit:
                continue
            if not match_draft_position_group(f.player, cat_flt, f.matched_position):
                continue
            if orig_flt != "全部出身" and f.origin != orig_flt:
                continue
            if tier_flt != "全部等級" and f.salary_tier != tier_flt:
                continue

            tier = (
                "good" if (f.is_urgent_fit and f.star >= 260) else
                "info" if f.is_urgent_fit else
                "muted" if f.tag == "本屆已補" else
                "warn" if f.star >= 290 else "normal"
            )
            p = f.player
            show_pitch = p.category in (PlayerCategory.PITCHER, PlayerCategory.TWO_WAY)
            show_bat = p.category in (PlayerCategory.BATTER, PlayerCategory.TWO_WAY)
            vel_txt = str(p.velocity) if show_pitch and p.velocity > 0 else "-"
            sta_txt = format_grade_value(p.stamina) if show_pitch else "-"
            rec_txt = format_grade_value(p.recovery) if show_pitch else "-"
            pitches_txt = str(len(p.pitch_slots)) if show_pitch else "-"
            avg_con = (p.contact_r + p.contact_l) / 2.0
            best_fld = max(p.fielding.values(), default=0)
            con_txt = format_grade_value(avg_con) if show_bat else "-"
            pwr_txt = format_grade_value(p.power) if show_bat else "-"
            spd_txt = format_grade_value(p.speed) if show_bat else "-"
            arm_txt = format_grade_value(p.arm) if show_bat else "-"
            fld_txt = format_grade_value(best_fld) if show_bat else "-"

            fit_rows.append(
                (
                    p,
                    [
                        f.tag,
                        p.name,
                        str(f.age) if f.age > 0 else "-",
                        f.origin,
                        f.salary_tier,
                        f.matched_position,
                        f.aptitude_summary,
                        p.player_type or "-",
                        str(f.star),
                        str(f.future_star) if f.future_star is not None else format_grade_value(f.potential_score),
                        vel_txt,
                        sta_txt,
                        rec_txt,
                        pitches_txt,
                        con_txt,
                        pwr_txt,
                        spd_txt,
                        arm_txt,
                        fld_txt,
                        f.traits_summary,
                        f"{f.fit_score:.1f}",
                    ],
                    tier,
                )
            )
        self._draft_tree.set_rows(fit_rows)

    def _refresh_fa(self) -> None:
        ours, _ = self._our_and_rival_players()
        src_flt = self._fa_source_var.get()
        cat_flt = self._fa_cat_var.get()
        kw = self._fa_search_var.get().strip().lower()
        upgrade_only = self._fa_upgrade_only.get()

        # 嚴格隔離：只評估具明確旅外歸國 / FA 宣言狀態碼之市場池球員，防止現役球員滲漏
        source_pool = self._market_pool

        filtered_market: list[Player] = []
        for p in source_pool:
            if src_flt == "旅外歸國" and p.market_type != "OVERSEAS_RETURN":
                continue
            if src_flt == "國內 FA" and p.market_type != "DOMESTIC_FA":
                continue
            if kw and kw not in p.name.lower():
                continue
            if cat_flt == "投手" and p.category not in (PlayerCategory.PITCHER, PlayerCategory.TWO_WAY):
                continue
            if cat_flt == "野手" and p.category not in (PlayerCategory.BATTER, PlayerCategory.TWO_WAY):
                continue
            if cat_flt == "二刀流" and p.category != PlayerCategory.TWO_WAY:
                continue
            filtered_market.append(p)

        evals = evaluate_fa_targets(
            ours,
            filtered_market,
            self._league_ctx,
            season_year=self._season_year,
            all_league_players=self._all_players,
            require_market_status=True,
            depth_chart=self._get_depth_chart(),
        )
        rows: list[tuple[Optional[Player], list[str], str]] = []
        for e in evals:
            if upgrade_only and not kw and e.net_star_upgrade < 20:
                continue
            tier = (
                "good" if e.verdict == "強烈推薦網羅" else
                "info" if e.verdict == "顯著升級" else
                "warn" if e.market_type == "OVERSEAS_RETURN" else
                "muted" if e.verdict == "性價比偏低" else "normal"
            )
            name_disp = e.player.name
            if e.is_two_way:
                name_disp += " [二刀流]"
            elif e.player.is_foreign:
                name_disp += " [洋]"
            rows.append(
                (
                    e.player,
                    [
                        e.market_badge,
                        e.verdict,
                        name_disp,
                        e.origin_team,
                        e.role_key,
                        str(e.age) if e.age > 0 else "-",
                        e.player.display_star,
                        e.payroll_impact_text,
                        e.team_top3_summary,
                        f"{e.net_star_upgrade:+d}★ (綜合{e.upgrade_score:+.0f})",
                        e.pitch_mix_summary,
                        e.risk_flags,
                    ],
                    tier,
                )
            )
        self._fa_tree.set_rows(rows[:120])

    def _build_free_agent_tab(self, parent: tk.Misc) -> None:
        top_bar = ctk.CTkFrame(parent, fg_color=BG_PANEL, corner_radius=8)
        top_bar.pack(fill="x", pady=(0, 6))

        self.scan_free_btn = ctk.CTkButton(
            top_bar,
            text="掃描自由合約池 (Live)",
            width=165,
            fg_color=ACCENT,
            command=self._handle_scan_free_agents,
        )
        self.scan_free_btn.pack(side="left", padx=(10, 10), pady=7)

        self._free_status_lbl = ctk.CTkLabel(
            top_bar,
            text="尚未掃描自由合約池（進入「和自由合約選手談約」畫面後按掃描，純二元 [簽約]/[不簽] 評估）",
            font=ctk.CTkFont(size=12),
            text_color=FG_MUTED,
        )
        self._free_status_lbl.pack(side="left", padx=(0, 12), pady=7)

        self._free_origin_var = ctk.StringVar(value="全部")
        ctk.CTkSegmentedButton(
            top_bar,
            values=["全部", "僅本土", "僅洋將 [助]"],
            variable=self._free_origin_var,
            command=lambda _: self._refresh_free_agents(),
        ).pack(side="right", padx=(0, 10), pady=7)

        bar = ctk.CTkFrame(parent, fg_color=BG_PANEL, corner_radius=8)
        bar.pack(fill="x", pady=(0, 8))

        ctk.CTkLabel(bar, text="類別:", text_color=FG_MUTED).pack(side="left", padx=(12, 4), pady=7)
        self._free_cat_var = ctk.StringVar(value="全部")
        ctk.CTkSegmentedButton(
            bar,
            values=["全部", "投手", "野手"],
            variable=self._free_cat_var,
            command=lambda _: self._refresh_free_agents(),
        ).pack(side="left", padx=(0, 14), pady=7)

        self._free_sign_only = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            bar,
            text="僅看 [簽約]",
            variable=self._free_sign_only,
            command=self._refresh_free_agents,
        ).pack(side="left", padx=(0, 14), pady=7)

        ctk.CTkLabel(bar, text="搜尋:", text_color=FG_MUTED).pack(side="left", padx=(0, 4))
        self._free_search_var = ctk.StringVar(value="")
        self._free_search_var.trace_add("write", lambda *_: self._refresh_free_agents())
        ctk.CTkEntry(
            bar,
            textvariable=self._free_search_var,
            placeholder_text="輸入姓名（如 森下 / 大竹 / エスピノーザ）...",
            width=220,
        ).pack(side="left", padx=(0, 12), pady=7)

        cols = [
            ("decision", "二元建議", 74, "center"),
            ("tag", "分類標籤", 104, "center"),
            ("name", "球員", 122, "w"),
            ("nat", "身分", 52, "center"),
            ("team", "原隊", 68, "center"),
            ("role", "定位", 50, "center"),
            ("age", "年齡", 44, "center"),
            ("star", "真實★", 54, "e"),
            ("ceil", "潛力", 54, "center"),
            ("sal", "固定 Ask 年俸", 92, "e"),
            ("score", "CP值", 60, "e"),
            ("top3", "我隊同位前三", 136, "w"),
            ("reason", "簽約 / 略過依據", 210, "w"),
        ]
        self._free_tree = _SimplePlayerTree(parent, cols, on_inspect=self._on_inspect)
        self._free_tree.pack(fill="both", expand=True)

    def _handle_scan_free_agents(self) -> None:
        if self._on_scan_free_agents is not None:
            self._on_scan_free_agents()

    def set_free_agent_pool(
        self,
        free_agents: list[Player],
        status_text: Optional[str] = None,
    ) -> None:
        self._free_agent_pool = list(free_agents)
        if status_text:
            self._free_status_lbl.configure(text=status_text, text_color="#fbbf24")
        if self.tabs.get() == self.TAB_FREE:
            self._dirty_tabs[self.TAB_FREE] = False
            self._refresh_free_agents()
        else:
            self._dirty_tabs[self.TAB_FREE] = True

    def _refresh_free_agents(self) -> None:
        ours, _ = self._our_and_rival_players()
        if not self._free_agent_pool:
            self._free_tree.set_rows([])
            return

        report = evaluate_free_agent_pool(
            ours,
            self._free_agent_pool,
            season_year=self._season_year,
            depth_chart=self._get_depth_chart(),
        )
        self._free_status_lbl.configure(
            text=(
                f"自由合約池 {len(self._free_agent_pool)} 人  |  "
                f"支配下 {report.roster_count}/{report.roster_cap} (餘{report.roster_slots_left}格)  |  "
                f"洋將 {report.foreign_count}/{report.foreign_limit}  |  "
                f"建議 [簽約]：本土 {report.sign_domestic_count} / 洋將 {report.sign_foreign_count}"
            ),
            text_color="#34d399",
        )

        orig_flt = self._free_origin_var.get()
        cat_flt = self._free_cat_var.get()
        sign_only = self._free_sign_only.get()
        kw = self._free_search_var.get().strip().lower()

        rows: list[tuple[Optional[Player], list[str], str]] = []
        for d in report.decisions:
            if sign_only and d.decision != "[簽約]":
                continue
            if orig_flt == "僅本土" and d.is_foreign:
                continue
            if orig_flt == "僅洋將 [助]" and not d.is_foreign:
                continue
            if cat_flt == "投手" and d.player.category not in (PlayerCategory.PITCHER, PlayerCategory.TWO_WAY):
                continue
            if cat_flt == "野手" and d.player.category not in (PlayerCategory.BATTER, PlayerCategory.TWO_WAY):
                continue
            if kw and kw not in d.player.name.lower():
                continue

            tier = (
                "good" if (d.decision == "[簽約]" and not d.is_foreign) else
                "info" if (d.decision == "[簽約]" and d.is_foreign) else
                "warn" if d.tag == "[洋將名額考量]" else "muted"
            )
            rows.append(
                (
                    d.player,
                    [
                        d.decision,
                        d.tag,
                        d.player.name,
                        "[助]" if d.is_foreign else "本土",
                        d.origin_team,
                        d.role_key,
                        str(d.age) if d.age > 0 else "-",
                        d.player.display_star,
                        format_grade_value(d.ceiling) if d.ceiling is not None else "-",
                        format_salary_jp(d.ask_salary),
                        f"{d.cp_score:.1f}",
                        d.team_top3_summary,
                        d.reason,
                    ],
                    tier,
                )
            )
        self._free_tree.set_rows(rows)

    def _build_foreign_scout_tab(self, parent: tk.Misc) -> None:
        top_bar = ctk.CTkFrame(parent, fg_color=BG_PANEL, corner_radius=8)
        top_bar.pack(fill="x", pady=(0, 6))

        self.scan_foreign_btn = ctk.CTkButton(
            top_bar,
            text="掃描新洋將池 (Live)",
            width=155,
            fg_color=ACCENT,
            command=self._handle_scan_foreign,
        )
        self.scan_foreign_btn.pack(side="left", padx=(10, 10), pady=7)

        self._foreign_status_lbl = ctk.CTkLabel(
            top_bar,
            text="尚未掃描實機新洋將池（目前以聯盟洋將預覽；派出球探並有候選人進入候補名單後按掃描即可繞過 ? 迷霧）",
            font=ctk.CTkFont(size=12),
            text_color=FG_MUTED,
        )
        self._foreign_status_lbl.pack(side="left", padx=(0, 10), pady=7)

        self._foreign_mode_var = ctk.StringVar(value="補齊一軍即戰力")
        ctk.CTkSegmentedButton(
            top_bar,
            values=["補齊一軍即戰力", "挖掘二軍可培養新星"],
            variable=self._foreign_mode_var,
            command=lambda _: self._refresh_foreign_scout(),
        ).pack(side="right", padx=(0, 10), pady=7)

        bar = ctk.CTkFrame(parent, fg_color=BG_PANEL, corner_radius=8)
        bar.pack(fill="x", pady=(0, 8))

        self._foreign_quota_lbl = ctk.CTkLabel(
            bar,
            text="洋將名額: -",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#60a5fa",
        )
        self._foreign_quota_lbl.pack(side="left", padx=(12, 16), pady=7)

        ctk.CTkLabel(bar, text="守位/角色:", text_color=FG_MUTED).pack(side="left", padx=(0, 4))
        self._foreign_pos_var = ctk.StringVar(value="全部")
        ctk.CTkOptionMenu(
            bar,
            variable=self._foreign_pos_var,
            values=["全部", "投手", "野手", "SP", "RP", "CL", "C", "1B", "2B", "3B", "SS", "LF", "CF", "RF"],
            width=96,
            command=lambda _: self._refresh_foreign_scout(),
        ).pack(side="left", padx=(0, 14), pady=7)

        ctk.CTkLabel(bar, text="搜尋:", text_color=FG_MUTED).pack(side="left", padx=(0, 4))
        self._foreign_search_var = ctk.StringVar(value="")
        self._foreign_search_var.trace_add("write", lambda *_: self._refresh_foreign_scout())
        ctk.CTkEntry(
            bar,
            textvariable=self._foreign_search_var,
            placeholder_text="輸入洋將姓名...",
            width=180,
        ).pack(side="left", padx=(0, 10), pady=7)

        split = ResizableSplitPane(parent, orient="horizontal", initial_ratio=0.29)
        split.pack(fill="both", expand=True)

        # 左側：本隊即戰力 & 潛力空缺自動診斷
        left = ctk.CTkFrame(split, fg_color=BG_PANEL, corner_radius=8)
        split.add(left, minsize=200, stretch="always")
        ctk.CTkLabel(
            left,
            text="本隊需求自動診斷 (即戰力 / 潛力空缺)",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=FG_TEXT,
            anchor="w",
        ).pack(fill="x", padx=10, pady=8)

        n_cols = [
            ("pos", "守位", 54, "center"),
            ("tags", "需求標記", 118, "center"),
            ("starter", "#1主力", 80, "w"),
            ("star", "★", 44, "e"),
            ("age", "齡", 36, "center"),
            ("perf", "產出", 74, "center"),
            ("reason", "診斷依據", 136, "w"),
        ]
        self._needs_tree = _SimplePlayerTree(left, n_cols)
        self._needs_tree.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        # 右側：雙軌新洋將評分表
        right = ctk.CTkFrame(split, fg_color=BG_PANEL, corner_radius=8)
        split.add(right, minsize=300, stretch="always")
        ctk.CTkLabel(
            right,
            text="新洋將候選雷達（繞過球探迷霧 · 點擊表頭排序 · 雙擊檢視詳情）",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=FG_TEXT,
            anchor="w",
        ).pack(fill="x", padx=10, pady=8)

        f_cols = [
            ("tag", "推薦標籤", 114, "center"),
            ("name", "洋將姓名", 112, "w"),
            ("pos", "適配", 48, "center"),
            ("age", "年齡", 42, "center"),
            ("ptype", "類型", 64, "center"),
            ("star", "真實★", 54, "e"),
            ("ceil", "真實潛力", 66, "center"),
            ("headroom", "成長空間", 64, "e"),
            ("mix", "球種 / 基礎能力", 168, "w"),
            ("traits", "紅/青特", 100, "center"),
            ("score", "球探分", 58, "e"),
            ("reason", "評估與名額依據", 180, "w"),
        ]
        self._foreign_tree = _SimplePlayerTree(right, f_cols, on_inspect=self._on_inspect)
        self._foreign_tree.pack(fill="both", expand=True, padx=8, pady=(0, 8))

    def _handle_scan_foreign(self) -> None:
        if self._on_scan_foreign_pool is not None:
            self._on_scan_foreign_pool()

    def set_foreign_pool(
        self,
        foreign_players: list[Player],
        status_text: Optional[str] = None,
    ) -> None:
        self._foreign_pool = list(foreign_players)
        if status_text:
            self._foreign_status_lbl.configure(text=status_text, text_color="#fbbf24")
        elif self._foreign_pool:
            self._foreign_status_lbl.configure(
                text=f"已鎖定實機新洋將池：共 {len(self._foreign_pool)} 名候選（已繞過球探迷霧）",
                text_color="#34d399",
            )
        if self.tabs.get() == self.TAB_FOREIGN:
            self._dirty_tabs[self.TAB_FOREIGN] = False
            self._refresh_foreign_scout()
        else:
            self._dirty_tabs[self.TAB_FOREIGN] = True

    def _refresh_foreign_scout(self) -> None:
        ours, rivals = self._our_and_rival_players()
        pool = (
            self._foreign_pool
            if self._foreign_pool
            else [p for p in rivals if p.is_foreign]
        )
        mode = (
            FOREIGN_SCOUT_MODE_FARM
            if self._foreign_mode_var.get() == "挖掘二軍可培養新星"
            else FOREIGN_SCOUT_MODE_IMMEDIATE
        )
        pos_flt = self._foreign_pos_var.get()
        kw = self._foreign_search_var.get().strip().lower()

        report = evaluate_foreign_scout_pool(
            ours,
            pool,
            league_ctx=self._league_ctx,
            mode=mode,
            position_filter=pos_flt,
            season_year=self._season_year,
            depth_chart=self._get_depth_chart(),
        )

        self._foreign_quota_lbl.configure(text=report.needs.quota.summary)

        need_rows: list[tuple[Optional[Player], list[str], str]] = []
        for g in report.needs.gaps:
            tier = "danger" if g.is_immediate_gap else "warn" if g.is_farm_gap else "good"
            tag_txt = " / ".join(g.gap_tags) if g.gap_tags else "健康"
            need_rows.append(
                (
                    None,
                    [
                        f"{g.position} {g.label_zh}",
                        tag_txt,
                        g.starter_name,
                        str(g.starter_star) if g.starter_star > 0 else "-",
                        str(g.starter_age) if g.starter_age > 0 else "-",
                        g.starter_metric,
                        g.reason,
                    ],
                    tier,
                )
            )
        self._needs_tree.set_rows(need_rows)

        rows: list[tuple[Optional[Player], list[str], str]] = []
        for c in report.candidates:
            if kw and kw not in c.player.name.lower():
                continue
            tier = (
                "good" if c.tag in ("[極缺即戰力補洞]", "[二軍養成潛力股]") else
                "warn" if c.tag == "[洋將名額受限]" else "normal"
            )
            rows.append(
                (
                    c.player,
                    [
                        c.tag,
                        c.player.name,
                        c.matched_position,
                        str(c.age) if c.age > 0 else "-",
                        c.player_type,
                        str(c.true_star),
                        f"{format_grade_value(c.potential_score)} (★{c.potential_star})",
                        f"{c.growth_headroom:+d}★",
                        c.pitch_mix_summary,
                        c.traits_summary,
                        f"{c.scout_score:.1f}",
                        c.reason,
                    ],
                    tier,
                )
            )
        self._foreign_tree.set_rows(rows)
