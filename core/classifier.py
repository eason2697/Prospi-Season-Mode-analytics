"""球員分類引擎：區分投手 / 野手 / 二刀流與先發 / 中繼 / 終結角色。"""

from __future__ import annotations

from core.constants import BATTER_PLAYER_TYPES, PITCHER_PLAYER_TYPES
from core.models import PitcherRole, Player, PlayerCategory


def has_pitching_capability(player: Player) -> bool:
    """判斷是否具備投球能力（不以 outs > 0 誤判客串野手）。"""
    if player.main_position == "P":
        return True
    if (
        player.velocity >= 135
        and player.stamina >= 30
        and len(player.pitch_slots) >= 2
    ):
        return True
    return False


def has_batting_capability(player: Player) -> bool:
    """判斷是否具備打擊能力。"""
    if player.main_position != "P":
        return True
    avg_contact = (player.contact_r + player.contact_l) / 2.0
    if player.power >= 55 or avg_contact >= 45.0:
        return True
    return False


_APT_ROLE_PTS: dict[str, float] = {"◎": 30.0, "○": 18.0, "△": 6.0, "-": 0.0}


def compute_pitcher_role_scores(player: Player) -> tuple[float, float]:
    """綜合適性、體力與回復力計算投手的 (先發傾向分, 後援傾向分)。

    - 高體力額外拉高先發傾向並抑制後援傾向。
    - 高回復力額外拉高後援傾向並抑制先發傾向。
    """
    apt = player.pitcher_aptitude or {}
    sp_apt = _APT_ROLE_PTS.get(apt.get("SP", "-"), 0.0)
    rp_apt = max(
        _APT_ROLE_PTS.get(apt.get("MR", "-"), 0.0),
        _APT_ROLE_PTS.get(apt.get("CL", "-"), 0.0),
    )
    sta = float(player.stamina)
    rec = float(player.recovery)
    sp_score = sp_apt + sta * 1.15 - max(0.0, rec - 58.0) * 0.65
    rp_score = rp_apt + rec * 1.15 - max(0.0, sta - 62.0) * 0.70
    return sp_score, rp_score


def classify_pitcher_role(player: Player) -> PitcherRole:
    """判斷投手定位：SP / CL / RP（兼顧實戰出賽、適性、高體力偏先發、高回復力偏後援）。"""
    stats = player.pitcher_stats
    if stats.games >= 5 and (stats.games_started / stats.games) >= 0.5:
        return PitcherRole.SP
    if stats.saves >= 5:
        return PitcherRole.CL

    apt = player.pitcher_aptitude or {}
    has_apt_or_rec = bool(apt) or player.recovery > 0
    if has_apt_or_rec:
        sp_score, rp_score = compute_pitcher_role_scores(player)
        # 高回復力且回復力明顯高於體力 -> 偏向後援（CL/RP）
        if player.recovery >= 62 and rp_score > sp_score and player.stamina < 68:
            if apt.get("CL") == "◎" or (player.velocity >= 152 and player.avg_control >= 48.0):
                return PitcherRole.CL
            return PitcherRole.RP
        # 高體力或先發傾向明確勝出 -> 歸類先發
        if (player.stamina >= 60 and sp_score >= rp_score - 4.0) or (
            player.stamina >= 54 and sp_score >= rp_score + 6.0
        ):
            return PitcherRole.SP
        if rp_score > sp_score:
            if apt.get("CL") == "◎" or (player.velocity >= 152 and player.avg_control >= 48.0):
                return PitcherRole.CL
            return PitcherRole.RP

    if player.stamina >= 58:
        return PitcherRole.SP
    if player.velocity >= 152 and player.avg_control >= 48.0:
        return PitcherRole.CL
    return PitcherRole.RP


def classify_player_type(player: Player) -> str:
    """判定球員類型（選手タイプ）。

    若已從記憶體讀取 player_type_id，優先查表映射；
    否則依投手或野手能力分布推斷對應的遊戲球員類型。
    """
    is_pitcher_primary = (
        player.category == PlayerCategory.PITCHER
        or (player.category == PlayerCategory.TWO_WAY and player.main_position == "P")
    )

    if player.player_type_id is not None:
        table = PITCHER_PLAYER_TYPES if is_pitcher_primary else BATTER_PLAYER_TYPES
        if player.player_type_id in table:
            return table[player.player_type_id]

    if is_pitcher_primary:
        vel = player.velocity
        sta = player.stamina
        ctl = player.avg_control
        num_pitches = len(player.pitch_slots)

        if vel >= 154 and ctl < 68:
            return PITCHER_PLAYER_TYPES[1]  # 速球派
        if vel >= 152 and sta >= 62 and ctl >= 62:
            return PITCHER_PLAYER_TYPES[0]  # 本格派
        if sta >= 75 and vel < 150:
            return PITCHER_PLAYER_TYPES[5]  # 耐力型
        if vel < 146 and (num_pitches >= 4 or ctl >= 65):
            return PITCHER_PLAYER_TYPES[3]  # 軟投派
        if ctl >= 65 or num_pitches >= 4:
            return PITCHER_PLAYER_TYPES[2]  # 技巧派
        if vel >= 149:
            return PITCHER_PLAYER_TYPES[0]  # 本格派
        return PITCHER_PLAYER_TYPES[2]  # 技巧派

    # 野手類型推斷
    avg_con = (player.contact_r + player.contact_l) / 2.0
    pwr = float(player.power)
    spd = float(player.speed)
    best_field = float(max(player.fielding.values(), default=40))
    def_score = (best_field + player.arm + player.throwing + player.catching) / 4.0

    if avg_con >= 70 and pwr >= 70 and spd >= 70 and def_score >= 65:
        return BATTER_PLAYER_TYPES[5]  # 全能型
    if avg_con >= 70 and pwr >= 70:
        return BATTER_PLAYER_TYPES[6]  # 打擊型
    if pwr >= avg_con + 10 and pwr >= 65:
        return BATTER_PLAYER_TYPES[2]  # 重砲型
    if spd >= max(avg_con, pwr) + 8 and spd >= 65:
        return BATTER_PLAYER_TYPES[3]  # 俊足型
    if def_score >= max(avg_con, pwr) + 8 and def_score >= 60:
        return BATTER_PLAYER_TYPES[4]  # 守備型
    if avg_con >= pwr + 8 and avg_con >= 60:
        return BATTER_PLAYER_TYPES[1]  # 巧打型
    return BATTER_PLAYER_TYPES[0]  # 平衡型


