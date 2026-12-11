"""進階棒球數據 (Sabermetrics) 計算引擎。"""

from __future__ import annotations

from typing import Optional

from core.constants import (
    ABIL_BYTES,
    BALL_DIR_RANGES,
    FIELDING_POSITIONS,
    FIP_CONSTANT,
    GS_GRADES,
    PITCH_EMPTY_ID,
    PITCH_SLOT_COUNT,
)
from core.models import (
    BatterMetrics,
    BatterStats,
    LeagueContext,
    PitcherMetrics,
    PitcherStats,
    Player,
    PlayerCategory,
)


def _safe_div(num: float, den: float) -> Optional[float]:
    if den <= 0:
        return None
    return num / den


def compute_league_context(
    players: list[Player],
    fip_constant: float = FIP_CONSTANT,
) -> LeagueContext:
    """以全聯盟球員累加總和計算當季聯盟基準線。"""
    # 投手池（所有 outs > 0 球員累加）
    p_outs = 0
    p_er = 0
    p_hr = 0
    p_bb = 0
    p_hbp = 0
    p_so = 0
    p_hits = 0

    # 野手池（所有 pa > 0 且 category 為 BATTER / TWO_WAY 的球員累加）
    b_pa = 0
    b_ab = 0
    b_hits = 0
    b_bb = 0
    b_hbp = 0
    b_sf = 0
    b_1b = 0
    b_2b = 0
    b_3b = 0
    b_hr = 0
    b_tb = 0

    for player in players:
        ps = player.pitcher_stats
        if ps.outs > 0:
            p_outs += ps.outs
            p_er += ps.er
            p_hr += ps.hr
            p_bb += ps.bb
            p_hbp += ps.hbp
            p_so += ps.so
            p_hits += ps.hits

        if player.category in (PlayerCategory.BATTER, PlayerCategory.TWO_WAY):
            bs = player.batter_stats
            if bs.pa > 0:
                b_pa += bs.pa
                b_ab += bs.ab
                b_hits += bs.hits
                b_bb += bs.bb
                b_hbp += bs.hbp
                b_sf += bs.sf
                b_1b += bs.singles
                b_2b += bs.doubles
                b_3b += bs.triples
                b_hr += bs.hr
                b_tb += bs.total_bases

    sum_ip = p_outs / 3.0
    era = _safe_div(p_er * 9.0, sum_ip)
    fip_core = _safe_div(13 * p_hr + 3 * (p_bb + p_hbp) - 2 * p_so, sum_ip)
    fip = (fip_core + fip_constant) if fip_core is not None else None
    whip = _safe_div(p_bb + p_hits, sum_ip)

    avg = _safe_div(b_hits, b_ab)
    obp_den = b_ab + b_bb + b_hbp + b_sf
    obp = _safe_div(b_hits + b_bb + b_hbp, obp_den)
    slg = _safe_div(b_tb, b_ab)
    ops = (obp + slg) if (obp is not None and slg is not None) else None
    woba_num = (
        0.69 * b_bb
        + 0.72 * b_hbp
        + 0.89 * b_1b
        + 1.27 * b_2b
        + 1.62 * b_3b
        + 2.10 * b_hr
    )
    woba_den = b_ab + b_bb + b_hbp + b_sf
    woba = _safe_div(woba_num, woba_den)

    return LeagueContext(
        era=era,
        fip=fip,
        whip=whip,
        avg=avg,
        obp=obp,
        slg=slg,
        ops=ops,
        woba=woba,
    )


