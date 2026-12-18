"""休賽季 GM 決策引擎：契約更改/戰力外、選秀需求雷達、海外歸國/FA 升級評估、FA 28人保護名單。

嚴格遵守單向資料流：只消費 Player / LeagueContext 與 core/ 既有模組，絕不觸碰記憶體層。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from core.classifier import compute_pitcher_role_scores
from core.constants import (
    DEFAULT_SEASON_YEAR,
    FIELDING_POSITIONS,
    MARKET_TYPE_DOMESTIC_FA,
    MARKET_TYPE_OVERSEAS_RETURN,
    POSITION_LABELS_ZH,
    RED_TRAIT_LABELS,
    TEAM_NAMES,
    format_grade_value,
)
from core.depth_chart import PITCHER_ROLES_ORDER, PositionDepth, build_team_depth_chart
from core.models import LeagueContext, PitcherRole, Player, PlayerCategory
from core.sabermetrics import (
    compute_batter_metrics,
    compute_pitcher_metrics,
    compute_player_overall,
)

DEFAULT_BUDGET_CAP = 450_000  # 預設團隊薪資預算上限：45 億日圓（單位：万円）

# 守位稀缺性加權（捕手、游擊、中外野、主力牛棚/先發更具保護與補強價值）
POSITION_SCARCITY_BONUS: dict[str, float] = {
    "C": 14.0,
    "SS": 13.0,
    "CF": 10.0,
    "2B": 9.0,
    "SP": 11.0,
    "CL": 10.0,
    "SU": 9.0,
    "RP": 8.0,
    "3B": 7.0,
    "RF": 6.0,
    "LF": 5.0,
    "1B": 4.0,
}


def format_salary_jp(salary_man: int) -> str:
    """將年俸（單位：万円）格式化為易讀文字（例如 54000 -> '5.40億', 850 -> '850萬'）。"""
    if salary_man <= 0:
        return "-"
    if salary_man >= 10_000:
        return f"{salary_man / 10_000:.2f}億"
    return f"{salary_man:,}萬"


def _player_role_key(player: Player) -> str:
    if player.category == PlayerCategory.PITCHER or (
        player.category == PlayerCategory.TWO_WAY and player.main_position == "P"
    ):
        if player.assigned_role in PITCHER_ROLES_ORDER:
            return player.assigned_role
        return player.pitcher_role.value if player.pitcher_role != PitcherRole.NONE else "RP"
    return player.main_position


def _estimate_fair_salary(
    player: Player,
    *,
    wrc_plus: Optional[float],
    fip: Optional[float],
    ip: float,
    pa: int,
) -> int:
    """依星等與球季實戰產出估算合理年俸（万円）。"""
    star = player.sort_star
    # 星等基準（野球魂 2026 實測星等約 150..650+）
    if star >= 500:
        base = 35_000 + (star - 500) * 180
    elif star >= 400:
        base = 15_000 + (star - 400) * 200
    elif star >= 300:
        base = 4_000 + (star - 300) * 110
    elif star >= 220:
        base = 1_200 + (star - 220) * 35
    else:
        base = max(450, star * 5)

    perf_mult = 1.0
    if player.category in (PlayerCategory.PITCHER, PlayerCategory.TWO_WAY) and ip >= 30.0 and fip is not None:
        if fip <= 2.40:
            perf_mult = 1.35
        elif fip <= 3.00:
            perf_mult = 1.15
        elif fip >= 4.50:
            perf_mult = 0.70
    elif player.category in (PlayerCategory.BATTER, PlayerCategory.TWO_WAY) and pa >= 120 and wrc_plus is not None:
        if wrc_plus >= 135:
            perf_mult = 1.35
        elif wrc_plus >= 115:
            perf_mult = 1.15
        elif wrc_plus <= 75:
            perf_mult = 0.70

    return max(450, int(round(base * perf_mult / 50.0)) * 50)


# =====================================================================
# 1. 契約更改與戰力外診斷 (CONTRACT RENEWAL & RELEASE)
# =====================================================================


@dataclass(slots=True)
class ContractEvaluation:
    player: Player
    role_key: str
    age: int
    years_in_pro: Optional[int]
    salary: int
    prev_salary: int
    est_fair_salary: int
    surplus_value: int
    star: int
    ceiling: Optional[int]
    wrc_plus: Optional[float]
    fip: Optional[float]
    ip: float
    pa: int
    flag: str  # UNDERPAID_BREAKOUT / DECLINING_VETERAN / CUT_CANDIDATE / CORE_KEEP / DEVELOP / STANDARD
    flag_zh: str
    reason: str


@dataclass(slots=True)
class ContractReport:
    evaluations: list[ContractEvaluation]
    total_payroll: int
    budget_cap: int
    cap_space: int
    cut_savings: int
    underpaid_count: int
    declining_count: int
    cut_count: int


def evaluate_contracts(
    team_players: list[Player],
    league_ctx: LeagueContext,
    season_year: int = DEFAULT_SEASON_YEAR,
    budget_cap: int = DEFAULT_BUDGET_CAP,
) -> ContractReport:
    """掃描全隊年俸、年齡、星等/潛力與 wRC+/FIP，產出續約與戰力外診斷報告。"""
    evals: list[ContractEvaluation] = []
    total_payroll = 0
    cut_savings = 0

    for p in team_players:
        age = p.age(season_year)
        years_in_pro = p.pro_years(season_year)
        role_key = _player_role_key(p)
        star = p.sort_star
        ceiling = p.growth_ceiling
        sal = p.salary
        total_payroll += sal

        wrc_plus: Optional[float] = None
        fip: Optional[float] = None
        ip = 0.0
        pa = 0

        if p.category in (PlayerCategory.PITCHER, PlayerCategory.TWO_WAY):
            pm = compute_pitcher_metrics(p.pitcher_stats)
            fip = pm.fip
            ip = pm.ip
        if p.category in (PlayerCategory.BATTER, PlayerCategory.TWO_WAY):
            bm = compute_batter_metrics(p.batter_stats, league_woba=league_ctx.woba)
            wrc_plus = bm.wrc_plus
            pa = bm.pa

        fair = _estimate_fair_salary(p, wrc_plus=wrc_plus, fip=fip, ip=ip, pa=pa)
        surplus = fair - sal if sal > 0 else 0

        # 判定標籤優先順序：低薪爆發 > 老化衰退 > 戰力外候補 > 核心續約 / 育成留隊 / 一般續約
        is_breakout_perf = (
            (wrc_plus is not None and pa >= 100 and wrc_plus >= 115)
            or (fip is not None and ip >= 25.0 and fip <= 3.10)
            or (star >= 410 and p.is_first_team)
        )
        is_poor_perf = (
            (wrc_plus is not None and pa >= 80 and wrc_plus <= 85)
            or (fip is not None and ip >= 15.0 and fip >= 4.20)
        )
        salary_dropped = p.prev_salary > 0 and sal > 0 and sal < p.prev_salary
        # 本土新秀入隊前 2 年（含大齡大學／社會人新秀）給予養成保護期，不直接判定為滯留二軍
        is_recent_domestic_rookie = (
            not p.is_foreign
            and years_in_pro is not None
            and years_in_pro <= 2
        )

        if age > 0 and age <= 29 and is_breakout_perf and sal > 0 and (sal <= 12_000 or sal <= fair * 0.65):
            flag = "UNDERPAID_BREAKOUT"
            flag_zh = "低薪爆發 (複數年綁約)"
            perf_note = (
                f"wRC+ {wrc_plus:.0f}" if wrc_plus is not None and pa >= 100
                else f"FIP {fip:.2f}" if fip is not None and ip >= 25.0
                else f"★{star}"
            )
            reason = f"{age}歲主力產出 ({perf_note})，現年俸 {format_salary_jp(sal)} 遠低於市價"
        elif age >= 32 and (is_poor_perf or salary_dropped or (not p.is_first_team and sal >= 5_000)):
            flag = "DECLINING_VETERAN"
            flag_zh = "老化衰退 (減薪/交易)"
            parts: list[str] = [f"{age}歲"]
            if is_poor_perf:
                parts.append("實戰下滑")
            if salary_dropped:
                parts.append("年俸走跌")
            if not p.is_first_team:
                parts.append("降二軍")
            reason = "、".join(parts)
        elif (
            not p.is_first_team
            and not is_recent_domestic_rookie
            and age >= 24
            and star < 300
            and (ceiling is None or ceiling < 64)
            and (pa < 60 and ip < 15.0)
        ):
            flag = "CUT_CANDIDATE"
            flag_zh = "戰力外候補"
            ceil_txt = f"潛力{ceiling}" if ceiling is not None else "無高潛力"
            tenure_txt = f"（入隊第{years_in_pro}年）" if years_in_pro is not None else ""
            reason = f"{age}歲{tenure_txt}滯留二軍，★{star} / {ceil_txt}"
            cut_savings += sal
        elif star >= 420 or (p.is_first_team and is_breakout_perf):
            flag = "CORE_KEEP"
            flag_zh = "核心續約"
            reason = f"一軍主力核心 (★{star})"
        elif (
            (age > 0 and age <= 24 or is_recent_domestic_rookie)
            and (ceiling is not None and ceiling >= 70 or star >= 260)
        ):
            flag = "DEVELOP"
            flag_zh = "重點育成"
            tenure_txt = f"（入隊第{years_in_pro}年）" if years_in_pro is not None else ""
            reason = f"{age}歲{tenure_txt}新秀培養期" if age > 0 else f"入隊第{years_in_pro}年新秀培養期"
        else:
            flag = "STANDARD"
            flag_zh = "一般續約"
            reason = (
                f"入隊第{years_in_pro}年新秀觀察期"
                if is_recent_domestic_rookie
                else "維持現有定位"
            )

        evals.append(
            ContractEvaluation(
                player=p,
                role_key=role_key,
                age=age,
                years_in_pro=years_in_pro,
                salary=sal,
                prev_salary=p.prev_salary,
                est_fair_salary=fair,
                surplus_value=surplus,
                star=star,
                ceiling=ceiling,
                wrc_plus=wrc_plus,
                fip=fip,
                ip=ip,
                pa=pa,
                flag=flag,
                flag_zh=flag_zh,
                reason=reason,
            )
        )

    flag_order = {
        "UNDERPAID_BREAKOUT": 0,
        "DECLINING_VETERAN": 1,
        "CUT_CANDIDATE": 2,
        "CORE_KEEP": 3,
        "DEVELOP": 4,
        "STANDARD": 5,
    }
    evals.sort(key=lambda e: (flag_order.get(e.flag, 9), -e.salary, -e.star))

    return ContractReport(
        evaluations=evals,
        total_payroll=total_payroll,
        budget_cap=budget_cap,
        cap_space=budget_cap - total_payroll,
        cut_savings=cut_savings,
        underpaid_count=sum(1 for e in evals if e.flag == "UNDERPAID_BREAKOUT"),
        declining_count=sum(1 for e in evals if e.flag == "DECLINING_VETERAN"),
        cut_count=sum(1 for e in evals if e.flag == "CUT_CANDIDATE"),
    )


# =====================================================================
# 2. 選秀需求雷達與適性配對 (DRAFT BOARD & FIT)
# =====================================================================


@dataclass(slots=True)
class DraftPick:
    """本屆選秀會議我隊已指名之新秀記錄（用於即時扣除重覆守位急迫度、避免若手搶育成機會）。"""

    player: Player
    position: str
    round_num: Optional[int] = None


DRAFT_GAP_SLOTS: tuple[str, ...] = FIELDING_POSITIONS + ("SP", "RP", "CL")
DRAFT_MULTI_SLOT_POSITIONS: frozenset[str] = frozenset({"SP", "RP"})


def get_draft_pick_candidate_positions(player: Player) -> list[str]:
    """回傳該選秀新秀可合理計入之守位/投手角色清單（按適性排序）。"""
    cands: list[str] = []
    if player.category in (PlayerCategory.PITCHER, PlayerCategory.TWO_WAY):
        sp_score, rp_score = compute_pitcher_role_scores(player)
        apt = player.pitcher_aptitude or {}
        pitch_cands: list[tuple[float, str]] = []
        if apt.get("SP") in ("◎", "○") or player.stamina >= 60 or player.pitcher_role == PitcherRole.SP:
            pitch_cands.append((sp_score, "SP"))
        if apt.get("MR") in ("◎", "○") or player.recovery >= 60 or player.pitcher_role in (PitcherRole.RP, PitcherRole.SU):
            pitch_cands.append((rp_score, "RP"))
        if apt.get("CL") in ("◎", "○") or player.pitcher_role == PitcherRole.CL:
            cl_bonus = 6.0 if apt.get("CL") == "◎" else -4.0
            pitch_cands.append((rp_score + cl_bonus, "CL"))
        if not pitch_cands:
            pitch_cands.append((sp_score, "SP") if sp_score >= rp_score else (rp_score, "RP"))
        pitch_cands.sort(key=lambda item: item[0], reverse=True)
        for _, pos in pitch_cands:
            if pos not in cands:
                cands.append(pos)

    if player.category in (PlayerCategory.BATTER, PlayerCategory.TWO_WAY):
        if player.main_position in FIELDING_POSITIONS and player.main_position not in cands:
            cands.append(player.main_position)
        sec = sorted(
            ((pos, val) for pos, val in player.fielding.items() if pos in FIELDING_POSITIONS and val >= 40),
            key=lambda x: x[1],
            reverse=True,
        )
        for pos, _ in sec:
            if pos not in cands:
                cands.append(pos)

    if not cands:
        fallback = _player_role_key(player)
        if fallback == "SU":
            fallback = "RP"
        if fallback in DRAFT_GAP_SLOTS:
            cands.append(fallback)
        else:
            cands.append("RP" if player.main_position == "P" else "1B")
    return cands


def infer_draft_pick_position(
    player: Player,
    preferred_pos: Optional[str] = None,
) -> str:
    """推斷選秀指名新秀應計入之守位/角色槽位（優先採用畫面顯示的 preferred_pos）。"""
    if preferred_pos in DRAFT_GAP_SLOTS:
        return preferred_pos
    return get_draft_pick_candidate_positions(player)[0]


@dataclass(slots=True)
class PositionGap:
    position: str
    label_zh: str
    urgency_score: int  # 0..100
    is_urgent: bool
    starter_name: str
    starter_age: int
    young_successor_count: int
    reason: str
    drafted_count: int = 0
    drafted_names: list[str] = field(default_factory=list)


@dataclass(slots=True)
class DraftProspectFit:
    player: Player
    matched_position: str
    is_urgent_fit: bool
    fit_score: float
    tag: str
    age: int
    star: int
    ceiling: Optional[int]
    gap_reason: str
    origin: str = ""
    potential_score: int = 0
    aptitude_summary: str = ""
    stats_summary: str = ""
    traits_summary: str = "-"
    salary_tier: str = "3千萬級"
    est_bonus_man: int = 3_000
    future_star: Optional[int] = None


def compute_draft_true_star(player: Player) -> int:
    """回傳球員真實星等：優先採實機 actual_star，否則以 2026 版原生總評公式計算。"""
    if player.actual_star is not None:
        return player.actual_star
    return compute_player_overall(player)


def compute_draft_potential(player: Player, season_year: int, true_star: int) -> int:
    """估算選秀新秀潛力天花板（若有記憶體潛力值直接採納，否則依年齡紅利推估 0..99）。"""
    if player.growth_ceiling is not None and player.growth_ceiling > 0:
        return player.growth_ceiling
    age = player.age(season_year)
    # 17-18歲高中生具最高成長空間，24歲社會人偏向即戰力
    age_upside = max(0, (25 - age) * 3) if 16 <= age <= 26 else 0
    base = int(round(true_star / 5.2))
    return max(30, min(99, base + age_upside))


def filter_drafted_prospects(
    prospects: list[Player],
    team_players: list[Player],
    drafted_keys: Optional[set[tuple[str, int]]] = None,
) -> tuple[list[Player], list[Player]]:
    """自動過濾已被 NPB 12 球團挑走（或已標記選走）的新秀，回傳 (剩餘名單, 已剔除名單)。"""
    roster_name_birth = {
        (p.name, p.birth_year)
        for p in team_players
        if 0 <= p.team_id <= 11
    }
    roster_uids = {
        p.player_uid
        for p in team_players
        if 0 <= p.team_id <= 11 and p.player_uid != 0
    }
    excluded = drafted_keys or set()

    remaining: list[Player] = []
    removed: list[Player] = []
    for p in prospects:
        key = (p.name, p.birth_year)
        is_taken = (
            key in roster_name_birth
            or (p.player_uid != 0 and p.player_uid in roster_uids)
            or key in excluded
        )
        if is_taken:
            removed.append(p)
        else:
            remaining.append(p)
    return remaining, removed


DRAFT_POSITION_GROUPS: tuple[str, ...] = (
    "全部",
    "先發",
    "後援",
    "捕手",
    "角落內野",
    "中線內野",
    "外野",
)

DRAFT_SALARY_TIERS: tuple[str, ...] = (
    "全部等級",
    "1億級",
    "5千萬級",
    "3千萬級",
)


def classify_draft_salary_tier(
    true_star: int,
    potential_score: int,
    future_star: Optional[int] = None,
    has_attention: bool = False,
) -> tuple[str, int]:
    """依選秀新秀目前戰力與遊戲內部大賽/球團關注標記分類推定簽約金等級：1億級 / 5千萬級 / 3千萬級。

    經實機 3 錨點驗證：
    - 寺山 俊太朗 (目前★313, 大賽+球團關注) -> 1億級
    - 西田 悠雅   (目前★315, 無關注)       -> 5千萬級
    - 香取 瑛太   (目前★240, 未來★452)     -> 3千萬級（未來★高不影響當下簽約金）
    """
    if has_attention and true_star >= 265:
        return "1億級", 10_000
    if true_star >= 320:
        return "1億級", 10_000
    if true_star >= 245 or (true_star >= 230 and potential_score >= 76):
        return "5千萬級", 5_000
    return "3千萬級", 3_000


def match_draft_position_group(
    player: Player,
    group: str,
    matched_position: str = "",
) -> bool:
    """依選秀守位分組（先發 / 後援 / 捕手 / 角落內野 / 中線內野 / 外野）判定候選新秀是否符合。"""
    if not group or group == "全部":
        return True

    is_pitch = player.category in (PlayerCategory.PITCHER, PlayerCategory.TWO_WAY)
    is_bat = player.category in (PlayerCategory.BATTER, PlayerCategory.TWO_WAY)

    if group == "先發":
        if not is_pitch:
            return False
        apt = player.pitcher_aptitude or {}
        sp_score, rp_score = compute_pitcher_role_scores(player)
        if player.stamina >= 60 and sp_score >= rp_score - 8.0:
            return True
        if player.recovery >= 62 and player.stamina < 52 and apt.get("SP") not in ("◎", "○"):
            return False
        return (
            apt.get("SP") in ("◎", "○")
            or matched_position == "SP"
            or player.pitcher_role == PitcherRole.SP
        )
    if group == "後援":
        if not is_pitch:
            return False
        apt = player.pitcher_aptitude or {}
        sp_score, rp_score = compute_pitcher_role_scores(player)
        if player.recovery >= 60 and rp_score >= sp_score - 8.0:
            return True
        return (
            apt.get("MR") in ("◎", "○")
            or apt.get("CL") in ("◎", "○")
            or matched_position in ("RP", "SU", "CL")
            or player.pitcher_role in (PitcherRole.RP, PitcherRole.SU, PitcherRole.CL)
        )

    pos_groups: dict[str, tuple[str, ...]] = {
        "捕手": ("C",),
        "角落內野": ("1B", "3B"),
        "中線內野": ("2B", "SS"),
        "外野": ("LF", "CF", "RF"),
    }
    targets = pos_groups.get(group)
    if targets is None:
        return True
    if not is_bat:
        return False
    return (
        player.main_position in targets
        or matched_position in targets
        or any(player.fielding.get(pos, 0) >= 40 for pos in targets)
    )


@dataclass(slots=True)
class DraftBoardReport:
    gaps: list[PositionGap]
    urgent_positions: set[str]
    prospects: list[DraftProspectFit]


def detect_team_gaps(
    team_players: list[Player],
    season_year: int = DEFAULT_SEASON_YEAR,
    depth_chart: Optional[dict[str, PositionDepth]] = None,
    drafted_picks: Optional[list[DraftPick]] = None,
) -> list[PositionGap]:
    """掃描球隊 Depth Chart，找出高齡斷層與深度不足的急迫補強守位。

    若傳入本屆選秀已指名名單 ``drafted_picks``，會自動將已選新秀計入該守位的年輕接班與深度，
    並對已補位之單一守位（或已選 ≥2 人之 SP/RP）主動調降急迫度與解除 Urgent 判定，
    避免玩家重覆選同守位而擠壓若手二軍出賽與 +經驗 機會。
    """
    if depth_chart is None:
        depth_chart = build_team_depth_chart(team_players)

    existing_keys = {(p.name, p.birth_year) for p in team_players}
    existing_uids = {p.player_uid for p in team_players if p.player_uid != 0}
    picks_by_pos: dict[str, list[DraftPick]] = {}
    seen_pick_keys: set[tuple[str, int]] = set()
    for pk in drafted_picks or []:
        key = (pk.player.name, pk.player.birth_year)
        if key in seen_pick_keys:
            continue
        if key in existing_keys or (pk.player.player_uid != 0 and pk.player.player_uid in existing_uids):
            continue
        seen_pick_keys.add(key)
        slot = infer_draft_pick_position(pk.player, preferred_pos=pk.position)
        picks_by_pos.setdefault(slot, []).append(pk)

    check_slots = DRAFT_GAP_SLOTS
    gaps: list[PositionGap] = []

    for pos in check_slots:
        depth = depth_chart[pos]
        starter = depth.starter
        s_name = starter.player.name if starter is not None else "從缺"
        s_age = starter.player.age(season_year) if starter is not None else 0

        # 統計 <= 24 歲且具實戰/潛力接班資格之人數
        young_succ = 0
        for cand in depth.all_candidates:
            p = cand.player
            a = p.age(season_year)
            if 0 < a <= 24:
                has_apt = (
                    cand.aptitude_symbol in ("◎", "○")
                    if pos in PITCHER_ROLES_ORDER
                    else cand.suitability >= 45
                )
                if has_apt and (p.sort_star >= 250 or (p.growth_ceiling or 0) >= 68):
                    young_succ += 1

        pos_picks = picks_by_pos.get(pos, [])
        drafted_count = len(pos_picks)
        drafted_names = [pk.player.name for pk in pos_picks]
        effective_young_succ = young_succ + drafted_count
        effective_total_count = depth.total_count + drafted_count

        score = 20
        reasons: list[str] = []
        if drafted_count > 0:
            names_preview = "、".join(drafted_names[:2])
            if drafted_count > 2:
                names_preview += f" 等{drafted_count}人"
            reasons.append(f"本屆已選{drafted_count}人({names_preview})")

        if starter is None:
            score += 65
            reasons.append("一軍主力從缺")
        else:
            if s_age >= 32:
                score += 35
                reasons.append(f"主力高齡 {s_age}歲")
            elif s_age >= 30:
                score += 20
                reasons.append(f"主力已達 {s_age}歲")
            if pos not in PITCHER_ROLES_ORDER and starter.suitability < 55:
                score += 20
                reasons.append(f"主力守備偏弱({starter.suitability_grade})")
            if starter.player.sort_star < 330:
                score += 15
                reasons.append(f"主力星等偏低(★{starter.player.sort_star})")

        if effective_young_succ == 0:
            score += 25
            reasons.append("無 ≤24歲接班人")
        elif effective_young_succ == 1 and s_age >= 30:
            score += 10
            reasons.append("年輕接班僅 1 人")

        if effective_total_count <= 2:
            score += 15
            reasons.append(f"全隊深度僅 {effective_total_count} 人")

        if drafted_count > 0:
            if pos in DRAFT_MULTI_SLOT_POSITIONS:
                # 先發/中繼有多個輪值名額：每選 1 人扣 20 分，已選滿 2 人則解除急迫避免重覆搶出賽機會
                score = max(0, score - 20 * drafted_count)
                if drafted_count >= 2:
                    score = min(score, 55)
            else:
                # 單一先發守位 (C..RF, CL)：已選 1 人即解除本屆 Urgent，避免若手互搶二軍打席/經驗
                score = max(0, score - 35 * drafted_count)
                score = min(score, 55)

        score = min(100, score)
        is_urgent = score >= 60
        gaps.append(
            PositionGap(
                position=pos,
                label_zh=POSITION_LABELS_ZH.get(pos, pos),
                urgency_score=score,
                is_urgent=is_urgent,
                starter_name=s_name,
                starter_age=s_age,
                young_successor_count=effective_young_succ,
                reason="、".join(reasons) if reasons else "世代交替健康",
                drafted_count=drafted_count,
                drafted_names=drafted_names,
            )
        )

    gaps.sort(key=lambda g: g.urgency_score, reverse=True)
    return gaps


def build_draft_board(
    team_players: list[Player],
    season_year: int = DEFAULT_SEASON_YEAR,
    prospect_pool: Optional[list[Player]] = None,
    depth_chart: Optional[dict[str, PositionDepth]] = None,
    drafted_picks: Optional[list[DraftPick]] = None,
) -> DraftBoardReport:
    """整合球隊斷層缺口與新秀/選秀候選池，自動標記 [Urgent Fit]（並即時反映本屆已選名單）。"""
    gaps = detect_team_gaps(
        team_players,
        season_year=season_year,
        depth_chart=depth_chart,
        drafted_picks=drafted_picks,
    )
    gap_map = {g.position: g for g in gaps}
    urgent_set = {g.position for g in gaps if g.is_urgent}

    fits: list[DraftProspectFit] = []
    for p in prospect_pool or []:
        cand_positions: list[str] = []
        if p.category in (PlayerCategory.PITCHER, PlayerCategory.TWO_WAY):
            if (
                p.pitcher_aptitude.get("SP") in ("◎", "○")
                or p.stamina >= 60
                or p.pitcher_role == PitcherRole.SP
            ):
                cand_positions.append("SP")
            if (
                p.pitcher_aptitude.get("MR") in ("◎", "○")
                or p.recovery >= 60
                or p.pitcher_role in (PitcherRole.RP, PitcherRole.SU)
            ):
                cand_positions.append("RP")
            if p.pitcher_aptitude.get("CL") in ("◎", "○") or p.pitcher_role == PitcherRole.CL:
                cand_positions.append("CL")
        if p.category in (PlayerCategory.BATTER, PlayerCategory.TWO_WAY):
            if p.main_position in gap_map:
                cand_positions.append(p.main_position)
            for pos, val in p.fielding.items():
                if val >= 50 and pos in gap_map and pos not in cand_positions:
                    cand_positions.append(pos)

        if not cand_positions:
            cand_positions = [_player_role_key(p)]

        # 挑選最符合球隊急迫需求與投手體力/回復力傾向的守位
        if p.category == PlayerCategory.PITCHER and len(cand_positions) > 1:
            sp_score, rp_score = compute_pitcher_role_scores(p)

            def _pitch_cand_key(pos: str) -> float:
                urg = (gap_map[pos].urgency_score if pos in gap_map else 0) * 0.35
                if pos == "SP":
                    return sp_score + urg
                if pos == "CL":
                    cl_bonus = 6.0 if p.pitcher_aptitude.get("CL") == "◎" else -4.0
                    return rp_score + cl_bonus + urg
                return rp_score + urg

            best_pos = max(cand_positions, key=_pitch_cand_key)
        else:
            best_pos = max(
                cand_positions,
                key=lambda pos: gap_map[pos].urgency_score if pos in gap_map else 0,
            )
        gap = gap_map.get(best_pos)
        is_urgent = best_pos in urgent_set
        urgency_bonus = (gap.urgency_score * 0.45) if gap is not None else 0.0
        true_star = compute_draft_true_star(p)
        pot_score = compute_draft_potential(p, season_year, true_star)
        fit_score = round(true_star * 0.22 + pot_score * 0.75 + urgency_bonus, 1)

        if p.main_position == "P":
            apt = p.pitcher_aptitude
            apt_str = f"先{apt.get('SP','-')} 中{apt.get('MR','-')} 抑{apt.get('CL','-')}"
            stats_str = f"{p.velocity}km/體{p.stamina}/{len(p.pitch_slots)}球種"
        else:
            top_f = sorted(
                ((pos, v) for pos, v in p.fielding.items() if v > 0),
                key=lambda x: x[1],
                reverse=True,
            )[:3]
            apt_str = " ".join(f"{pos}:{v}" for pos, v in top_f) if top_f else p.main_position
            avg_c = int(round((p.contact_r + p.contact_l) / 2.0))
            stats_str = f"巧{avg_c}/長{p.power}/速{p.speed}"

        trait_parts: list[str] = []
        if p.blue_traits:
            trait_parts.append("青:" + "/".join(p.blue_traits))
        if p.red_traits:
            trait_parts.append("紅:" + "/".join(RED_TRAIT_LABELS.get(k, k) for k in p.red_traits))
        traits_str = " | ".join(trait_parts) if trait_parts else "-"

        future_star = p.draft_future_star
        salary_tier, est_bonus_man = classify_draft_salary_tier(
            true_star,
            pot_score,
            future_star=future_star,
            has_attention=p.draft_attention,
        )

        if is_urgent:
            fit_tag = "[Urgent Fit]"
        elif gap is not None and gap.drafted_count > 0:
            fit_tag = "本屆已補"
        else:
            fit_tag = "深度儲備"

        fits.append(
            DraftProspectFit(
                player=p,
                matched_position=best_pos,
                is_urgent_fit=is_urgent,
                fit_score=fit_score,
                tag=fit_tag,
                age=p.age(season_year),
                star=true_star,
                ceiling=p.growth_ceiling,
                gap_reason=gap.reason if gap is not None else "-",
                origin=p.draft_origin or "-",
                potential_score=pot_score,
                aptitude_summary=apt_str,
                stats_summary=stats_str,
                traits_summary=traits_str,
                salary_tier=salary_tier,
                est_bonus_man=est_bonus_man,
                future_star=future_star,
            )
        )

    # 若有遊戲內部未來★，優先依遊戲內部數據（未來★ -> 真實★ -> 綜合 Value）排序；
    # 否則維持原本依 Urgent Fit / Value 分排序。
    has_game_future = any(f.future_star is not None for f in fits)
    if has_game_future:
        fits.sort(
            key=lambda f: (f.future_star or 0, f.star, f.fit_score),
            reverse=True,
        )
    else:
        fits.sort(key=lambda f: (f.is_urgent_fit, f.fit_score, f.star), reverse=True)
    return DraftBoardReport(gaps=gaps, urgent_positions=urgent_set, prospects=fits)


# =====================================================================
# 3. 海外歸國與 FA 戰力升級評估 (OVERSEAS RETURN & FA NEGOTIATION)
# =====================================================================


@dataclass(slots=True)
class FATargetEvaluation:
    player: Player
    origin_team: str
    role_key: str
    age: int
    star: int
    salary: int
    target_metric_label: str  # e.g. "wRC+ 142" or "FIP 2.65"
    team_top3_summary: str  # e.g. "現有前三均 ★410 / FIP 3.35"
    net_star_upgrade: int  # target star - team #1~#3 avg star
    net_metric_delta_text: str  # e.g. "+28 wRC+" or "-0.70 FIP"
    pitch_mix_summary: str
    risk_flags: str
    verdict: str
    market_type: str = ""  # OVERSEAS_RETURN / DOMESTIC_FA / FREE_AGENT / ""
    fa_rank: str = ""  # A / B / C / ""
    market_badge: str = ""  # [旅外歸國 - 無補償] / [FA - A級 (需補償)] ...
    is_two_way: bool = False
    two_way_bonus: float = 0.0
    age_curve_score: float = 0.0
    age_curve_label: str = ""
    trait_penalty: float = 0.0
    upgrade_score: float = 0.0
    payroll_impact_text: str = "-"


def classify_fa_rank(
    target: Player,
    all_league_players: Optional[list[Player]] = None,
) -> str:
    """依 NPB 國內選手原球團年俸順位判定 FA 等級 (A:1-3 / B:4-10 / C:11+)。"""
    if target.market_type in ("OVERSEAS_RETURN", "FREE_AGENT"):
        return ""
    if target.fa_rank in ("A", "B", "C"):
        return target.fa_rank

    origin_tid = target.origin_team_id if target.origin_team_id is not None else target.team_id
    if all_league_players and 0 <= origin_tid <= 11:
        teammates = [
            p for p in all_league_players
            if p.team_id == origin_tid and not p.is_foreign and p.salary > 0
        ]
        if len(teammates) >= 10:
            # 確保目標本人納入排序（休賽季移出母隊後可能不在 12 隊名單中）
            included = any(p.name == target.name and p.birth_year == target.birth_year for p in teammates)
            salaries = sorted(
                [p.salary for p in teammates] + ([] if included else [target.salary]),
                reverse=True,
            )
            higher_count = sum(1 for s in salaries if s > target.salary)
            rank = higher_count + 1
            if rank <= 3:
                return "A"
            if rank <= 10:
                return "B"
            return "C"

    # 無完整母隊薪資表時以 NPB 年俸區間兜底估算
    if target.salary >= 15_000:
        return "A"
    if target.salary >= 6_000:
        return "B"
    return "C"


def format_market_rule_badge(market_type: str, fa_rank: str) -> str:
    """產出統一市場規則徽章：[旅外歸國 - 無補償] vs [FA - A/B/C級 (需補償/無補償)]。"""
    if market_type == "OVERSEAS_RETURN":
        return "[旅外歸國 - 無補償]"
    if market_type == "FREE_AGENT":
        return "[自由契約 - 無補償]"
    if market_type == "DOMESTIC_FA":
        if fa_rank in ("A", "B"):
            return f"[FA - {fa_rank}級 (需補償)]"
        if fa_rank == "C":
            return "[FA - C級 (無補償)]"
        return "[FA - 待定]"
    # 尚未掃描實機市場池時的聯盟預覽模式
    if fa_rank in ("A", "B"):
        return f"[FA預覽 - {fa_rank}級 (需補償)]"
    return "[FA預覽 - C級 (無補償)]"


def _market_age_curve(age: int) -> tuple[float, str]:
    """評估補強目標的年齡曲線分數與階段標籤。"""
    if age <= 0:
        return 0.0, "未知"
    if age <= 23:
        return 22.0, "高成長"
    if age <= 29:
        return 18.0, "黃金期"
    if age <= 32:
        return 4.0, "成熟期"
    if age <= 35:
        return -12.0, "緩衰期"
    return -24.0, "高齡衰退"


def _best_two_way_bat_position(target: Player) -> str:
    """為二刀流球員挑選最適野手比較守位（主守位非 P 時用主守位，否則挑最高守備適性或 DH）。"""
    if target.main_position != "P" and target.main_position in FIELDING_POSITIONS:
        return target.main_position
    best_pos = "DH"
    best_val = 34
    for pos, val in target.fielding.items():
        if pos in FIELDING_POSITIONS and val > best_val:
            best_val = val
            best_pos = pos
    return best_pos


def is_offseason_market_player(
    player: Player,
    *,
    include_free_agents: bool = False,
) -> bool:
    """依單一球員明確休賽季市場狀態碼判定是否為旅外歸國 / FA 宣言選手，防止現役名冊球員滲漏。"""
    allowed_types = (
        ("OVERSEAS_RETURN", "DOMESTIC_FA", "FREE_AGENT")
        if include_free_agents
        else ("OVERSEAS_RETURN", "DOMESTIC_FA")
    )
    if player.market_type in allowed_types:
        return True
    allowed_raw = (
        (MARKET_TYPE_OVERSEAS_RETURN, MARKET_TYPE_DOMESTIC_FA, 2, 3)
        if include_free_agents
        else (MARKET_TYPE_OVERSEAS_RETURN, MARKET_TYPE_DOMESTIC_FA)
    )
    return player.market_status_raw in allowed_raw


def filter_offseason_market(
    players: list[Player],
    *,
    include_free_agents: bool = False,
) -> list[Player]:
    """嚴格隔離休賽季市場池，僅保留具明確旅外歸國 / FA 宣言狀態碼之球員。"""
    return [
        p
        for p in players
        if is_offseason_market_player(p, include_free_agents=include_free_agents)
    ]


def evaluate_fa_targets(
    team_players: list[Player],
    market_players: list[Player],
    league_ctx: LeagueContext,
    season_year: int = DEFAULT_SEASON_YEAR,
    all_league_players: Optional[list[Player]] = None,
    budget_cap: int = DEFAULT_BUDGET_CAP,
    require_market_status: bool = False,
    depth_chart: Optional[dict[str, PositionDepth]] = None,
) -> list[FATargetEvaluation]:
    """將海外歸國 / 國內 FA / 市場目標與我方同守位 #1-#3 比對，計算淨戰力升級、二刀流價值與薪資影響。"""
    if depth_chart is None:
        depth_chart = build_team_depth_chart(team_players)
    team_payroll = sum(p.salary for p in team_players)
    candidates = (
        filter_offseason_market(market_players)
        if require_market_status
        else market_players
    )
    results: list[FATargetEvaluation] = []

    for target in candidates:
        is_two_way = target.category == PlayerCategory.TWO_WAY
        primary_role = _player_role_key(target)
        is_pitcher_primary = target.category == PlayerCategory.PITCHER or (
            is_two_way and target.main_position == "P"
        )
        depth_key = primary_role if primary_role in depth_chart else ("RP" if is_pitcher_primary else "DH")
        depth = depth_chart[depth_key]
        team_top3 = [c.player for c in depth.all_candidates[:3]]

        top3_avg_star = (
            int(round(sum(p.sort_star for p in team_top3) / len(team_top3)))
            if team_top3
            else 0
        )
        net_star = target.sort_star - top3_avg_star
        age = target.age(season_year)
        age_score, age_lbl = _market_age_curve(age)
        trait_pen = float(len(target.red_traits) * 10)

        fa_rank = classify_fa_rank(target, all_league_players=all_league_players)
        badge = format_market_rule_badge(target.market_type, fa_rank)
        if target.market_type in ("OVERSEAS_RETURN", "FREE_AGENT") or fa_rank == "C":
            comp_bonus = 10.0
        elif fa_rank == "B":
            comp_bonus = -6.0
        elif fa_rank == "A":
            comp_bonus = -10.0
        else:
            comp_bonus = 0.0

        two_way_bonus = 0.0
        display_role = primary_role

        if is_two_way:
            p_role = (
                target.pitcher_role.value
                if target.pitcher_role != PitcherRole.NONE
                else "SP"
            )
            b_pos = _best_two_way_bat_position(target)
            display_role = f"{p_role}/{b_pos}(二刀流)"

            # 投球面比較（獨立讀取，不覆寫打擊面）
            p_depth = depth_chart.get(p_role, depth_chart["SP"])
            p_top3 = [c.player for c in p_depth.all_candidates[:3]]
            p_top3_star = int(round(sum(p.sort_star for p in p_top3) / len(p_top3))) if p_top3 else 0

            # 打擊面比較（獨立讀取，不覆寫投球面）
            b_depth = depth_chart.get(b_pos, depth_chart["DH"])
            b_top3 = [c.player for c in b_depth.all_candidates[:3]]
            b_top3_star = int(round(sum(p.sort_star for p in b_top3) / len(b_top3))) if b_top3 else 0

            tm = compute_pitcher_metrics(target.pitcher_stats)
            bm = compute_batter_metrics(target.batter_stats, league_woba=league_ctx.woba)
            p_lbl = f"FIP {tm.fip:.2f}" if tm.fip is not None else f"{target.velocity}km/{format_grade_value(target.stamina)}"
            b_lbl = f"wRC+ {bm.wrc_plus:.0f}" if bm.wrc_plus is not None else f"長{target.power}/速{target.speed}"
            t_metric_lbl = f"{p_lbl} | {b_lbl}"

            avg_con = int(round((target.contact_r + target.contact_l) / 2.0))
            # 二刀流額外名額節省與雙向產出紅利
            sec_bat_power = (avg_con * 0.4 + target.power * 0.6)
            two_way_bonus = round(max(15.0, min(45.0, (sec_bat_power - 30.0) * 0.65 + 15.0)), 1)

            top3_txt = f"投{p_role}前{len(p_top3)}均★{p_top3_star} | 打{b_pos}前{len(b_top3)}均★{b_top3_star}"
            delta_txt = f"二刀流 +{two_way_bonus:.0f}分"
            pitch_summary = (
                f"投:{target.velocity}km/{format_grade_value(target.stamina)}/"
                f"回{format_grade_value(target.recovery)}/{len(target.pitch_slots)}球種 | "
                f"打:巧{avg_con}/長{target.power}/速{target.speed}"
            )
        elif is_pitcher_primary:
            tm = compute_pitcher_metrics(target.pitcher_stats)
            t_fip = tm.fip
            t_metric_lbl = (
                f"FIP {t_fip:.2f}"
                if t_fip is not None
                else f"{target.velocity}km/{format_grade_value(target.stamina)}"
            )
            team_fips = [
                compute_pitcher_metrics(p.pitcher_stats).fip
                for p in team_top3
                if p.pitcher_stats.outs >= 30
            ]
            valid_fips = [v for v in team_fips if v is not None]
            avg_team_fip = (sum(valid_fips) / len(valid_fips)) if valid_fips else None
            if t_fip is not None and avg_team_fip is not None:
                delta_fip = t_fip - avg_team_fip
                delta_txt = f"{delta_fip:+.2f} FIP"
            else:
                delta_txt = f"{net_star:+d}★"
            top3_txt = (
                f"前{len(team_top3)}均 ★{top3_avg_star}"
                + (f" / FIP {avg_team_fip:.2f}" if avg_team_fip is not None else "")
            )
            pitch_summary = (
                f"{target.velocity}km · 體{format_grade_value(target.stamina)} · "
                f"回{format_grade_value(target.recovery)} · {len(target.pitch_slots)}球種"
                if target.pitch_slots
                else f"{target.velocity}km · 體{format_grade_value(target.stamina)}"
            )
        else:
            bm = compute_batter_metrics(target.batter_stats, league_woba=league_ctx.woba)
            t_wrc = bm.wrc_plus
            t_metric_lbl = f"wRC+ {t_wrc:.0f}" if t_wrc is not None else f"長打 {target.power}"
            team_wrcs = [
                compute_batter_metrics(p.batter_stats, league_woba=league_ctx.woba).wrc_plus
                for p in team_top3
                if p.batter_stats.pa >= 30
            ]
            valid_wrcs = [v for v in team_wrcs if v is not None]
            avg_team_wrc = (sum(valid_wrcs) / len(valid_wrcs)) if valid_wrcs else None
            if t_wrc is not None and avg_team_wrc is not None:
                delta_wrc = t_wrc - avg_team_wrc
                delta_txt = f"{delta_wrc:+.0f} wRC+"
            else:
                delta_txt = f"{net_star:+d}★"
            top3_txt = (
                f"前{len(team_top3)}均 ★{top3_avg_star}"
                + (f" / wRC+ {avg_team_wrc:.0f}" if avg_team_wrc is not None else "")
            )
            pitch_summary = f"巧{int((target.contact_r + target.contact_l) / 2)}/長{target.power}/速{target.speed}"

        upgrade_score = round(net_star + age_score + two_way_bonus - trait_pen + comp_bonus, 1)

        # 薪資影響試算
        if target.salary > 0:
            rem_space = budget_cap - (team_payroll + target.salary)
            space_note = (
                f"餘{format_salary_jp(rem_space)}"
                if rem_space >= 0
                else f"超支{format_salary_jp(-rem_space)}"
            )
            payroll_txt = f"+{format_salary_jp(target.salary)} ({space_note})"
        else:
            payroll_txt = "-"

        risks: list[str] = [f"{age_lbl}({age_score:+.0f})"]
        if is_two_way:
            risks.append(f"二刀流(+{two_way_bonus:.0f})")
        if target.red_traits:
            risks.append("紅特:" + "/".join(RED_TRAIT_LABELS.get(k, k) for k in target.red_traits))
        if target.is_foreign:
            risks.append("占洋將格")
        if target.market_type == "DOMESTIC_FA" and fa_rank in ("A", "B"):
            risks.append(f"需{fa_rank}級補償")
        risk_str = " · ".join(risks)

        if upgrade_score >= 60.0 or (net_star >= 50 and age <= 32):
            verdict = "強烈推薦網羅"
        elif upgrade_score >= 20.0 or net_star >= 20:
            verdict = "顯著升級"
        elif upgrade_score >= -15.0:
            verdict = "深度補強"
        else:
            verdict = "性價比偏低"

        if target.market_type == "OVERSEAS_RETURN":
            origin_label = "旅外歸國 (無所屬)"
        else:
            origin_tid = target.origin_team_id if target.origin_team_id is not None else target.team_id
            origin_label = TEAM_NAMES.get(origin_tid, "無所屬")

        results.append(
            FATargetEvaluation(
                player=target,
                origin_team=origin_label,
                role_key=display_role,
                age=age,
                star=target.sort_star,
                salary=target.salary,
                target_metric_label=t_metric_lbl,
                team_top3_summary=top3_txt,
                net_star_upgrade=net_star,
                net_metric_delta_text=delta_txt,
                pitch_mix_summary=pitch_summary,
                risk_flags=risk_str,
                verdict=verdict,
                market_type=target.market_type,
                fa_rank=fa_rank,
                market_badge=badge,
                is_two_way=is_two_way,
                two_way_bonus=two_way_bonus,
                age_curve_score=age_score,
                age_curve_label=age_lbl,
                trait_penalty=trait_pen,
                upgrade_score=upgrade_score,
                payroll_impact_text=payroll_txt,
            )
        )

    results.sort(key=lambda r: (r.upgrade_score, r.net_star_upgrade, r.star), reverse=True)
    return results


