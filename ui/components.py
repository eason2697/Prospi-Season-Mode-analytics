"""通用 UI 元件庫（RankBadge 等全專案共用元件）。"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Optional

import customtkinter as ctk

from core.constants import grade_colors, rating_to_grade

BG_DARK = "#12151c"
BG_PANEL = "#1a1f2b"
BG_CARD = "#1f2636"
BG_CARD_ALT = "#252d40"
BG_SIDEBAR = "#151924"
BG_ROW_EVEN = "#1b202c"
BG_ROW_ODD = "#222838"
BG_SELECT = "#2b4c7e"
FG_TEXT = "#e6edf3"
FG_MUTED = "#8b949e"
ACCENT = "#3b82f6"
ACCENT_HOVER = "#2563eb"
BORDER_SUBTLE = "#2b3347"
SASH_COLOR = "#2c364d"


def bind_treeview_horizontal_scroll(tree: ttk.Treeview, step_px: int = 48) -> None:
    """為 ttk.Treeview 綁定 Shift + 滾輪水平捲動（Windows 預設不支援）。"""

    def _on_shift_wheel(event: tk.Event) -> str:
        delta = getattr(event, "delta", 0)
        if delta == 0:
            return "break"
        notches = int(delta / 120)
        if notches == 0:
            notches = 1 if delta > 0 else -1
        tree.xview_scroll(-notches * step_px, "units")
        return "break"

    tree.bind("<Shift-MouseWheel>", _on_shift_wheel, add="+")


def attach_adaptive_treeview_columns(
    tree: ttk.Treeview,
    columns: list[tuple[str, str, int, str]],
) -> None:
    """讓 ttk.Treeview 同時支援寬容器自動填滿與窄容器水平捲動。

    - 容器寬度 > 欄位基準總寬度：依比例放大欄寬填滿整個容器（不留黑邊）。
    - 容器寬度 <= 欄位基準總寬度：維持各欄基準寬度 (stretch=False)，自動啟用水平捲軸。
    - 使用者手動拖曳表頭分隔線調整欄寬時，自動記住新的基準寬度。
    """
    col_ids = [c[0] for c in columns]
    if not col_ids:
        return
    base_widths: dict[str, int] = {cid: width for cid, _, width, _ in columns}
    min_widths: dict[str, int] = {cid: min(width, 40) for cid, _, width, _ in columns}
    state: dict[str, object] = {
        "last_avail": -1,
        "after_id": None,
        "dragging_sep": False,
        "expanded": False,
    }

    def _apply_widths() -> None:
        state["after_id"] = None
        if not tree.winfo_exists():
            return
        avail = tree.winfo_width() - 2
        if avail <= 40:
            return
        if abs(avail - int(state["last_avail"])) < 2:
            return
        state["last_avail"] = avail

        total_base = sum(base_widths.values())
        if total_base <= 0:
            return

        if avail > total_base:
            scale = avail / total_base
            used = 0
            for cid in col_ids[:-1]:
                w = max(base_widths[cid], int(round(base_widths[cid] * scale)))
                tree.column(cid, width=w)
                used += w
            last_cid = col_ids[-1]
            last_w = max(base_widths[last_cid], avail - used)
            tree.column(last_cid, width=last_w)
            state["expanded"] = True
        else:
            for cid in col_ids:
                tree.column(cid, width=base_widths[cid])
            state["expanded"] = False

    def _schedule_sync(_event: tk.Event) -> None:
        aid = state["after_id"]
        if aid is not None:
            try:
                tree.after_cancel(str(aid))
            except tk.TclError:
                pass
        state["after_id"] = tree.after(32, _apply_widths)

    def _on_press(event: tk.Event) -> None:
        if tree.identify_region(event.x, event.y) == "separator":
            state["dragging_sep"] = True

    def _on_release(_event: tk.Event) -> None:
        if not state["dragging_sep"]:
            return
        state["dragging_sep"] = False
        for cid in col_ids:
            try:
                cur_w = int(tree.column(cid, "width"))
            except (tk.TclError, ValueError):
                continue
            base_widths[cid] = max(min_widths[cid], cur_w)
        state["last_avail"] = tree.winfo_width() - 2

    tree.bind("<Configure>", _schedule_sync, add="+")
    tree.bind("<ButtonPress-1>", _on_press, add="+")
    tree.bind("<ButtonRelease-1>", _on_release, add="+")


class ResizableSplitPane(tk.PanedWindow):
    """可自由拖曳調整區塊大小的深色分割容器（雙擊分隔線可重設預設比例）。"""

    def __init__(
        self,
        master: tk.Misc,
        *,
        orient: str = "horizontal",
        initial_ratio: Optional[float] = None,
        initial_first_size: Optional[int] = None,
        sashwidth: int = 7,
        bg: str = SASH_COLOR,
    ) -> None:
        super().__init__(
            master,
            orient=orient,
            bg=bg,
            bd=0,
            sashwidth=sashwidth,
            sashpad=0,
            sashrelief="flat",
            showhandle=False,
            opaqueresize=True,
        )
        self._orient = orient
        self._initial_ratio = initial_ratio
        self._initial_first_size = initial_first_size
        self._initial_applied = False

        self.bind("<Configure>", self._on_configure, add="+")
        self.bind("<Double-Button-1>", self._on_double_click, add="+")

    def _container_size(self) -> int:
        return self.winfo_width() if self._orient == "horizontal" else self.winfo_height()

    def _compute_default_pos(self, total: int) -> Optional[int]:
        if self._initial_first_size is not None:
            return max(1, min(self._initial_first_size, total - 1))
        if self._initial_ratio is not None:
            return max(1, min(int(round(total * self._initial_ratio)), total - 1))
        return None

    def _place_default_sash(self) -> None:
        if len(self.panes()) < 2:
            return
        total = self._container_size()
        if total <= 100:
            return
        pos = self._compute_default_pos(total)
        if pos is None:
            return
        try:
            if self._orient == "horizontal":
                self.sash_place(0, pos, 0)
            else:
                self.sash_place(0, 0, pos)
        except tk.TclError:
            pass

    def _on_configure(self, _event: tk.Event) -> None:
        if self._initial_applied or len(self.panes()) < 2:
            return
        if self._container_size() <= 100:
            return
        self._initial_applied = True
        self.after_idle(self._place_default_sash)

    def _on_double_click(self, event: tk.Event) -> None:
        try:
            part = self.identify(event.x, event.y)
        except tk.TclError:
            return
        if part and "sash" in part:
            self._place_default_sash()


def _resolve_parent_bg(master: tk.Misc, fg_color: str) -> str:
    """解析父容器背景色，讓原生 tk.Frame 外層與父層無縫融合。"""
    if fg_color and fg_color != "transparent":
        return fg_color
    cur: Optional[tk.Misc] = master
    for _ in range(6):
        if cur is None:
            break
        try:
            fg = cur.cget("fg_color")
            if isinstance(fg, (list, tuple)) and fg:
                fg = fg[-1]
            if isinstance(fg, str) and fg and fg != "transparent":
                return fg
        except (tk.TclError, AttributeError, ValueError):
            pass
        try:
            bg = cur.cget("bg")
            if isinstance(bg, str) and bg:
                return bg
        except (tk.TclError, AttributeError, ValueError):
            pass
        cur = getattr(cur, "master", None)
    return BG_PANEL


class RankBadge(tk.Frame):
    """通用 S～G 能力等第徽章元件（輕量原生 tk.Frame + tk.Label，零 CTkCanvas 開銷）。

    支援傳入數值（自動轉 S～G）或直接傳入等第字串（例如捕手引導 'B'）。
    """

    def __init__(
        self,
        master: tk.Misc,
        value: Optional[int | float] = None,
        *,
        grade: Optional[str] = None,
        label: Optional[str] = None,
        show_value: bool = True,
        compact: bool = False,
        fg_color: str = "transparent",
    ) -> None:
        resolved_bg = _resolve_parent_bg(master, fg_color)
        super().__init__(master, bg=resolved_bg, bd=0, highlightthickness=0)
        self._bg_color = resolved_bg
        self._show_value = show_value
        self._compact = compact

        font_size = 8 if compact else 9
        font_family = "Microsoft JhengHei UI"
        px = 5 if compact else 6
        py = 0 if compact else 1

        self._prefix_lbl: Optional[tk.Label] = None
        if label:
            self._prefix_lbl = tk.Label(
                self,
                text=label,
                bg=resolved_bg,
                fg=FG_MUTED,
                font=(font_family, font_size),
            )
            self._prefix_lbl.pack(side="left", padx=(0, 4))

        self._pill = tk.Label(
            self,
            text="-",
            font=(font_family, font_size, "bold"),
            padx=px,
            pady=py,
            anchor="center",
        )
        self._pill.pack(side="left")

        self._val_lbl: Optional[tk.Label] = None
        if show_value:
            self._val_lbl = tk.Label(
                self,
                text="",
                bg=resolved_bg,
                fg=FG_TEXT,
                font=(font_family, font_size, "bold"),
            )
            self._val_lbl.pack(side="left", padx=(4, 0))

        self.set_rating(value=value, grade=grade)

    def set_bg(self, bg_color: str) -> None:
        """同步外層與文字標籤背景色（供卡片選取高亮切換使用）。"""
        if bg_color == self._bg_color:
            return
        self._bg_color = bg_color
        self.configure(bg=bg_color)
        if self._prefix_lbl is not None:
            self._prefix_lbl.configure(bg=bg_color)
        if self._val_lbl is not None:
            self._val_lbl.configure(bg=bg_color)

    def set_rating(
        self,
        value: Optional[int | float] = None,
        *,
        grade: Optional[str] = None,
    ) -> None:
        """更新徽章的等第配色與數值顯示。"""
        resolved_grade = grade.upper() if grade else rating_to_grade(value)
        bg, fg = grade_colors(resolved_grade)
        self._pill.configure(text=resolved_grade, bg=bg, fg=fg)

        if self._val_lbl is not None:
            if value is None:
                self._val_lbl.configure(text="")
            else:
                self._val_lbl.configure(text=str(int(round(value))))