def compute_pitcher_split_tags(
    stats: PitcherStats,
    era_minus_fip: Optional[float] = None,
    babip: Optional[float] = None,
) -> list[str]:
    """依據分項、盜壘與運氣數據產生投手標籤。"""
    tags: list[str] = []
    overall_avg = _safe_div(stats.hits, stats.total_ab)
    vs_r_avg = _safe_div(stats.vs_r_h, stats.vs_r_ab)
    vs_l_avg = _safe_div(stats.vs_l_h, stats.vs_l_ab)
    risp_avg = _safe_div(stats.risp_h, stats.risp_ab)

    # 抗壓：得點圈被打擊率明顯低於整體或 <= .200
    if stats.risp_ab >= 10 and risp_avg is not None:
        if risp_avg <= 0.200 or (overall_avg is not None and risp_avg <= overall_avg - 0.030):
            tags.append("抗壓")

    # 怕左打：對左打被打擊率顯著偏高
    if stats.vs_l_ab >= 10 and vs_l_avg is not None:
        if vs_l_avg >= 0.300 or (
            stats.vs_r_ab >= 10 and vs_r_avg is not None and (vs_l_avg - vs_r_avg) >= 0.050
        ):
            tags.append("怕左打")

    # 對右專武：對右打壓制力強
    if stats.vs_r_ab >= 10 and vs_r_avg is not None and vs_r_avg <= 0.210:
        tags.append("對右專武")

    # 防盜弱：被盜壘成功率 >= 75%
    if stats.sb_att >= 5 and (stats.sb_allowed / stats.sb_att) >= 0.75:
        tags.append("防盜弱")

    # 運氣判定（需達 10 局即 outs >= 30 才標註，防小樣本雜訊）
    if stats.outs >= 30:
        if (era_minus_fip is not None and era_minus_fip >= 0.80) or (
            babip is not None and babip >= 0.335
        ):
            tags.append("運氣差")
        if era_minus_fip is not None and (-era_minus_fip) >= 0.80:
            tags.append("帳面偏運")

    return tags


def compute_pitcher_metrics(
    stats: PitcherStats,
    fip_constant: float = FIP_CONSTANT,
) -> PitcherMetrics:
    """計算投手進階數據。"""
    ip = stats.ip
    era = _safe_div(stats.er * 9.0, ip)
    fip_core = _safe_div(13 * stats.hr + 3 * (stats.bb + stats.hbp) - 2 * stats.so, ip)
    fip = (fip_core + fip_constant) if fip_core is not None else None
    era_minus_fip = (era - fip) if (era is not None and fip is not None) else None
    whip = _safe_div(stats.bb + stats.hits, ip)
    k_per_9 = _safe_div(stats.so * 9.0, ip)
    bb_per_9 = _safe_div(stats.bb * 9.0, ip)
    k_bb = _safe_div(stats.so, stats.bb)
    k_bb_pct = _safe_div((stats.so - stats.bb) * 100.0, stats.bf)

    bip_den = stats.total_ab - stats.so - stats.hr
    babip = _safe_div(max(0, stats.hits - stats.hr), bip_den)
    qs_pct = _safe_div(stats.qs * 100.0, stats.games_started)

    return PitcherMetrics(
        ip=ip,
        ip_display=stats.ip_display,
        era=era,
        fip=fip,
        whip=whip,
        k_per_9=k_per_9,
        bb_per_9=bb_per_9,
        k_bb=k_bb,
        k_bb_pct=k_bb_pct,
        babip=babip,
        qs_pct=qs_pct,
        split_tags=compute_pitcher_split_tags(
            stats,
            era_minus_fip=era_minus_fip,
            babip=babip,
        ),
        era_minus_fip=era_minus_fip,
    )


def compute_batter_metrics(
    stats: BatterStats,
    league_woba: Optional[float] = None,
) -> BatterMetrics:
    """計算野手進階數據。"""
    pa = stats.pa
    ab = stats.ab
    avg = _safe_div(stats.hits, ab)
    obp_den = ab + stats.bb + stats.hbp + stats.sf
    obp = _safe_div(stats.hits + stats.bb + stats.hbp, obp_den)
    slg = _safe_div(stats.total_bases, ab)
    ops = (obp + slg) if (obp is not None and slg is not None) else None
    iso = (slg - avg) if (slg is not None and avg is not None) else None
    bb_pct = _safe_div(stats.bb * 100.0, pa)
    k_pct = _safe_div(stats.so * 100.0, pa)

    bip_den = ab - stats.so - stats.hr
    babip = _safe_div(max(0, stats.hits - stats.hr), bip_den)

    woba_num = (
        0.69 * stats.bb
        + 0.72 * stats.hbp
        + 0.89 * stats.singles
        + 1.27 * stats.doubles
        + 1.62 * stats.triples
        + 2.10 * stats.hr
    )
    woba_den = ab + stats.bb + stats.hbp + stats.sf
    woba = _safe_div(woba_num, woba_den)

    wrc_plus = (
        (woba / league_woba) * 100.0
        if (woba is not None and league_woba is not None and league_woba > 0)
        else None
    )

    tags: list[str] = []
    if stats.pa >= 50 and babip is not None and babip <= 0.245:
        tags.append("衰運")

    return BatterMetrics(
        pa=pa,
        ab=ab,
        avg=avg,
        obp=obp,
        slg=slg,
        ops=ops,
        iso=iso,
        bb_pct=bb_pct,
        k_pct=k_pct,
        babip=babip,
        woba=woba,
        wrc_plus=wrc_plus,
        tags=tags,
    )