# =====================================================================
# 4. FA 人的補償 28 人保護名單與搶人建議 (PROTECTION LIST & STEALS)
# =====================================================================


@dataclass(slots=True)
class ProtectionEntry:
    rank: int
    player: Player
    role_key: str
    age: int
    star: int
    ceiling: Optional[int]
    score: float
    status: str  # EXEMPT_FOREIGN / EXEMPT_ROOKIE / PROTECTED / EXPOSED
    status_zh: str
    reason: str


@dataclass(slots=True)
class ProtectionListReport:
    exempt: list[ProtectionEntry]
    protected: list[ProtectionEntry]  # max 28
    exposed: list[ProtectionEntry]


def _age_curve_bonus(age: int) -> float:
    if age <= 0:
        return 0.0
    if 19 <= age <= 24:
        return 18.0
    if 25 <= age <= 28:
        return 14.0
    if 29 <= age <= 31:
        return 6.0
    if 32 <= age <= 34:
        return -6.0
    return -16.0


def build_protection_list(
    team_players: list[Player],
    season_year: int = DEFAULT_SEASON_YEAR,
    limit: int = 28,
) -> ProtectionListReport:
    """依 NPB 規則自動產出 FA 人的補償 28 人保護名單（自動排除洋將與本季新秀）。"""
    exempt: list[ProtectionEntry] = []
    eligible_raw: list[Player] = []

    for p in team_players:
        age = p.age(season_year)
        role_key = _player_role_key(p)
        if p.is_foreign:
            exempt.append(
                ProtectionEntry(
                    rank=0,
                    player=p,
                    role_key=role_key,
                    age=age,
                    star=p.sort_star,
                    ceiling=p.growth_ceiling,
                    score=0.0,
                    status="EXEMPT_FOREIGN",
                    status_zh="免保護 [助]",
                    reason="洋將依 NPB 規則自動免保護",
                )
            )
        elif p.entry_year >= season_year:
            exempt.append(
                ProtectionEntry(
                    rank=0,
                    player=p,
                    role_key=role_key,
                    age=age,
                    star=p.sort_star,
                    ceiling=p.growth_ceiling,
                    score=0.0,
                    status="EXEMPT_ROOKIE",
                    status_zh="免保護 [新人]",
                    reason=f"{p.entry_year}年入團新秀自動免保護",
                )
            )
        else:
            eligible_raw.append(p)

    # 計算各守位人數以反映「本隊薄弱守位稀缺加權」
    pos_counts: dict[str, int] = {}
    for p in eligible_raw:
        rk = _player_role_key(p)
        pos_counts[rk] = pos_counts.get(rk, 0) + 1

    scored: list[ProtectionEntry] = []
    for p in eligible_raw:
        age = p.age(season_year)
        role_key = _player_role_key(p)
        star = p.sort_star
        ceil = p.growth_ceiling

        star_pts = star * 0.14  # ~40..85 pts
        ceil_pts = (ceil * 0.45) if ceil is not None else (star * 0.05)
        age_pts = _age_curve_bonus(age)
        scarcity_pts = POSITION_SCARCITY_BONUS.get(role_key, 6.0)
        if pos_counts.get(role_key, 0) <= 3:
            scarcity_pts += 6.0
        first_team_pts = 8.0 if p.is_first_team else 0.0

        total = round(star_pts + ceil_pts + age_pts + scarcity_pts + first_team_pts, 1)

        reasons: list[str] = []
        if star >= 420:
            reasons.append("主力核心")
        if 0 < age <= 25:
            reasons.append("年輕資產")
        if ceil is not None and ceil >= 75:
            reasons.append(f"高潛力({ceil})")
        if pos_counts.get(role_key, 0) <= 3 or role_key in ("C", "SS", "SP", "CL"):
            reasons.append(f"{role_key}稀缺")
        if not reasons:
            reasons.append("陣容輪換")

        scored.append(
            ProtectionEntry(
                rank=0,
                player=p,
                role_key=role_key,
                age=age,
                star=star,
                ceiling=ceil,
                score=total,
                status="PROTECTED",
                status_zh="保護",
                reason=" · ".join(reasons),
            )
        )

    scored.sort(key=lambda e: (e.score, e.star, -e.age), reverse=True)
    protected: list[ProtectionEntry] = []
    exposed: list[ProtectionEntry] = []
    for idx, entry in enumerate(scored, start=1):
        entry.rank = idx
        if idx <= limit:
            entry.status = "PROTECTED"
            entry.status_zh = f"保護 #{idx}"
            protected.append(entry)
        else:
            entry.status = "EXPOSED"
            entry.status_zh = f"未保護 #{idx}"
            exposed.append(entry)

    return ProtectionListReport(exempt=exempt, protected=protected, exposed=exposed)


