"""戰情室總覽頁：空間棒球場鑽石配置（LF/CF/RF、3B/SS/2B/1B、中央投手丘 SP/RP/SU/CL、本壘 C/DH）。

採用原生 Tk Frame/Label 與單一 Canvas 卡片列表渲染，避免大量 CustomTkinter 子元件
在切換守位或拖曳分割線時產生重繪卡頓。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

import customtkinter as ctk

from core.constants import APTITUDE_COLORS, TEAM_NAMES, grade_colors, rating_to_grade
from core.depth_chart import (
    DIAMOND_POSITIONS,
    PITCHER_ROLES_ORDER,
    PositionCandidate,
    PositionDepth,
    build_team_depth_chart,
)
from core.models import Player
from ui.components import (
    ACCENT,
    BG_CARD,
    BG_CARD_ALT,
    BG_DARK,
    BG_PANEL,
    BORDER_SUBTLE,
    FG_MUTED,
    FG_TEXT,
    RankBadge,
    ResizableSplitPane,
)

BG_FIELD = "#13211a"
BORDER_FIELD = "#233d30"
BG_MOUND = "#241f1c"
BORDER_MOUND = "#5c4a3a"
BG_TAB_IDLE = "#1b1715"
FOREIGN_BG = "#9a3412"
FOREIGN_FG = "#ffedd5"
TYPE_BG = "#1e293b"
TYPE_FG = "#93c5fd"

FONT_FAMILY = "Microsoft JhengHei UI"
FONT_TITLE = (FONT_FAMILY, 11, "bold")
FONT_CARD_HDR = (FONT_FAMILY, 10, "bold")
FONT_STAR = (FONT_FAMILY, 10, "bold")
FONT_NAME = (FONT_FAMILY, 10, "bold")
FONT_BODY = (FONT_FAMILY, 9)
FONT_BODY_BOLD = (FONT_FAMILY, 9, "bold")
FONT_SMALL = (FONT_FAMILY, 8)
FONT_SMALL_BOLD = (FONT_FAMILY, 8, "bold")
FONT_DETAIL_TITLE = (FONT_FAMILY, 12, "bold")
FONT_DETAIL_SUB = (FONT_FAMILY, 9)
FONT_SECTION = (FONT_FAMILY, 10, "bold")
FONT_CAND_NAME = (FONT_FAMILY, 11, "bold")


def _draw_rounded_rect(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    radius: float,
    **kwargs: object,
) -> int:
    r = min(radius, max(0.0, (x2 - x1) / 2.0), max(0.0, (y2 - y1) / 2.0))
    pts = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, splinesteps=12, **kwargs)


def _make_aptitude_pill(
    parent: tk.Misc,
    symbol: str,
    *,
    bg_parent: str,
) -> tk.Label:
    bg, fg = APTITUDE_COLORS.get(symbol, APTITUDE_COLORS["-"])
    return tk.Label(
        parent,
        text=symbol,
        bg=bg,
        fg=fg,
        font=FONT_BODY_BOLD,
        width=2,
        pady=0,
    )


class _DiamondPositionCard(tk.Frame):
    """鑽石球場上的野手守位（含 DH）卡片（固定版面與元件池複用，零 destroy 開銷）。"""

    def __init__(
        self,
        master: tk.Misc,
        position: str,
        on_select: Callable[[str], None],
    ) -> None:
        super().__init__(
            master,
            bg=BG_CARD,
            highlightthickness=1,
            highlightbackground=BORDER_SUBTLE,
            highlightcolor=BORDER_SUBTLE,
            cursor="hand2",
        )
        self.position = position
        self._on_select = on_select
        self._selected = False
        self._current_bg = BG_CARD

        self._body = tk.Frame(self, bg=BG_CARD)
        self._body.pack(fill="both", expand=True, padx=8, pady=6)

        # Header row
        self._hdr = tk.Frame(self._body, bg=BG_CARD)
        self._hdr.pack(fill="x", pady=(0, 4))

        self._pos_lbl = tk.Label(
            self._hdr,
            text=position,
            font=FONT_CARD_HDR,
            bg=BG_CARD,
            fg=FG_TEXT,
            anchor="w",
        )
        self._pos_lbl.pack(side="left")

        self._star_lbl = tk.Label(
            self._hdr,
            text="",
            font=FONT_STAR,
            bg=BG_CARD,
            fg="#fbbf24",
        )
        self._star_lbl.pack(side="left", padx=(6, 0))

        self._count_lbl = tk.Label(
            self._hdr,
            text="",
            font=FONT_SMALL_BOLD,
            bg=BG_CARD,
            fg="#4ade80",
            anchor="e",
        )
        self._count_lbl.pack(side="right")

        # Starter container (fixed)
        self._starter_row = tk.Frame(self._body, bg=BG_CARD)
        self._starter_top = tk.Frame(self._starter_row, bg=BG_CARD)
        self._starter_top.pack(fill="x")

        self._starter_name_lbl = tk.Label(
            self._starter_top,
            text="",
            font=FONT_NAME,
            bg=BG_CARD,
            fg=FG_TEXT,
            anchor="w",
        )
        self._starter_name_lbl.pack(side="left")

        self._starter_foreign_lbl = tk.Label(
            self._starter_top,
            text="洋",
            bg=FOREIGN_BG,
            fg=FOREIGN_FG,
            font=FONT_SMALL_BOLD,
            padx=4,
        )

        self._starter_badge = RankBadge(
            self._starter_top,
            value=None,
            compact=False,
            fg_color=BG_CARD,
        )
        self._starter_badge.pack(side="right")

        self._starter_meta = tk.Frame(self._starter_row, bg=BG_CARD)
        self._starter_type_lbl = tk.Label(
            self._starter_meta,
            text="",
            bg=TYPE_BG,
            fg=TYPE_FG,
            font=FONT_SMALL,
            padx=5,
            pady=1,
        )
        self._starter_type_lbl.pack(side="left")

        # Empty starter fallback
        self._empty_starter_lbl = tk.Label(
            self._body,
            text="（一軍暫無適性人選）",
            font=FONT_BODY,
            bg=BG_CARD,
            fg="#f87171",
            anchor="w",
        )

        # Divider + fixed 2 preview slots (板凳 / 二軍)
        self._divider = tk.Frame(self._body, height=1, bg=BORDER_SUBTLE)
        self._preview_slots: list[tuple[tk.Frame, tk.Label, tk.Label, RankBadge]] = []
        for _ in range(2):
            row = tk.Frame(self._body, bg=BG_CARD)
            tag_lbl = tk.Label(
                row,
                text="",
                font=FONT_BODY_BOLD,
                bg=BG_CARD,
                fg="#60a5fa",
            )
            tag_lbl.pack(side="left")
            name_lbl = tk.Label(
                row,
                text="",
                font=FONT_BODY,
                bg=BG_CARD,
                fg=FG_TEXT,
                anchor="w",
            )
            name_lbl.pack(side="left", fill="x", expand=True)
            badge = RankBadge(
                row,
                value=None,
                show_value=False,
                compact=True,
                fg_color=BG_CARD,
            )
            badge.pack(side="right")
            self._preview_slots.append((row, tag_lbl, name_lbl, badge))

        self._extra_lbl = tk.Label(
            self._body,
            text="",
            font=FONT_SMALL,
            bg=BG_CARD,
            fg=FG_MUTED,
            anchor="w",
        )

        self._bind_click_recursive(self)

    def _bind_click_recursive(self, widget: tk.Misc) -> None:
        widget.bind("<Button-1>", self._handle_click, add="+")
        for child in widget.winfo_children():
            self._bind_click_recursive(child)

    def _handle_click(self, _event: tk.Event) -> None:
        self._on_select(self.position)

    def _set_bg_recursive(self, widget: tk.Misc, old_bg: str, new_bg: str) -> None:
        if isinstance(widget, RankBadge):
            widget.set_bg(new_bg)
            return
        try:
            if widget.cget("bg") == old_bg:
                widget.configure(bg=new_bg)
        except tk.TclError:
            pass
        for child in widget.winfo_children():
            self._set_bg_recursive(child, old_bg, new_bg)

    def set_selected(self, selected: bool) -> None:
        if selected == self._selected:
            return
        self._selected = selected
        new_bg = BG_CARD_ALT if selected else BG_CARD
        border = ACCENT if selected else BORDER_SUBTLE
        old_bg = self._current_bg
        self._current_bg = new_bg
        self.configure(
            bg=new_bg,
            highlightbackground=border,
            highlightcolor=border,
            highlightthickness=2 if selected else 1,
        )
        self._set_bg_recursive(self._body, old_bg, new_bg)

    def render(self, depth: PositionDepth) -> None:
        """透過 .configure() 與 set_rating() 原地更新資料，絕不 destroy 重建子元件。"""
        self._pos_lbl.configure(text=f"{depth.position}  {depth.label_zh}")

        if depth.starter is not None:
            self._star_lbl.configure(text=f"★{depth.starter.player.display_star}")
        else:
            self._star_lbl.configure(text="")

        count_color = "#4ade80" if depth.first_team_count > 0 else "#f87171"
        self._count_lbl.configure(
            text=f"一{depth.first_team_count} / 二{depth.second_team_count}",
            fg=count_color,
        )

        # Hide variable body widgets cleanly before re-packing in order
        self._starter_row.pack_forget()
        self._empty_starter_lbl.pack_forget()
        self._divider.pack_forget()
        for row, _, _, _ in self._preview_slots:
            row.pack_forget()
        self._extra_lbl.pack_forget()

        if depth.starter is not None:
            p = depth.starter.player
            self._starter_name_lbl.configure(text=p.name)
            if p.is_foreign:
                self._starter_foreign_lbl.pack(
                    side="left", padx=(5, 0), after=self._starter_name_lbl
                )
            else:
                self._starter_foreign_lbl.pack_forget()

            self._starter_badge.set_rating(value=depth.starter.suitability)

            if p.player_type:
                self._starter_type_lbl.configure(text=p.player_type)
                self._starter_meta.pack(fill="x", pady=(2, 0))
            else:
                self._starter_meta.pack_forget()

            self._starter_row.pack(fill="x", pady=1)
        else:
            self._empty_starter_lbl.pack(fill="x", pady=2)

        preview_items: list[tuple[str, PositionCandidate]] = []
        if depth.first_team_bench:
            preview_items.append(("板凳", depth.first_team_bench[0]))
        if depth.second_team_farm:
            preview_items.append(("二軍", depth.second_team_farm[0]))

        if preview_items:
            self._divider.pack(fill="x", pady=(5, 3))
            for idx, (tag_txt, cand) in enumerate(preview_items):
                row, tag_lbl, name_lbl, badge = self._preview_slots[idx]
                p = cand.player
                tag_color = "#60a5fa" if tag_txt == "板凳" else "#a78bfa"
                foreign_mark = " [洋]" if p.is_foreign else ""
                tag_lbl.configure(text=f"[{tag_txt}]", fg=tag_color)
                name_lbl.configure(text=f" {p.name}{foreign_mark} ★{p.display_star}")
                badge.set_rating(value=cand.suitability)
                row.pack(fill="x", pady=1)

        extra = max(0, len(depth.first_team_bench) - 1) + max(0, len(depth.second_team_farm) - 1)
        if extra > 0:
            self._extra_lbl.configure(text=f"+ 其餘 {extra} 名候補")
            self._extra_lbl.pack(fill="x", pady=(2, 0))


class _PitcherMoundCard(tk.Frame):
    """中央投手丘卡片：內建 SP / RP / SU / CL 頁籤切換並連動右側清單（元件池複用，零 destroy）。"""

    INITIAL_POOL_SIZE = 6

    def __init__(
        self,
        master: tk.Misc,
        on_select_role: Callable[[str], None],
    ) -> None:
        super().__init__(
            master,
            bg=BG_MOUND,
            highlightthickness=2,
            highlightbackground=BORDER_MOUND,
            highlightcolor=BORDER_MOUND,
            cursor="hand2",
        )
        self._on_select_role = on_select_role
        self._active_role: str = "SP"
        self._selected: bool = False
        self._depths: dict[str, PositionDepth] = {}
        self._tab_labels: dict[str, tk.Label] = {}
        self._wheel_handler: Optional[Callable[[tk.Event], str]] = None

        top_bar = tk.Frame(self, bg=BG_MOUND)
        top_bar.pack(fill="x", padx=8, pady=(6, 4))

        self._title_lbl = tk.Label(
            top_bar,
            text="P  投手丘",
            font=FONT_CARD_HDR,
            bg=BG_MOUND,
            fg="#fda4af",
            anchor="w",
        )
        self._title_lbl.pack(side="left")

        self._count_lbl = tk.Label(
            top_bar,
            text="",
            font=FONT_SMALL_BOLD,
            bg=BG_MOUND,
            fg="#4ade80",
            anchor="e",
        )
        self._count_lbl.pack(side="right")

        tab_bar = tk.Frame(self, bg=BG_TAB_IDLE, padx=2, pady=2)
        tab_bar.pack(fill="x", padx=8, pady=(0, 5))
        for col_idx, role in enumerate(PITCHER_ROLES_ORDER):
            tab_bar.grid_columnconfigure(col_idx, weight=1, uniform="mound_tabs")
            lbl = tk.Label(
                tab_bar,
                text=role,
                font=FONT_BODY_BOLD,
                bg=BG_TAB_IDLE,
                fg=FG_TEXT,
                pady=3,
                cursor="hand2",
            )
            lbl.grid(row=0, column=col_idx, sticky="ew", padx=1)
            lbl.bind("<Button-1>", lambda _e, r=role: self._handle_tab_change(r))
            self._tab_labels[role] = lbl

        self._list_body = tk.Frame(self, bg=BG_MOUND)
        self._list_body.pack(fill="both", expand=True, padx=8, pady=(0, 6))
        self._list_body.bind("<Button-1>", self._handle_body_click, add="+")

        self._empty_lbl = tk.Label(
            self._list_body,
            text="（一軍暫無指派此槽位投手）",
            font=FONT_BODY,
            bg=BG_MOUND,
            fg="#f87171",
            anchor="w",
        )
        self._empty_lbl.bind("<Button-1>", self._handle_body_click, add="+")

        # 預建投手列元件池 (row, idx_lbl, name_lbl, foreign_lbl, star_lbl, apt_lbl)
        self._row_pool: list[tuple[tk.Frame, tk.Label, tk.Label, tk.Label, tk.Label, tk.Label]] = []
        for _ in range(self.INITIAL_POOL_SIZE):
            self._row_pool.append(self._create_pooled_row())

        self._extra_lbl = tk.Label(
            self._list_body,
            text="",
            font=FONT_SMALL,
            bg=BG_MOUND,
            fg=FG_MUTED,
            anchor="w",
        )
        self._extra_lbl.bind("<Button-1>", self._handle_body_click, add="+")

        self._title_lbl.bind("<Button-1>", self._handle_body_click)
        self._update_tab_styles()

    def _handle_body_click(self, _event: tk.Event) -> None:
        self._on_select_role(self._active_role)

    def _create_pooled_row(
        self,
    ) -> tuple[tk.Frame, tk.Label, tk.Label, tk.Label, tk.Label, tk.Label]:
        row = tk.Frame(self._list_body, bg=BG_MOUND)
        idx_lbl = tk.Label(
            row,
            text="",
            width=3,
            font=FONT_SMALL_BOLD,
            bg=BG_MOUND,
            fg=FG_MUTED,
            anchor="w",
        )
        idx_lbl.pack(side="left")

        name_lbl = tk.Label(
            row,
            text="",
            font=FONT_BODY,
            bg=BG_MOUND,
            fg=FG_TEXT,
            anchor="w",
        )
        name_lbl.pack(side="left")

        foreign_lbl = tk.Label(
            row,
            text="洋",
            bg=FOREIGN_BG,
            fg=FOREIGN_FG,
            font=FONT_SMALL_BOLD,
            padx=3,
        )

        star_lbl = tk.Label(
            row,
            text="",
            font=FONT_BODY_BOLD,
            bg=BG_MOUND,
            fg="#fbbf24",
        )
        star_lbl.pack(side="left", padx=(5, 0))

        apt_lbl = _make_aptitude_pill(row, "-", bg_parent=BG_MOUND)
        apt_lbl.pack(side="right")

        for w in (row, idx_lbl, name_lbl, foreign_lbl, star_lbl, apt_lbl):
            w.bind("<Button-1>", self._handle_body_click, add="+")
            if self._wheel_handler is not None:
                w.bind("<MouseWheel>", self._wheel_handler, add="+")

        return row, idx_lbl, name_lbl, foreign_lbl, star_lbl, apt_lbl

    def set_wheel_handler(self, handler: Callable[[tk.Event], str]) -> None:
        self._wheel_handler = handler

    def _update_tab_styles(self) -> None:
        for role, lbl in self._tab_labels.items():
            if role == self._active_role:
                lbl.configure(bg=ACCENT, fg="#ffffff")
            else:
                lbl.configure(bg=BG_TAB_IDLE, fg=FG_MUTED)

    def set_selected(self, selected: bool, role: Optional[str] = None) -> None:
        role_changed = role in PITCHER_ROLES_ORDER and role != self._active_role
        if role_changed and role is not None:
            self._active_role = role
            self._update_tab_styles()
            self._render_active_role()
        if selected != self._selected:
            self._selected = selected
            border = ACCENT if selected else BORDER_MOUND
            self.configure(highlightbackground=border, highlightcolor=border)

    def update_depths(self, depth_chart: dict[str, PositionDepth]) -> None:
        self._depths = {r: depth_chart[r] for r in PITCHER_ROLES_ORDER if r in depth_chart}
        self._render_active_role()

    def _handle_tab_change(self, role: str) -> None:
        if role != self._active_role:
            self._active_role = role
            self._update_tab_styles()
            self._render_active_role()
        self._on_select_role(role)

    def _render_active_role(self) -> None:
        self._empty_lbl.pack_forget()
        self._extra_lbl.pack_forget()
        for row, _, _, _, _, _ in self._row_pool:
            row.pack_forget()

        depth = self._depths.get(self._active_role)
        if depth is None:
            self._title_lbl.configure(text=f"P  {self._active_role}")
            self._count_lbl.configure(text="")
            return

        limit = depth.slot_limit or 0
        filled = len(depth.active_slots)
        self._title_lbl.configure(text=f"P  {depth.position} {depth.label_zh}")
        self._count_lbl.configure(
            text=f"{filled}/{limit} 登錄 · 二{depth.second_team_count}",
            fg="#4ade80" if filled > 0 else "#f87171",
        )

        if not depth.active_slots:
            self._empty_lbl.pack(fill="x", pady=3)
        else:
            while len(self._row_pool) < len(depth.active_slots):
                self._row_pool.append(self._create_pooled_row())

            for idx, cand in enumerate(depth.active_slots):
                p = cand.player
                row, idx_lbl, name_lbl, foreign_lbl, star_lbl, apt_lbl = self._row_pool[idx]
                idx_lbl.configure(text=f"#{idx + 1}")
                name_lbl.configure(
                    text=p.name,
                    font=FONT_BODY_BOLD if idx == 0 else FONT_BODY,
                )
                if p.is_foreign:
                    foreign_lbl.pack(side="left", padx=(4, 0), after=name_lbl)
                else:
                    foreign_lbl.pack_forget()
                star_lbl.configure(text=f"★{p.display_star}")
                sym = cand.aptitude_symbol or "-"
                apt_bg, apt_fg = APTITUDE_COLORS.get(sym, APTITUDE_COLORS["-"])
                apt_lbl.configure(text=sym, bg=apt_bg, fg=apt_fg)
                row.pack(fill="x", pady=1)

        extra = len(depth.first_team_bench) + len(depth.second_team_farm)
        if extra > 0:
            self._extra_lbl.configure(text=f"+ 右側檢視 {extra} 名適性候補 (◎/○/△)")
            self._extra_lbl.pack(fill="x", pady=(3, 0))


class _CandidateCanvasList(tk.Frame):
    """單一 Canvas 渲染的守位候補清單（點擊切換與拖曳縮放皆毫秒級完成）。"""

    CARD_HEIGHT = 64
    CARD_GAP = 8
    SECTION_HDR_H = 30
    EMPTY_ROW_H = 26

    def __init__(
        self,
        master: tk.Misc,
        on_inspect_player: Callable[[Player], None],
    ) -> None:
        super().__init__(master, bg=BG_DARK)
        self._on_inspect = on_inspect_player
        self._sections: list[tuple[str, list[PositionCandidate], str, str, bool]] = []
        self._season_year: int = 2026
        self._card_hits: list[tuple[float, float, Player, int]] = []
        self._hovered_rect: Optional[int] = None
        self._resize_after_id: Optional[str] = None
        self._last_width: int = 0

        self.canvas = tk.Canvas(
            self,
            bg=BG_DARK,
            highlightthickness=0,
            bd=0,
        )
        self._vscroll = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self._vscroll.set)

        self.canvas.grid(row=0, column=0, sticky="nsew")
        self._vscroll.grid(row=0, column=1, sticky="ns")
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        self.canvas.bind("<Configure>", self._on_configure)
        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<MouseWheel>", self._on_wheel)

    def set_sections(
        self,
        sections: list[tuple[str, list[PositionCandidate], str, str, bool]],
        *,
        season_year: int,
    ) -> None:
        self._sections = sections
        self._season_year = season_year
        self.canvas.yview_moveto(0.0)
        self._redraw()

    def _on_configure(self, event: tk.Event) -> None:
        if abs(event.width - self._last_width) < 3:
            return
        if self._resize_after_id is not None:
            try:
                self.after_cancel(self._resize_after_id)
            except tk.TclError:
                pass
        self._resize_after_id = self.after(16, self._redraw)

    def _on_wheel(self, event: tk.Event) -> str:
        delta = getattr(event, "delta", 0)
        if delta:
            step = -int(delta / 120) * 3
            if step == 0:
                step = -3 if delta > 0 else 3
            self.canvas.yview_scroll(step, "units")
        return "break"

    def _hit_test(self, canvas_y: float) -> Optional[tuple[Player, int]]:
        for y0, y1, player, rect_id in self._card_hits:
            if y0 <= canvas_y <= y1:
                return player, rect_id
        return None

    def _on_motion(self, event: tk.Event) -> None:
        cy = self.canvas.canvasy(event.y)
        hit = self._hit_test(cy)
        new_rect = hit[1] if hit is not None else None
        if new_rect == self._hovered_rect:
            return
        if self._hovered_rect is not None:
            try:
                self.canvas.itemconfigure(self._hovered_rect, fill=BG_CARD, outline=BORDER_SUBTLE)
            except tk.TclError:
                pass
        self._hovered_rect = new_rect
        if new_rect is not None:
            self.canvas.itemconfigure(new_rect, fill=BG_CARD_ALT, outline=ACCENT)
            self.canvas.configure(cursor="hand2")
        else:
            self.canvas.configure(cursor="")

    def _on_leave(self, _event: tk.Event) -> None:
        if self._hovered_rect is not None:
            try:
                self.canvas.itemconfigure(self._hovered_rect, fill=BG_CARD, outline=BORDER_SUBTLE)
            except tk.TclError:
                pass
            self._hovered_rect = None
        self.canvas.configure(cursor="")

    def _on_click(self, event: tk.Event) -> None:
        cy = self.canvas.canvasy(event.y)
        hit = self._hit_test(cy)
        if hit is not None:
            self._on_inspect(hit[0])

    def _redraw(self) -> None:
        self._resize_after_id = None
        w = max(240, self.canvas.winfo_width())
        self._last_width = w
        self._hovered_rect = None
        self._card_hits.clear()
        self.canvas.delete("all")

        pad_x = 8
        card_x1 = pad_x
        card_x2 = w - pad_x
        y = 8

        for title, candidates, accent_color, empty_text, is_pitcher in self._sections:
            self.canvas.create_text(
                card_x1 + 2,
                y + self.SECTION_HDR_H // 2,
                text=title,
                fill=accent_color,
                font=FONT_SECTION,
                anchor="w",
            )
            y += self.SECTION_HDR_H

            if not candidates:
                self.canvas.create_text(
                    card_x1 + 10,
                    y + self.EMPTY_ROW_H // 2,
                    text=empty_text,
                    fill=FG_MUTED,
                    font=FONT_BODY,
                    anchor="w",
                )
                y += self.EMPTY_ROW_H
                continue

            for cand in candidates:
                y0 = y
                y1 = y + self.CARD_HEIGHT
                rect_id = _draw_rounded_rect(
                    self.canvas,
                    card_x1,
                    y0,
                    card_x2,
                    y1,
                    7,
                    fill=BG_CARD,
                    outline=BORDER_SUBTLE,
                    width=1,
                )
                self._draw_candidate_contents(
                    cand,
                    x1=card_x1,
                    x2=card_x2,
                    y0=y0,
                    is_pitcher=is_pitcher,
                )
                self._card_hits.append((y0, y1, cand.player, rect_id))
                y = y1 + self.CARD_GAP

            y += 4

        self.canvas.configure(scrollregion=(0, 0, w, max(y + 8, 1)))

    def _draw_candidate_contents(
        self,
        cand: PositionCandidate,
        *,
        x1: float,
        x2: float,
        y0: float,
        is_pitcher: bool,
    ) -> None:
        p = cand.player
        row1_y = y0 + 21
        row2_y = y0 + 45
        cx = x1 + 12

        # Row 1: 球員姓名 + [洋將] + 主守位標記
        name_id = self.canvas.create_text(
            cx,
            row1_y,
            text=p.name,
            fill=FG_TEXT,
            font=FONT_CAND_NAME,
            anchor="w",
        )
        bbox = self.canvas.bbox(name_id)
        cx = (bbox[2] if bbox else cx + 80) + 8

        if p.is_foreign:
            pill_w = 34
            _draw_rounded_rect(
                self.canvas,
                cx,
                row1_y - 9,
                cx + pill_w,
                row1_y + 9,
                4,
                fill=FOREIGN_BG,
                outline="",
            )
            self.canvas.create_text(
                cx + pill_w / 2,
                row1_y,
                text="洋將",
                fill=FOREIGN_FG,
                font=FONT_SMALL_BOLD,
                anchor="center",
            )
            cx += pill_w + 8

        if not is_pitcher:
            pos_tag = "主守" if cand.is_main_position else f"主:{p.main_position}"
            self.canvas.create_text(
                cx,
                row1_y,
                text=pos_tag,
                fill=FG_MUTED,
                font=FONT_SMALL,
                anchor="w",
            )

        # Row 2: ★星等 + 類型膠囊 + 年齡 · 投打
        cx2 = x1 + 12
        star_id = self.canvas.create_text(
            cx2,
            row2_y,
            text=f"★{p.display_star}",
            fill="#fbbf24",
            font=FONT_BODY_BOLD,
            anchor="w",
        )
        sb = self.canvas.bbox(star_id)
        cx2 = (sb[2] if sb else cx2 + 44) + 8

        if p.player_type:
            type_id = self.canvas.create_text(
                cx2 + 6,
                row2_y,
                text=p.player_type,
                fill=TYPE_FG,
                font=FONT_SMALL,
                anchor="w",
            )
            tb = self.canvas.bbox(type_id)
            if tb:
                pill_bg = _draw_rounded_rect(
                    self.canvas,
                    tb[0] - 6,
                    row2_y - 9,
                    tb[2] + 6,
                    row2_y + 9,
                    4,
                    fill=TYPE_BG,
                    outline="",
                )
                self.canvas.tag_lower(pill_bg, type_id)
                cx2 = tb[2] + 14

        age = p.age(self._season_year)
        age_str = f"{age}歲" if age > 0 else "-"
        hand = f"{'左' if p.throws_left else '右'}投{'左' if p.bats_left else '右'}打"
        self.canvas.create_text(
            cx2,
            row2_y,
            text=f"{age_str} · {hand}",
            fill=FG_MUTED,
            font=FONT_BODY,
            anchor="w",
        )

        # 右側徽章：投手適性 (◎/○/△) 或野手 RankBadge (S~G + 數值)
        mid_y = y0 + self.CARD_HEIGHT / 2
        right_x = x2 - 12
        if is_pitcher:
            sym = cand.aptitude_symbol or "-"
            pill_bg_c, pill_fg_c = APTITUDE_COLORS.get(sym, APTITUDE_COLORS["-"])
            pill_w = 26
            _draw_rounded_rect(
                self.canvas,
                right_x - pill_w,
                mid_y - 12,
                right_x,
                mid_y + 12,
                5,
                fill=pill_bg_c,
                outline="",
            )
            self.canvas.create_text(
                right_x - pill_w / 2,
                mid_y,
                text=sym,
                fill=pill_fg_c,
                font=FONT_STAR,
                anchor="center",
            )
            self.canvas.create_text(
                right_x - pill_w - 6,
                mid_y,
                text="適性",
                fill=FG_MUTED,
                font=FONT_SMALL,
                anchor="e",
            )
        else:
            grade = rating_to_grade(cand.suitability)
            pill_bg_c, pill_fg_c = grade_colors(grade)
            val_id = self.canvas.create_text(
                right_x,
                mid_y,
                text=str(int(round(cand.suitability))),
                fill=FG_TEXT,
                font=FONT_BODY_BOLD,
                anchor="e",
            )
            vb = self.canvas.bbox(val_id)
            pill_right = (vb[0] if vb else right_x - 20) - 5
            pill_w = 24
            _draw_rounded_rect(
                self.canvas,
                pill_right - pill_w,
                mid_y - 11,
                pill_right,
                mid_y + 11,
                4,
                fill=pill_bg_c,
                outline="",
            )
            self.canvas.create_text(
                pill_right - pill_w / 2,
                mid_y,
                text=grade,
                fill=pill_fg_c,
                font=FONT_BODY_BOLD,
                anchor="center",
            )
            suit_label = "適性" if cand.position != "DH" else "打力"
            self.canvas.create_text(
                pill_right - pill_w - 6,
                mid_y,
                text=suit_label,
                fill=FG_MUTED,
                font=FONT_SMALL,
                anchor="e",
            )


class WarRoomView(ctk.CTkFrame):
    """戰情室總覽頁：左側真實空間鑽石球場圖 + 右側完整守位候補清單。"""

    # 6-column x 5-row 空間棒球場座標: (row, col, colspan)
    FIELD_LAYOUT: dict[str, tuple[int, int, int]] = {
        "CF": (0, 2, 2),
        "LF": (1, 0, 2),
        "RF": (1, 4, 2),
        "SS": (2, 1, 2),
        "2B": (2, 3, 2),
        "3B": (3, 0, 2),
        "1B": (3, 4, 2),
        "C": (4, 2, 2),
        "DH": (4, 4, 2),
    }

    def __init__(
        self,
        master: tk.Misc,
        on_inspect_player: Callable[[Player], None],
    ) -> None:
        super().__init__(master, fg_color=BG_DARK)
        self._on_inspect_player = on_inspect_player
        self._depth_chart: dict[str, PositionDepth] = {}
        self._selected_pos: str = "SP"
        self._season_year: int = 2026
        self._cards: dict[str, _DiamondPositionCard] = {}

        self._build_header_strip()
        self._build_main_split()

    def _build_header_strip(self) -> None:
        strip = ctk.CTkFrame(self, fg_color=BG_PANEL, corner_radius=8)
        strip.pack(fill="x", padx=12, pady=(0, 8))

        self._summary_lbl = ctk.CTkLabel(
            strip,
            text="戰情室總覽 | 請先載入遊戲記憶體或範例資料",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=FG_TEXT,
            anchor="w",
        )
        self._summary_lbl.pack(side="left", padx=14, pady=8)

        ctk.CTkLabel(
            strip,
            text="點擊球場守位或中央投手丘 SP/RP/SU/CL 檢視完整候補，點擊右側球員開啟詳情",
            font=ctk.CTkFont(size=12),
            text_color=FG_MUTED,
            anchor="e",
        ).pack(side="right", padx=14, pady=8)

    def _build_main_split(self) -> None:
        container = ResizableSplitPane(
            self,
            orient="horizontal",
            initial_ratio=0.58,
        )
        container.pack(fill="both", expand=True, padx=12, pady=(0, 10))

        # 左側：原生 Tk 捲動容器承載鑽石球場圖（拖曳縮放無 CTk 重繪負擔）
        field_pane = tk.Frame(
            container,
            bg=BG_FIELD,
            highlightthickness=1,
            highlightbackground=BORDER_FIELD,
        )
        container.add(field_pane, minsize=340, stretch="always")

        self._field_canvas = tk.Canvas(
            field_pane,
            bg=BG_FIELD,
            highlightthickness=0,
            bd=0,
        )
        field_vsb = ttk.Scrollbar(field_pane, orient="vertical", command=self._field_canvas.yview)
        self._field_canvas.configure(yscrollcommand=field_vsb.set)
        self._field_canvas.grid(row=0, column=0, sticky="nsew")
        field_vsb.grid(row=0, column=1, sticky="ns")
        field_pane.grid_rowconfigure(0, weight=1)
        field_pane.grid_columnconfigure(0, weight=1)

        diamond = tk.Frame(self._field_canvas, bg=BG_FIELD)
        self._diamond_win_id = self._field_canvas.create_window((0, 0), window=diamond, anchor="nw")

        for col in range(6):
            diamond.grid_columnconfigure(col, weight=1, uniform="diamond")

        for pos in DIAMOND_POSITIONS:
            r, c, span = self.FIELD_LAYOUT[pos]
            card = _DiamondPositionCard(
                diamond,
                position=pos,
                on_select=self._select_position,
            )
            card.grid(row=r, column=c, columnspan=span, sticky="nsew", padx=5, pady=5)
            self._cards[pos] = card

        # 中央投手丘 (row=3, col=2..3)
        self._mound_card = _PitcherMoundCard(
            diamond,
            on_select_role=self._select_position,
        )
        self._mound_card.grid(row=3, column=2, columnspan=2, sticky="nsew", padx=5, pady=5)

        field_cfg_state: dict[str, Optional[str | int]] = {
            "width_after": None,
            "scroll_after": None,
            "last_w": -1,
        }

        def _apply_field_width(width: int) -> None:
            field_cfg_state["width_after"] = None
            if not self._field_canvas.winfo_exists():
                return
            w = max(320, width)
            if abs(w - int(field_cfg_state["last_w"] or -1)) < 2:
                return
            field_cfg_state["last_w"] = w
            self._field_canvas.itemconfigure(self._diamond_win_id, width=w)

        def _sync_field_width(event: tk.Event) -> None:
            aid = field_cfg_state["width_after"]
            if aid is not None:
                try:
                    self._field_canvas.after_cancel(str(aid))
                except tk.TclError:
                    pass
            w = event.width
            field_cfg_state["width_after"] = self._field_canvas.after(
                24, lambda: _apply_field_width(w)
            )

        def _apply_field_scroll() -> None:
            field_cfg_state["scroll_after"] = None
            if not self._field_canvas.winfo_exists():
                return
            bbox = self._field_canvas.bbox("all")
            if bbox:
                self._field_canvas.configure(scrollregion=bbox)

        def _sync_field_scroll(_event: tk.Event) -> None:
            aid = field_cfg_state["scroll_after"]
            if aid is not None:
                try:
                    self._field_canvas.after_cancel(str(aid))
                except tk.TclError:
                    pass
            field_cfg_state["scroll_after"] = self._field_canvas.after(
                24, _apply_field_scroll
            )

        def _on_field_wheel(event: tk.Event) -> str:
            delta = getattr(event, "delta", 0)
            if delta:
                step = -int(delta / 120) * 3
                if step == 0:
                    step = -3 if delta > 0 else 3
                self._field_canvas.yview_scroll(step, "units")
            return "break"

        self._field_canvas.bind("<Configure>", _sync_field_width)
        diamond.bind("<Configure>", _sync_field_scroll)
        self._field_canvas.bind("<MouseWheel>", _on_field_wheel)
        diamond.bind("<MouseWheel>", _on_field_wheel)

        def _bind_wheel_recursive(w: tk.Misc) -> None:
            w.bind("<MouseWheel>", _on_field_wheel, add="+")
            for c in w.winfo_children():
                _bind_wheel_recursive(c)

        self._mound_card.set_wheel_handler(_on_field_wheel)
        _bind_wheel_recursive(diamond)
        self._diamond_frame = diamond

        # 右側：守位完整候補檢視面板（單一 Canvas 卡片列表）
        right_panel = tk.Frame(
            container,
            bg=BG_PANEL,
            highlightthickness=1,
            highlightbackground=BORDER_SUBTLE,
        )
        container.add(right_panel, minsize=260, stretch="always")

        self._detail_title = tk.Label(
            right_panel,
            text="守位完整候補名單",
            font=FONT_DETAIL_TITLE,
            bg=BG_PANEL,
            fg=FG_TEXT,
            anchor="w",
        )
        self._detail_title.pack(fill="x", padx=14, pady=(12, 2))

        self._detail_subtitle = tk.Label(
            right_panel,
            text="",
            font=FONT_DETAIL_SUB,
            bg=BG_PANEL,
            fg=FG_MUTED,
            anchor="w",
        )
        self._detail_subtitle.pack(fill="x", padx=14, pady=(0, 8))

        self._detail_list = _CandidateCanvasList(
            right_panel,
            on_inspect_player=self._on_inspect_player,
        )
        self._detail_list.pack(fill="both", expand=True, padx=10, pady=(0, 10))

    def update_data(
        self,
        players: list[Player],
        *,
        selected_team_id: Optional[int],
        season_year: int,
        depth_chart: Optional[dict[str, PositionDepth]] = None,
    ) -> None:
        """重新計算並刷新鑽石球場圖與右側候補清單（若外部已傳入 depth_chart 則直接複用）。"""
        self._season_year = season_year
        if selected_team_id is not None:
            scoped = [p for p in players if p.team_id == selected_team_id]
            team_label = TEAM_NAMES.get(selected_team_id, f"球團#{selected_team_id}")
        else:
            scoped = list(players)
            team_label = "全聯盟 12 球團"

        first_cnt = sum(1 for p in scoped if p.is_first_team)
        second_cnt = len(scoped) - first_cnt
        foreign_cnt = sum(1 for p in scoped if p.is_foreign)
        self._summary_lbl.configure(
            text=(
                f"戰情室總覽 — {team_label} ({season_year})   |   "
                f"總計 {len(scoped)} 人（一軍 {first_cnt} / 二軍 {second_cnt}）   |   "
                f"洋將 {foreign_cnt} 名"
            )
        )

        self._depth_chart = (
            depth_chart if depth_chart is not None else build_team_depth_chart(scoped)
        )
        for pos, card in self._cards.items():
            depth = self._depth_chart.get(pos)
            if depth is not None:
                card.render(depth)

        self._mound_card.update_depths(self._depth_chart)
        self._select_position(self._selected_pos)

    def _select_position(self, position: str) -> None:
        self._selected_pos = position
        for pos, card in self._cards.items():
            card.set_selected(pos == position)
        is_pitcher = position in PITCHER_ROLES_ORDER
        self._mound_card.set_selected(is_pitcher, role=position if is_pitcher else None)
        self._render_detail_panel()

    def _render_detail_panel(self) -> None:
        depth = self._depth_chart.get(self._selected_pos)
        if depth is None:
            self._detail_title.configure(text=f"{self._selected_pos} 候補名單")
            self._detail_subtitle.configure(text="尚無資料")
            self._detail_list.set_sections([], season_year=self._season_year)
            return

        is_pitcher = depth.position in PITCHER_ROLES_ORDER
        self._detail_title.configure(
            text=f"{depth.position}  {depth.label_zh} — 完整候補名單"
        )
        if is_pitcher and depth.slot_limit is not None:
            self._detail_subtitle.configure(
                text=(
                    f"實際登錄 {len(depth.active_slots)}/{depth.slot_limit} 名  |  "
                    f"適性候補：一軍 {len(depth.first_team_bench)} / 二軍 {len(depth.second_team_farm)} 名"
                )
            )
            sections = [
                (
                    f"★ 一軍實際登錄槽位（{len(depth.active_slots)}/{depth.slot_limit}）",
                    depth.active_slots,
                    "#34d399",
                    "目前一軍無指派此槽位投手",
                    True,
                ),
                (
                    f"一軍適性候補（◎/○/△ 排序 · {len(depth.first_team_bench)}）",
                    depth.first_team_bench,
                    "#60a5fa",
                    "無其他具適性之一軍投手",
                    True,
                ),
                (
                    f"二軍適性候補（◎/○/△ 排序 · {len(depth.second_team_farm)}）",
                    depth.second_team_farm,
                    "#a78bfa",
                    "二軍無具此角色適性投手",
                    True,
                ),
            ]
        else:
            self._detail_subtitle.configure(
                text=(
                    f"共 {depth.total_count} 名具備適性球員  |  "
                    f"一軍 {depth.first_team_count} 名（含主力）  /  二軍 {depth.second_team_count} 名"
                )
            )
            sections = [
                (
                    "★ 一軍先發推薦",
                    [depth.starter] if depth.starter is not None else [],
                    "#34d399",
                    "目前一軍無此守位適性球員",
                    False,
                ),
                (
                    f"一軍板凳候補（{len(depth.first_team_bench)}）",
                    depth.first_team_bench,
                    "#60a5fa",
                    "無其他一軍候補",
                    False,
                ),
                (
                    f"二軍候補名單（{len(depth.second_team_farm)}）",
                    depth.second_team_farm,
                    "#a78bfa",
                    "二軍無此守位適性球員",
                    False,
                ),
            ]

        self._detail_list.set_sections(sections, season_year=self._season_year)