# =====================================================================
# 2026 版原生總評計算器 (移植自 prospi-pedit player.rs Player::overall)
# =====================================================================

_POS_TO_CODE: dict[str, int] = {
    "P": 0,
    "C": 1,
    "1B": 2,
    "2B": 3,
    "3B": 4,
    "SS": 5,
    "LF": 6,
    "CF": 7,
    "RF": 8,
}

_PITCH_POWER_RATING: tuple[int, ...] = (0, 1, 3, 6, 15, 30, 60, 90)
_PITCH_MOVE_BONUS: tuple[int, ...] = (0, 1, 3, 5, 12, 18, 25, 32)
_PITCH_CONTROL_BONUS: tuple[int, ...] = (0, 1, 2, 4, 6, 9, 12, 18)
_CATCHER_CALL_BONUS: tuple[int, ...] = (0, 1, 3, 5, 8, 12, 17, 23)

_COMMON_SPECIALS: tuple[int, ...] = (0x00, 0x01, 0x02, 0x3D)
_FIELDER_SPECIALS: tuple[int, ...] = (
    0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E,
    0x0F, 0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x34, 0x35,
    0x36, 0x37, 0x38, 0x39, 0x3A, 0x3C, 0x3E, 0x3F, 0x40,
)
_PITCHER_SPECIALS: tuple[int, ...] = (
    0x19, 0x1A, 0x1B, 0x1C, 0x1D, 0x1E, 0x1F, 0x20, 0x21, 0x22, 0x23, 0x24,
    0x25, 0x26, 0x27, 0x28, 0x29, 0x2A, 0x2B, 0x2C, 0x2D, 0x2E, 0x2F, 0x30,
    0x31, 0x32, 0x33, 0x3B,
)

# 離線無 raw_abil 時的特能名稱 -> (所屬類別: 'common'|'fielder'|'pitcher', 總評加減分)
_OFFLINE_BLUE_TRAIT_BONUS: dict[str, tuple[str, int]] = {
    # 等級型 (bit3 == 1)
    "巧打型打者": ("fielder", 12),
    "壞球追擊": ("fielder", 5),
    "高速擊球": ("fielder", 15),
    "機會創造者": ("fielder", 6),
    "界外球纏鬥": ("fielder", 3),
    "代打": ("fielder", 6),
    "逆境": ("fielder", 6),
    "觸身球": ("fielder", 2),
    "出人意料": ("fielder", 6),
    "安打高手": ("fielder", 6),
    "滿壘男": ("fielder", 3),
    # 變體型
    "致勝一擊": ("fielder", 6),
    "全力的致勝一擊": ("fielder", 12),
    "對變化球○": ("fielder", 6),
    "對直球○": ("fielder", 6),
    "存在感": ("fielder", 10),
    "威壓感[野手]": ("fielder", 25),
    "廣角打法": ("fielder", 25),
    "拉打型打者": ("fielder", 10),
    "纏鬥": ("fielder", 6),
    "連續開轟": ("fielder", 6),
    "再來一發": ("fielder", 12),
    "擊球反應○": ("pitcher", 7),
    "短打衝刺○": ("common", 2),
    "雷射肩": ("fielder", 6),
    "高速雷射肩": ("fielder", 12),
    "拉鋸戰": ("pitcher", 6),
    "飛球型投手": ("pitcher", 2),
    "滾地球型投手": ("pitcher", 2),
    "援護○": ("pitcher", 12),
    "威壓感[投手]": ("pitcher", 25),
    "牽制○": ("pitcher", 2),
    "牽制◎": ("pitcher", 5),
    "逃遁球": ("pitcher", 6),
    "出手": ("pitcher", 15),
    "狂野球": ("pitcher", 5),
    "對跑者○": ("pitcher", 6),
    "球速穩定○": ("pitcher", 6),
    "內野安打○": ("fielder", 6),
    "午場比賽": ("common", 2),
    "晚場比賽": ("common", 2),
    "推打": ("fielder", 3),
    "再見英雄": ("fielder", 3),
    "第一球": ("fielder", 6),
    "死守本壘": ("fielder", 2),
    "守備職人": ("fielder", 12),
    "奪三振": ("pitcher", 12),
    "變換檔位": ("pitcher", 12),
    "攻擊內角": ("pitcher", 6),
    "緊急登板○": ("pitcher", 6),
    "漸入佳境": ("pitcher", 3),
    "藏球": ("pitcher", 12),
    "力量分配": ("pitcher", 2),
    "頭部滑壘": ("fielder", 2),
    "神之手": ("fielder", 6),
    "盜壘頭部滑壘": ("fielder", 2),
    "衝回本壘": ("fielder", 2),
    "大場面": ("common", 2),
    "哥吉拉": ("fielder", 0),  # 2026 實機跳表 0x40 貢獻為 0
}