@dataclass(slots=True)
class CompensationStealTarget:
    player: Player
    rival_team: str
    rival_rank: int
    role_key: str
    age: int
    star: int
    ceiling: Optional[int]
    steal_score: float
    fits_urgent_gap: bool
    note: str


def recommend_compensation_steals(
    rival_players: list[Player],
    our_players: list[Player],
    season_year: int = DEFAULT_SEASON_YEAR,
    limit: int = 28,
    depth_chart: Optional[dict[str, PositionDepth]] = None,
) -> list[CompensationStealTarget]:
    """模擬對手 28 人保護名單，從其未保護名單中交叉比對我隊缺口推薦最佳人的補償搶人目標。"""
    rival_report = build_protection_list(rival_players, season_year=season_year, limit=limit)
    our_gaps = detect_team_gaps(our_players, season_year=season_year, depth_chart=depth_chart)
    urgent_set = {g.position for g in our_gaps if g.is_urgent}

    targets: list[CompensationStealTarget] = []
    for entry in rival_report.exposed:
        p = entry.player
        fits_urgent = entry.role_key in urgent_set or any(
            pos in urgent_set and val >= 55 for pos, val in p.fielding.items()
        )
        steal_score = round(entry.score + (15.0 if fits_urgent else 0.0), 1)
        notes: list[str] = []
        if fits_urgent:
            notes.append("[Urgent Fit]")
        if 0 < entry.age <= 25:
            notes.append(f"{entry.age}歲潛力股")
        if entry.star >= 320:
            notes.append(f"即戰力★{entry.star}")
        if not notes:
            notes.append(entry.reason)

        targets.append(
            CompensationStealTarget(
                player=p,
                rival_team=TEAM_NAMES.get(p.team_id, f"球團#{p.team_id}"),
                rival_rank=entry.rank,
                role_key=entry.role_key,
                age=entry.age,
                star=entry.star,
                ceiling=entry.ceiling,
                steal_score=steal_score,
                fits_urgent_gap=fits_urgent,
                note=" · ".join(notes),
            )
        )

    targets.sort(key=lambda t: (t.fits_urgent_gap, t.steal_score, t.star), reverse=True)
    return targets


