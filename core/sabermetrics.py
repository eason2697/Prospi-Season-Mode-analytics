"""進階棒球數據 (Sabermetrics) 計算引擎。"""

from __future__ import annotations

from typing import Optional

from core.constants import FIP_CONSTANT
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