_OFFLINE_GRADED_TRAIT_BASE: dict[str, tuple[str, int]] = {
    "短打": ("fielder", 25),
    "得分機會": ("fielder", 30),
    "犀利度": ("pitcher", 50),
    "尾勁": ("pitcher", 50),
    "對危機": ("pitcher", 30),
    "快速投球": ("pitcher", 15),
    "抗壓性": ("pitcher", 25),
    "對左打者": ("pitcher", 25),
    "跑壘": ("fielder", 25),
    "盜壘": ("fielder", 30),
    "抗傷能力": ("common", 15),
}

_OFFLINE_RED_TRAIT_PENALTY: dict[str, tuple[str, int]] = {
    "strikeout": ("fielder", -7),
    "hit_react_down": ("pitcher", -7),
    "bunt_dash_down": ("common", -2),
    "close_game_down": ("pitcher", -6),
    "bad_luck": ("pitcher", -12),
    "hr_prone": ("pitcher", -7),
    "nervous": ("pitcher", -6),
    "vs_runner_down": ("pitcher", -6),
    "walks": ("pitcher", -6),
    "shoot_spin": ("pitcher", -6),
    "slow_starter": ("pitcher", -6),
    "vel_unstable": ("pitcher", -6),
    "choke_near_win": ("pitcher", -10),
    "infield_hit_down": ("fielder", -6),
}


def _trunc_div(a: int, b: int) -> int:
    """Rust 語意整數除法（負數向零截斷，避免 Python // 向下取整誤差）。"""
    return int(a / b)


def _ball_dir(pitch_id: int) -> Optional[int]:
    for lo, hi, direction in BALL_DIR_RANGES:
        if lo <= pitch_id <= hi:
            return direction
    return None


def _overall_stat_rating(v: int) -> int:
    if v > 89:
        return _trunc_div((v - 90) * 20, 10) + 101
    if v > 79:
        return _trunc_div((v - 80) * 18, 10) + 83
    if v > 69:
        return _trunc_div((v - 70) * 16, 10) + 67
    if v > 59:
        return _trunc_div((v - 60) * 14, 10) + 53
    if v > 49:
        return _trunc_div((v - 50) * 12, 10) + 41
    if v > 39:
        return _trunc_div((v - 40) * 11, 10) + 30
    if v > 19:
        return v - 10
    return _trunc_div(v, 2)


def _overall_speed_rating(v: int) -> int:
    if v > 169:
        return _trunc_div((v - 170) * 24, 5) + 151
    if v > 164:
        return _trunc_div((v - 165) * 22, 5) + 129
    if v > 159:
        return _trunc_div((v - 160) * 20, 5) + 109
    if v > 154:
        return _trunc_div((v - 155) * 18, 5) + 91
    if v > 149:
        return _trunc_div((v - 150) * 16, 5) + 75
    if v > 144:
        return _trunc_div((v - 145) * 15, 5) + 60
    if v > 139:
        return _trunc_div((v - 140) * 14, 5) + 46
    if v > 134:
        return _trunc_div((v - 135) * 13, 5) + 33
    if v > 129:
        return _trunc_div((v - 130) * 12, 5) + 21
    if v > 124:
        return _trunc_div((v - 125) * 11, 5) + 10
    return max(0, v * 2 - 240)