# =====================================================================
# 5. 自由合約談約二元決策引擎 (FREE AGENT / NON-TENDER BINARY EVALUATOR)
#    遊戲實機規則：無競標戰、無自訂報價，僅「更新合約 (固定 Ask)」vs「自由合約 (放棄)」
# =====================================================================

DEFAULT_ROSTER_CAP = 70
DEFAULT_FOREIGN_LIMIT = 4


@dataclass(slots=True)
class FreeAgentDecision:
    player: Player
    origin_team: str
    role_key: str
    age: int
    star: int
    ceiling: Optional[int]
    ask_salary: int  # 固定期望年俸 (万円)
    is_foreign: bool
    cp_score: float
    net_star_upgrade: int
    team_top3_summary: str
    decision: str  # "[簽約]" | "[不簽]"
    tag: str  # "[本土高CP值]" | "[本土補洞]" | "[洋將補洞]" | "[洋將名額考量]" | "[略過]"
    reason: str


@dataclass(slots=True)
class FreeAgentReport:
    decisions: list[FreeAgentDecision]
    roster_count: int
    roster_cap: int
    roster_slots_left: int
    foreign_count: int
    foreign_limit: int
    sign_domestic_count: int
    sign_foreign_count: int


def evaluate_free_agent_pool(
    team_players: list[Player],
    free_agents: list[Player],
    season_year: int = DEFAULT_SEASON_YEAR,
    budget_cap: int = DEFAULT_BUDGET_CAP,
    roster_cap: int = DEFAULT_ROSTER_CAP,
    foreign_limit: int = DEFAULT_FOREIGN_LIMIT,
    depth_chart: Optional[dict[str, PositionDepth]] = None,
) -> FreeAgentReport:
    """針對「和自由合約選手談約」池產出純二元 [簽約] / [不簽] 建議（依真實★、潛力、紅特、Depth Chart 需求對固定 Ask 與 70 人/洋將名額）。"""
    if depth_chart is None:
        depth_chart = build_team_depth_chart(team_players)
    gaps = detect_team_gaps(team_players, season_year=season_year, depth_chart=depth_chart)
    gap_map = {g.position: g for g in gaps}

    roster_count = len(team_players)
    roster_slots_left = max(0, roster_cap - roster_count)
    foreign_count = sum(1 for p in team_players if p.is_foreign)
    team_payroll = sum(p.salary for p in team_players)
    cap_space = budget_cap - team_payroll

    scored_rows: list[FreeAgentDecision] = []

    for p in free_agents:
        ask = p.ask_salary if p.ask_salary > 0 else p.salary
        star = p.sort_star
        ceil = p.growth_ceiling
        age = p.age(season_year)
        role_key = _player_role_key(p)
        is_pitcher = p.category == PlayerCategory.PITCHER or (
            p.category == PlayerCategory.TWO_WAY and p.main_position == "P"
        )
        depth_key = role_key if role_key in depth_chart else ("RP" if is_pitcher else "DH")
        depth = depth_chart[depth_key]
        team_top3 = [c.player for c in depth.all_candidates[:3]]
        top3_avg_star = (
            int(round(sum(tp.sort_star for tp in team_top3) / len(team_top3)))
            if team_top3
            else 0
        )
        net_star = star - top3_avg_star
        top3_txt = f"前{len(team_top3)}均 ★{top3_avg_star} ({net_star:+d}★)"

        gap = gap_map.get(depth_key)
        is_urgent_need = bool(gap and gap.is_urgent)
        need_bonus = (gap.urgency_score * 0.35) if gap is not None else 0.0
        ceil_bonus = max(0.0, ((ceil or 40) - 55) * 1.4)
        trait_pen = float(len(p.red_traits) * 14)
        age_bonus = 18.0 if (0 < age <= 26) else (8.0 if age <= 31 else (-8.0 if age >= 36 else 0.0))

        # 價值分子（真實★ + 潛力 + 守位急迫度 + 年齡 - 紅特）對固定 Ask 年俸的 CP 值
        ask_man = max(500, ask)
        raw_value = max(
            10.0,
            (star - 180) + net_star * 0.45 + need_bonus + ceil_bonus + age_bonus - trait_pen,
        )
        salary_cost_factor = (ask_man / 1000.0) ** 0.48
        domestic_mult = 1.18 if not p.is_foreign else 0.90
        cp_score = round((raw_value / salary_cost_factor) * domestic_mult, 1)

        origin_tid = p.origin_team_id if p.origin_team_id is not None else p.team_id
        origin_name = TEAM_NAMES.get(origin_tid, "無所屬")

        # 二元決策門檻：[簽約] vs [不簽]
        reasons: list[str] = []
        if is_urgent_need:
            reasons.append(f"補{depth_key}急迫缺口")
        if net_star >= 15:
            reasons.append(f"即戰力升級({net_star:+d}★)")
        elif star >= 330:
            reasons.append(f"高星深度(★{star})")
        if ceil is not None and ceil >= 70 and 0 < age <= 28:
            reasons.append(f"高潛力({ceil})")
        if p.red_traits:
            reasons.append("紅特:" + "/".join(RED_TRAIT_LABELS.get(k, k) for k in p.red_traits))

        affordable = (cap_space <= 0) or (ask <= cap_space) or (ask <= 2_000)

        if roster_slots_left <= 0:
            decision = "[不簽]"
            tag = "[名額已滿]"
            reasons.insert(0, f"支配下已滿({roster_count}/{roster_cap})")
        elif not p.is_foreign:
            is_domestic_bargain = (star >= 330 and ask <= 10_000) or (cp_score >= 95.0 and star >= 300)
            is_domestic_fit = (net_star >= 0 and star >= 300) or (is_urgent_need and star >= 290 and ask <= 9_000)
            is_young_upside = (0 < age <= 26 and ((ceil or 0) >= 68 or star >= 280) and ask <= 2_500)
            if (is_domestic_bargain or is_domestic_fit or is_young_upside) and affordable:
                decision = "[簽約]"
                tag = "[本土高CP值]" if is_domestic_bargain else "[本土補洞]"
            else:
                decision = "[不簽]"
                tag = "[略過]"
                if (is_domestic_bargain or is_domestic_fit or is_young_upside) and not affordable:
                    reasons.insert(0, "超出薪資預算空間")
                elif not reasons:
                    reasons.append("戰力/CP 未達門檻")
        else:
            foreign_room = foreign_count < foreign_limit
            is_elite_foreign = star >= 380 and (net_star >= 10 or is_urgent_need)
            is_solid_foreign = star >= 340 and is_urgent_need and ask <= 12_000
            if (is_elite_foreign or is_solid_foreign) and affordable:
                if foreign_room or star >= 420:
                    decision = "[簽約]"
                    tag = "[洋將補洞]"
                    if not foreign_room:
                        reasons.append(f"現有洋將{foreign_count}/{foreign_limit}須取捨")
                else:
                    decision = "[不簽]"
                    tag = "[洋將名額考量]"
                    reasons.append(f"洋將已達{foreign_count}/{foreign_limit}")
            else:
                decision = "[不簽]"
                tag = "[洋將名額考量]" if star >= 320 else "[略過]"
                if (is_elite_foreign or is_solid_foreign) and not affordable:
                    reasons.insert(0, "超出薪資預算空間")
                elif not reasons:
                    reasons.append("佔洋將格且性價比不足")

        scored_rows.append(
            FreeAgentDecision(
                player=p,
                origin_team=origin_name,
                role_key=role_key,
                age=age,
                star=star,
                ceiling=ceil,
                ask_salary=ask,
                is_foreign=p.is_foreign,
                cp_score=cp_score,
                net_star_upgrade=net_star,
                team_top3_summary=top3_txt,
                decision=decision,
                tag=tag,
                reason=" · ".join(reasons) if reasons else "維持陣容現狀",
            )
        )

    # 排序：[簽約] 優先 -> 本土優先於洋將 -> CP 值降冪 -> 星等降冪
    scored_rows.sort(
        key=lambda r: (
            1 if r.decision == "[簽約]" else 0,
            1 if not r.is_foreign else 0,
            r.cp_score,
            r.star,
        ),
        reverse=True,
    )

    # 若推薦 [簽約] 總數超過剩餘支配下名額，超額者標記 [不簽] (保留 CP 最高者)
    if roster_slots_left > 0:
        used_slots = 0
        for row in scored_rows:
            if row.decision == "[簽約]":
                if used_slots < roster_slots_left:
                    used_slots += 1
                else:
                    row.decision = "[不簽]"
                    row.tag = "[名額受限]"
                    row.reason = f"受支配下餘額({roster_slots_left}格)限制 · {row.reason}"

    return FreeAgentReport(
        decisions=scored_rows,
        roster_count=roster_count,
        roster_cap=roster_cap,
        roster_slots_left=roster_slots_left,
        foreign_count=foreign_count,
        foreign_limit=foreign_limit,
        sign_domestic_count=sum(1 for r in scored_rows if r.decision == "[簽約]" and not r.is_foreign),
        sign_foreign_count=sum(1 for r in scored_rows if r.decision == "[簽約]" and r.is_foreign),
    )


