"""陣容深度與鑽石球場守位候補引擎（純領域邏輯，只消費 Player 模型）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from core.classifier import compute_pitcher_aptitude, resolve_pitcher_assigned_role
from core.constants import (
    APTITUDE_RANK,
    FIELDING_POSITIONS,
    POSITION_LABELS_ZH,
    rating_to_grade,
)
from core.models import Player, PlayerCategory

DIAMOND_POSITIONS: tuple[str, ...] = (
    "LF",
    "CF",
    "RF",
    "3B",
    "SS",
    "2B",
    "1B",
    "C",
    "DH",
)

PITCHER_ROLES_ORDER: tuple[str, ...] = ("SP", "RP", "SU", "CL")

PITCHER_SLOT_LIMITS: dict[str, int] = {
    "SP": 6,
    "RP": 6,
    "SU": 2,
    "CL": 1,
}

PITCHER_ROLE_TO_APTITUDE_KEY: dict[str, str] = {
    "SP": "SP",
    "RP": "MR",
    "SU": "MR",
    "CL": "CL",
}

ALL_DEPTH_SLOTS: tuple[str, ...] = DIAMOND_POSITIONS + PITCHER_ROLES_ORDER


@dataclass(slots=True)
class PositionCandidate:
    """單一守位（或投手角色）的候選球員項目。"""

    player: Player
    position: str
    suitability: int
    suitability_grade: str
    is_main_position: bool
    aptitude_symbol: Optional[str] = None


@dataclass(slots=True)
class PositionDepth:
    """單一守位或投手角色的完整深度清單。"""

    position: str
    label_zh: str
    starter: Optional[PositionCandidate] = None
    active_slots: list[PositionCandidate] = field(default_factory=list)
    first_team_bench: list[PositionCandidate] = field(default_factory=list)
    second_team_farm: list[PositionCandidate] = field(default_factory=list)
    slot_limit: Optional[int] = None

    @property
    def first_team_count(self) -> int:
        if self.active_slots:
            return len(self.active_slots) + len(self.first_team_bench)
        return (1 if self.starter is not None else 0) + len(self.first_team_bench)

    @property
    def second_team_count(self) -> int:
        return len(self.second_team_farm)

    @property
    def total_count(self) -> int:
        return self.first_team_count + self.second_team_count

    @property
    def all_candidates(self) -> list[PositionCandidate]:
        items: list[PositionCandidate] = []
        if self.active_slots:
            items.extend(self.active_slots)
        elif self.starter is not None:
            items.append(self.starter)
        items.extend(self.first_team_bench)
        items.extend(self.second_team_farm)
        return items


def compute_dh_suitability(player: Player) -> int:
    """計算指定打擊（DH）綜合打擊適性分數 (0..99)。"""
    avg_con = (player.contact_r + player.contact_l) / 2.0
    score = int(round(avg_con * 0.45 + player.power * 0.55))
    return max(0, min(99, score))


def compute_pitcher_role_suitability(player: Player, role: str) -> int:
    """計算投手在 SP / RP / SU / CL 角色的綜合適性分數 (0..99)。"""
    vel_score = max(0.0, min(99.0, (player.velocity - 118) * 2.4))
    ctl_score = max(0.0, min(99.0, player.avg_control))
    if role == "SP":
        score = int(round(player.stamina * 0.50 + ctl_score * 0.30 + vel_score * 0.20))
    else:
        score = int(round(vel_score * 0.55 + ctl_score * 0.45))
    return max(0, min(99, score))


def _pitcher_aptitude_for_slot(player: Player, slot: str) -> str:
    apt_map = player.pitcher_aptitude or compute_pitcher_aptitude(player)
    key = PITCHER_ROLE_TO_APTITUDE_KEY.get(slot, "MR")
    return apt_map.get(key, "-")


def _make_pitcher_candidate(player: Player, slot: str, *, is_assigned: bool) -> PositionCandidate:
    sym = _pitcher_aptitude_for_slot(player, slot)
    suit = compute_pitcher_role_suitability(player, slot)
    return PositionCandidate(
        player=player,
        position=slot,
        suitability=suit,
        suitability_grade=rating_to_grade(suit),
        is_main_position=is_assigned,
        aptitude_symbol=sym,
    )


def _assign_active_pitcher_slots(players: list[Player]) -> dict[str, list[Player]]:
    """將一軍投手映射至實際定位槽位（SP≤6, RP≤6, SU≤2, CL≤1），不以適性排序覆蓋實際分工。"""
    first_pitchers = [
        p
        for p in players
        if p.is_first_team and p.category in (PlayerCategory.PITCHER, PlayerCategory.TWO_WAY)
    ]
    buckets: dict[str, list[Player]] = {r: [] for r in PITCHER_ROLES_ORDER}
    used: set[int] = set()

    # 1. 優先放入已明確指派 assigned_role 的球員，並依實際槽位順序 (assigned_slot_order) 排序
    explicit_by_role: dict[str, list[Player]] = {r: [] for r in PITCHER_ROLES_ORDER}
    for p in first_pitchers:
        if p.assigned_role in explicit_by_role:
            explicit_by_role[p.assigned_role].append(p)
    for role, plist in explicit_by_role.items():
        plist.sort(
            key=lambda p: (
                p.assigned_slot_order if p.assigned_slot_order is not None else 999,
                p.roster_index,
            )
        )
        for p in plist[: PITCHER_SLOT_LIMITS[role]]:
            buckets[role].append(p)
            used.add(id(p))

    remaining = [p for p in first_pitchers if id(p) not in used]

    # 2. 依記憶體真實一軍登錄旗標 (0x139C: 0=先發登錄, 1=後援登錄) 拆分先發群與牛棚群
    sp_pool: list[Player] = []
    rel_pool: list[Player] = []
    for p in remaining:
        if p.pitcher_reg_flag == 0:
            sp_pool.append(p)
        elif p.pitcher_reg_flag == 1:
            rel_pool.append(p)
        elif resolve_pitcher_assigned_role(p) == "SP":
            sp_pool.append(p)
        else:
            rel_pool.append(p)

    # SP (max 6)：若具記憶體名單順序 (0x13A5) 依序排列，否則依先發場次與局數
    has_roster_idx = any(p.roster_index > 0 for p in sp_pool)
    if has_roster_idx:
        sp_pool.sort(key=lambda p: (p.roster_index, -p.pitcher_stats.games_started, -p.sort_star))
    else:
        sp_pool.sort(
            key=lambda p: (p.pitcher_stats.games_started, p.pitcher_stats.outs, p.sort_star),
            reverse=True,
        )
    for p in sp_pool:
        if len(buckets["SP"]) < PITCHER_SLOT_LIMITS["SP"]:
            buckets["SP"].append(p)
            used.add(id(p))

    # 牛棚群依實際出賽定位分配：CL (max 1) -> SU (max 2) -> RP (max 6)
    rel_rem = [p for p in rel_pool if id(p) not in used]

    # CL (max 1)：優先取救援成功最多者（或無數據時取 CL 角色）
    if len(buckets["CL"]) < PITCHER_SLOT_LIMITS["CL"]:
        cl_cands = [p for p in rel_rem if p.pitcher_stats.saves > 0]
        if cl_cands:
            cl_cands.sort(key=lambda p: (p.pitcher_stats.saves, p.pitcher_stats.games, p.sort_star), reverse=True)
        else:
            cl_cands = [p for p in rel_rem if resolve_pitcher_assigned_role(p) == "CL"]
            cl_cands.sort(key=lambda p: p.sort_star, reverse=True)
        for p in cl_cands:
            if len(buckets["CL"]) < PITCHER_SLOT_LIMITS["CL"]:
                buckets["CL"].append(p)
                used.add(id(p))

    # SU (max 2)：從其餘牛棚投手取中繼點最高者（含未任 CL 的高救援/高中繼勝利組如マルティネス）
    rel_rem = [p for p in rel_pool if id(p) not in used]
    if len(buckets["SU"]) < PITCHER_SLOT_LIMITS["SU"]:
        su_cands = [p for p in rel_rem if p.pitcher_stats.holds > 0]
        if su_cands:
            su_cands.sort(key=lambda p: (p.pitcher_stats.holds, p.pitcher_stats.games, p.sort_star), reverse=True)
        else:
            su_cands = [p for p in rel_rem if resolve_pitcher_assigned_role(p) == "SU"]
            su_cands.sort(key=lambda p: p.sort_star, reverse=True)
        for p in su_cands:
            if len(buckets["SU"]) < PITCHER_SLOT_LIMITS["SU"]:
                buckets["SU"].append(p)
                used.add(id(p))

    # RP (max 6)：其餘所有牛棚投手
    rel_rem = [p for p in rel_pool if id(p) not in used]
    rel_rem.sort(
        key=lambda p: (
            max(0, p.pitcher_stats.games - p.pitcher_stats.games_started),
            p.pitcher_stats.holds,
            p.sort_star,
        ),
        reverse=True,
    )
    for p in rel_rem:
        if len(buckets["RP"]) < PITCHER_SLOT_LIMITS["RP"]:
            buckets["RP"].append(p)
            used.add(id(p))

    return buckets


def _build_pitcher_slot_depth(
    players: list[Player],
    slot: str,
    assigned_active: list[Player],
) -> PositionDepth:
    """建立單一投手槽位深度：主卡顯示實際指派名單，右側抽屜依適性 (◎/○/△) 篩選排序。"""
    label_zh = POSITION_LABELS_ZH.get(slot, slot)
    active_cands = [_make_pitcher_candidate(p, slot, is_assigned=True) for p in assigned_active]
    active_ids = {id(p) for p in assigned_active}

    # 右側抽屜候補：依該槽位對應適性 (SP / MR / CL) 篩選 ◎/○/△ 並排序
    bench_cands: list[PositionCandidate] = []
    farm_cands: list[PositionCandidate] = []
    for p in players:
        if p.category not in (PlayerCategory.PITCHER, PlayerCategory.TWO_WAY):
            continue
        sym = _pitcher_aptitude_for_slot(p, slot)
        if APTITUDE_RANK.get(sym, 0) <= 0:
            continue
        if p.is_first_team:
            if id(p) in active_ids:
                continue
            bench_cands.append(_make_pitcher_candidate(p, slot, is_assigned=False))
        else:
            farm_cands.append(_make_pitcher_candidate(p, slot, is_assigned=False))

    sort_key = lambda c: (APTITUDE_RANK.get(c.aptitude_symbol or "-", 0), c.player.sort_star)
    bench_cands.sort(key=sort_key, reverse=True)
    farm_cands.sort(key=sort_key, reverse=True)

    return PositionDepth(
        position=slot,
        label_zh=label_zh,
        starter=active_cands[0] if active_cands else None,
        active_slots=active_cands,
        first_team_bench=bench_cands,
        second_team_farm=farm_cands,
        slot_limit=PITCHER_SLOT_LIMITS[slot],
    )


def build_position_depth(players: list[Player], position: str) -> PositionDepth:
    """為指定守位或投手角色建立完整候補深度。"""
    if position in PITCHER_ROLES_ORDER:
        assigned = _assign_active_pitcher_slots(players)
        return _build_pitcher_slot_depth(players, position, assigned[position])

    label_zh = POSITION_LABELS_ZH.get(position, position)
    first_candidates: list[PositionCandidate] = []
    second_candidates: list[PositionCandidate] = []

    if position in FIELDING_POSITIONS:
        for p in players:
            if p.category not in (PlayerCategory.BATTER, PlayerCategory.TWO_WAY):
                continue
            suit = p.fielding.get(position, 0)
            is_main = p.main_position == position
            if not is_main and suit <= 0:
                continue
            cand = PositionCandidate(
                player=p,
                position=position,
                suitability=suit,
                suitability_grade=rating_to_grade(suit),
                is_main_position=is_main,
            )
            if p.is_first_team:
                first_candidates.append(cand)
            else:
                second_candidates.append(cand)

        first_candidates.sort(
            key=lambda c: (c.is_main_position, c.suitability, c.player.sort_star),
            reverse=True,
        )
        second_candidates.sort(
            key=lambda c: (c.is_main_position, c.suitability, c.player.sort_star),
            reverse=True,
        )

    elif position == "DH":
        for p in players:
            if p.category not in (PlayerCategory.BATTER, PlayerCategory.TWO_WAY):
                continue
            suit = compute_dh_suitability(p)
            cand = PositionCandidate(
                player=p,
                position="DH",
                suitability=suit,
                suitability_grade=rating_to_grade(suit),
                is_main_position=False,
            )
            if p.is_first_team:
                first_candidates.append(cand)
            else:
                second_candidates.append(cand)

        first_candidates.sort(
            key=lambda c: (c.suitability, c.player.sort_star),
            reverse=True,
        )
        second_candidates.sort(
            key=lambda c: (c.suitability, c.player.sort_star),
            reverse=True,
        )

    starter = first_candidates[0] if first_candidates else None
    bench = first_candidates[1:] if len(first_candidates) > 1 else []

    return PositionDepth(
        position=position,
        label_zh=label_zh,
        starter=starter,
        active_slots=[starter] if starter is not None else [],
        first_team_bench=bench,
        second_team_farm=second_candidates,
    )


def build_team_depth_chart(players: list[Player]) -> dict[str, PositionDepth]:
    """建立全守位（含 DH 與 SP/RP/SU/CL 投手群）的完整深度字典。"""
    chart: dict[str, PositionDepth] = {
        pos: build_position_depth(players, pos) for pos in DIAMOND_POSITIONS
    }
    assigned = _assign_active_pitcher_slots(players)
    for role in PITCHER_ROLES_ORDER:
        chart[role] = _build_pitcher_slot_depth(players, role, assigned[role])
    return chart