def _overall_trait_rating(v: int) -> int:
    if v in (1, 2):
        return 1
    if 3 <= v <= 6:
        return 2
    if v == 7:
        return 4
    return 0


def _signed_bits(v: int, shift: int, bits: int) -> int:
    mask = (1 << bits) - 1
    x = (v >> shift) & mask
    sign = 1 << (bits - 1)
    return x - (1 << bits) if (x & sign) != 0 else x


def _special_value(a: bytes, sid: int) -> int:
    if sid == 0x00:
        return (a[0x0D] >> 6) & 1
    if sid == 0x01:
        return _signed_bits(a[0x0B], 4, 2)
    if sid == 0x02:
        return _signed_bits(a[0x05], 0, 3)
    if sid == 0x03:
        return (a[0] >> 3) & 1
    if sid == 0x04:
        return a[0] >> 7
    if sid == 0x05:
        return (a[5] >> 4) & 3
    if sid == 0x06:
        return (a[1] >> 3) & 1
    if sid == 0x07:
        return _signed_bits(a[0], 0, 3)
    if sid == 0x08:
        return _signed_bits(a[0], 4, 3)
    if sid == 0x09:
        return a[1] >> 7
    if sid == 0x0A:
        return (a[2] >> 3) & 1
    if sid == 0x0B:
        return a[2] >> 7
    if sid == 0x0C:
        return (a[3] >> 3) & 1
    if sid == 0x0D:
        return _signed_bits(a[5], 6, 2)
    if sid == 0x0E:
        return a[3] >> 7
    if sid == 0x0F:
        return a[6] & 3
    if sid == 0x10:
        return (a[4] >> 3) & 1
    if sid == 0x11:
        return a[4] >> 7
    if sid == 0x12:
        return _signed_bits(a[6], 2, 2)
    if sid == 0x13:
        return (a[5] >> 3) & 1
    if sid == 0x14:
        return (a[0x0B] >> 6) & 1
    if sid == 0x15:
        return _signed_bits(a[6], 4, 2)
    if sid == 0x16:
        return a[0x0B] >> 7
    if sid == 0x17:
        return a[0x0C] & 1
    if sid == 0x18:
        return a[6] >> 6
    if sid == 0x19:
        return _signed_bits(a[7], 6, 2)
    if sid == 0x1A:
        return (a[0x0C] >> 3) & 1
    if sid == 0x1B:
        return _signed_bits(a[8], 0, 2)
    if sid == 0x1C:
        return _signed_bits(a[8], 2, 2)
    if sid == 0x1D:
        return (a[0x0C] >> 4) & 1
    if sid == 0x1E:
        return (a[8] >> 4) & 3
    if sid == 0x1F:
        return (a[0x0C] >> 5) & 1
    if sid == 0x20:
        return a[8] >> 6
    if sid == 0x21:
        return _signed_bits(a[1], 0, 3)
    if sid == 0x22:
        return _signed_bits(a[9], 0, 2)
    if sid == 0x23:
        return _signed_bits(a[1], 4, 3)
    if sid == 0x24:
        return _signed_bits(a[9], 2, 2)
    if sid == 0x25:
        return _signed_bits(a[2], 0, 3)
    if sid == 0x26:
        return _signed_bits(a[2], 4, 3)
    if sid == 0x27:
        return _signed_bits(a[9], 4, 2)
    if sid == 0x28:
        return _signed_bits(a[9], 6, 2)
    if sid == 0x29:
        return (a[0x0C] >> 6) & 1
    if sid == 0x2A:
        return _signed_bits(a[10], 0, 2)
    if sid == 0x2B:
        return a[0x0C] >> 7
    if sid == 0x2C:
        return _signed_bits(a[10], 2, 2)
    if sid == 0x2D:
        return _signed_bits(a[10], 4, 2)
    if sid == 0x2E:
        return _signed_bits(a[10], 6, 2)
    if sid == 0x2F:
        return _signed_bits(a[0x0B], 0, 2)
    if sid == 0x30:
        return a[0x0D] & 1
    if sid == 0x31:
        return (a[0x0D] >> 1) & 1
    if sid == 0x32:
        return _signed_bits(a[3], 0, 3)
    if sid == 0x33:
        return _signed_bits(a[3], 4, 3)
    if sid == 0x34:
        return (a[0x0D] >> 2) & 1
    if sid == 0x35:
        return (a[0x0D] >> 3) & 1
    if sid == 0x36:
        return _signed_bits(a[0x0B], 2, 2)
    if sid == 0x37:
        return _signed_bits(a[4], 0, 3)
    if sid == 0x38:
        return _signed_bits(a[4], 4, 3)
    if sid == 0x39:
        return (a[0x0D] >> 4) & 1
    if sid == 0x3A:
        return (a[0x0D] >> 5) & 1
    if sid == 0x3B:
        return _signed_bits(a[7], 0, 2)
    if sid == 0x3C:
        return (a[0x0C] >> 1) & 1
    if sid == 0x3D:
        return _signed_bits(a[7], 2, 2)
    if sid == 0x3E:
        return (a[7] >> 4) & 3
    if sid == 0x3F:
        return (a[0x0C] >> 2) & 1
    # 2026 實機跳表 0x1461980e8[0x40] 直接回傳 0（哥吉拉不計入總評）
    return 0