# =====================================================================
# 6. 球隊缺口與洋將名額自動診斷 (TEAM NEEDS & FOREIGN QUOTA)
# =====================================================================

POTENTIAL_STAR_FACTOR = 5.5
MAX_FIRST_TEAM_FOREIGN = 4
MAX_FIRST_TEAM_FOREIGN_PER_SIDE = 3

FATAL_RED_TRAIT_KEYS: frozenset[str] = frozenset({
    "hr_prone",
    "walks",
    "strikeout",
    "chance_x",
    "一発",
    "一發",
    "四球",
    "三振",
    "チャンス×",
    "得點圈×",
})

EXTRA_TRAIT_LABELS: dict[str, str] = {
    **RED_TRAIT_LABELS,
    "chance_x": "チャンス×",
}


def _trait_label(key: str) -> str:
    return EXTRA_TRAIT_LABELS.get(key, key)


def _is_pitcher_side(player: Player) -> bool:
    return player.category == PlayerCategory.PITCHER or (
        player.category == PlayerCategory.TWO_WAY and player.main_position == "P"
    )


def compute_growth_headroom(
    player: Player,
    season_year: int = DEFAULT_SEASON_YEAR,
) -> tuple[int, int, int, int]:
    """回傳 (true_star, potential_score_0_99, potential_star_ceiling, growth_headroom)。"""
    true_star = compute_draft_true_star(player)
    pot_score = compute_draft_potential(player, season_year, true_star)
    pot_star = int(round(pot_score * POTENTIAL_STAR_FACTOR))
    headroom = pot_star - true_star
    return true_star, pot_score, pot_star, headroom


