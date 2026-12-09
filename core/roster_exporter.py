"""球隊陣容純文字 (.txt) 輸出引擎 — 專為大型語言模型 (LLM) 分析與建議設計。

純領域邏輯模組，只消費 Player / LeagueContext 模型，不依賴任何 UI 元件。
依各守位 (SP / RP / SU / CL / C / 1B / 2B / 3B / SS / LF / CF / RF) 分類，
完整輸出每位球員的基礎資訊、投打守每一項能力值、球種庫、適性、特殊能力與本季進階數據。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

from core.classifier import (
    compute_pitcher_aptitude,
    resolve_pitcher_assigned_role,
)
from core.constants import (
    DEFAULT_SEASON_YEAR,
    FIELDING_POSITIONS,
    POSITION_LABELS_ZH,
    RED_TRAIT_LABELS,
    TEAM_NAMES,
    format_grade_value,
)
from core.depth_chart import PITCHER_ROLES_ORDER, _assign_active_pitcher_slots
from core.models import LeagueContext, Player, PlayerCategory
from core.sabermetrics import compute_batter_metrics, compute_pitcher_metrics

POSITION_GROUP_ORDER: tuple[str, ...] = PITCHER_ROLES_ORDER + FIELDING_POSITIONS


def _fmt_opt_float(val: Optional[float], decimals: int = 2, suffix: str = "") -> str:
    if val is None:
        return "-"
    return f"{val:.{decimals}f}{suffix}"


def _fmt_opt_rate3(val: Optional[float]) -> str:
    if val is None:
        return "-"
    return f"{val:.3f}"


def _fmt_opt_int(val: Optional[float]) -> str:
    if val is None:
        return "-"
    return f"{val:.0f}"


def _fmt_salary(salary: int) -> str:
    if salary <= 0:
        return "-"
    if salary >= 10000:
        oku = salary / 10000.0
        return f"{oku:.2f}億 ({salary}萬)"
    return f"{salary}萬"


def _fmt_handedness(player: Player) -> str:
    throws = "左投" if player.throws_left else "右投"
    bats = "左打" if player.bats_left else "右打"
    return f"{throws}{bats}"


def _fmt_traits(player: Player) -> tuple[str, str]:
    red = (
        "、".join(RED_TRAIT_LABELS.get(k, k) for k in player.red_traits)
        if player.red_traits
        else "無"
    )
    blue = "、".join(player.blue_traits) if player.blue_traits else "無"
    return red, blue


def _fmt_pitch_slots(player: Player) -> str:
    if not player.pitch_slots:
        return "無"
    parts = [
        f"{slot.name}(球威{slot.power}/控球{slot.control_grade}{slot.control_score})"
        for slot in player.pitch_slots
    ]
    return "、".join(parts)


def _fmt_fielding_all(player: Player) -> str:
    parts = []
    for pos in FIELDING_POSITIONS:
        val = player.fielding.get(pos, 0)
        mark = "*" if pos == player.main_position else ""
        parts.append(f"{pos}{mark}:{format_grade_value(val)}")
    return " ".join(parts)


def _fmt_pitcher_aptitude(player: Player) -> str:
    apt = player.pitcher_aptitude or compute_pitcher_aptitude(player)
    return f"SP:{apt.get('SP', '-')} / MR:{apt.get('MR', '-')} / CL:{apt.get('CL', '-')}"


def _resolve_pitcher_export_group(
    player: Player,
    active_slot_map: dict[int, str],
) -> str:
    if id(player) in active_slot_map:
        return active_slot_map[id(player)]
    role = resolve_pitcher_assigned_role(player)
    if role in PITCHER_ROLES_ORDER:
        return role
    return "RP"


def group_players_by_position(players: list[Player]) -> dict[str, list[Player]]:
    """將球員清單依守位分組 (SP/RP/SU/CL + C..RF)，並依一軍優先、星等降冪排序。

    每位球員僅出現在其主守位／投手定位分組一次，避免重複計數；
    二刀流球員會在其所屬分組中同時完整顯示投球與打擊／守備能力。
    """
    groups: dict[str, list[Player]] = {pos: [] for pos in POSITION_GROUP_ORDER}

    # 先取得一軍投手實際分工槽位映射
    active_buckets = _assign_active_pitcher_slots(players)
    active_slot_map: dict[int, str] = {}
    active_order_map: dict[int, int] = {}
    for role, plist in active_buckets.items():
        for idx, p in enumerate(plist):
            active_slot_map[id(p)] = role
            active_order_map[id(p)] = idx

    for p in players:
        if p.main_position == "P" or p.category == PlayerCategory.PITCHER:
            group_key = _resolve_pitcher_export_group(p, active_slot_map)
        elif p.main_position in FIELDING_POSITIONS:
            group_key = p.main_position
        else:
            # 未知守位退回最高守備適性位置，或預設 1B
            if p.fielding:
                best_pos = max(p.fielding.items(), key=lambda kv: kv[1])[0]
                group_key = best_pos if best_pos in FIELDING_POSITIONS else "1B"
            else:
                group_key = "1B"
        groups[group_key].append(p)

    # 排序：一軍優先，其次一軍投手依實際槽位序，其餘依星等降冪與姓名
    for pos, plist in groups.items():
        if pos in PITCHER_ROLES_ORDER:
            plist.sort(
                key=lambda p: (
                    0 if p.is_first_team else 1,
                    active_order_map.get(id(p), 999),
                    -p.sort_star,
                    p.name,
                )
            )
        else:
            plist.sort(
                key=lambda p: (
                    0 if p.is_first_team else 1,
                    -p.sort_star,
                    -p.fielding.get(pos, 0),
                    p.name,
                )
            )

    return groups


def format_player_abilities(
    player: Player,
    *,
    season_year: int = DEFAULT_SEASON_YEAR,
    league_ctx: Optional[LeagueContext] = None,
) -> str:
    """將單一球員的所有能力值、特殊能力與本季數據格式化為易於 LLM 閱讀的多行區塊。"""
    squad = "一軍" if player.is_first_team else "二軍"
    age = player.age(season_year)
    age_text = f"{age}歲" if age > 0 else "年齡未知"
    hand = _fmt_handedness(player)
    ptype = player.player_type or "-"
    ceiling = format_grade_value(player.growth_ceiling) if player.growth_ceiling is not None else "-"

    tags: list[str] = []
    if player.category == PlayerCategory.TWO_WAY:
        tags.append("二刀流")
    if player.is_foreign:
        tags.append("洋將")
    tag_suffix = f" [{'/'.join(tags)}]" if tags else ""

    header_parts = [
        f"[{squad}] {player.name}{tag_suffix}",
        f"★{player.display_star}",
        f"主守:{player.main_position}",
        f"類型:{ptype}",
        age_text,
        hand,
        f"潛力:{ceiling}",
    ]
    if player.salary > 0:
        header_parts.append(f"年俸:{_fmt_salary(player.salary)}")
    lines = ["  • " + " | ".join(header_parts)]

    is_pitcher = player.category in (PlayerCategory.PITCHER, PlayerCategory.TWO_WAY)
    is_batter = player.category in (PlayerCategory.BATTER, PlayerCategory.TWO_WAY)

    # 投球能力（投手與二刀流顯示完整投球能力與球種庫）
    if is_pitcher:
        avg_ctl_str = format_grade_value(player.avg_control) if player.pitch_slots else "-"
        lines.append(
            f"    投球能力: 球速 {player.velocity}km/h | "
            f"體力 {format_grade_value(player.stamina)} | "
            f"回復 {format_grade_value(player.recovery)} | "
            f"均控球 {avg_ctl_str} | "
            f"適性 {_fmt_pitcher_aptitude(player)}"
        )
        lines.append(
            f"    球種庫({len(player.pitch_slots)}種): {_fmt_pitch_slots(player)}"
        )

    # 打擊與基礎身體能力（所有球員皆完整列出每一項能力值）
    lines.append(
        f"    打擊能力: 右巧打 {format_grade_value(player.contact_r)} | "
        f"左巧打 {format_grade_value(player.contact_l)} | "
        f"長打 {format_grade_value(player.power)} | "
        f"走力 {format_grade_value(player.speed)}"
    )
    lines.append(
        f"    守備基礎: 肩力 {format_grade_value(player.arm)} | "
        f"傳球 {format_grade_value(player.throwing)} | "
        f"捕球 {format_grade_value(player.catching)} | "
        f"捕手引導 {player.catcher_lead}"
    )

    # 全守位適性 (C ~ RF)
    if is_batter or any(v > 0 for v in player.fielding.values()):
        lines.append(f"    守位適性: {_fmt_fielding_all(player)}")

    # 特殊能力 (紅特 / 藍特)
    red_str, blue_str = _fmt_traits(player)
    trait_line = f"    特殊能力: 紅特({red_str})"
    if player.blue_traits:
        trait_line += f" | 藍特({blue_str})"
    lines.append(trait_line)

    # 本季實戰成績與進階數據（有出賽紀錄才列出，無則精簡標註）
    if is_pitcher:
        ps = player.pitcher_stats
        if ps.outs > 0 or ps.games > 0:
            pm = compute_pitcher_metrics(ps)
            p_tags = f" [{'/'.join(pm.split_tags)}]" if pm.split_tags else ""
            lines.append(
                f"    投球成績: {ps.games}登板({ps.games_started}先發) {pm.ip_display}局 "
                f"{ps.wins}勝{ps.losses}敗 {ps.holds}H {ps.saves}SV | "
                f"ERA {_fmt_opt_float(pm.era)} / FIP {_fmt_opt_float(pm.fip)} / "
                f"WHIP {_fmt_opt_float(pm.whip)} | "
                f"K/9 {_fmt_opt_float(pm.k_per_9)} / BB/9 {_fmt_opt_float(pm.bb_per_9)} / "
                f"K-BB% {_fmt_opt_float(pm.k_bb_pct, 1, '%')} / "
                f"BABIP {_fmt_opt_rate3(pm.babip)}{p_tags}"
            )
        else:
            lines.append("    投球成績: 本季尚無出賽紀錄")

    if is_batter:
        bs = player.batter_stats
        if bs.pa > 0 or bs.games > 0:
            bm = compute_batter_metrics(
                bs,
                league_woba=league_ctx.woba if league_ctx is not None else None,
            )
            b_tags = f" [{'/'.join(bm.tags)}]" if bm.tags else ""
            lines.append(
                f"    打擊成績: {bs.games}出賽 {bs.pa}PA | "
                f"AVG {_fmt_opt_rate3(bm.avg)} / OBP {_fmt_opt_rate3(bm.obp)} / "
                f"SLG {_fmt_opt_rate3(bm.slg)} / OPS {_fmt_opt_rate3(bm.ops)} | "
                f"{bs.hr}HR {bs.rbi}RBI {bs.sb}SB | "
                f"BB% {_fmt_opt_float(bm.bb_pct, 1, '%')} / "
                f"K% {_fmt_opt_float(bm.k_pct, 1, '%')} / "
                f"wOBA {_fmt_opt_rate3(bm.woba)} / "
                f"wRC+ {_fmt_opt_int(bm.wrc_plus)}{b_tags}"
            )
        else:
            lines.append("    打擊成績: 本季尚無出賽紀錄")

    return "\n".join(lines)


def _format_single_team_section(
    team_players: list[Player],
    *,
    team_label: str,
    season_year: int,
    league_ctx: Optional[LeagueContext],
) -> list[str]:
    lines: list[str] = []
    first_cnt = sum(1 for p in team_players if p.is_first_team)
    second_cnt = len(team_players) - first_cnt
    foreign_cnt = sum(1 for p in team_players if p.is_foreign)
    pitcher_cnt = sum(1 for p in team_players if p.category == PlayerCategory.PITCHER)
    batter_cnt = sum(1 for p in team_players if p.category == PlayerCategory.BATTER)
    two_way_cnt = sum(1 for p in team_players if p.category == PlayerCategory.TWO_WAY)
    total_salary = sum(p.salary for p in team_players if p.salary > 0)

    lines.append(f"【球團總覽】{team_label}")
    summary = (
        f"總人數: {len(team_players)}人 (一軍 {first_cnt} / 二軍 {second_cnt}) | "
        f"投手 {pitcher_cnt} / 野手 {batter_cnt} / 二刀流 {two_way_cnt} | "
        f"洋將 {foreign_cnt}人"
    )
    if total_salary > 0:
        summary += f" | 總年俸 {_fmt_salary(total_salary)}"
    lines.append(summary)
    lines.append("")

    groups = group_players_by_position(team_players)
    for pos in POSITION_GROUP_ORDER:
        plist = groups[pos]
        pos_zh = POSITION_LABELS_ZH.get(pos, pos)
        role_kind = "投手群" if pos in PITCHER_ROLES_ORDER else "野手群"
        p_first = sum(1 for p in plist if p.is_first_team)
        p_second = len(plist) - p_first
        lines.append(
            f"--- 【{role_kind} | {pos} {pos_zh}】 共 {len(plist)} 人 (一軍 {p_first} / 二軍 {p_second}) ---"
        )
        if not plist:
            lines.append("  (無球員)")
        else:
            for player in plist:
                lines.append(
                    format_player_abilities(
                        player,
                        season_year=season_year,
                        league_ctx=league_ctx,
                    )
                )
        lines.append("")

    return lines


def export_team_roster_text(
    players: list[Player],
    *,
    team_id: Optional[int] = None,
    season_year: int = DEFAULT_SEASON_YEAR,
    league_ctx: Optional[LeagueContext] = None,
    exported_at: Optional[datetime] = None,
) -> str:
    """產生完整球隊陣容純文字報告 (.txt 內容)，供各大 LLM 模型分析與提出補強／調度建議。"""
    ts = (exported_at or datetime.now()).strftime("%Y-%m-%d %H:%M")

    if team_id is not None:
        target_players = [p for p in players if p.team_id == team_id]
        team_title = TEAM_NAMES.get(team_id, f"球團#{team_id}")
    else:
        target_players = list(players)
        team_title = "全聯盟 (12 球團)"

    lines: list[str] = [
        "=" * 78,
        f"職棒野球魂 2026 球隊陣容完整能力報告 — {team_title}",
        f"球季: {season_year}  |  輸出時間: {ts}",
        "=" * 78,
        "",
        "【數據說明（供 AI 模型判讀）】",
        "- 能力等第 (0~99): S(90+) A(80-89) B(70-79) C(60-69) D(50-59) E(40-49) F(20-39) G(0-19)",
        "- ★星等: 綜合戰力指標（~開頭代表估算星等）；潛力: 球員長期成長上限",
        "- 投手適性: ◎(主戰) > ○(可勝任) > △(勉強) > -(無適性)；SP先發 / MR中繼布局 / CL終結",
        "- 守位適性中標註 * 者為該球員主守位；每名球員皆完整列出投打守各項能力值",
    ]

    if league_ctx is not None and (league_ctx.era is not None or league_ctx.ops is not None):
        lines.append(
            f"- 聯盟基準({season_year}): "
            f"投手 ERA {_fmt_opt_float(league_ctx.era)} / FIP {_fmt_opt_float(league_ctx.fip)} / "
            f"WHIP {_fmt_opt_float(league_ctx.whip)} | "
            f"野手 AVG {_fmt_opt_rate3(league_ctx.avg)} / OBP {_fmt_opt_rate3(league_ctx.obp)} / "
            f"SLG {_fmt_opt_rate3(league_ctx.slg)} / OPS {_fmt_opt_rate3(league_ctx.ops)} / "
            f"wOBA {_fmt_opt_rate3(league_ctx.woba)}"
        )

    lines.append("")

    if not target_players:
        lines.append("(目前無可輸出之球員資料)")
        return "\n".join(lines) + "\n"

    if team_id is not None:
        lines.extend(
            _format_single_team_section(
                target_players,
                team_label=team_title,
                season_year=season_year,
                league_ctx=league_ctx,
            )
        )
    else:
        # 全聯盟模式：依球團 ID 分段輸出
        by_team: dict[int, list[Player]] = {}
        for p in target_players:
            by_team.setdefault(p.team_id, []).append(p)
        for tid in sorted(by_team.keys()):
            t_label = TEAM_NAMES.get(tid, f"球團#{tid}")
            lines.append("=" * 78)
            lines.extend(
                _format_single_team_section(
                    by_team[tid],
                    team_label=t_label,
                    season_year=season_year,
                    league_ctx=league_ctx,
                )
            )

    return "\n".join(lines).rstrip() + "\n"


def write_roster_txt(
    filepath: str | Path,
    players: list[Player],
    *,
    team_id: Optional[int] = None,
    season_year: int = DEFAULT_SEASON_YEAR,
    league_ctx: Optional[LeagueContext] = None,
) -> int:
    """將球隊陣容報告寫入 UTF-8 .txt 檔案，並回傳實際輸出的球員人數。"""
    target_players = (
        [p for p in players if p.team_id == team_id]
        if team_id is not None
        else list(players)
    )
    content = export_team_roster_text(
        players,
        team_id=team_id,
        season_year=season_year,
        league_ctx=league_ctx,
    )
    out_path = Path(filepath)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(content, encoding="utf-8")
    return len(target_players)