def compute_pitcher_aptitude(player: Player) -> dict[str, str]:
    """計算投手在先發(SP) / 中繼(MR) / 抑え(CL) 的適性 (◎ / ○ / △ / -)。

    若 player.pitcher_aptitude 已有預填值（如未來由記憶體直接讀取），則保留不覆寫。
    """
    existing = player.pitcher_aptitude
    if existing and all(k in existing for k in ("SP", "MR", "CL")):
        return existing

    stats = player.pitcher_stats
    sta = player.stamina
    vel = player.velocity
    ctl = player.avg_control
    gs_ratio = (stats.games_started / stats.games) if stats.games > 0 else 0.0

    # SP 適性
    if sta >= 62 or (stats.games_started >= 5 and gs_ratio >= 0.5):
        sp_apt = "◎"
    elif sta >= 50 or stats.games_started >= 2:
        sp_apt = "○"
    elif sta >= 42:
        sp_apt = "△"
    else:
        sp_apt = "-"

    # MR (中繼/布局) 適性
    if (stats.games >= 5 and gs_ratio < 0.3) or stats.holds >= 3 or sta < 58:
        mr_apt = "◎"
    elif sta < 70 or stats.games > stats.games_started:
        mr_apt = "○"
    else:
        mr_apt = "△"

    # CL (終結者) 適性
    if stats.saves >= 5 or (sta < 55 and vel >= 152 and ctl >= 48.0):
        cl_apt = "◎"
    elif stats.saves >= 1 or (sta < 60 and vel >= 148 and ctl >= 44.0):
        cl_apt = "○"
    elif sta < 62 and vel >= 145:
        cl_apt = "△"
    else:
        cl_apt = "-"

    return {
        "SP": existing.get("SP", sp_apt),
        "MR": existing.get("MR", mr_apt),
        "CL": existing.get("CL", cl_apt),
    }


def resolve_pitcher_assigned_role(player: Player) -> str:
    """判定投手在一軍名單上的實際定位槽位 (SP / RP / SU / CL)。

    優先順序：
    1. 明確指派的 player.assigned_role（未來對應記憶體輪值槽位）
    2. 實戰出賽定位（救援數 -> CL、中繼點 -> SU、先發場次 -> SP、後援登板 -> RP）
    3. 角色分類後備 (player.pitcher_role)
    """
    if player.assigned_role in ("SP", "RP", "SU", "CL"):
        return player.assigned_role

    stats = player.pitcher_stats
    if stats.games > 0:
        if stats.saves >= 5 or (stats.saves >= 2 and stats.saves > stats.holds):
            return "CL"
        if stats.games_started >= 1 and (stats.games_started / stats.games) >= 0.4:
            return "SP"
        if stats.holds >= 5 or (stats.holds >= 2 and stats.saves == 0):
            return "SU"
        return "RP"

    if player.pitcher_role in (PitcherRole.SP, PitcherRole.RP, PitcherRole.SU, PitcherRole.CL):
        return player.pitcher_role.value
    return "RP"


def classify_player(player: Player) -> tuple[PlayerCategory, PitcherRole]:
    """分類球員並寫回 category / pitcher_role / pitcher_aptitude / player_type。"""
    can_pitch = has_pitching_capability(player)
    can_bat = has_batting_capability(player)

    if can_pitch and can_bat:
        category = PlayerCategory.TWO_WAY
    elif can_pitch:
        category = PlayerCategory.PITCHER
    elif can_bat:
        category = PlayerCategory.BATTER
    else:
        category = PlayerCategory.PITCHER if player.main_position == "P" else PlayerCategory.BATTER

    if category in (PlayerCategory.PITCHER, PlayerCategory.TWO_WAY):
        role = classify_pitcher_role(player)
        player.pitcher_aptitude = compute_pitcher_aptitude(player)
    else:
        role = PitcherRole.NONE

    player.category = category
    player.pitcher_role = role
    player.player_type = classify_player_type(player)
    return category, role


def format_pitcher_category_zh(player: Player) -> str:
    """投手表格分類顯示文字。"""
    role_map = {
        PitcherRole.SP: "先發",
        PitcherRole.RP: "中繼",
        PitcherRole.SU: "布局",
        PitcherRole.CL: "終結",
        PitcherRole.NONE: "-",
    }
    role_label = role_map.get(player.pitcher_role, "-")
    if player.category == PlayerCategory.TWO_WAY:
        return f"二刀流/{role_label}"
    return role_label


def format_batter_position_zh(player: Player) -> str:
    """野手表格守位顯示文字（含二刀流標記）。"""
    if player.category == PlayerCategory.TWO_WAY:
        return f"{player.main_position}(二刀流)"
    return player.main_position