@dataclass(slots=True)
class ForeignQuotaStatus:
    total_foreign: int
    first_team_foreign: int
    first_team_pitchers: int
    first_team_batters: int
    max_first_team: int = MAX_FIRST_TEAM_FOREIGN
    max_per_side: int = MAX_FIRST_TEAM_FOREIGN_PER_SIDE
    can_add_pitcher_1gun: bool = True
    can_add_batter_1gun: bool = True
    summary: str = ""


@dataclass(slots=True)
class TeamNeedGap:
    position: str
    label_zh: str
    starter_name: str
    starter_star: int
    starter_age: int
    starter_metric: str
    depth_count: int
    farm_prospect_count: int
    is_immediate_gap: bool
    is_farm_gap: bool
    immediate_score: int  # 0..100
    farm_score: int  # 0..100
    gap_tags: list[str] = field(default_factory=list)
    reason: str = ""


@dataclass(slots=True)
class TeamNeedsReport:
    quota: ForeignQuotaStatus
    gaps: list[TeamNeedGap]
    immediate_gap_positions: set[str]
    farm_gap_positions: set[str]


def diagnose_team_needs(
    team_players: list[Player],
    league_ctx: Optional[LeagueContext] = None,
    season_year: int = DEFAULT_SEASON_YEAR,
    depth_chart: Optional[dict[str, PositionDepth]] = None,
) -> TeamNeedsReport:
    """掃描 Depth Chart、wRC+/FIP 產出與現役 [助] 名額（一軍上限 4 人、投/野各上限 3 人），自動標記即戰力與潛力空缺。"""
    ctx = league_ctx or LeagueContext()
    if depth_chart is None:
        depth_chart = build_team_depth_chart(team_players)

    foreign_players = [p for p in team_players if p.is_foreign]
    first_foreign = [p for p in foreign_players if p.is_first_team]
    first_p = sum(1 for p in first_foreign if _is_pitcher_side(p))
    first_b = len(first_foreign) - first_p
    can_p = (len(first_foreign) < MAX_FIRST_TEAM_FOREIGN) and (first_p < MAX_FIRST_TEAM_FOREIGN_PER_SIDE)
    can_b = (len(first_foreign) < MAX_FIRST_TEAM_FOREIGN) and (first_b < MAX_FIRST_TEAM_FOREIGN_PER_SIDE)
    quota = ForeignQuotaStatus(
        total_foreign=len(foreign_players),
        first_team_foreign=len(first_foreign),
        first_team_pitchers=first_p,
        first_team_batters=first_b,
        can_add_pitcher_1gun=can_p,
        can_add_batter_1gun=can_b,
        summary=(
            f"一軍 [助] {len(first_foreign)}/{MAX_FIRST_TEAM_FOREIGN} "
            f"(投{first_p}/野{first_b}, 上限各{MAX_FIRST_TEAM_FOREIGN_PER_SIDE}) · "
            f"全隊 [助] {len(foreign_players)}人"
        ),
    )

    check_slots = FIELDING_POSITIONS + ("SP", "RP", "CL")
    gaps: list[TeamNeedGap] = []

    for pos in check_slots:
        depth = depth_chart[pos]
        is_pitcher_slot = pos in PITCHER_ROLES_ORDER
        starter = depth.starter
        s_name = starter.player.name if starter is not None else "從缺"
        s_star = starter.player.sort_star if starter is not None else 0
        s_age = starter.player.age(season_year) if starter is not None else 0

        starter_metric = "-"
        weak_metric = False
        if starter is not None:
            sp = starter.player
            if is_pitcher_slot:
                pm = compute_pitcher_metrics(sp.pitcher_stats)
                if pm.fip is not None and sp.pitcher_stats.outs >= 30:
                    starter_metric = f"FIP {pm.fip:.2f}"
                    if pm.fip > 4.00:
                        weak_metric = True
            else:
                bm = compute_batter_metrics(sp.batter_stats, league_woba=ctx.woba)
                if bm.wrc_plus is not None and sp.batter_stats.pa >= 30:
                    starter_metric = f"wRC+ {bm.wrc_plus:.0f}"
                    if bm.wrc_plus < 95.0:
                        weak_metric = True

        # 統計 <= 23 歲且潛力 >= B (70) 之二軍/年輕潛力儲備人數
        farm_prospects = 0
        for cand in depth.all_candidates:
            p = cand.player
            age = p.age(season_year)
            if 0 < age <= 23:
                has_apt = (
                    cand.aptitude_symbol in ("◎", "○")
                    if is_pitcher_slot
                    else cand.suitability >= 45
                )
                if has_apt and (p.growth_ceiling or 0) >= 70:
                    farm_prospects += 1

        # 1. 極度缺乏即戰力判定
        imm_score = 0
        imm_reasons: list[str] = []
        thin_limit = 4 if pos in ("SP", "RP") else 2
        if starter is None:
            imm_score += 80
            imm_reasons.append("#1主力從缺")
        else:
            if s_star < 350:
                imm_score += 42
                imm_reasons.append(f"#1★{s_star}<350")
            if s_age >= 33:
                imm_score += 32
                imm_reasons.append(f"主力{s_age}歲(≥33)")
            if weak_metric:
                imm_score += 34
                imm_reasons.append(f"產出偏弱({starter_metric})")
        if depth.total_count <= thin_limit:
            imm_score += 24
            imm_reasons.append(f"深度不足({depth.total_count}人)")

        is_immediate_gap = len(imm_reasons) > 0
        if is_immediate_gap:
            imm_score = min(100, imm_score + int(POSITION_SCARCITY_BONUS.get(pos, 6.0)))

        # 2. 可培養潛力空缺判定
        is_farm_gap = farm_prospects == 0
        farm_reasons: list[str] = []
        if is_farm_gap:
            farm_score = min(
                100,
                65
                + int(POSITION_SCARCITY_BONUS.get(pos, 6.0))
                + (15 if s_age >= 30 or starter is None else 0),
            )
            farm_reasons.append("無≤23歲潛力≥B新星")
        else:
            farm_score = 15

        tags: list[str] = []
        if is_immediate_gap:
            tags.append("極度缺乏即戰力")
        if is_farm_gap:
            tags.append("可培養潛力空缺")

        all_reasons = imm_reasons + farm_reasons
        gaps.append(
            TeamNeedGap(
                position=pos,
                label_zh=POSITION_LABELS_ZH.get(pos, pos),
                starter_name=s_name,
                starter_star=s_star,
                starter_age=s_age,
                starter_metric=starter_metric,
                depth_count=depth.total_count,
                farm_prospect_count=farm_prospects,
                is_immediate_gap=is_immediate_gap,
                is_farm_gap=is_farm_gap,
                immediate_score=imm_score,
                farm_score=farm_score,
                gap_tags=tags,
                reason="、".join(all_reasons) if all_reasons else "戰力與梯隊健康",
            )
        )

    gaps.sort(
        key=lambda g: (g.is_immediate_gap, g.immediate_score, g.is_farm_gap, g.farm_score),
        reverse=True,
    )
    return TeamNeedsReport(
        quota=quota,
        gaps=gaps,
        immediate_gap_positions={g.position for g in gaps if g.is_immediate_gap},
        farm_gap_positions={g.position for g in gaps if g.is_farm_gap},
    )