def _special_raw(sid: int, v: int) -> int:
    if v == 0:
        return 0
    if sid in (0x00, 0x01, 0x0E, 0x1B, 0x31, 0x34, 0x39, 0x3A, 0x3C):
        return 10
    if sid in (0x02, 0x26):
        return v * 15
    if sid in (0x03, 0x1A, 0x1D, 0x21, 0x23, 0x30, 0x3F):
        return 50
    if sid == 0x04:
        return 20
    if sid == 0x05:
        return 25 if v == 1 else 50 if v == 2 else 0
    if sid in (0x06, 0x40):
        return 60
    if sid in (0x07, 0x18, 0x28, 0x2E, 0x32, 0x33, 0x36, 0x37, 0x3E):
        return v * 25
    if sid in (0x08, 0x25, 0x38, 0x3B):
        return v * 30
    if sid in (0x09, 0x0B, 0x0C, 0x0D, 0x10, 0x11, 0x17, 0x1F, 0x29, 0x35):
        return 25
    if sid in (0x0A, 0x13, 0x14, 0x16, 0x2B):
        return 15
    if sid in (0x0F, 0x1E):
        return 40 if v == 1 else 100 if v == 2 else 0
    if sid == 0x12:
        return 40 if v == -1 else 100 if v == 1 else 0
    if sid in (0x15, 0x22):
        return -30 if v == -1 else 25 if v == 1 else 0
    if sid in (0x19, 0x24, 0x2A, 0x2C, 0x2D):
        return -25
    if sid == 0x1C:
        return v * 50
    if sid in (0x20, 0x3D):
        return v * 10
    if sid == 0x27:
        return 20 if v == -1 else 60 if v == 1 else 0
    if sid == 0x2F:
        return -40
    return 0


def _special_quarter(sid: int, a: bytes) -> int:
    v = _special_value(a, sid)
    if v == 0:
        return 0
    raw_val = _special_raw(sid, v)
    q = _trunc_div(raw_val, 4)
    if q == 0:
        return 1 if raw_val >= 0 else -1
    return q


