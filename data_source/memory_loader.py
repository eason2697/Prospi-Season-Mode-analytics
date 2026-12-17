"""職棒野球魂 2026 記憶體讀取器 (pmanager 02 已驗證結構 / Windows pymem)。"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import json
import logging
import math
from pathlib import Path
import re
import struct
import sys
import time
from typing import Iterable, Optional

from core.classifier import classify_player
from core.constants import (
    ABIL_BYTES,
    ABIL_GRADED_BIT3,
    ABIL_KNOWN,
    ABIL_LEVELS,
    ACTUAL_STAR_OFFSET,
    BATTING_STYLE_RAW_MAP,
    BATTING_STYLE_UNKNOWN,
    BLUE_TRAIT_BIT_RULES,
    DEFAULT_SEASON_YEAR,
    DRAFT_META_FUTURE_STAR_OFFSET,
    DRAFT_META_INTEREST_OFFSET,
    DRAFT_META_PICKED_ROUND_OFFSET,
    DRAFT_META_PTR_ADJUST,
    DRAFT_META_TAG_MAX,
    DRAFT_META_TAG_MIN,
    DRAFT_META_TAG_OFFSET,
    DRAFT_META_TAG_VALUE,
    DRAFT_META_TOURNAMENT_OFFSET,
    DRAFT_META_UNPICKED_VALUE,
    DRAFT_ORIGIN_MAP,
    DRAFT_ORIGIN_OFFSET,
    DRAFT_POOL_TEAM_ID,
    FALLBACK_STRIDES,
    FIELDING_POSITIONS,
    FOREIGN_SCOUT_EMPTY_TEAM_ID,
    FOREIGN_SCOUT_STRIDE,
    GROWTH_BASE,
    GROWTH_CURVE_MAP,
    GROWTH_DENOM,
    GROWTH_OFFSET,
    GROWTH_THRESHOLD_SIG_OFFSET,
    GROWTH_THRESHOLDS,
    GS_GRADES,
    HOT_REGION_END,
    HOT_REGION_START,
    LIVE_STAR_ENTRY_STRIDE,
    LIVE_STAR_GROWTH_F1_OFFSET,
    LIVE_STAR_GROWTH_F2_OFFSET,
    LIVE_STAR_POOL_HINT_OFFSET,
    LIVE_STAR_TEAM_MAX_SLOTS,
    LIVE_STAR_TEAM_STRIDE,
    LIVE_STAR_UID_OFFSET,
    LIVE_STAR_VALUE_OFFSET,
    MARKET_NEG_ASK_OFFSET,
    MARKET_NEG_ENTRY_STRIDE,
    MARKET_NEG_PTR_ADJUST,
    MARKET_POOL_STRIDE,
    MARKET_STATUS_OFFSET,
    MARKET_TYPE_MAP,
    MARKET_TYPE_OFFSET,
    PITCH_EMPTY_ID,
    PITCH_MAX_CONTROL,
    PITCH_MAX_ID,
    PITCH_MAX_POWER,
    PITCH_SLOT_COUNT,
    PITCHER_APTITUDE_RAW_MAP,
    PLAYER_GROWTH_CURVE_MASK,
    PLAYER_GROWTH_CURVE_OFFSET,
    PLAYER_PREV_SALARY_OFFSET,
    PLAYER_READ,
    PLAYER_SALARY_OFFSET,
    PLAYER_UID_OFFSET,
    POSITION_MAP,
    PROCESS_NAME,
    REC_INNER,
    RED_TRAIT_BIT_RULES,
    SCAN_CHUNK_OVERLAP,
    SCAN_CHUNK_SIZE,
    STRIDE,
    TEAM_NAMES,
    TEAM_PITCHER_SLOT_COUNT,
    TEAM_PITCHER_SLOT_LAYOUT,
    TEAM_PITCHER_SLOT_TABLE_OFFSET,
)
from core.models import BatterStats, PitcherStats, PitchSlot, Player
from core.sabermetrics import compute_player_overall

MEM_COMMIT = 0x1000
MEM_PRIVATE = 0x20000
PAGE_NOACCESS = 0x01
PAGE_GUARD = 0x100
WRITABLE_PROTECTS = frozenset({0x04, 0x08})  # RW, WC (排除 0x40/0x80 可執行區段，避開 Denuvo .xcode)
PRIMARY_HEAP_START = 0x100000000
PRIMARY_HEAP_END = 0x170000000
POOL_ADDR_GAP = 0x2000000  # 基底位址相隔超過 32MB 視為獨立候選資料庫 Pool
DEFAULT_SCAN_LOG_PATH = Path(__file__).resolve().parent.parent / "logs" / "memory_scan.log"
DEFAULT_USER_PREFS_PATH = Path(__file__).resolve().parent.parent / "logs" / "user_prefs.json"

# 0xA19 = 0x07 (birth_year 1970..2040 的高位元組)，搭配 C 層快速搜尋再驗證前 3 bytes
_BIRTH_HI_RE = re.compile(rb"\x07")

_CJK_RE = re.compile(r"[\u3040-\u309F\u30A0-\u30FF\u4E00-\u9FFF]")
_FOREIGN_NAME_RE = re.compile(r"^[A-Z][A-Za-z.\-' ]{1,19}$")
_FORBIDDEN_NAME_CHARS = frozenset(";:=#></\\{}[]@$%^*|~`\"!?+_()0123456789")
_FORBIDDEN_NAME_SUBSTRINGS = (
    "cert",
    "root",
    ".com",
    ".net",
    ".org",
    "http",
    "platinum",
    "windows",
    "microsoft",
    "system",
)
_PLACEHOLDER_NAMES = frozenset({"未初期化", "プロスピ", "スピ"})


@dataclass(slots=True)
class LoadResult:
    """記憶體讀取結果、自動偵測球團與球季年份。"""

    players: list[Player]
    detected_team_id: Optional[int] = None
    detected_season_year: int = DEFAULT_SEASON_YEAR


class MemoryLoadError(RuntimeError):
    """記憶體讀取過程中的可預期錯誤。"""


def _ball_sig_ok(pitch_bytes: bytes) -> bool:
    """嚴格驗證 0x30..0x54 (12 槽位) 遊戲二進位球種簽章規則。"""
    if len(pitch_bytes) < PITCH_SLOT_COUNT * 3:
        return False

    # 第 6 槽 (index 5 -> offset 15) 不可為空且 <= 45
    if pitch_bytes[15] == PITCH_EMPTY_ID or pitch_bytes[15] > PITCH_MAX_ID:
        return False

    empty_slots: set[int] = set()
    for slot in range(PITCH_SLOT_COUNT):
        base = slot * 3
        bid = pitch_bytes[base]
        power = pitch_bytes[base + 1]
        control = pitch_bytes[base + 2]
        if bid > PITCH_MAX_ID or power > PITCH_MAX_POWER or control > PITCH_MAX_CONTROL:
            return False
        if bid == PITCH_EMPTY_ID:
            if power != 0 or control != 0:
                return False
            empty_slots.add(slot)

    if not empty_slots:
        return False

    for slot in empty_slots:
        if slot < 6 and (slot + 6) not in empty_slots:
            return False

    return True


def _extract_ability_nibbles(raw: bytes) -> list[int]:
    """萃取 0x08..0x16 (15 bytes -> 30 nibbles)。"""
    nibbles: list[int] = []
    for byte in raw[0x08:0x17]:
        nibbles.append(byte & 0x0F)
        nibbles.append((byte >> 4) & 0x0F)
    return nibbles


def _extract_red_traits(raw: bytes) -> list[str]:
    """解析 2026 版所有負面紅特（等級型 E/F/G + 變體型 bitmask）並去重。"""
    nibbles = _extract_ability_nibbles(raw)[: ABIL_BYTES * 2]
    traits: list[str] = []
    seen: set[str] = set()

    def _add(key: str) -> None:
        if key and key not in seen:
            seen.add(key)
            traits.append(key)

    # 等級型負面紅特 (nibble 0..10): low 3 bits in (5, 6, 7) => G / F / E
    for idx in range(min(11, len(nibbles))):
        grade = nibbles[idx] & 0x07
        if grade in (5, 6, 7):
            base_name = ABIL_KNOWN.get(idx, "")
            if base_name:
                _add(f"{base_name}{ABIL_LEVELS[grade]}")

    # 變體型負面紅特 (nibble 11..27)
    for idx, bit, key, _ in RED_TRAIT_BIT_RULES:
        if idx < len(nibbles) and (nibbles[idx] & (1 << bit)) != 0:
            _add(key)
    return traits


def _extract_blue_traits(raw: bytes) -> list[str]:
    """依 2026 版 14 bytes (28 nibbles) 規則解析正面青特（等級型 0..10 + 變體型 11..27）。"""
    nibbles = _extract_ability_nibbles(raw)[: ABIL_BYTES * 2]
    traits: list[str] = []
    seen: set[str] = set()

    def _add(label: str) -> None:
        if label and label not in seen:
            seen.add(label)
            traits.append(label)

    # 等級型青特 (nibble 0..10): low 3 bits in 1..3 => C/B/A；bit3 == 1 => ABIL_GRADED_BIT3
    for idx in range(min(11, len(nibbles))):
        val = nibbles[idx]
        grade = val & 0x07
        bit3 = (val >> 3) & 1
        if grade in (1, 2, 3):
            base_name = ABIL_KNOWN.get(idx, "")
            if base_name:
                _add(f"{base_name}{ABIL_LEVELS[grade]}")
        if bit3 == 1 and grade in (0, 1, 2, 3):
            _add(ABIL_GRADED_BIT3.get(idx, ""))

    # 變體型正面青特 (nibble 11..27)
    for idx, bit, label in BLUE_TRAIT_BIT_RULES:
        if idx < len(nibbles) and (nibbles[idx] & (1 << bit)) != 0:
            _add(label)

    return traits


def _extract_pitch_traits(raw: bytes) -> tuple[int, int, int]:
    """解析 P+0x28 DWORD bits 22..30 的 3 項投球特性等級 (各 3-bit)。"""
    if len(raw) < 0x2C:
        return (0, 0, 0)
    def_dword = _u32(raw, 0x28)
    return (
        (def_dword >> 22) & 0x07,
        (def_dword >> 25) & 0x07,
        (def_dword >> 28) & 0x07,
    )


def _extract_batting_style(raw: bytes) -> int:
    """解析野手彈道風格索引 (0x2C bit7 + 0x2D bits 0..1)。"""
    if len(raw) < 0x2E:
        return BATTING_STYLE_UNKNOWN
    key = ((raw[0x2C] & 0x80) != 0, raw[0x2D] & 0x03)
    return BATTING_STYLE_RAW_MAP.get(key, BATTING_STYLE_UNKNOWN)


def _is_valid_name(name: str) -> bool:
    """過濾系統字串與符號雜訊，接受日文/CJK 或合法洋將姓名。"""
    if not (2 <= len(name) <= 20):
        return False
    if any(ch in _FORBIDDEN_NAME_CHARS for ch in name):
        return False
    lower = name.lower()
    if any(token in lower for token in _FORBIDDEN_NAME_SUBSTRINGS):
        return False
    if _CJK_RE.search(name):
        return True
    if _FOREIGN_NAME_RE.fullmatch(name) and any(ch.islower() for ch in name):
        return True
    return False


def _parse_name(raw: bytes) -> str:
    """解析 0x914..0x954 以 NULL 分隔的 UTF-8 球員姓名。"""
    chunk = raw[0x914:0x954]
    parts: list[str] = []
    for seg in chunk.split(b"\x00"):
        if not seg:
            if len(parts) >= 2:
                break
            continue
        try:
            text = seg.decode("utf-8").strip()
        except UnicodeDecodeError:
            break
        if text and all(ch.isprintable() for ch in text):
            parts.append(text)
            if len(parts) >= 2:
                break
    name = " ".join(parts).strip()
    return name if _is_valid_name(name) else ""


def _u16(raw: bytes, offset: int) -> int:
    return struct.unpack_from("<H", raw, offset)[0]


def _u32(raw: bytes, offset: int) -> int:
    return struct.unpack_from("<I", raw, offset)[0]


def _exp_to_growth_stat(val: int) -> int:
    """將單項潛力經驗值依分段公式換算為 0..99。"""
    for th, base, den in zip(GROWTH_THRESHOLDS, GROWTH_BASE, GROWTH_DENOM):
        if val >= th:
            return max(0, min(99, int(base + (val - th) / den)))
    return 0


def is_valid_growth_signature(sig_raw: Optional[bytes]) -> bool:
    """驗證 address + 0xB014 + 0x118 (32 bytes) 是否吻合遊戲原生固定經驗值門檻陣列。"""
    if not sig_raw or len(sig_raw) < 32:
        return False
    return struct.unpack_from("<8i", sig_raw, 0) == GROWTH_THRESHOLDS


def parse_growth_ceilings(
    growth_raw: Optional[bytes],
    threshold_sig_raw: Optional[bytes] = None,
) -> list[int]:
    """解析 address + 0xB014 + 0x40 的 <10i 前 8 個經驗值並換算為 0..99。

    若提供 threshold_sig_raw (address + 0xB014 + 0x118, 32 bytes)，須完全吻合
    GROWTH_THRESHOLDS 才認定具備有效成長結構，否則安全回傳空串列。
    """
    if threshold_sig_raw is not None and not is_valid_growth_signature(threshold_sig_raw):
        return []
    if not growth_raw or len(growth_raw) < 40:
        return []
    raw_vals = struct.unpack_from("<10i", growth_raw, 0)[:8]
    if all(v == 0 for v in raw_vals):
        return []
    return [_exp_to_growth_stat(v) for v in raw_vals]


def parse_growth_curve(raw: bytes) -> tuple[Optional[int], str]:
    """解析單筆球員記錄 0x0E60 低 3 bits 的成長曲線 (普通/早熟/晚成/超晚成/兩階段)。"""
    if len(raw) <= PLAYER_GROWTH_CURVE_OFFSET:
        return None, ""
    curve_id = raw[PLAYER_GROWTH_CURVE_OFFSET] & PLAYER_GROWTH_CURVE_MASK
    return curve_id, GROWTH_CURVE_MAP.get(curve_id, "")


def classify_growth_stage(f1: float, f2: float) -> str:
    """依即時星等表 +0x0C/+0x10 兩組浮點成長倍率判定成長階段（成長期/全盛期/衰退期）。"""
    if not (math.isfinite(f1) and math.isfinite(f2)) or f2 <= 0.0:
        return ""
    if f2 >= 1.25:
        return "成長期"
    if f2 >= 0.85 and f1 > 0.50:
        return "全盛期"
    return "衰退期"


def _estimate_star(
    main_position: str,
    velocity: int,
    stamina: int,
    pitch_slots: list[PitchSlot],
    contact_r: int,
    contact_l: int,
    power: int,
    speed: int,
    arm: int,
    throwing: int,
    catching: int,
    fielding: dict[str, int],
    recovery: int = 50,
    red_trait_count: int = 0,
    *,
    catcher_lead: str = "E",
    pitcher_defense: int = 0,
    pitch_traits: tuple[int, int, int] = (0, 0, 0),
    batting_style: int = 0,
    raw_abil: Optional[bytes] = None,
    blue_traits: Optional[list[str]] = None,
    red_traits: Optional[list[str]] = None,
) -> int:
    """以 2026 版原生總評公式 (compute_player_overall) 計算預估星等 (0..999)。"""
    eff_red = list(red_traits) if red_traits is not None else (["unknown"] * max(0, red_trait_count))
    tmp = Player(
        name="",
        team_id=0,
        main_position=main_position,
        velocity=velocity,
        stamina=stamina,
        recovery=recovery,
        pitch_slots=pitch_slots,
        contact_r=contact_r,
        contact_l=contact_l,
        power=power,
        speed=speed,
        arm=arm,
        throwing=throwing,
        catching=catching,
        catcher_lead=catcher_lead,
        fielding=fielding,
        red_traits=eff_red,
        blue_traits=list(blue_traits) if blue_traits is not None else [],
        pitcher_defense=pitcher_defense,
        pitch_traits=pitch_traits,
        batting_style=batting_style,
        raw_abil=raw_abil,
    )
    return compute_player_overall(tmp, raw_abil=raw_abil)


def _pick_actual_star(raw: bytes, _estimated_star: int = 0) -> Optional[int]:
    """直接讀取單一固定偏移量 ACTUAL_STAR_OFFSET 的 <H 實際★ (1..999)，不與估算值比對距離。"""
    if ACTUAL_STAR_OFFSET + 2 > len(raw):
        return None
    val = _u16(raw, ACTUAL_STAR_OFFSET)
    return val if 1 <= val <= 999 else None


def _is_valid_team_birth(raw: bytes, team_id: int) -> bool:
    """快速驗證記錄是否為指定球團且 birth_year 在 1970..2040。"""
    if len(raw) < 0xA1A:
        return False
    if raw[0xA16] != team_id:
        return False
    birth_year = _u16(raw, 0xA18)
    return 1970 <= birth_year <= 2040


def _diagnose_parse_failure(raw: bytes) -> str:
    """回傳 parse_player_record 失敗的精簡診斷原因。"""
    if len(raw) < PLAYER_READ:
        return f"緩衝區長度不足 ({len(raw)} < {PLAYER_READ})"
    team_id = raw[0xA16]
    if not (0 <= team_id <= 11):
        return f"無效 team_id={team_id}"
    birth_year = _u16(raw, 0xA18)
    if not (1970 <= birth_year <= 2040):
        return f"出生年超出合理範圍 ({birth_year})"
    if not _parse_name(raw):
        return "姓名解析失敗或未通過驗證"
    return "未知解析失敗"


class _FlushingFileHandler(logging.FileHandler):
    """每次寫入 Log 後立即 flush，確保卡頓時磁碟內容即時可見。"""

    def emit(self, record: logging.LogRecord) -> None:
        super().emit(record)
        self.flush()


def _open_scan_logger(log_path: Path) -> tuple[logging.Logger, logging.FileHandler]:
    """建立覆寫模式 (UTF-8) 的超輕量記憶體掃描診斷 Logger，自動建立 logs 目錄。"""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("prospi.memory_scan")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for old_handler in list(logger.handlers):
        logger.removeHandler(old_handler)
        try:
            old_handler.close()
        except Exception:
            pass
    handler = _FlushingFileHandler(log_path, mode="w", encoding="utf-8")
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(handler)
    return logger, handler


def parse_player_record(
    raw: bytes,
    address: int = 0,
    growth_raw: Optional[bytes] = None,
) -> Optional[Player]:
    """將單筆原始記憶體緩衝區解析為 Player 物件。"""
    if len(raw) < PLAYER_READ:
        return None

    team_id = raw[0xA16]
    if not (0 <= team_id <= 11):
        return None

    birth_year = _u16(raw, 0xA18)
    if not (1970 <= birth_year <= 2040):
        return None

    name = _parse_name(raw)
    if not name:
        return None

    # 守備適性 0x18..0x1F
    fielding = {
        pos: raw[0x18 + idx]
        for idx, pos in enumerate(FIELDING_POSITIONS)
    }

    # 打擊與守備基礎值 0x20..0x28
    contact_r = raw[0x20]
    contact_l = raw[0x21]
    power = raw[0x22]
    speed = raw[0x23]
    arm = raw[0x24]
    throwing = raw[0x25]
    catching = raw[0x26]

    # 球速 / 體力 0x29 (<H)、回復力 0x27、投手守備 0x28、投球特性 0x28[22..30] 與 投手適性 SP/MR/CL 0x2A
    recovery = raw[0x27]
    pitcher_defense = raw[0x28]
    pitch_traits = _extract_pitch_traits(raw)
    batting_style = _extract_batting_style(raw)
    vel_sta = _u16(raw, 0x29)
    velocity = (vel_sta & 0x7F) + 80
    stamina = (vel_sta >> 7) & 0x7F

    apt_word = _u16(raw, 0x2A)
    pitcher_aptitude = {
        "SP": PITCHER_APTITUDE_RAW_MAP[(apt_word >> 6) & 0x07],
        "MR": PITCHER_APTITUDE_RAW_MAP[(apt_word >> 9) & 0x07],
        "CL": PITCHER_APTITUDE_RAW_MAP[(apt_word >> 12) & 0x07],
    }

    # 捕手引導 0x2C
    lead_idx = (raw[0x2C] >> 4) & 0x07
    catcher_lead = GS_GRADES[lead_idx]

    # 12 球種槽位 0x30..0x54（僅過濾單槽位明顯越界，不要求空槽或鏡像）
    pitch_slots: list[PitchSlot] = []
    for idx in range(PITCH_SLOT_COUNT):
        base = 0x30 + idx * 3
        pid = raw[base]
        pwr = raw[base + 1]
        ctl = raw[base + 2]
        if (
            pid != PITCH_EMPTY_ID
            and pid <= PITCH_MAX_ID
            and pwr <= PITCH_MAX_POWER
            and ctl <= PITCH_MAX_CONTROL
        ):
            pitch_slots.append(PitchSlot(pitch_id=pid, power=pwr, control=ctl, slot_index=idx))

    # 基本資料 0xA14..0xA30
    is_foreign = bool(raw[0xA14] & 0x10)
    hand_byte = raw[0xA1F]
    throws_left = bool(hand_byte & 0x01)
    bats_left = ((hand_byte >> 1) & 0x03) in (1, 2)
    entry_year = _u16(raw, 0xA20)
    pos_code = (_u16(raw, 0xA30) >> 3) & 0x0F
    main_position = POSITION_MAP.get(pos_code, "P" if pos_code == 0 else "RF")

    # 一/二軍真實旗標 0x1394 (1=一軍, 2=二軍, fallback raw[0xA17] == 1)
    first_flag = raw[0x1394]
    if first_flag == 1:
        is_first_team = True
    elif first_flag == 2:
        is_first_team = False
    else:
        is_first_team = raw[0xA17] == 1

    # 估算與實際星等
    raw_abil = bytes(raw[0x08 : 0x08 + ABIL_BYTES])
    red_traits = _extract_red_traits(raw)
    blue_traits = _extract_blue_traits(raw)
    estimated_star = _estimate_star(
        main_position=main_position,
        velocity=velocity,
        stamina=stamina,
        pitch_slots=pitch_slots,
        contact_r=contact_r,
        contact_l=contact_l,
        power=power,
        speed=speed,
        arm=arm,
        throwing=throwing,
        catching=catching,
        fielding=fielding,
        recovery=recovery,
        red_trait_count=len(red_traits),
        catcher_lead=catcher_lead,
        pitcher_defense=pitcher_defense,
        pitch_traits=pitch_traits,
        batting_style=batting_style,
        raw_abil=raw_abil,
        blue_traits=blue_traits,
        red_traits=red_traits,
    )
    actual_star = _pick_actual_star(raw, estimated_star)

    # 投手球季數據
    vs_r_word = _u32(raw, 0x1020)
    risp_word = _u32(raw, 0x1024)
    pitcher_stats = PitcherStats(
        games=_u16(raw, 0x10DE),
        games_started=_u16(raw, 0x103C),
        outs=_u16(raw, 0x10DA),
        cg=_u16(raw, 0x104A),
        sho=_u16(raw, 0x104C),
        qs=_u16(raw, 0x105C),
        hqs=_u16(raw, 0x105E),
        wins=_u16(raw, 0x1040),
        losses=_u16(raw, 0x1042),
        saves=_u16(raw, 0x1048),
        holds=_u16(raw, 0x104E),
        so=_u16(raw, 0x1036),
        bb=_u16(raw, 0x1028),
        hbp=_u16(raw, 0x1030),
        wp=_u16(raw, 0x1050),
        bf=_u16(raw, 0x1034),
        hits=_u16(raw, 0x102E),
        hr=_u16(raw, 0x102A),
        runs=_u16(raw, 0x1032),
        er=_u16(raw, 0x102C),
        sb_att=_u16(raw, 0x1038),
        sb_allowed=_u16(raw, 0x103A),
        vs_r_ab=vs_r_word & 0x7FF,
        vs_r_h=(vs_r_word >> 12) & 0x3FF,
        risp_ab=risp_word & 0x7FF,
        risp_h=(risp_word >> 12) & 0x3FF,
    )

    # 野手球季數據（經實測 5 名球員記憶體 Dump 交叉驗證）
    batter_sb = _u16(raw, 0x107A)
    batter_sb_att = _u16(raw, 0x107C)
    batter_stats = BatterStats(
        games=_u16(raw, 0x10CC),
        rbi=_u16(raw, 0x1064),
        doubles=_u16(raw, 0x1066),
        hr=_u16(raw, 0x1068),
        runs=_u16(raw, 0x106A),
        so=_u16(raw, 0x106C),
        triples=_u16(raw, 0x106E),
        singles=_u16(raw, 0x1070),
        bb=_u16(raw, 0x1072),
        pa=_u16(raw, 0x1074),
        sh=_u16(raw, 0x1076),
        sf=_u16(raw, 0x1078),
        sb=batter_sb,
        cs=max(0, batter_sb_att - batter_sb),
        hbp=_u16(raw, 0x1082),
    )

    growth_curve_id, growth_curve = parse_growth_curve(raw)
    player = Player(
        name=name,
        team_id=team_id,
        main_position=main_position,
        is_first_team=is_first_team,
        is_foreign=is_foreign,
        birth_year=birth_year,
        entry_year=entry_year,
        throws_left=throws_left,
        bats_left=bats_left,
        velocity=velocity,
        stamina=stamina,
        recovery=recovery,
        pitch_slots=pitch_slots,
        contact_r=contact_r,
        contact_l=contact_l,
        power=power,
        speed=speed,
        arm=arm,
        throwing=throwing,
        catching=catching,
        catcher_lead=catcher_lead,
        fielding=fielding,
        actual_star=actual_star,
        estimated_star=estimated_star,
        salary=_u32(raw, PLAYER_SALARY_OFFSET),
        prev_salary=_u32(raw, PLAYER_PREV_SALARY_OFFSET),
        growth_ceilings=parse_growth_ceilings(growth_raw),
        growth_curve_id=growth_curve_id,
        growth_curve=growth_curve,
        red_traits=red_traits,
        blue_traits=blue_traits,
        pitcher_stats=pitcher_stats,
        batter_stats=batter_stats,
        address=address,
        player_uid=_u32(raw, PLAYER_UID_OFFSET),
        draft_origin=DRAFT_ORIGIN_MAP.get(raw[DRAFT_ORIGIN_OFFSET], ""),
        squad_flag_raw=first_flag,
        pitcher_reg_flag=raw[0x139C] if (first_flag == 1 and raw[0x139C] in (0, 1)) else None,
        roster_index=raw[0x13A5],
        pitcher_aptitude=pitcher_aptitude,
        pitcher_defense=pitcher_defense,
        pitch_traits=pitch_traits,
        batting_style=batting_style,
        raw_abil=raw_abil,
    )
    classify_player(player)
    return player


def parse_draft_record(
    raw: bytes,
    address: int = 0,
    growth_raw: Optional[bytes] = None,
) -> Optional[Player]:
    """解析單筆選秀候選池 (team_id=57) 原始記憶體緩衝區，繞過球探迷霧讀取真實能力。"""
    if len(raw) < PLAYER_READ:
        return None
    if raw[0xA16] != DRAFT_POOL_TEAM_ID or raw[0xA17] != DRAFT_POOL_TEAM_ID:
        return None
    birth_year = _u16(raw, 0xA18)
    if not (1995 <= birth_year <= 2040):
        return None
    name = _parse_name(raw)
    if not name:
        return None

    fielding = {pos: raw[0x18 + idx] for idx, pos in enumerate(FIELDING_POSITIONS)}
    contact_r = raw[0x20]
    contact_l = raw[0x21]
    power = raw[0x22]
    speed = raw[0x23]
    arm = raw[0x24]
    throwing = raw[0x25]
    catching = raw[0x26]

    recovery = raw[0x27]
    pitcher_defense = raw[0x28]
    pitch_traits = _extract_pitch_traits(raw)
    batting_style = _extract_batting_style(raw)
    vel_sta = _u16(raw, 0x29)
    velocity = (vel_sta & 0x7F) + 80
    stamina = (vel_sta >> 7) & 0x7F

    apt_word = _u16(raw, 0x2A)
    pitcher_aptitude = {
        "SP": PITCHER_APTITUDE_RAW_MAP[(apt_word >> 6) & 0x07],
        "MR": PITCHER_APTITUDE_RAW_MAP[(apt_word >> 9) & 0x07],
        "CL": PITCHER_APTITUDE_RAW_MAP[(apt_word >> 12) & 0x07],
    }

    lead_idx = (raw[0x2C] >> 4) & 0x07
    catcher_lead = GS_GRADES[lead_idx]

    # 選秀池球種槽位 power/control 最高位含旗標，須以 0x3F / 0x07 遮罩取得真實值
    pitch_slots: list[PitchSlot] = []
    for idx in range(PITCH_SLOT_COUNT):
        base = 0x30 + idx * 3
        pid = raw[base]
        pwr = raw[base + 1] & 0x3F
        ctl = raw[base + 2] & 0x07
        if pid != PITCH_EMPTY_ID and pid <= PITCH_MAX_ID and pwr > 0:
            pitch_slots.append(PitchSlot(pitch_id=pid, power=pwr, control=ctl, slot_index=idx))

    is_foreign = bool(raw[0xA14] & 0x10)
    hand_byte = raw[0xA1F]
    throws_left = bool(hand_byte & 0x01)
    bats_left = ((hand_byte >> 1) & 0x03) in (1, 2)
    entry_year = _u16(raw, 0xA20)
    pos_code = (_u16(raw, 0xA30) >> 3) & 0x0F
    main_position = POSITION_MAP.get(pos_code, "P" if pos_code == 0 else "RF")

    raw_abil = bytes(raw[0x08 : 0x08 + ABIL_BYTES])
    red_traits = _extract_red_traits(raw)
    blue_traits = _extract_blue_traits(raw)
    estimated_star = _estimate_star(
        main_position=main_position,
        velocity=velocity,
        stamina=stamina,
        pitch_slots=pitch_slots,
        contact_r=contact_r,
        contact_l=contact_l,
        power=power,
        speed=speed,
        arm=arm,
        throwing=throwing,
        catching=catching,
        fielding=fielding,
        recovery=recovery,
        red_trait_count=len(red_traits),
        catcher_lead=catcher_lead,
        pitcher_defense=pitcher_defense,
        pitch_traits=pitch_traits,
        batting_style=batting_style,
        raw_abil=raw_abil,
        blue_traits=blue_traits,
        red_traits=red_traits,
    )

    growth_curve_id, growth_curve = parse_growth_curve(raw)
    player = Player(
        name=name,
        team_id=DRAFT_POOL_TEAM_ID,
        main_position=main_position,
        is_first_team=False,
        is_foreign=is_foreign,
        birth_year=birth_year,
        entry_year=entry_year,
        throws_left=throws_left,
        bats_left=bats_left,
        velocity=velocity,
        stamina=stamina,
        recovery=recovery,
        pitch_slots=pitch_slots,
        contact_r=contact_r,
        contact_l=contact_l,
        power=power,
        speed=speed,
        arm=arm,
        throwing=throwing,
        catching=catching,
        catcher_lead=catcher_lead,
        fielding=fielding,
        actual_star=None,
        estimated_star=estimated_star,
        growth_ceilings=parse_growth_ceilings(growth_raw),
        growth_curve_id=growth_curve_id,
        growth_curve=growth_curve,
        red_traits=red_traits,
        blue_traits=blue_traits,
        address=address,
        player_uid=_u32(raw, PLAYER_UID_OFFSET),
        draft_origin=DRAFT_ORIGIN_MAP.get(raw[DRAFT_ORIGIN_OFFSET], ""),
        pitcher_aptitude=pitcher_aptitude,
        pitcher_defense=pitcher_defense,
        pitch_traits=pitch_traits,
        batting_style=batting_style,
        raw_abil=raw_abil,
    )
    classify_player(player)
    return player


def parse_foreign_scout_record(
    raw: bytes,
    address: int = 0,
    growth_raw: Optional[bytes] = None,
) -> Optional[Player]:
    """解析新洋將球探池（球隊主動搜尋 / 未所屬洋將，team_id=57），支援 0xE90 精簡結構與完整記錄。"""
    if len(raw) < FOREIGN_SCOUT_STRIDE:
        return None
    tid = raw[0xA16]
    if tid != DRAFT_POOL_TEAM_ID or raw[0xA17] != DRAFT_POOL_TEAM_ID:
        return None
    if not (raw[0xA14] & 0x10):
        return None
    birth_year = _u16(raw, 0xA18)
    if not (1980 <= birth_year <= 2040):
        return None
    name = _parse_name(raw)
    if not name or name in _PLACEHOLDER_NAMES:
        return None

    fielding = {pos: raw[0x18 + idx] for idx, pos in enumerate(FIELDING_POSITIONS)}
    contact_r = raw[0x20]
    contact_l = raw[0x21]
    power = raw[0x22]
    speed = raw[0x23]
    arm = raw[0x24]
    throwing = raw[0x25]
    catching = raw[0x26]

    recovery = raw[0x27]
    pitcher_defense = raw[0x28]
    pitch_traits = _extract_pitch_traits(raw)
    batting_style = _extract_batting_style(raw)
    vel_sta = _u16(raw, 0x29)
    velocity = (vel_sta & 0x7F) + 80
    stamina = (vel_sta >> 7) & 0x7F

    apt_word = _u16(raw, 0x2A)
    pitcher_aptitude = {
        "SP": PITCHER_APTITUDE_RAW_MAP[(apt_word >> 6) & 0x07],
        "MR": PITCHER_APTITUDE_RAW_MAP[(apt_word >> 9) & 0x07],
        "CL": PITCHER_APTITUDE_RAW_MAP[(apt_word >> 12) & 0x07],
    }

    lead_idx = (raw[0x2C] >> 4) & 0x07
    catcher_lead = GS_GRADES[lead_idx]

    pitch_slots: list[PitchSlot] = []
    for idx in range(PITCH_SLOT_COUNT):
        base = 0x30 + idx * 3
        pid = raw[base]
        pwr = raw[base + 1] & 0x3F
        ctl = raw[base + 2] & 0x07
        if pid != PITCH_EMPTY_ID and pid <= PITCH_MAX_ID and pwr > 0:
            pitch_slots.append(PitchSlot(pitch_id=pid, power=pwr, control=ctl, slot_index=idx))

    hand_byte = raw[0xA1F]
    throws_left = bool(hand_byte & 0x01)
    bats_left = ((hand_byte >> 1) & 0x03) in (1, 2)
    entry_year = _u16(raw, 0xA20)
    pos_code = (_u16(raw, 0xA30) >> 3) & 0x0F
    main_position = POSITION_MAP.get(pos_code, "P" if pos_code == 0 else "RF")

    raw_abil = bytes(raw[0x08 : 0x08 + ABIL_BYTES])
    red_traits = _extract_red_traits(raw)
    blue_traits = _extract_blue_traits(raw)
    estimated_star = _estimate_star(
        main_position=main_position,
        velocity=velocity,
        stamina=stamina,
        pitch_slots=pitch_slots,
        contact_r=contact_r,
        contact_l=contact_l,
        power=power,
        speed=speed,
        arm=arm,
        throwing=throwing,
        catching=catching,
        fielding=fielding,
        recovery=recovery,
        red_trait_count=len(red_traits),
        catcher_lead=catcher_lead,
        pitcher_defense=pitcher_defense,
        pitch_traits=pitch_traits,
        batting_style=batting_style,
        raw_abil=raw_abil,
        blue_traits=blue_traits,
        red_traits=red_traits,
    )
    actual_star = _pick_actual_star(raw, estimated_star) if len(raw) >= PLAYER_READ else None
    salary = _u32(raw, PLAYER_SALARY_OFFSET) if len(raw) >= PLAYER_SALARY_OFFSET + 4 else 0

    growth_curve_id, growth_curve = parse_growth_curve(raw)
    player = Player(
        name=name,
        team_id=tid,
        main_position=main_position,
        is_first_team=False,
        is_foreign=True,
        birth_year=birth_year,
        entry_year=entry_year,
        throws_left=throws_left,
        bats_left=bats_left,
        velocity=velocity,
        stamina=stamina,
        recovery=recovery,
        pitch_slots=pitch_slots,
        contact_r=contact_r,
        contact_l=contact_l,
        power=power,
        speed=speed,
        arm=arm,
        throwing=throwing,
        catching=catching,
        catcher_lead=catcher_lead,
        fielding=fielding,
        actual_star=actual_star,
        estimated_star=estimated_star,
        salary=salary,
        growth_ceilings=parse_growth_ceilings(growth_raw),
        growth_curve_id=growth_curve_id,
        growth_curve=growth_curve,
        red_traits=red_traits,
        blue_traits=blue_traits,
        address=address,
        player_uid=_u32(raw, PLAYER_UID_OFFSET),
        pitcher_aptitude=pitcher_aptitude,
        market_type="FOREIGN_SCOUT",
        pitcher_defense=pitcher_defense,
        pitch_traits=pitch_traits,
        batting_style=batting_style,
        raw_abil=raw_abil,
    )
    classify_player(player)
    return player


def parse_market_record(
    raw: bytes,
    address: int = 0,
    growth_raw: Optional[bytes] = None,
    market_type_override: Optional[str] = None,
) -> Optional[Player]:
    """解析休賽季市場池 (stride=0x3120: 旅外歸國 / 國內FA / 自由契約) 單筆記錄。

    完整保留二刀流球員的投球與打擊雙向能力、球季數據與紅特，互不覆寫。
    """
    if len(raw) < PLAYER_READ:
        return None

    if market_type_override is not None:
        market_type = market_type_override
        mtype_code = (
            4 if market_type == "OVERSEAS_RETURN"
            else 1 if market_type == "DOMESTIC_FA"
            else 2 if market_type == "FREE_AGENT"
            else 0
        )
    else:
        if len(raw) < MARKET_POOL_STRIDE:
            return None
        mtype_code = _u32(raw, MARKET_TYPE_OFFSET)
        market_type = MARKET_TYPE_MAP.get(mtype_code, "")
        if not market_type:
            return None

    team_id = raw[0xA16]
    if not (0 <= team_id <= 11 or team_id == DRAFT_POOL_TEAM_ID):
        return None

    birth_year = _u16(raw, 0xA18)
    if not (1970 <= birth_year <= 2040):
        return None

    name = _parse_name(raw)
    if not name or name == "未初期化":
        return None

    # 守備適性 0x18..0x1F 與打擊/守備基礎值 0x20..0x26（永遠完整讀取）
    fielding = {pos: raw[0x18 + idx] for idx, pos in enumerate(FIELDING_POSITIONS)}
    contact_r = raw[0x20]
    contact_l = raw[0x21]
    power = raw[0x22]
    speed = raw[0x23]
    arm = raw[0x24]
    throwing = raw[0x25]
    catching = raw[0x26]

    # 回復力 0x27、投手守備 0x28、投球特性 0x28[22..30]、球速/體力 0x29、投手適性 0x2A、捕手引導 0x2C（永遠完整讀取）
    recovery = raw[0x27]
    pitcher_defense = raw[0x28]
    pitch_traits = _extract_pitch_traits(raw)
    batting_style = _extract_batting_style(raw)
    vel_sta = _u16(raw, 0x29)
    velocity = (vel_sta & 0x7F) + 80
    stamina = (vel_sta >> 7) & 0x7F

    apt_word = _u16(raw, 0x2A)
    pitcher_aptitude = {
        "SP": PITCHER_APTITUDE_RAW_MAP[(apt_word >> 6) & 0x07],
        "MR": PITCHER_APTITUDE_RAW_MAP[(apt_word >> 9) & 0x07],
        "CL": PITCHER_APTITUDE_RAW_MAP[(apt_word >> 12) & 0x07],
    }

    lead_idx = (raw[0x2C] >> 4) & 0x07
    catcher_lead = GS_GRADES[lead_idx]

    # 12 球種槽位 0x30..0x54（永遠完整讀取，不覆寫打擊資料）
    pitch_slots: list[PitchSlot] = []
    for idx in range(PITCH_SLOT_COUNT):
        base = 0x30 + idx * 3
        pid = raw[base]
        pwr = raw[base + 1]
        ctl = raw[base + 2]
        if (
            pid != PITCH_EMPTY_ID
            and pid <= PITCH_MAX_ID
            and pwr <= PITCH_MAX_POWER
            and ctl <= PITCH_MAX_CONTROL
        ):
            pitch_slots.append(PitchSlot(pitch_id=pid, power=pwr, control=ctl, slot_index=idx))

    is_foreign = bool(raw[0xA14] & 0x10)
    hand_byte = raw[0xA1F]
    throws_left = bool(hand_byte & 0x01)
    bats_left = ((hand_byte >> 1) & 0x03) in (1, 2)
    entry_year = _u16(raw, 0xA20)
    pos_code = (_u16(raw, 0xA30) >> 3) & 0x0F
    main_position = POSITION_MAP.get(pos_code, "P" if pos_code == 0 else "RF")

    # 旅外歸國 (mtype=4 / team_id=57) 無現役 NPB 所屬球團，不將歷史選秀隊 (0xA17) 誤歸為原隊；
    # 國內 FA (mtype=1) 直接讀取單一球員結構內的明確所屬球團位元組 raw[0xA16] (0..11)
    origin_team_id: Optional[int] = None
    if market_type != "OVERSEAS_RETURN" and 0 <= team_id <= 11:
        origin_team_id = team_id

    raw_abil = bytes(raw[0x08 : 0x08 + ABIL_BYTES])
    red_traits = _extract_red_traits(raw)
    blue_traits = _extract_blue_traits(raw)
    estimated_star = _estimate_star(
        main_position=main_position,
        velocity=velocity,
        stamina=stamina,
        pitch_slots=pitch_slots,
        contact_r=contact_r,
        contact_l=contact_l,
        power=power,
        speed=speed,
        arm=arm,
        throwing=throwing,
        catching=catching,
        fielding=fielding,
        recovery=recovery,
        red_trait_count=len(red_traits),
        catcher_lead=catcher_lead,
        pitcher_defense=pitcher_defense,
        pitch_traits=pitch_traits,
        batting_style=batting_style,
        raw_abil=raw_abil,
        blue_traits=blue_traits,
        red_traits=red_traits,
    )
    actual_star = _pick_actual_star(raw, estimated_star)

    # 投打實戰數據分開讀取至獨立結構，確保二刀流互不覆寫
    vs_r_word = _u32(raw, 0x1020)
    risp_word = _u32(raw, 0x1024)
    pitcher_stats = PitcherStats(
        games=_u16(raw, 0x10DE),
        games_started=_u16(raw, 0x103C),
        outs=_u16(raw, 0x10DA),
        cg=_u16(raw, 0x104A),
        sho=_u16(raw, 0x104C),
        qs=_u16(raw, 0x105C),
        hqs=_u16(raw, 0x105E),
        wins=_u16(raw, 0x1040),
        losses=_u16(raw, 0x1042),
        saves=_u16(raw, 0x1048),
        holds=_u16(raw, 0x104E),
        so=_u16(raw, 0x1036),
        bb=_u16(raw, 0x1028),
        hbp=_u16(raw, 0x1030),
        wp=_u16(raw, 0x1050),
        bf=_u16(raw, 0x1034),
        hits=_u16(raw, 0x102E),
        hr=_u16(raw, 0x102A),
        runs=_u16(raw, 0x1032),
        er=_u16(raw, 0x102C),
        sb_att=_u16(raw, 0x1038),
        sb_allowed=_u16(raw, 0x103A),
        vs_r_ab=vs_r_word & 0x7FF,
        vs_r_h=(vs_r_word >> 12) & 0x3FF,
        risp_ab=risp_word & 0x7FF,
        risp_h=(risp_word >> 12) & 0x3FF,
    )

    batter_sb = _u16(raw, 0x107A)
    batter_sb_att = _u16(raw, 0x107C)
    batter_stats = BatterStats(
        games=_u16(raw, 0x10CC),
        rbi=_u16(raw, 0x1064),
        doubles=_u16(raw, 0x1066),
        hr=_u16(raw, 0x1068),
        runs=_u16(raw, 0x106A),
        so=_u16(raw, 0x106C),
        triples=_u16(raw, 0x106E),
        singles=_u16(raw, 0x1070),
        bb=_u16(raw, 0x1072),
        pa=_u16(raw, 0x1074),
        sh=_u16(raw, 0x1076),
        sf=_u16(raw, 0x1078),
        sb=batter_sb,
        cs=max(0, batter_sb_att - batter_sb),
        hbp=_u16(raw, 0x1082),
    )

    growth_curve_id, growth_curve = parse_growth_curve(raw)
    player = Player(
        name=name,
        team_id=team_id,
        main_position=main_position,
        is_first_team=False,
        is_foreign=is_foreign,
        birth_year=birth_year,
        entry_year=entry_year,
        throws_left=throws_left,
        bats_left=bats_left,
        velocity=velocity,
        stamina=stamina,
        recovery=recovery,
        pitch_slots=pitch_slots,
        contact_r=contact_r,
        contact_l=contact_l,
        power=power,
        speed=speed,
        arm=arm,
        throwing=throwing,
        catching=catching,
        catcher_lead=catcher_lead,
        fielding=fielding,
        actual_star=actual_star,
        estimated_star=estimated_star,
        salary=_u32(raw, PLAYER_SALARY_OFFSET),
        prev_salary=_u32(raw, PLAYER_PREV_SALARY_OFFSET),
        growth_ceilings=parse_growth_ceilings(growth_raw),
        growth_curve_id=growth_curve_id,
        growth_curve=growth_curve,
        red_traits=red_traits,
        blue_traits=blue_traits,
        pitcher_stats=pitcher_stats,
        batter_stats=batter_stats,
        address=address,
        player_uid=_u32(raw, PLAYER_UID_OFFSET),
        pitcher_aptitude=pitcher_aptitude,
        market_type=market_type,
        market_status_raw=mtype_code,
        origin_team_id=origin_team_id,
        pitcher_defense=pitcher_defense,
        pitch_traits=pitch_traits,
        batting_style=batting_style,
        raw_abil=raw_abil,
    )
    classify_player(player)
    return player


def detect_season_year(players: list[Player]) -> int:
    """由全聯盟球員最大 birth_year + 18 自動推算球季年份。"""
    years = [p.birth_year for p in players if 1970 <= p.birth_year <= 2040]
    if not years:
        return DEFAULT_SEASON_YEAR
    return max(years) + 18


@dataclass(slots=True)
class _CandidatePool:
    """記憶體掃描發現的獨立候選資料庫實例。"""

    min_addr: int
    max_addr: int
    anchors: dict[int, tuple[int, int]]
    anchor_counts: dict[int, int]


def _summarize_user_team_features(players: list[Player]) -> dict[int, dict[str, int]]:
    """彙整各隊玩家專屬特徵：有效非零潛力人數與 0x1394 一軍/二軍分布。"""
    stats: dict[int, dict[str, int]] = {}
    for p in players:
        if not (0 <= p.team_id <= 11):
            continue
        bucket = stats.setdefault(
            p.team_id,
            {"total": 0, "first_exact": 0, "second_exact": 0, "valid_growth": 0},
        )
        bucket["total"] += 1
        if p.squad_flag_raw == 1:
            bucket["first_exact"] += 1
        elif p.squad_flag_raw == 2:
            bucket["second_exact"] += 1
        if p.growth_ceiling and p.growth_ceiling > 0:
            bucket["valid_growth"] += 1
    return stats


def load_last_team_id(prefs_path: Path = DEFAULT_USER_PREFS_PATH) -> Optional[int]:
    """讀取本地偏好快取 logs/user_prefs.json 的 last_team_id。"""
    try:
        data = json.loads(prefs_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    tid = data.get("last_team_id") if isinstance(data, dict) else None
    if isinstance(tid, int) and not isinstance(tid, bool) and 0 <= tid <= 11:
        return tid
    return None


def save_last_team_id(team_id: int, prefs_path: Path = DEFAULT_USER_PREFS_PATH) -> None:
    """將玩家手動選擇的球團 ID 寫入 logs/user_prefs.json。"""
    if not (0 <= team_id <= 11):
        return
    try:
        prefs_path.parent.mkdir(parents=True, exist_ok=True)
        prefs_path.write_text(
            json.dumps({"last_team_id": team_id}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass


def detect_user_team_id(
    players: list[Player],
    preferred_team_id: Optional[int] = None,
) -> Optional[int]:
    """雙重特徵偵測玩家操控球團：優先比對有效潛力上限人數，其次 0x1394 一軍/二軍完整分布，平手時採用本地記憶兜底。"""
    if not players:
        return None

    stats = _summarize_user_team_features(players)
    if not stats:
        return None

    def has_valid_squad(s: dict[str, int]) -> bool:
        return 15 <= s["first_exact"] <= 32 and 15 <= s["second_exact"] <= 60

    def score(tid: int) -> tuple[int, int, float, int]:
        s = stats[tid]
        total = s["total"]
        exact_total = s["first_exact"] + s["second_exact"]
        exact_ratio = exact_total / total if total > 0 else 0.0
        return (
            s["valid_growth"],
            1 if has_valid_squad(s) else 0,
            exact_ratio,
            -abs(total - 70),
        )

    candidates = [
        tid
        for tid, s in stats.items()
        if s["valid_growth"] > 0 or has_valid_squad(s)
    ]
    if not candidates:
        return None

    best_score = max(score(tid) for tid in candidates)
    tied = [tid for tid in candidates if score(tid) == best_score]
    if len(tied) > 1 and preferred_team_id in tied:
        return preferred_team_id
    return max(tied, key=lambda tid: stats[tid]["first_exact"] + stats[tid]["second_exact"])


class _MemoryBasicInformation(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", wintypes.DWORD),
        ("__alignment1", wintypes.DWORD),
        ("RegionSize", ctypes.c_size_t),
        ("State", wintypes.DWORD),
        ("Protect", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("__alignment2", wintypes.DWORD),
    ]


class ProspiMemoryLoader:
    """從執行中的 prospi-Win64-Shipping.exe 掃描並讀取球員資料。"""

    def __init__(
        self,
        process_name: str = PROCESS_NAME,
        log_path: Optional[Path | str] = None,
        prefs_path: Optional[Path | str] = None,
    ) -> None:
        self.process_name = process_name
        self.log_path = Path(log_path) if log_path is not None else DEFAULT_SCAN_LOG_PATH
        self.prefs_path = Path(prefs_path) if prefs_path is not None else DEFAULT_USER_PREFS_PATH
        self._pm = None

    def connect(self) -> None:
        if sys.platform != "win32":
            raise MemoryLoadError("僅支援 Windows 平台讀取遊戲記憶體。")
        try:
            import pymem  # type: ignore
        except ImportError as exc:
            raise MemoryLoadError("缺少 pymem 套件，請先安裝 pymem。") from exc

        try:
            self._pm = pymem.Pymem(self.process_name)
        except Exception as exc:
            raise MemoryLoadError(f"找不到執行中的 {self.process_name}。") from exc

    def close(self) -> None:
        if self._pm is not None:
            try:
                self._pm.close_process()
            except Exception:
                pass
            self._pm = None

    def _iter_writable_regions(
        self,
        start: int,
        end: int,
    ) -> Iterable[tuple[int, int]]:
        assert self._pm is not None
        kernel32 = ctypes.windll.kernel32
        virtual_query_ex = kernel32.VirtualQueryEx
        virtual_query_ex.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            ctypes.POINTER(_MemoryBasicInformation),
            ctypes.c_size_t,
        ]
        virtual_query_ex.restype = ctypes.c_size_t

        mbi = _MemoryBasicInformation()
        addr = start
        mbi_size = ctypes.sizeof(mbi)

        while addr < end:
            res = virtual_query_ex(
                self._pm.process_handle,
                ctypes.c_void_p(addr),
                ctypes.byref(mbi),
                mbi_size,
            )
            if res == 0:
                break
            base = mbi.BaseAddress or addr
            size = mbi.RegionSize
            if size == 0:
                break
            protect = mbi.Protect
            if (
                mbi.State == MEM_COMMIT
                and mbi.Type == MEM_PRIVATE
                and (protect & 0xFF) in WRITABLE_PROTECTS
                and not (protect & (PAGE_GUARD | PAGE_NOACCESS))
                and size >= PLAYER_READ
            ):
                yield base, size
            addr = base + size

    def _safe_read(self, address: int, size: int) -> Optional[bytes]:
        if self._pm is None or address <= 0:
            return None
        try:
            return self._pm.read_bytes(address, size)
        except Exception:
            return None

    def _read_growth_raw(self, addr: int) -> Optional[bytes]:
        """先驗證 addr + 0xB014 + 0x118 固定門檻簽章，吻合才讀取成長經驗值區段。"""
        sig_raw = self._safe_read(addr + GROWTH_THRESHOLD_SIG_OFFSET, 32)
        if not is_valid_growth_signature(sig_raw):
            return None
        return self._safe_read(addr + GROWTH_OFFSET, 40)

    def _is_same_team_at(self, addr: int, team_id: int) -> bool:
        raw = self._safe_read(addr, 0xA1A)
        return bool(raw and _is_valid_team_birth(raw, team_id))

    def _detect_stride(self, anchor_addr: int, team_id: int) -> Optional[int]:
        """優先測試 STRIDE=0x30D8 與備援步長，驗證 addr+stride 與 addr+2*stride 皆為同隊。"""
        for stride in (STRIDE, *FALLBACK_STRIDES):
            if self._is_same_team_at(anchor_addr + stride, team_id) and self._is_same_team_at(
                anchor_addr + 2 * stride, team_id
            ):
                return stride
        return None

    def _walk_team_block(
        self,
        anchor_addr: int,
        team_id: int,
        stride: int,
        scan_logger: Optional[logging.Logger] = None,
    ) -> list[Player]:
        """沿已驗證步長向前後走訪，直到連續 misses >= 40 為止。"""
        addresses: list[int] = [anchor_addr]

        for direction in (-1, 1):
            misses = 0
            step = 1
            while misses < 40 and step <= 400:
                addr = anchor_addr + direction * step * stride
                raw = self._safe_read(addr, PLAYER_READ)
                if raw and _is_valid_team_birth(raw, team_id):
                    addresses.append(addr)
                    misses = 0
                else:
                    misses += 1
                step += 1

        players: list[Player] = []
        for addr in sorted(set(addresses)):
            raw = self._safe_read(addr, PLAYER_READ)
            if not raw:
                if scan_logger is not None:
                    scan_logger.warning(
                        "解析異常 team_id=%d addr=0x%X: 無法讀取球員記錄 (%d bytes)",
                        team_id,
                        addr,
                        PLAYER_READ,
                    )
                continue
            growth_raw = self._read_growth_raw(addr)
            try:
                player = parse_player_record(raw, address=addr, growth_raw=growth_raw)
            except Exception as exc:
                if scan_logger is not None:
                    scan_logger.error(
                        "解析異常 team_id=%d addr=0x%X: %s",
                        team_id,
                        addr,
                        exc,
                    )
                continue
            if player is None:
                if scan_logger is not None:
                    scan_logger.warning(
                        "解析異常 team_id=%d addr=0x%X: %s",
                        team_id,
                        addr,
                        _diagnose_parse_failure(raw),
                    )
                continue
            if player.team_id != team_id:
                if scan_logger is not None:
                    scan_logger.warning(
                        "解析異常 team_id=%d addr=0x%X: 球團 ID 不符 (actual=%d)",
                        team_id,
                        addr,
                        player.team_id,
                    )
                continue
            players.append(player)
        self._apply_team_pitcher_slot_table(players, stride)
        return players

    def _apply_team_pitcher_slot_table(self, players: list[Player], stride: int) -> None:
        """讀取球團 team_base + 0x0E4F88 實際投手登錄槽位表（SP[0..5], RP[0..5], SU[0..1], CL[0]）。"""
        if not players or stride != STRIDE:
            return
        uid_map = {p.player_uid: p for p in players if p.player_uid != 0}
        if not uid_map:
            return
        team_base = min(p.address for p in players)
        tbl = self._safe_read(
            team_base + TEAM_PITCHER_SLOT_TABLE_OFFSET,
            TEAM_PITCHER_SLOT_COUNT * 8,
        )
        if not tbl or len(tbl) < TEAM_PITCHER_SLOT_COUNT * 8:
            return
        for slot_idx, role, order in TEAM_PITCHER_SLOT_LAYOUT:
            uid = struct.unpack_from("<I", tbl, slot_idx * 8)[0]
            if uid != 0 and uid in uid_map:
                p = uid_map[uid]
                p.assigned_role = role
                p.assigned_slot_order = order

    def _enrich_live_stars(
        self,
        players: list[Player],
        search_regions: list[tuple[int, int]],
        pool_min_addr: int,
        scan_logger: Optional[logging.Logger] = None,
    ) -> int:
        """從 12 球團實機即時星等表 (0x54-stride / 0x1780 team-stride) 補齊畫面真實星等。"""
        uid_map = {p.player_uid: p for p in players if p.player_uid != 0}
        if not uid_map:
            return 0

        # 蒐集每隊前段連續兩名球員的 (uid0, uid1) 作為低假陽性表頭簽章
        by_team: dict[int, list[Player]] = {}
        for p in players:
            if p.player_uid != 0:
                by_team.setdefault(p.team_id, []).append(p)
        sample_pairs: list[tuple[bytes, int]] = []
        for tplayers in by_team.values():
            tplayers.sort(key=lambda item: item.address)
            for idx in range(len(tplayers) - 1):
                if tplayers[idx + 1].address - tplayers[idx].address == STRIDE:
                    sample_pairs.append(
                        (
                            struct.pack("<I", tplayers[idx].player_uid),
                            tplayers[idx + 1].player_uid,
                        )
                    )
                    break

        table_anchor: Optional[int] = None

        # 快速路徑：先檢查 pool_min_addr + LIVE_STAR_POOL_HINT_OFFSET 附近
        hint_base = pool_min_addr + LIVE_STAR_POOL_HINT_OFFSET
        hint_block = self._safe_read(hint_base, 15 * LIVE_STAR_TEAM_STRIDE)
        if hint_block and len(hint_block) >= LIVE_STAR_TEAM_STRIDE:
            for team_slot in range(len(hint_block) // LIVE_STAR_TEAM_STRIDE):
                t_off = team_slot * LIVE_STAR_TEAM_STRIDE
                hits = 0
                for slot in range(min(5, LIVE_STAR_TEAM_MAX_SLOTS)):
                    e_off = t_off + slot * LIVE_STAR_ENTRY_STRIDE
                    if e_off + LIVE_STAR_UID_OFFSET + 4 > len(hint_block):
                        break
                    star_val = _u32(hint_block, e_off + LIVE_STAR_VALUE_OFFSET)
                    uid_val = _u32(hint_block, e_off + LIVE_STAR_UID_OFFSET)
                    if uid_val in uid_map and 1 <= star_val <= 999:
                        hits += 1
                if hits >= 2:
                    table_anchor = hint_base + t_off
                    break

        # 動態搜尋備援：優先在 pool_min_addr 所屬區段內以雙 UID 簽章定位 0x54-stride 表
        if table_anchor is None and sample_pairs:
            ordered_regions = sorted(
                search_regions,
                key=lambda r: (0 if r[0] <= pool_min_addr < r[0] + r[1] else 1, r[0]),
            )
            step_size = max(1, SCAN_CHUNK_SIZE - SCAN_CHUNK_OVERLAP)
            min_entry_tail = LIVE_STAR_ENTRY_STRIDE + 4
            for base, size in ordered_regions:
                off = 0
                while off < size and table_anchor is None:
                    rlen = min(SCAN_CHUNK_SIZE, size - off)
                    buf = self._safe_read(base + off, rlen)
                    if buf:
                        buf_len = len(buf)
                        for pat, next_uid in sample_pairs[:4]:
                            pos = 0
                            while True:
                                idx = buf.find(pat, pos)
                                if idx == -1 or idx + min_entry_tail > buf_len:
                                    break
                                if idx >= LIVE_STAR_UID_OFFSET:
                                    entry_off = idx - LIVE_STAR_UID_OFFSET
                                    star0 = _u32(buf, entry_off + LIVE_STAR_VALUE_OFFSET)
                                    uid1 = _u32(buf, idx + LIVE_STAR_ENTRY_STRIDE)
                                    star1 = _u32(
                                        buf,
                                        entry_off + LIVE_STAR_ENTRY_STRIDE + LIVE_STAR_VALUE_OFFSET,
                                    )
                                    if (
                                        uid1 == next_uid
                                        and 1 <= star0 <= 999
                                        and 1 <= star1 <= 999
                                    ):
                                        table_anchor = base + off + entry_off
                                        break
                                pos = idx + 4
                            if table_anchor is not None:
                                break
                    if off + rlen >= size:
                        break
                    off += step_size
                if table_anchor is not None:
                    break

        if table_anchor is None:
            return 0

        # 回推至該球團星等表首筆條目
        team_start = table_anchor
        for _ in range(LIVE_STAR_TEAM_MAX_SLOTS):
            prev_addr = team_start - LIVE_STAR_ENTRY_STRIDE
            prev_raw = self._safe_read(prev_addr, LIVE_STAR_UID_OFFSET + 4)
            if not prev_raw or len(prev_raw) < LIVE_STAR_UID_OFFSET + 4:
                break
            prev_uid = _u32(prev_raw, LIVE_STAR_UID_OFFSET)
            prev_star = _u32(prev_raw, LIVE_STAR_VALUE_OFFSET)
            if prev_uid in uid_map and 1 <= prev_star <= 999:
                team_start = prev_addr
            else:
                break

        # 沿 LIVE_STAR_TEAM_STRIDE (0x1780) 雙向走訪最多 15 個球團區塊
        matched_uids: set[int] = set()
        for k in range(-14, 15):
            ts = team_start + k * LIVE_STAR_TEAM_STRIDE
            raw_team = self._safe_read(ts, LIVE_STAR_TEAM_STRIDE)
            if not raw_team or len(raw_team) < LIVE_STAR_ENTRY_STRIDE:
                continue
            for slot in range(LIVE_STAR_TEAM_MAX_SLOTS):
                e_off = slot * LIVE_STAR_ENTRY_STRIDE
                if e_off + LIVE_STAR_UID_OFFSET + 4 > len(raw_team):
                    break
                star_val = _u32(raw_team, e_off + LIVE_STAR_VALUE_OFFSET)
                uid_val = _u32(raw_team, e_off + LIVE_STAR_UID_OFFSET)
                if uid_val in uid_map and 1 <= star_val <= 999:
                    target_player = uid_map[uid_val]
                    target_player.actual_star = star_val
                    if e_off + LIVE_STAR_GROWTH_F2_OFFSET + 4 <= len(raw_team):
                        f1, f2 = struct.unpack_from(
                            "<ff", raw_team, e_off + LIVE_STAR_GROWTH_F1_OFFSET
                        )
                        stage = classify_growth_stage(f1, f2)
                        if stage:
                            target_player.growth_stage = stage
                    matched_uids.add(uid_val)

        if scan_logger is not None and matched_uids:
            scan_logger.info(
                "實機即時星等表載入: 命中 %d/%d 人 (table_anchor=0x%X)",
                len(matched_uids),
                len(uid_map),
                team_start,
            )
        return len(matched_uids)

    def _count_team_block(self, anchor_addr: int, team_id: int, stride: int) -> int:
        """快速沿步長統計該 Anchor 區塊的同隊有效記錄數量，用於區分碎片與完整名單。"""
        count = 1
        for direction in (-1, 1):
            misses = 0
            step = 1
            while misses < 40 and step <= 400:
                addr = anchor_addr + direction * step * stride
                if self._is_same_team_at(addr, team_id):
                    count += 1
                    misses = 0
                else:
                    misses += 1
                step += 1
        return count

    def _find_or_create_pool(
        self,
        pools: list[_CandidatePool],
        anchor_addr: int,
    ) -> _CandidatePool:
        """依位址距離 (POOL_ADDR_GAP=0x2000000) 歸類至既有 Pool 或建立新 Pool。"""
        for pool in pools:
            if (pool.min_addr - POOL_ADDR_GAP) <= anchor_addr <= (pool.max_addr + POOL_ADDR_GAP):
                return pool
        pool = _CandidatePool(
            min_addr=anchor_addr,
            max_addr=anchor_addr,
            anchors={},
            anchor_counts={},
        )
        pools.append(pool)
        return pool

    def _has_solid_tid_near(
        self,
        pools: list[_CandidatePool],
        anchor_addr: int,
        tid: int,
        min_solid_count: int = 30,
    ) -> bool:
        """若該位址所屬 Pool 已收錄完整名單 (>= min_solid_count 人) 的球團 Anchor，直接略過。"""
        for pool in pools:
            if (pool.min_addr - POOL_ADDR_GAP) <= anchor_addr <= (pool.max_addr + POOL_ADDR_GAP):
                return tid in pool.anchors and pool.anchor_counts.get(tid, 0) >= min_solid_count
        return False

    def _collect_anchors_in_chunk(
        self,
        buf: bytes,
        chunk_base: int,
        target_set: set[int],
        pools: list[_CandidatePool],
    ) -> None:
        """單次掃描單一緩衝區，收集所有目標球團 (0..11) 的候選 Pool Anchor。"""
        buf_len = len(buf)
        for match in _BIRTH_HI_RE.finditer(buf, 0xA19):
            hi_pos = match.start()
            lo_byte = buf[hi_pos - 1]
            if lo_byte < 0xB2 or lo_byte > 0xF8:
                continue
            tid = buf[hi_pos - 3]
            if tid != buf[hi_pos - 2] or tid not in target_set:
                continue

            rec_start = hi_pos - 0xA19
            anchor_addr = chunk_base + rec_start
            if self._has_solid_tid_near(pools, anchor_addr, tid):
                continue

            if rec_start + PLAYER_READ <= buf_len:
                if not _ball_sig_ok(buf[rec_start + 0x30 : rec_start + 0x54]):
                    continue
            else:
                candidate = self._safe_read(anchor_addr, PLAYER_READ)
                if not candidate or not _ball_sig_ok(candidate[0x30:0x54]):
                    continue

            # 排除 addr - 0x1CB0 為同隊有效球員的次記錄位置
            if self._is_same_team_at(anchor_addr - REC_INNER, tid):
                continue
            stride = self._detect_stride(anchor_addr, tid)
            if stride is not None:
                pool = self._find_or_create_pool(pools, anchor_addr)
                new_count = self._count_team_block(anchor_addr, tid, stride)
                existing_count = pool.anchor_counts.get(tid, -1)
                if tid not in pool.anchors or (existing_count < 30 and new_count > existing_count):
                    pool.min_addr = min(pool.min_addr, anchor_addr)
                    pool.max_addr = max(pool.max_addr, anchor_addr)
                    pool.anchors[tid] = (anchor_addr, stride)
                    pool.anchor_counts[tid] = new_count

    def _discover_candidate_pools(
        self,
        regions: list[tuple[int, int]],
        target_set: set[int],
    ) -> list[_CandidatePool]:
        """單次遍歷指定可寫區段，收集候選資料庫 Pool（含 >256MB 大區段分塊讀取）。"""
        pools: list[_CandidatePool] = []
        if not target_set:
            return pools
        step_size = max(1, SCAN_CHUNK_SIZE - SCAN_CHUNK_OVERLAP)

        for base, size in regions:
            if size < PLAYER_READ:
                continue

            offset = 0
            while offset < size:
                read_len = min(SCAN_CHUNK_SIZE, size - offset)
                chunk_base = base + offset
                buf = self._safe_read(chunk_base, read_len)
                if buf:
                    self._collect_anchors_in_chunk(buf, chunk_base, target_set, pools)

                if offset + read_len >= size:
                    break
                offset += step_size
        return pools

    def _evaluate_candidate_pools(
        self,
        candidate_pools: list[_CandidatePool],
        targets: list[int],
        scan_logger: logging.Logger,
        start_index: int = 1,
    ) -> list[
        tuple[
            tuple[int, bool, int, int],
            int,
            _CandidatePool,
            list[Player],
            dict[int, list[Player]],
            int,
            int,
            int,
        ]
    ]:
        """走訪各候選 Pool 的球團名單並計算季賽評分。"""
        evaluated: list[
            tuple[
                tuple[int, bool, int, int],
                int,
                _CandidatePool,
                list[Player],
                dict[int, list[Player]],
                int,
                int,
                int,
            ]
        ] = []

        for offset_idx, pool in enumerate(candidate_pools):
            pool_idx = start_index + offset_idx
            dedup: dict[tuple[int, str, int], Player] = {}
            per_team: dict[int, list[Player]] = {}
            for tid in targets:
                anchor_info = pool.anchors.get(tid)
                if anchor_info is None:
                    continue
                anchor, stride = anchor_info
                team_players = self._walk_team_block(
                    anchor, tid, stride, scan_logger=scan_logger
                )
                per_team[tid] = team_players
                for player in team_players:
                    key = (player.team_id, player.name, player.birth_year)
                    prev = dedup.get(key)
                    if prev is None or (
                        (player.pitcher_stats.outs + player.batter_stats.pa)
                        > (prev.pitcher_stats.outs + prev.batter_stats.pa)
                    ):
                        dedup[key] = player

            pool_players = list(dedup.values())
            team_count = len(pool.anchors)
            inferred_year = detect_season_year(pool_players)
            total_stats = sum(
                p.pitcher_stats.outs + p.batter_stats.pa for p in pool_players
            )
            valid_growth_count = sum(
                1 for p in pool_players if p.growth_ceiling and p.growth_ceiling > 0
            )
            is_full_league = team_count == 12 and len(pool_players) >= 700
            score_key = (
                is_full_league,
                inferred_year,
                total_stats > 0,
                total_stats,
                len(pool_players),
                valid_growth_count,
            )
            scan_logger.info(
                "候選 Pool #%d: base=0x%X 隊數=%d 推算年份=%d 總人數=%d 總累積數據=%d 有效潛力人數=%d",
                pool_idx,
                pool.min_addr,
                len(pool.anchors),
                inferred_year,
                len(pool_players),
                total_stats,
                valid_growth_count,
            )
            if pool_players:
                evaluated.append(
                    (
                        score_key,
                        pool_idx,
                        pool,
                        pool_players,
                        per_team,
                        inferred_year,
                        total_stats,
                        valid_growth_count,
                    )
                )
        return evaluated

    def load_teams_with_detection(
        self,
        team_ids: Optional[Iterable[int]] = None,
    ) -> LoadResult:
        """兩階段掃描候選 Pool（優先主堆積區），自動評分選出季賽存檔庫並雙重偵測玩家球團。"""
        t_start = time.perf_counter()
        scan_logger, handler = _open_scan_logger(self.log_path)
        try:
            if self._pm is None:
                try:
                    self.connect()
                except Exception as exc:
                    scan_logger.error("程序連線失敗 (%s): %s", self.process_name, exc)
                    raise

            pid = getattr(self._pm, "process_id", None)
            pid_suffix = f" (PID={pid})" if pid is not None else ""
            scan_logger.info("程序連線成功: %s%s", self.process_name, pid_suffix)

            targets = list(team_ids) if team_ids is not None else list(TEAM_NAMES.keys())
            target_set = set(targets)

            # 第一階段：優先掃描遊戲主堆積區 (0x100000000..0x170000000)
            phase1_regions = [
                r
                for r in self._iter_writable_regions(PRIMARY_HEAP_START, PRIMARY_HEAP_END)
                if r[1] >= PLAYER_READ
            ]
            scan_logger.info(
                "第一階段優先熱區掃描開始: 區段數量=%d (範圍 0x%X..0x%X)",
                len(phase1_regions),
                PRIMARY_HEAP_START,
                PRIMARY_HEAP_END,
            )
            phase1_pools = self._discover_candidate_pools(phase1_regions, target_set)
            evaluated = self._evaluate_candidate_pools(
                phase1_pools, targets, scan_logger, start_index=1
            )

            has_season_pool = any(
                (inferred_year >= 2026 or total_stats > 0 or valid_growth_count > 0)
                for (_, _, _, _, _, inferred_year, total_stats, valid_growth_count) in evaluated
            )

            if has_season_pool:
                scan_logger.info("第二階段備援掃描: 略過 (第一階段已命中季賽存檔 Pool)")
                all_scan_regions = phase1_regions
            else:
                phase2_regions = [
                    r
                    for r in self._iter_writable_regions(0x10000, 0x7FFFFFFFFFFF)
                    if r[1] >= PLAYER_READ
                    and not (PRIMARY_HEAP_START <= r[0] < PRIMARY_HEAP_END)
                ]
                scan_logger.info(
                    "第二階段備援掃描開始: 區段數量=%d (第一階段未命中季賽 Pool)",
                    len(phase2_regions),
                )
                phase2_pools = self._discover_candidate_pools(phase2_regions, target_set)
                evaluated.extend(
                    self._evaluate_candidate_pools(
                        phase2_pools,
                        targets,
                        scan_logger,
                        start_index=len(phase1_pools) + 1,
                    )
                )
                all_scan_regions = phase1_regions + phase2_regions

            scan_logger.info("Multi-Pool 探索完成: 共評估 %d 個有效候選 Pool", len(evaluated))

            if evaluated:
                # 全聯盟掃描時，優先硬篩完整 12 隊且總人數 >= 700 的主資料庫 Pool，
                # 防止殘缺 UI 快取 Pool（如 7 隊 357 人）因零星潛力值搶勝。
                full_league_pools = [
                    item
                    for item in evaluated
                    if len(item[2].anchors) == 12 and len(item[3]) >= 700
                ]
                selection_pool = full_league_pools if (len(targets) == 12 and full_league_pools) else evaluated
                (
                    _,
                    win_idx,
                    win_pool,
                    players,
                    win_per_team,
                    season_year,
                    win_stats,
                    win_growth,
                ) = max(selection_pool, key=lambda item: item[0])
                scan_logger.info(
                    "選定季賽 Pool #%d: base=0x%X (推算年份=%d, 總累積數據=%d, 有效潛力人數=%d, 總人數=%d)",
                    win_idx,
                    win_pool.min_addr,
                    season_year,
                    win_stats,
                    win_growth,
                    len(players),
                )
                self._enrich_live_stars(players, all_scan_regions, win_pool.min_addr, scan_logger)
                for tid in targets:
                    team_name = TEAM_NAMES.get(tid, f"Team-{tid}")
                    anchor_info = win_pool.anchors.get(tid)
                    if anchor_info is None:
                        scan_logger.warning(
                            "球團掃描: team_id=%d (%s) 找不到 Anchor",
                            tid,
                            team_name,
                        )
                        continue
                    anchor, stride = anchor_info
                    team_players = win_per_team.get(tid, [])
                    first_count = sum(1 for p in team_players if p.is_first_team)
                    second_count = len(team_players) - first_count
                    scan_logger.info(
                        "球團掃描: team_id=%d (%s) anchor=0x%X stride=0x%X 總人數=%d (一軍=%d, 二軍=%d)",
                        tid,
                        team_name,
                        anchor,
                        stride,
                        len(team_players),
                        first_count,
                        second_count,
                    )
            else:
                players = []
                season_year = DEFAULT_SEASON_YEAR
                for tid in targets:
                    team_name = TEAM_NAMES.get(tid, f"Team-{tid}")
                    scan_logger.warning(
                        "球團掃描: team_id=%d (%s) 找不到 Anchor",
                        tid,
                        team_name,
                    )

            preferred_tid = load_last_team_id(self.prefs_path)
            detected_team = (
                detect_user_team_id(players, preferred_team_id=preferred_tid)
                if team_ids is None
                else None
            )
            elapsed_sec = time.perf_counter() - t_start

            scan_logger.info(
                "推算球季年份: %d (有效去重總人數=%d)",
                season_year,
                len(players),
            )
            if team_ids is not None:
                scan_logger.info("自動偵測玩家球團: 略過 (指定球團掃描，detected_team_id=None)")
            elif detected_team is not None:
                feat = _summarize_user_team_features(players).get(detected_team, {})
                scan_logger.info(
                    "自動偵測玩家球團: detected_team_id=%d (%s) 依據=[有效潛力=%d, 0x1394一軍=%d, 二軍=%d, last_team_id=%s]",
                    detected_team,
                    TEAM_NAMES.get(detected_team, f"Team-{detected_team}"),
                    feat.get("valid_growth", 0),
                    feat.get("first_exact", 0),
                    feat.get("second_exact", 0),
                    preferred_tid,
                )
            else:
                scan_logger.info("自動偵測玩家球團: 未判定 (detected_team_id=None)")
            scan_logger.info("總掃描耗時: elapsed_sec=%.3fs", elapsed_sec)

            return LoadResult(
                players=players,
                detected_team_id=detected_team,
                detected_season_year=season_year,
            )
        finally:
            scan_logger.removeHandler(handler)
            handler.close()

    def load_teams(self, team_ids: Optional[Iterable[int]] = None) -> list[Player]:
        """讀取指定球團（預設全 12 球團）球員資料。"""
        return self.load_teams_with_detection(team_ids).players

    def load_draft_pool(self, season_year: int = DEFAULT_SEASON_YEAR) -> list[Player]:
        """動態掃描遊戲主堆積區的選秀候選池 (team_id=57)，回傳當屆完整選秀名單（如 140 人）。"""
        if self._pm is None:
            self.connect()

        regions = [
            r
            for r in self._iter_writable_regions(PRIMARY_HEAP_START, PRIMARY_HEAP_END)
            if r[1] >= PLAYER_READ
        ]
        min_by = max(1995, season_year - 28)
        max_by = min(2040, season_year - 16)
        step_size = max(1, SCAN_CHUNK_SIZE - SCAN_CHUNK_OVERLAP)

        raw_hits: list[tuple[int, Player]] = []
        for base, size in regions:
            off = 0
            while off < size:
                rlen = min(SCAN_CHUNK_SIZE, size - off)
                buf = self._safe_read(base + off, rlen)
                if buf:
                    buf_len = len(buf)
                    for m in _BIRTH_HI_RE.finditer(buf, 0xA19):
                        hi = m.start()
                        if buf[hi - 3] != DRAFT_POOL_TEAM_ID or buf[hi - 2] != DRAFT_POOL_TEAM_ID:
                            continue
                        rec_s = hi - 0xA19
                        if rec_s < 0 or rec_s + PLAYER_READ > buf_len:
                            continue
                        by = struct.unpack_from("<H", buf, rec_s + 0xA18)[0]
                        if not (min_by <= by <= max_by):
                            continue
                        addr = base + off + rec_s
                        rec = buf[rec_s : rec_s + PLAYER_READ]
                        graw = self._read_growth_raw(addr)
                        p = parse_draft_record(rec, address=addr, growth_raw=graw)
                        if p is not None:
                            raw_hits.append((addr, p))
                if off + rlen >= size:
                    break
                off += step_size

        if not raw_hits:
            return []

        raw_hits.sort(key=lambda x: x[0])
        clusters: list[list[Player]] = []
        last_addr = -1
        for addr, p in raw_hits:
            if not clusters or (addr - last_addr) > 0x600000:
                clusters.append([p])
            else:
                clusters[-1].append(p)
            last_addr = addr

        best_pool: list[Player] = []
        best_key: tuple[int, int] = (-1, -1)
        for cl in clusters:
            dedup: dict[tuple[str, int], Player] = {}
            for p in cl:
                key = (p.name, p.birth_year)
                if key not in dedup:
                    dedup[key] = p
            pool_list = list(dedup.values())
            max_by_in_pool = max((p.birth_year for p in pool_list), default=0)
            score = (len(pool_list), max_by_in_pool)
            if score > best_key:
                best_key = score
                best_pool = pool_list

        # 遊戲動態配置 140 名選秀新秀時可能跨堆積區分裂（例如 100 人 + 40 人相距 > 6MB），
        # 且堆積區內可能同時存在靜態壓縮複本 (如 stride 0xE90) 與即時選秀會議物件群，
        # 兩者同在一個超大可寫區段內卻相距數百 MB。
        # 因此將全部叢集起點皆作為熱區提示傳入，並於未命中時備援掃描同區段其餘範圍，確保命中 0xA0 元資料表。
        hint_addr = min((p.address for p in best_pool if p.address != 0), default=None)
        cluster_anchors: list[int] = []
        if hint_addr is not None:
            cluster_anchors.append(hint_addr)
        for cl in clusters:
            cl_addr = min((p.address for p in cl if p.address != 0), default=0)
            if cl_addr != 0 and cl_addr not in cluster_anchors:
                cluster_anchors.append(cl_addr)
        all_candidates = [p for _, p in raw_hits]
        matched_meta = self._enrich_draft_metadata(
            all_candidates,
            regions,
            hint_addr=hint_addr,
            hint_addrs=cluster_anchors,
        )
        if matched_meta > 0:
            merged: dict[tuple[str, int], Player] = {}
            for p in all_candidates:
                if p.draft_meta_addr == 0:
                    continue
                key = (p.name, p.birth_year)
                prev = merged.get(key)
                if prev is None or (prev.draft_picked_round is not None and p.draft_picked_round is None):
                    merged[key] = p
            return [p for p in merged.values() if p.draft_picked_round is None]

        return best_pool

    def _enrich_draft_metadata(
        self,
        prospects: list[Player],
        search_regions: list[tuple[int, int]],
        *,
        hint_addr: Optional[int] = None,
        hint_addrs: Optional[Iterable[int]] = None,
    ) -> int:
        """從選秀會議遊戲內部 0xA0-stride 元資料表補齊未來★ (+0x18)、元資料位址與已指名狀態 (+0x0C)。"""
        addr_map = {
            p.address + DRAFT_META_PTR_ADJUST: p
            for p in prospects
            if p.address != 0
        }
        if not addr_map:
            return 0

        anchors: list[int] = []
        if hint_addrs is not None:
            for a in hint_addrs:
                if a and a not in anchors:
                    anchors.append(a)
        if hint_addr is not None and hint_addr not in anchors:
            anchors.insert(0, hint_addr)
        if not anchors:
            anchors.append(min(p.address for p in prospects if p.address != 0))

        # 第一階段：建立每個候選叢集前後 ±32MB 的合併熱區視窗（涵蓋所有叢集，避免單一靜態叢集遮蔽超大區段）
        hot_by_region: dict[int, list[tuple[int, int]]] = {}
        for anchor in anchors:
            for idx, (base, size) in enumerate(search_regions):
                if base <= anchor < base + size:
                    w_start = max(base, (anchor - 0x2000000) & ~0xFFF)
                    w_end = min(base + size, (anchor + 0x2000000 + 0xFFF) & ~0xFFF)
                    hot_by_region.setdefault(idx, []).append((w_start, w_end))
                    break

        hot_intervals: list[tuple[int, int]] = []
        merged_hot_by_region: dict[int, list[tuple[int, int]]] = {}
        for idx, spans in hot_by_region.items():
            spans.sort()
            merged_spans: list[tuple[int, int]] = []
            for s, e in spans:
                if merged_spans and s <= merged_spans[-1][1]:
                    merged_spans[-1] = (merged_spans[-1][0], max(merged_spans[-1][1], e))
                else:
                    merged_spans.append((s, e))
            merged_hot_by_region[idx] = merged_spans
            hot_intervals.extend(merged_spans)

        # 第二階段：若熱區視窗皆未命中，備援掃描各區段尚未涵蓋的剩餘範圍（絕不截斷放棄同區段其餘記憶體）
        fallback_intervals: list[tuple[int, int]] = []
        for idx, (base, size) in enumerate(search_regions):
            reg_end = base + size
            covered = merged_hot_by_region.get(idx)
            if not covered:
                fallback_intervals.append((base, reg_end))
                continue
            cur = base
            for s, e in covered:
                if cur < s:
                    fallback_intervals.append((cur, s))
                cur = max(cur, e)
            if cur < reg_end:
                fallback_intervals.append((cur, reg_end))

        step_size = max(1, SCAN_CHUNK_SIZE - SCAN_CHUNK_OVERLAP)
        matched = 0
        min_tail = DRAFT_META_INTEREST_OFFSET + 1
        addr_keys = addr_map.keys()

        def _scan_interval(scan_start: int, scan_end: int) -> None:
            nonlocal matched
            cur_addr = scan_start
            while cur_addr < scan_end and matched < len(addr_map):
                rlen = min(SCAN_CHUNK_SIZE, scan_end - cur_addr)
                buf = self._safe_read(cur_addr, rlen)
                if buf and len(buf) >= min_tail:
                    buf_len = len(buf)
                    n_q = (buf_len - min_tail) // 8 + 1
                    qview = memoryview(buf)[: n_q * 8].cast("Q")
                    if not addr_keys.isdisjoint(qview):
                        for q_idx, ptr in enumerate(qview):
                            target = addr_map.get(ptr)
                            if target is None or target.draft_meta_addr != 0:
                                continue
                            pos = q_idx * 8
                            tag = _u32(buf, pos + DRAFT_META_TAG_OFFSET)
                            f_star = _u16(buf, pos + DRAFT_META_FUTURE_STAR_OFFSET)
                            picked_byte = buf[pos + DRAFT_META_PICKED_ROUND_OFFSET]
                            if (
                                DRAFT_META_TAG_MIN <= tag <= DRAFT_META_TAG_MAX
                                and 100 <= f_star <= 999
                                and (picked_byte == DRAFT_META_UNPICKED_VALUE or 1 <= picked_byte <= 15)
                            ):
                                target.draft_meta_addr = cur_addr + pos
                                target.draft_picked_round = (
                                    None if picked_byte == DRAFT_META_UNPICKED_VALUE else picked_byte
                                )
                                target.draft_future_star = f_star
                                target.draft_attention = bool(
                                    buf[pos + DRAFT_META_TOURNAMENT_OFFSET] != 0
                                    or buf[pos + DRAFT_META_INTEREST_OFFSET] >= 16
                                )
                                matched += 1
                                if matched >= len(addr_map):
                                    break
                if cur_addr + rlen >= scan_end:
                    break
                cur_addr += step_size

        for scan_start, scan_end in hot_intervals:
            _scan_interval(scan_start, scan_end)
            if matched > 0:
                return matched

        for scan_start, scan_end in fallback_intervals:
            _scan_interval(scan_start, scan_end)
            if matched > 0:
                return matched

        return matched

    def sync_draft_pool(
        self,
        current_prospects: list[Player],
        season_year: int = DEFAULT_SEASON_YEAR,
    ) -> tuple[list[Player], list[Player]]:
        """輕量即時同步選秀池，自動偵測並剔除已被挑走的新秀。

        1. 若新秀已鎖定 0xA0 元資料位址 (draft_meta_addr)，優先直接讀取 +0x0C 判斷是否已被指名
           (0xFF=未指名，1..15=已於第N輪被球團挑走，< 2ms 完成全池同步)。
        2. 否則原地檢查原位址是否仍為 team_id=57 且姓名/出生年吻合 (< 5ms)。
        3. 若全數原位址失效（遊戲重新配置陣列），備援重掃當屆選秀池並以同屆交集比對剔除已選新秀；
           若已離開選秀畫面（交集為 0），則保留現有名單避免誤清空。
        """
        if not current_prospects:
            return [], []
        if self._pm is None:
            self.connect()

        remaining: list[Player] = []
        removed: list[Player] = []
        checked_in_place = 0
        meta_verified = 0

        for p in current_prospects:
            if p.address == 0:
                remaining.append(p)
                continue
            checked_in_place += 1

            # 1. 優先透過 0xA0 元資料 +0x0C 即時偵測選秀會議中的指名狀態
            if p.draft_meta_addr != 0:
                mraw = self._safe_read(p.draft_meta_addr, 0x10)
                if (
                    mraw
                    and len(mraw) >= 0x10
                    and struct.unpack_from("<Q", mraw, 0)[0] == p.address + DRAFT_META_PTR_ADJUST
                ):
                    meta_verified += 1
                    picked_byte = mraw[DRAFT_META_PICKED_ROUND_OFFSET]
                    if picked_byte == DRAFT_META_UNPICKED_VALUE:
                        remaining.append(p)
                    else:
                        p.draft_picked_round = picked_byte
                        removed.append(p)
                    continue

            # 2. 備援：檢查新秀本體位址是否仍維持 team_id=57
            raw = self._safe_read(p.address, 0xA20)
            if (
                raw
                and len(raw) >= 0xA1A
                and raw[0xA16] == DRAFT_POOL_TEAM_ID
                and raw[0xA17] == DRAFT_POOL_TEAM_ID
                and _u16(raw, 0xA18) == p.birth_year
                and _parse_name(raw) == p.name
            ):
                remaining.append(p)
            else:
                removed.append(p)

        # 若原地仍有有效新秀或元資料指標仍有效，代表陣列未搬移，直接回傳增量剔除結果
        if remaining or meta_verified > 0 or checked_in_place == 0:
            return remaining, removed

        # 全數原位址失效：可能遊戲重排陣列或已離開選秀畫面，重掃確認同屆交集
        fresh_pool = self.load_draft_pool(season_year=season_year)
        if not fresh_pool:
            return list(current_prospects), []

        fresh_by_key = {(p.name, p.birth_year): p for p in fresh_pool}
        overlap_count = sum(
            1 for p in current_prospects if (p.name, p.birth_year) in fresh_by_key
        )
        if overlap_count == 0:
            # 非同屆池（例如離開選秀畫面後僅剩靜態預設池），保留現有名單避免誤清空
            return list(current_prospects), []

        re_remaining: list[Player] = []
        re_removed: list[Player] = []
        for p in current_prospects:
            key = (p.name, p.birth_year)
            if key in fresh_by_key:
                re_remaining.append(fresh_by_key[key])
            else:
                re_removed.append(p)
        return re_remaining, re_removed

    def _is_market_slot_at(self, addr: int) -> bool:
        """快速檢查指定位址是否為有效的 0x3120 市場池記錄。"""
        raw = self._safe_read(addr, MARKET_POOL_STRIDE)
        if not raw or len(raw) < MARKET_POOL_STRIDE:
            return False
        mtype = _u32(raw, MARKET_TYPE_OFFSET)
        mstat = _u32(raw, MARKET_STATUS_OFFSET)
        if mtype not in MARKET_TYPE_MAP or not (1 <= mstat <= 20):
            return False
        tid = raw[0xA16]
        if not (0 <= tid <= 11 or tid == DRAFT_POOL_TEAM_ID):
            return False
        by = _u16(raw, 0xA18)
        if not (1970 <= by <= 2040):
            return False
        return bool(_parse_name(raw))

    def load_market_pool(self, include_free_agents: bool = False) -> list[Player]:
        """動態掃描遊戲主堆積區的休賽季市場池 (stride=0x3120: 旅外歸國 + 國內FA + 自由契約)。"""
        if self._pm is None:
            self.connect()

        regions = [
            r
            for r in self._iter_writable_regions(PRIMARY_HEAP_START, PRIMARY_HEAP_END)
            if r[1] >= MARKET_POOL_STRIDE
        ]
        step_size = max(1, SCAN_CHUNK_SIZE - SCAN_CHUNK_OVERLAP)
        anchors: list[int] = []
        visited_blocks: list[tuple[int, int]] = []

        for base, size in regions:
            off = 0
            while off < size:
                rlen = min(SCAN_CHUNK_SIZE, size - off)
                buf = self._safe_read(base + off, rlen)
                if buf:
                    buf_len = len(buf)
                    for m in _BIRTH_HI_RE.finditer(buf, 0xA19):
                        hi = m.start()
                        lo = buf[hi - 1]
                        if not (0xB2 <= lo <= 0xF8):
                            continue
                        rec_s = hi - 0xA19
                        if rec_s < 0 or rec_s + MARKET_POOL_STRIDE > buf_len:
                            continue
                        tid = buf[rec_s + 0xA16]
                        if not (0 <= tid <= 11 or tid == DRAFT_POOL_TEAM_ID):
                            continue
                        mtype = struct.unpack_from("<I", buf, rec_s + MARKET_TYPE_OFFSET)[0]
                        if mtype not in MARKET_TYPE_MAP:
                            continue
                        mstat = struct.unpack_from("<I", buf, rec_s + MARKET_STATUS_OFFSET)[0]
                        if not (1 <= mstat <= 20):
                            continue
                        addr = base + off + rec_s
                        if any(lo_a <= addr <= hi_a for lo_a, hi_a in visited_blocks):
                            continue
                        if not _parse_name(buf[rec_s : rec_s + PLAYER_READ]):
                            continue
                        if self._is_market_slot_at(addr + MARKET_POOL_STRIDE) or self._is_market_slot_at(
                            addr - MARKET_POOL_STRIDE
                        ):
                            anchors.append(addr)
                            visited_blocks.append((addr - 0x400000, addr + 0x400000))
                if off + rlen >= size:
                    break
                off += step_size

        if not anchors:
            return []

        priority_rank = {"OVERSEAS_RETURN": 3, "DOMESTIC_FA": 2, "FREE_AGENT": 1}
        best_pool: list[Player] = []
        best_score: tuple[int, int, int] = (-1, -1, -1)

        for anchor in anchors:
            addrs = [anchor]
            for direction in (-1, 1):
                misses = 0
                step = 1
                while misses < 8 and step <= 300:
                    addr = anchor + direction * step * MARKET_POOL_STRIDE
                    if self._is_market_slot_at(addr):
                        addrs.append(addr)
                        misses = 0
                    else:
                        misses += 1
                    step += 1

            block_dedup: dict[tuple[str, int], Player] = {}
            for addr in sorted(set(addrs)):
                raw = self._safe_read(addr, MARKET_POOL_STRIDE)
                if not raw or len(raw) < MARKET_POOL_STRIDE:
                    continue
                graw = self._read_growth_raw(addr)
                p = parse_market_record(raw, address=addr, growth_raw=graw)
                if p is None:
                    continue
                key = (p.name, p.birth_year)
                prev = block_dedup.get(key)
                if prev is None or (
                    priority_rank.get(p.market_type, 0),
                    p.sort_star,
                ) > (
                    priority_rank.get(prev.market_type, 0),
                    prev.sort_star,
                ):
                    block_dedup[key] = p

            block_players = list(block_dedup.values())
            # 區分真實休賽季市場池 (具實機實際★且年俸 > 420) 與靜態引退/OB池 (actual_star=None, sal=420)
            active_real_count = sum(
                1 for p in block_players if p.actual_star is not None and p.salary > 420
            )
            market_core_count = sum(
                1
                for p in block_players
                if p.market_type in ("OVERSEAS_RETURN", "DOMESTIC_FA")
                and (p.actual_star is not None or p.salary > 420)
            )
            score = (active_real_count, market_core_count, len(block_players))
            if score > best_score and active_real_count > 0:
                best_score = score
                best_pool = block_players

        if not best_pool:
            return []

        result = [
            p
            for p in best_pool
            if include_free_agents or p.market_type in ("OVERSEAS_RETURN", "DOMESTIC_FA")
        ]
        result.sort(
            key=lambda p: (priority_rank.get(p.market_type, 0), p.sort_star, p.salary),
            reverse=True,
        )
        return result

    def _attach_free_agent_ask_salaries(self, free_agents: list[Player]) -> int:
        """掃描 0x80-stride 談約表並寫入每位自由合約選手的明確期望年俸 (ask_salary，單位：万円)。"""
        if not free_agents or self._pm is None:
            return 0
        addr_map = {p.address: p for p in free_agents if p.address > 0}
        if not addr_map:
            return 0

        # 以自由合約球員的三重指標簽章 (addr + 0x08 連續 3 次) 精準定位 0x80-stride 談約表起點 (+0x00)
        sample_targets = [
            struct.pack("<QQQ", a + MARKET_NEG_PTR_ADJUST, a + MARKET_NEG_PTR_ADJUST, a + MARKET_NEG_PTR_ADJUST)
            for a in list(addr_map.keys())[:5]
        ]
        regions = [
            r
            for r in self._iter_writable_regions(PRIMARY_HEAP_START, PRIMARY_HEAP_END)
            if r[1] >= MARKET_NEG_ENTRY_STRIDE
        ]
        step_size = max(1, SCAN_CHUNK_SIZE - SCAN_CHUNK_OVERLAP)
        table_anchor: Optional[int] = None

        for base, size in regions:
            off = 0
            while off < size and table_anchor is None:
                rlen = min(SCAN_CHUNK_SIZE, size - off)
                buf = self._safe_read(base + off, rlen)
                if buf:
                    buf_len = len(buf)
                    for pat in sample_targets:
                        pos = 0
                        while True:
                            idx = buf.find(pat, pos)
                            if idx == -1 or idx + MARKET_NEG_ENTRY_STRIDE > buf_len:
                                break
                            ask = struct.unpack_from("<I", buf, idx + MARKET_NEG_ASK_OFFSET)[0]
                            if 100 <= ask <= 500_000:
                                table_anchor = base + off + idx
                                break
                            pos = idx + 8
                        if table_anchor is not None:
                            break
                if off + rlen >= size:
                    break
                off += step_size
            if table_anchor is not None:
                break

        if table_anchor is None:
            return 0

        matched = 0
        for direction in (-1, 1):
            misses = 0
            step = 0 if direction == 1 else 1
            while misses < 5 and step <= 250:
                entry_addr = table_anchor + direction * step * MARKET_NEG_ENTRY_STRIDE
                raw = self._safe_read(entry_addr, MARKET_NEG_ENTRY_STRIDE)
                if raw and len(raw) == MARKET_NEG_ENTRY_STRIDE:
                    p0, p1 = struct.unpack_from("<QQ", raw, 0)
                    rec_addr = p0 - MARKET_NEG_PTR_ADJUST
                    if p0 == p1 and rec_addr in addr_map:
                        target_p = addr_map[rec_addr]
                        ask = _u32(raw, MARKET_NEG_ASK_OFFSET)
                        if ask > 0:
                            target_p.ask_salary = ask
                            matched += 1
                        misses = 0
                    else:
                        misses += 1
                else:
                    misses += 1
                step += 1
        return matched

    def load_free_agent_pool(self) -> list[Player]:
        """掃描「和自由合約選手談約」市場池 (market_status_raw in 2, 3) 並萃取明確期望年俸 (Ask Salary)。"""
        all_market = self.load_market_pool(include_free_agents=True)
        free_agents = [p for p in all_market if p.market_type == "FREE_AGENT"]
        if not free_agents:
            return []
        self._attach_free_agent_ask_salaries(free_agents)
        # 若尚未進入談約畫面導致談約表未建立，以現年俸兜底
        for p in free_agents:
            if p.ask_salary <= 0:
                p.ask_salary = p.salary
        free_agents.sort(key=lambda p: (not p.is_foreign, p.sort_star, -p.ask_salary), reverse=True)
        return free_agents

    def load_foreign_scout_pool(self, season_year: int = DEFAULT_SEASON_YEAR) -> list[Player]:
        """動態掃描「新外国人選手獲得」球隊主動搜尋洋將池（team_id=57, 0xE90 精簡槽位，排除 WBC 國家隊靜態庫）。"""
        if self._pm is None:
            self.connect()

        regions = [
            r
            for r in self._iter_writable_regions(PRIMARY_HEAP_START, PRIMARY_HEAP_END)
            if r[1] >= FOREIGN_SCOUT_STRIDE
        ]
        min_by = max(1980, season_year - 40)
        max_by = min(2040, season_year - 17)
        step_size = max(1, SCAN_CHUNK_SIZE - SCAN_CHUNK_OVERLAP)

        def _is_scout_neighbor(buf_view: bytes, neighbor_s: int) -> bool:
            if neighbor_s < 0 or neighbor_s + 0xA1A > len(buf_view):
                return False
            nt1 = buf_view[neighbor_s + 0xA16]
            nt2 = buf_view[neighbor_s + 0xA17]
            if nt1 == FOREIGN_SCOUT_EMPTY_TEAM_ID and nt2 == FOREIGN_SCOUT_EMPTY_TEAM_ID:
                return True
            if nt1 == DRAFT_POOL_TEAM_ID and nt2 == DRAFT_POOL_TEAM_ID and (buf_view[neighbor_s + 0xA14] & 0x10):
                return True
            return False

        raw_hits: list[tuple[int, bool, Player]] = []
        for base, size in regions:
            off = 0
            while off < size:
                rlen = min(SCAN_CHUNK_SIZE, size - off)
                buf = self._safe_read(base + off, rlen)
                if buf:
                    buf_len = len(buf)
                    for m in _BIRTH_HI_RE.finditer(buf, 0xA19):
                        hi = m.start()
                        # 嚴格限定 team_id=57（排除 tid=32..55 的 WBC / 國際賽靜態國家隊資料庫）
                        if buf[hi - 3] != DRAFT_POOL_TEAM_ID or buf[hi - 2] != DRAFT_POOL_TEAM_ID:
                            continue
                        rec_s = hi - 0xA19
                        if rec_s < 0 or rec_s + FOREIGN_SCOUT_STRIDE > buf_len:
                            continue
                        if not (buf[rec_s + 0xA14] & 0x10):
                            continue
                        by = struct.unpack_from("<H", buf, rec_s + 0xA18)[0]
                        if not (min_by <= by <= max_by):
                            continue
                        addr = base + off + rec_s
                        is_compact = _is_scout_neighbor(buf, rec_s + FOREIGN_SCOUT_STRIDE) or _is_scout_neighbor(
                            buf, rec_s - FOREIGN_SCOUT_STRIDE
                        )
                        if is_compact:
                            # 0xE90 精簡槽位不可越界讀取 0xEEC / 0x0F28 或 +0xB054，避免讀入下一名洋將雜訊
                            rec = buf[rec_s : rec_s + FOREIGN_SCOUT_STRIDE]
                            graw = None
                        else:
                            if rec_s + PLAYER_READ > buf_len:
                                continue
                            rec = buf[rec_s : rec_s + PLAYER_READ]
                            graw = self._read_growth_raw(addr)
                        p = parse_foreign_scout_record(rec, address=addr, growth_raw=graw)
                        if p is not None:
                            raw_hits.append((addr, is_compact, p))
                if off + rlen >= size:
                    break
                off += step_size

        if not raw_hits:
            return []

        raw_hits.sort(key=lambda x: x[0])
        clusters: list[list[tuple[int, bool, Player]]] = []
        last_addr = -1
        for item in raw_hits:
            addr = item[0]
            if not clusters or (addr - last_addr) > 0x600000:
                clusters.append([item])
            else:
                clusters[-1].append(item)
            last_addr = addr

        best_pool: list[Player] = []
        best_key: tuple[int, int, int, int] = (-1, -1, -1, -1)
        for cl in clusters:
            dedup: dict[tuple[str, int], Player] = {}
            compact_hits = 0
            for _, is_compact, p in cl:
                if is_compact:
                    compact_hits += 1
                key = (p.name, p.birth_year)
                if key not in dedup:
                    dedup[key] = p
            pool_list = list(dedup.values())
            max_by_in_pool = max((p.birth_year for p in pool_list), default=0)
            min_addr = cl[0][0]
            # 優先選擇 0xE90 球隊主動搜尋表（即使僅找到 1~10 人），次依人數、出生年與較低季賽存檔位址排序
            score = (1 if compact_hits > 0 else 0, len(pool_list), max_by_in_pool, -min_addr)
            if score > best_key:
                best_key = score
                best_pool = pool_list

        return best_pool


def generate_sample_players() -> list[Player]:
    """產生內建範例球員資料，供無遊戲執行時測試 UI 與排序篩選。"""
    samples = [
        Player(
            name="大谷 翔平",
            team_id=11,
            main_position="P",
            is_first_team=True,
            squad_flag_raw=1,
            birth_year=1994,
            entry_year=2013,
            throws_left=False,
            bats_left=True,
            velocity=164,
            stamina=84,
            pitch_slots=[
                PitchSlot(0, 60, 6),
                PitchSlot(4, 56, 5),
                PitchSlot(12, 54, 5),
                PitchSlot(6, 44, 5),
            ],
            contact_r=82,
            contact_l=78,
            power=98,
            speed=86,
            arm=90,
            throwing=82,
            catching=68,
            catcher_lead="E",
            fielding={"C": 0, "1B": 35, "2B": 0, "3B": 0, "SS": 0, "LF": 55, "CF": 40, "RF": 65},
            actual_star=920,
            estimated_star=910,
            growth_ceilings=[95, 98, 92, 90, 88, 85, 84, 80],
            red_traits=["strikeout"],
            pitcher_stats=PitcherStats(
                games=23, games_started=23, outs=426, qs=17, hqs=11,
                wins=13, losses=4, so=185, bb=42, hbp=5, bf=575,
                hits=102, hr=12, runs=40, er=36, sb_att=8, sb_allowed=3,
                vs_r_ab=270, vs_r_h=48, risp_ab=80, risp_h=14,
            ),
            batter_stats=BatterStats(
                games=138, pa=610, bb=85, hr=44, hbp=6, rbi=105,
                so=142, singles=83, runs=108, triples=5, sb=24, doubles=30,
            ),
        ),
        Player(
            name="山本 由伸",
            team_id=6,
            main_position="P",
            is_first_team=True,
            squad_flag_raw=1,
            birth_year=1998,
            entry_year=2017,
            throws_left=False,
            bats_left=False,
            velocity=159,
            stamina=86,
            pitch_slots=[
                PitchSlot(0, 58, 7),
                PitchSlot(6, 54, 6),
                PitchSlot(12, 56, 6),
                PitchSlot(3, 48, 6),
            ],
            contact_r=22,
            contact_l=20,
            power=25,
            speed=50,
            arm=72,
            throwing=76,
            catching=70,
            fielding={"C": 0, "1B": 0, "2B": 0, "3B": 0, "SS": 0, "LF": 0, "CF": 0, "RF": 0},
            actual_star=890,
            estimated_star=875,
            growth_ceilings=[92, 94, 90, 88, 85, 84, 82, 80],
            red_traits=[],
            pitcher_stats=PitcherStats(
                games=24, games_started=24, outs=510, cg=3, sho=2, qs=20, hqs=15,
                wins=16, losses=5, so=178, bb=30, hbp=4, bf=650,
                hits=118, hr=6, runs=30, er=26, sb_att=10, sb_allowed=2,
                vs_r_ab=320, vs_r_h=58, risp_ab=70, risp_h=12,
            ),
        ),
        Player(
            name="大勢",
            team_id=0,
            main_position="P",
            is_first_team=True,
            squad_flag_raw=1,
            birth_year=1999,
            entry_year=2022,
            throws_left=False,
            bats_left=False,
            velocity=158,
            stamina=42,
            pitch_slots=[
                PitchSlot(0, 56, 4),
                PitchSlot(4, 48, 4),
                PitchSlot(12, 46, 3),
            ],
            contact_r=15,
            contact_l=15,
            power=18,
            speed=45,
            actual_star=745,
            estimated_star=740,
            growth_ceilings=[86, 84, 80, 78, 72, 70, 68, 65],
            red_traits=["hr_prone"],
            pitcher_stats=PitcherStats(
                games=52, games_started=0, outs=156, saves=34, holds=4,
                wins=2, losses=3, so=68, bb=16, hbp=2, bf=208,
                hits=36, hr=5, runs=14, er=12, sb_att=8, sb_allowed=7,
                vs_r_ab=105, vs_r_h=17, risp_ab=35, risp_h=6,
            ),
        ),
        Player(
            name="今永 昇太",
            team_id=5,
            main_position="P",
            is_first_team=True,
            squad_flag_raw=1,
            birth_year=1993,
            entry_year=2016,
            throws_left=True,
            bats_left=True,
            velocity=153,
            stamina=78,
            pitch_slots=[
                PitchSlot(0, 52, 6),
                PitchSlot(4, 48, 5),
                PitchSlot(10, 46, 5),
            ],
            actual_star=None,
            estimated_star=810,
            growth_ceilings=[85, 84, 80, 78, 75, 74, 72, 70],
            red_traits=["hr_prone"],
            pitcher_stats=PitcherStats(
                games=22, games_started=22, outs=444, qs=16,
                wins=12, losses=6, so=174, bb=24, hbp=3, bf=580,
                hits=125, hr=16, runs=46, er=44, sb_att=6, sb_allowed=2,
                vs_r_ab=410, vs_r_h=85, risp_ab=75, risp_h=18,
            ),
        ),
        Player(
            name="村上 宗隆",
            team_id=4,
            main_position="3B",
            is_first_team=True,
            squad_flag_raw=1,
            birth_year=2000,
            entry_year=2018,
            throws_left=False,
            bats_left=True,
            velocity=125,
            stamina=20,
            contact_r=72,
            contact_l=68,
            power=96,
            speed=66,
            arm=74,
            throwing=64,
            catching=58,
            fielding={"C": 0, "1B": 62, "2B": 0, "3B": 66, "SS": 0, "LF": 0, "CF": 0, "RF": 0},
            actual_star=865,
            estimated_star=850,
            growth_ceilings=[92, 96, 88, 80, 78, 74, 70, 68],
            red_traits=["strikeout"],
            batter_stats=BatterStats(
                games=140, pa=605, bb=96, hr=38, hbp=8, rbi=98,
                so=165, singles=69, runs=88, triples=1, sb=8, doubles=26,
            ),
        ),
        Player(
            name="近藤 健介",
            team_id=8,
            main_position="LF",
            is_first_team=True,
            squad_flag_raw=1,
            birth_year=1993,
            entry_year=2012,
            throws_left=False,
            bats_left=True,
            contact_r=90,
            contact_l=86,
            power=82,
            speed=68,
            arm=72,
            throwing=70,
            catching=74,
            catcher_lead="C",
            fielding={"C": 45, "1B": 0, "2B": 0, "3B": 0, "SS": 0, "LF": 74, "CF": 58, "RF": 72},
            actual_star=875,
            estimated_star=860,
            growth_ceilings=[94, 88, 84, 76, 74, 72, 70, 68],
            red_traits=[],
            batter_stats=BatterStats(
                games=136, pa=580, bb=98, hr=24, hbp=7, rbi=86,
                so=95, singles=92, runs=84, triples=2, sb=5, doubles=34,
            ),
        ),
        Player(
            name="度會 隆輝",
            team_id=5,
            main_position="RF",
            is_first_team=False,
            squad_flag_raw=2,
            birth_year=2002,
            entry_year=2024,
            throws_left=False,
            bats_left=True,
            contact_r=70,
            contact_l=62,
            power=66,
            speed=78,
            arm=70,
            throwing=66,
            catching=64,
            fielding={"C": 0, "1B": 0, "2B": 40, "3B": 42, "SS": 0, "LF": 56, "CF": 52, "RF": 66},
            actual_star=610,
            estimated_star=605,
            growth_ceilings=[88, 84, 82, 80, 76, 74, 72, 70],
            red_traits=[],
            batter_stats=BatterStats(
                games=48, pa=195, bb=18, hr=6, hbp=2, rbi=24,
                so=34, singles=33, runs=28, triples=3, sb=9, doubles=10,
            ),
        ),
    ]
    for p in samples:
        classify_player(p)
    return samples