# =====================================================================
# 7. 雙軌制新洋將球探雷達 (DUAL-TRACK NEW FOREIGNER SCOUT)
# =====================================================================

FOREIGN_SCOUT_MODE_IMMEDIATE = "IMMEDIATE"  # 補齊一軍即戰力
FOREIGN_SCOUT_MODE_FARM = "FARM"  # 挖掘二軍可培養新星


@dataclass(slots=True)
class ForeignScoutEvaluation:
    player: Player
    mode: str
    matched_position: str
    is_pitcher: bool
    age: int
    true_star: int
    potential_score: int
    potential_star: int
    growth_headroom: int
    player_type: str
    pitch_mix_summary: str
    traits_summary: str
    need_match_bonus: float
    trait_penalty: float
    scout_score: float
    tag: str
    quota_note: str
    reason: str


@dataclass(slots=True)
class ForeignScoutReport:
    mode: str
    needs: TeamNeedsReport
    candidates: list[ForeignScoutEvaluation]


def _foreign_candidate_positions(player: Player, valid_positions: set[str]) -> list[str]:
    cand_positions: list[str] = []
    if player.category in (PlayerCategory.PITCHER, PlayerCategory.TWO_WAY):
        if player.pitcher_aptitude.get("SP") in ("◎", "○") or player.pitcher_role == PitcherRole.SP:
            cand_positions.append("SP")
        if player.pitcher_aptitude.get("MR") in ("◎", "○") or player.pitcher_role in (PitcherRole.RP, PitcherRole.SU):
            cand_positions.append("RP")
        if player.pitcher_aptitude.get("CL") in ("◎", "○") or player.pitcher_role == PitcherRole.CL:
            cand_positions.append("CL")
    if player.category in (PlayerCategory.BATTER, PlayerCategory.TWO_WAY):
        if player.main_position in valid_positions:
            cand_positions.append(player.main_position)
        for pos, val in player.fielding.items():
            if val >= 50 and pos in valid_positions and pos not in cand_positions:
                cand_positions.append(pos)
    if not cand_positions:
        cand_positions = [_player_role_key(player)]
    return cand_positions


def _format_foreign_pitch_mix(player: Player) -> str:
    if _is_pitcher_side(player):
        top_pitches = sorted(player.pitch_slots, key=lambda s: (s.power, s.control_score), reverse=True)[:3]
        mix_str = "/".join(s.name for s in top_pitches) if top_pitches else "無球種"
        return f"{player.velocity}km · 體{format_grade_value(player.stamina)} · {mix_str}({len(player.pitch_slots)}種)"
    avg_c = int(round((player.contact_r + player.contact_l) / 2.0))
    best_fld = max(player.fielding.values(), default=0)
    return f"巧{avg_c}/長{player.power}/速{player.speed}/守{format_grade_value(best_fld)}"


def _format_foreign_traits(player: Player) -> tuple[str, float, float]:
    """回傳 (顯示文字, 紅特扣分, 青特加分)。"""
    red_pen = 0.0
    red_labels: list[str] = []
    for t in player.red_traits:
        lbl = _trait_label(t)
        red_labels.append(lbl)
        if t in FATAL_RED_TRAIT_KEYS or lbl in FATAL_RED_TRAIT_KEYS:
            red_pen += 28.0
        else:
            red_pen += 12.0

    blue_bonus = float(len(player.blue_traits) * 8.0)
    parts: list[str] = []
    if player.blue_traits:
        parts.append("青:" + "/".join(player.blue_traits))
    if red_labels:
        parts.append("紅:" + "/".join(red_labels))
    if not parts:
        return "無紅特(乾淨)", 0.0, 0.0
    return " | ".join(parts), red_pen, blue_bonus