def _offline_trait_deltas(player: Player) -> tuple[int, int, int]:
    """無 raw_abil 時依 player.blue_traits / red_traits 推算 (common, fielder, pitcher) 特能加減分。"""
    deltas = {"common": 0, "fielder": 0, "pitcher": 0}
    grade_mult = {"C": 1, "B": 2, "A": 3}

    for trait in player.blue_traits:
        if trait in _OFFLINE_BLUE_TRAIT_BONUS:
            bucket, pts = _OFFLINE_BLUE_TRAIT_BONUS[trait]
            deltas[bucket] += pts
            continue
        matched_graded = False
        if len(trait) >= 2 and trait[-1] in grade_mult:
            base_name = trait[:-1]
            if base_name in _OFFLINE_GRADED_TRAIT_BASE:
                bucket, unit_raw = _OFFLINE_GRADED_TRAIT_BASE[base_name]
                deltas[bucket] += _trunc_div(unit_raw * grade_mult[trait[-1]], 4)
                matched_graded = True
        elif trait in _OFFLINE_GRADED_TRAIT_BASE:
            bucket, unit_raw = _OFFLINE_GRADED_TRAIT_BASE[trait]
            deltas[bucket] += _trunc_div(unit_raw, 4)
            matched_graded = True
        if not matched_graded:
            bucket = "pitcher" if player.main_position == "P" else "fielder"
            deltas[bucket] += 6

    neg_grade_mult = {"E": -1, "F": -2, "G": -3}
    for key in player.red_traits:
        if key in _OFFLINE_RED_TRAIT_PENALTY:
            bucket, pts = _OFFLINE_RED_TRAIT_PENALTY[key]
            deltas[bucket] += pts
        elif len(key) >= 2 and key[-1] in neg_grade_mult and key[:-1] in _OFFLINE_GRADED_TRAIT_BASE:
            bucket, unit_raw = _OFFLINE_GRADED_TRAIT_BASE[key[:-1]]
            deltas[bucket] += _trunc_div(unit_raw * neg_grade_mult[key[-1]], 4)
        else:
            bucket = "pitcher" if player.main_position == "P" else "fielder"
            deltas[bucket] -= 6

    return deltas["common"], deltas["fielder"], deltas["pitcher"]