def evaluate_foreign_scout_pool(
    team_players: list[Player],
    foreign_pool: list[Player],
    league_ctx: Optional[LeagueContext] = None,
    *,
    mode: str = FOREIGN_SCOUT_MODE_IMMEDIATE,
    position_filter: Optional[str] = None,
    season_year: int = DEFAULT_SEASON_YEAR,
    depth_chart: Optional[dict[str, PositionDepth]] = None,
) -> ForeignScoutReport:
    """雙軌制新洋將球探評估：Mode A (補齊一軍即戰力) vs Mode B (挖掘二軍可培養新星)。"""
    needs = diagnose_team_needs(
        team_players,
        league_ctx=league_ctx,
        season_year=season_year,
        depth_chart=depth_chart,
    )
    gap_map = {g.position: g for g in needs.gaps}
    valid_pos = set(gap_map.keys())
    quota = needs.quota

    results: list[ForeignScoutEvaluation] = []
    pos_flt = (position_filter or "").strip()

    for p in foreign_pool:
        is_p = _is_pitcher_side(p)
        cand_positions = _foreign_candidate_positions(p, valid_pos)

        # 類別 / 守位篩選
        if pos_flt and pos_flt not in ("ALL", "全部"):
            if pos_flt in ("PITCHER", "投手"):
                if p.category not in (PlayerCategory.PITCHER, PlayerCategory.TWO_WAY):
                    continue
            elif pos_flt in ("BATTER", "野手"):
                if p.category not in (PlayerCategory.BATTER, PlayerCategory.TWO_WAY):
                    continue
            elif pos_flt not in cand_positions:
                continue

        age = p.age(season_year)
        true_star, pot_score, pot_star, headroom = compute_growth_headroom(p, season_year=season_year)
        traits_txt, trait_pen, blue_bonus = _format_foreign_traits(p)
        pitch_mix = _format_foreign_pitch_mix(p)

        if mode == FOREIGN_SCOUT_MODE_FARM:
            # Mode B: 嚴格篩選 Age <= 23；有實機潛力欄時要求 headroom >= 80，
            # 0xE90 精簡球探表無潛力欄 (growth_ceiling=None) 時改採年齡推估門檻 headroom >= 40
            min_headroom = 80 if p.growth_ceiling is not None else 40
            if not (0 < age <= 23) or headroom < min_headroom:
                continue

            if pos_flt in valid_pos and pos_flt in cand_positions:
                best_pos = pos_flt
            else:
                best_pos = max(
                    cand_positions,
                    key=lambda pos: gap_map[pos].farm_score if pos in gap_map else 0,
                )
            gap = gap_map.get(best_pos)
            is_farm_match = best_pos in needs.farm_gap_positions
            need_bonus = round((gap.farm_score * 0.45) if (gap is not None and is_farm_match) else 0.0, 1)
            scout_score = round(
                pot_star * 0.55 + headroom * 0.90 + need_bonus + blue_bonus - trait_pen * 0.4,
                1,
            )
            tag = "[二軍養成潛力股]"
            quota_note = "二軍育成不佔一軍格"
            pot_label = (
                f"潛力{format_grade_value(pot_score)}"
                if p.growth_ceiling is not None
                else f"潛力推估{format_grade_value(pot_score)}"
            )
            reasons: list[str] = [f"{age}歲", f"成長空間+{headroom}★", pot_label]
            if is_farm_match:
                reasons.append(f"填補{best_pos}潛力空缺")
            if trait_pen == 0.0:
                reasons.append("無致命紅特")
        else:
            # Mode A: 補齊一軍即戰力
            if pos_flt in valid_pos and pos_flt in cand_positions:
                best_pos = pos_flt
            else:
                best_pos = max(
                    cand_positions,
                    key=lambda pos: gap_map[pos].immediate_score if pos in gap_map else 0,
                )
            gap = gap_map.get(best_pos)
            is_imm_match = best_pos in needs.immediate_gap_positions
            need_bonus = round(
                (gap.immediate_score * 0.70)
                if (gap is not None and is_imm_match)
                else ((gap.immediate_score * 0.15) if gap is not None else 0.0),
                1,
            )
            can_add = quota.can_add_pitcher_1gun if is_p else quota.can_add_batter_1gun
            quota_pen = 0.0 if can_add else 18.0
            clean_bonus = 15.0 if trait_pen == 0.0 else 0.0
            scout_score = round(
                true_star + need_bonus + clean_bonus + blue_bonus - trait_pen - quota_pen,
                1,
            )

            if is_imm_match and true_star >= 320:
                tag = "[極缺即戰力補洞]"
            elif not can_add:
                tag = "[洋將名額受限]"
            else:
                tag = "[即戰力候補]"

            quota_note = (
                "可登錄一軍"
                if can_add
                else ("一軍投洋上限(3)" if is_p and quota.first_team_pitchers >= MAX_FIRST_TEAM_FOREIGN_PER_SIDE
                      else "一軍野洋上限(3)" if (not is_p) and quota.first_team_batters >= MAX_FIRST_TEAM_FOREIGN_PER_SIDE
                      else "一軍洋將已滿(4/4)")
            )
            reasons = []
            if is_imm_match and gap is not None:
                reasons.append(f"補{best_pos}缺口({gap.reason})")
            if trait_pen == 0.0:
                reasons.append("乾淨特能(+15)")
            else:
                reasons.append(f"紅特扣分(-{trait_pen:.0f})")
            if not can_add:
                reasons.append(quota_note)

        results.append(
            ForeignScoutEvaluation(
                player=p,
                mode=mode,
                matched_position=best_pos,
                is_pitcher=is_p,
                age=age,
                true_star=true_star,
                potential_score=pot_score,
                potential_star=pot_star,
                growth_headroom=headroom,
                player_type=p.player_type or "-",
                pitch_mix_summary=pitch_mix,
                traits_summary=traits_txt,
                need_match_bonus=need_bonus,
                trait_penalty=trait_pen,
                scout_score=scout_score,
                tag=tag,
                quota_note=quota_note,
                reason=" · ".join(reasons) if reasons else "戰力評估",
            )
        )

    if mode == FOREIGN_SCOUT_MODE_FARM:
        results.sort(key=lambda r: (r.scout_score, r.potential_star, r.growth_headroom), reverse=True)
    else:
        results.sort(key=lambda r: (r.scout_score, r.true_star, -r.trait_penalty), reverse=True)

    return ForeignScoutReport(mode=mode, needs=needs, candidates=results)


# =====================================================================
# 8. 春季キャンプ育成方針與守位轉換規劃 (SPRING CAMP PLANNER)
# =====================================================================


@dataclass(slots=True)
class SpringCampPlan:
    player: Player
    role_key: str
    age: int
    star: int
    potential_score: int
    growth_headroom: int
    category: str  # CONVERSION | TRAIT_FIX | STAT_FOCUS | MAINTENANCE
    category_zh: str
    priority: int  # 1 (最高) .. 4 (低)
    recommendation: str
    reason: str


@dataclass(slots=True)
class SpringCampReport:
    plans: list[SpringCampPlan]
    conversion_count: int
    trait_fix_count: int
    stat_focus_count: int
    maintenance_count: int


def _check_position_conversion(player: Player, role_key: str) -> Optional[tuple[str, str]]:
    """檢查是否需執行春季守位/角色轉換 (コンバート)，回傳 (建議方案, 理由) 或 None。"""
    if _is_pitcher_side(player):
        is_sp = role_key == "SP" or player.pitcher_role == PitcherRole.SP
        # 低體力先發 (Stamina <= D, 即 <= 59) -> 轉任牛棚 RP/CL
        if is_sp and player.stamina <= 59:
            target_role = "RP/CL" if player.velocity >= 150 else "RP"
            return (
                f"SP → {target_role}",
                f"先發體力偏低({format_grade_value(player.stamina)}≤D)，轉任後援發揮球威({player.velocity}km)",
            )
        return None

    avg_con = (player.contact_r + player.contact_l) / 2.0
    bat_index = avg_con * 0.5 + player.power * 0.5
    pos = player.main_position
    main_fld = player.fielding.get(pos, 0)

    if pos == "SS" and bat_index >= 58.0 and main_fld < 55:
        target = "3B/OF" if player.arm >= 55 else "LF/1B"
        return (
            f"SS → {target}",
            f"打擊火力佳(巧{int(round(avg_con))}/長{player.power})但游擊守備偏弱({format_grade_value(main_fld)})",
        )
    if pos == "2B" and bat_index >= 58.0 and main_fld < 52:
        return (
            "2B → 3B/OF",
            f"打擊火力佳(巧{int(round(avg_con))}/長{player.power})但二壘守備偏弱({format_grade_value(main_fld)})",
        )
    if pos == "3B" and bat_index >= 62.0 and main_fld < 48:
        return (
            "3B → 1B/LF",
            f"強打型(巧{int(round(avg_con))}/長{player.power})但三壘守備不足({format_grade_value(main_fld)})",
        )
    if pos == "C" and bat_index >= 62.0 and (main_fld < 48 or player.catcher_lead in ("F", "G")):
        return (
            "C → 1B/OF",
            f"打擊出色(長{player.power})但捕手守備/引導偏弱({format_grade_value(main_fld)}/引導{player.catcher_lead})",
        )
    return None


def generate_spring_camp_plans(
    team_players: list[Player],
    season_year: int = DEFAULT_SEASON_YEAR,
) -> SpringCampReport:
    """為全隊（70人支配下名單）自動產出春季キャンプ育成方針：守位轉換 / 紅特消去 / 天花板強化 / 狀態維持。"""
    plans: list[SpringCampPlan] = []

    for p in team_players:
        age = p.age(season_year)
        role_key = _player_role_key(p)
        true_star, pot_score, _pot_star, headroom = compute_growth_headroom(p, season_year=season_year)
        star = p.sort_star

        fatal_traits = [
            _trait_label(t)
            for t in p.red_traits
            if t in FATAL_RED_TRAIT_KEYS or _trait_label(t) in FATAL_RED_TRAIT_KEYS
        ]
        all_red_labels = [_trait_label(t) for t in p.red_traits]

        conv = _check_position_conversion(p, role_key)
        is_key_1gun = p.is_first_team and (star >= 340 or role_key in ("CL", "SU", "SP"))

        if conv is not None:
            rec, reason = conv
            category = "CONVERSION"
            category_zh = "コンバート (守位轉換)"
            priority = 1 if p.is_first_team or star >= 320 else 2
        elif fatal_traits and (is_key_1gun or p.is_first_team):
            category = "TRAIT_FIX"
            category_zh = "特能習得・赤特消去"
            priority = 1 if (role_key == "CL" or star >= 380) else 2
            rec = f"優先消去紅特: {'/'.join(fatal_traits)}"
            squad_note = "一軍主力/終結者" if (role_key == "CL" or star >= 380) else "一軍輪換"
            reason = f"{squad_note}(★{star}) 帶有致命紅特，優先於春訓消除"
        elif 0 < age <= 24 and headroom >= 80:
            category = "STAT_FOCUS"
            category_zh = "基礎能力強化"
            priority = 2 if pot_score >= 75 else 3
            if _is_pitcher_side(p):
                if p.velocity < 150 or len(p.pitch_slots) < 4:
                    rec = "球速・變化球天花板強化"
                elif role_key == "SP" and p.stamina < 68:
                    rec = "體力・控球天花板強化"
                else:
                    rec = "控球・球威天花板強化"
            else:
                avg_c = (p.contact_r + p.contact_l) / 2.0
                if p.power < 68 or avg_c < 65:
                    rec = "長打・巧打天花板強化"
                else:
                    rec = "守備・走力天花板強化"
            reason = f"{age}歲高潛力({format_grade_value(pot_score)})，成長空間 +{headroom}★ (≥80)"
        elif all_red_labels:
            category = "TRAIT_FIX"
            category_zh = "特能習得・赤特消去"
            priority = 3
            rec = f"消去紅特: {'/'.join(all_red_labels)}"
            reason = f"趁春訓消除負面特能 ({'/'.join(all_red_labels)})"
        else:
            category = "MAINTENANCE"
            category_zh = "狀態維持 / 實戰調整"
            priority = 4
            if age >= 32:
                rec = "體能維持與防傷調整"
                reason = f"{age}歲資深戰力，避免過度操練以維持一軍出賽"
            elif _is_pitcher_side(p):
                rec = "青特習得 / 球種微調"
                reason = f"能力趨近上限(★{star})，補強實戰特能與控球穩定度"
            else:
                rec = "青特習得 / 實戰打擊微調"
                reason = f"能力趨近上限(★{star})，補強得點圈與選球實戰特能"

        plans.append(
            SpringCampPlan(
                player=p,
                role_key=role_key,
                age=age,
                star=star,
                potential_score=pot_score,
                growth_headroom=headroom,
                category=category,
                category_zh=category_zh,
                priority=priority,
                recommendation=rec,
                reason=reason,
            )
        )

    plans.sort(key=lambda pl: (pl.priority, -pl.growth_headroom if pl.category == "STAT_FOCUS" else -pl.star, pl.age))
    return SpringCampReport(
        plans=plans,
        conversion_count=sum(1 for pl in plans if pl.category == "CONVERSION"),
        trait_fix_count=sum(1 for pl in plans if pl.category == "TRAIT_FIX"),
        stat_focus_count=sum(1 for pl in plans if pl.category == "STAT_FOCUS"),
        maintenance_count=sum(1 for pl in plans if pl.category == "MAINTENANCE"),
    )