def compute_player_overall(
    player: Player,
    raw_abil: Optional[bytes] = None,
    *,
    pitch_traits: Optional[tuple[int, int, int]] = None,
    pitcher_defense: Optional[int] = None,
    batting_style: Optional[int] = None,
) -> int:
    """依《職棒野球魂 2026》實機反編譯公式在本地計算總評 (0..999)。

    若傳入 14 bytes `raw_abil`（或 `player.raw_abil` 存在），則精準重現遊戲原生 `special_quarter`；
    若皆為 None（離線測試），則依 `player.blue_traits` 與 `player.red_traits` 推算特能加扣分。
    """
    abil = raw_abil if raw_abil is not None else player.raw_abil
    has_raw_abil = abil is not None and len(abil) >= ABIL_BYTES

    eff_pitch_traits = pitch_traits if pitch_traits is not None else player.pitch_traits
    eff_pitcher_def = pitcher_defense if pitcher_defense is not None else player.pitcher_defense
    eff_batting_style = batting_style if batting_style is not None else player.batting_style

    pos_code = _POS_TO_CODE.get(player.main_position, 0 if player.main_position == "P" else 8)
    stats = (
        max(0, min(99, player.contact_r)),
        max(0, min(99, player.contact_l)),
        max(0, min(99, player.power)),
        max(0, min(99, player.speed)),
        max(0, min(99, player.arm)),
        max(0, min(99, player.throwing)),
        max(0, min(99, player.catching)),
        max(0, min(99, player.recovery)),
    )

    def pos_rating(p: int) -> int:
        if p == 0:
            return eff_pitcher_def if pos_code == 0 else 0
        if 1 <= p <= len(FIELDING_POSITIONS):
            return player.fielding.get(FIELDING_POSITIONS[p - 1], 0)
        return 0

    if has_raw_abil:
        assert abil is not None
        common_sp = sum(_special_quarter(sid, abil) for sid in _COMMON_SPECIALS)
        fielder_sp = sum(_special_quarter(sid, abil) for sid in _FIELDER_SPECIALS)
        pitcher_sp = sum(_special_quarter(sid, abil) for sid in _PITCHER_SPECIALS)
    else:
        common_sp, fielder_sp, pitcher_sp = _offline_trait_deltas(player)

    common = _trunc_div(_overall_stat_rating(stats[7]) * 40, 100) + common_sp

    cr = _overall_stat_rating(stats[0])
    cl = _overall_stat_rating(stats[1])
    power_r = _overall_stat_rating(stats[2])
    speed_r = _overall_stat_rating(stats[3])
    arm_r = _overall_stat_rating(stats[4])
    throw_r = _overall_stat_rating(stats[5])
    catch_r = _overall_stat_rating(stats[6])

    field_sum = 0
    for p in range(1, 9):
        x = _overall_stat_rating(pos_rating(p))
        if p != pos_code:
            x = _trunc_div(x, 10)
        field_sum += x

    fielder = (
        _trunc_div((cl + cr) * 140, 200)
        + _trunc_div(power_r * 160, 100)
        + _trunc_div(speed_r * 50, 100)
        + _trunc_div(field_sum * 50, 100)
        + _trunc_div(throw_r * 40, 100)
        + _trunc_div(catch_r * 40, 100)
        + _trunc_div(arm_r * 40, 100)
    )

    catcher_fit = pos_rating(1)
    if catcher_fit != 0:
        catcher_mul = max(1, min(4, _trunc_div(catcher_fit, 20)))
        lead_idx = GS_GRADES.index(player.catcher_lead) if player.catcher_lead in GS_GRADES else 0
        call_bonus = _CATCHER_CALL_BONUS[lead_idx] if 0 <= lead_idx < len(_CATCHER_CALL_BONUS) else 0
        fielder += _trunc_div(_trunc_div(arm_r, 3) * catcher_fit, 100) + call_bonus * catcher_mul

    if eff_batting_style != 1:
        fielder += 3

    fielder += fielder_sp

    if pos_code != 0:
        return max(0, min(999, common + fielder))

    pitcher_base = _overall_speed_rating(player.velocity)
    pitcher_base += sum(_overall_trait_rating(t & 7) for t in eff_pitch_traits[:3])
    pitcher_base += _trunc_div(_overall_stat_rating(player.stamina) * 50, 100)
    pitcher_base += _trunc_div(_overall_stat_rating(pos_rating(0)) * 30, 100)

    pitch_scores: list[int] = []
    for slot in player.pitch_slots[:PITCH_SLOT_COUNT]:
        pid = slot.pitch_id & 0x7F
        if pid == PITCH_EMPTY_ID:
            continue
        b_power = (slot.power >> 3) & 7
        b_move = slot.power & 7
        b_control = slot.control & 7
        score = _PITCH_POWER_RATING[b_power]
        is_fastball_slot = (
            slot.slot_index in (5, 11)
            if slot.slot_index is not None
            else (_ball_dir(pid) == 5)
        )
        if is_fastball_slot:
            score = _trunc_div(score * 150, 100)
        elif _ball_dir(pid) != 5:
            score += _PITCH_MOVE_BONUS[b_move]
        score += _PITCH_CONTROL_BONUS[b_control]
        if pid in (2, 7, 12, 22, 27, 28, 32, 36, 38, 39):
            score += 3
        elif pid in (13, 16, 41, 42, 43):
            score += 5
        pitch_scores.append(score)

    pitch_scores.sort(reverse=True)
    pitch_scores = pitch_scores[:10]

    pitch_total = 0
    for i, score in enumerate(pitch_scores):
        if score == 0:
            continue
        weight = 100 if i < 3 else max(10, 120 - i * 10)
        pitch_total += _trunc_div(score * weight, 100)
    if pitch_total > 300:
        pitch_total = 300 + _trunc_div(pitch_total - 300, 2)

    pitcher = pitcher_base + pitch_total - 4 + pitcher_sp

    best_field = max((player.fielding.get(pos, 0) for pos in FIELDING_POSITIONS), default=0)
    batting_sum = stats[0] + stats[1] + stats[2]
    if best_field >= 20 and batting_sum >= 150:
        w = _trunc_div(best_field + batting_sum, 8)
        hybrid = _trunc_div(fielder * w, 100) + _trunc_div(
            pitcher * (100 - _trunc_div(w, 3)), 100
        )
        if hybrid > pitcher:
            return max(0, min(999, common + hybrid))

    overall = (
        common
        + pitcher
        + _trunc_div(throw_r * 20, 100)
        + _trunc_div(catch_r * 20, 100)
        + _trunc_div(arm_r * 20, 100)
    )
    return max(0, min(999, overall))
