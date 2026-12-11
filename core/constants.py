"""職棒野球魂 2026 常數與對照表 (pmanager 02 已驗證結構)。"""

from __future__ import annotations

PROCESS_NAME = "prospi-Win64-Shipping.exe"

# 記錄結構與步長
STRIDE = 0x30D8
FALLBACK_STRIDES = (0x1CB0, 0x2DB0, 0x3CA0)
REC_INNER = 0x1CB0
PLAYER_READ = 0x1400
GROWTH_OFFSET = 0xB014 + 0x40

# 熱區搜尋與分塊讀取常數
HOT_REGION_START = 0x100000000
HOT_REGION_END = 0x130000000
SCAN_CHUNK_SIZE = 32 * 1024 * 1024  # 32MB
SCAN_CHUNK_OVERLAP = 0x1000

# 球種槽位常數
PITCH_SLOT_COUNT = 12
PITCH_EMPTY_ID = 37
PITCH_MAX_ID = 45
PITCH_MAX_POWER = 63
PITCH_MAX_CONTROL = 7

# 捕手引導 / 控球評級與對應分數
GS_GRADES = ("G", "F", "E", "D", "C", "B", "A", "S")
GS_TO_SCORE = (15, 25, 35, 48, 62, 75, 85, 95)

# 潛力上限經驗值換算表
GROWTH_THRESHOLDS = (51000, 30000, 16000, 8000, 4000, 2000, 400, 0)
GROWTH_BASE = (90, 80, 70, 60, 50, 40, 20, 0)
GROWTH_DENOM = (2400, 2100, 1400, 800, 400, 200, 80, 20)

# 守備位置 (0xA30: (pos_idx >> 3) & 0xF)
POSITION_MAP: dict[int, str] = {
    0: "P",
    1: "C",
    2: "1B",
    3: "2B",
    4: "3B",
    5: "SS",
    6: "LF",
    7: "CF",
    8: "RF",
}

FIELDING_POSITIONS = ("C", "1B", "2B", "3B", "SS", "LF", "CF", "RF")

POSITION_LABELS_ZH: dict[str, str] = {
    "P": "投手",
    "SP": "先發投手",
    "RP": "中繼投手",
    "SU": "布局投手",
    "CL": "終結者",
    "C": "捕手",
    "1B": "一壘手",
    "2B": "二壘手",
    "3B": "三壘手",
    "SS": "游擊手",
    "LF": "左外野",
    "CF": "中外野",
    "RF": "右外野",
    "DH": "指定打擊",
}

# 投手角色適性符號配色 (底色, 字色)
APTITUDE_COLORS: dict[str, tuple[str, str]] = {
    "◎": ("#db2777", "#ffffff"),
    "○": ("#ea580c", "#ffffff"),
    "△": ("#eab308", "#111827"),
    "-": ("#334155", "#94a3b8"),
}

APTITUDE_RANK: dict[str, int] = {"◎": 3, "○": 2, "△": 1, "-": 0}

# 0x2A..0x2B 3-bit 投手適性原始值 (0..7) -> 遊戲適性符號對照表
# 經實機 11 名球員交叉驗證：0..1=-, 2=△, 3..5=○, 6..7=◎
PITCHER_APTITUDE_RAW_MAP: tuple[str, ...] = ("-", "-", "△", "○", "○", "○", "◎", "◎")

# 球員唯一 ID 與球團投手登錄槽位表（經實機 4 球團 + 動態對調 Diff 驗證）
PLAYER_UID_OFFSET = 0x08F8  # <I (uint32)
PLAYER_GROWTH_CURVE_OFFSET = 0x0E60  # u8 & 0x07: 成長曲線 (經實機 13 名中日球員與全聯盟 788 人驗證)
PLAYER_GROWTH_CURVE_MASK = 0x07
GROWTH_CURVE_MAP: dict[int, str] = {
    0: "普通",
    1: "早熟",
    2: "晚成",
    3: "超晚成",
    4: "特殊",
    5: "兩階段",
}
GROWTH_STAGE_ORDER: dict[str, int] = {
    "成長期": 1,
    "全盛期": 2,
    "衰退期": 3,
}
GROWTH_CURVE_ORDER: dict[str, int] = {
    "早熟": 1,
    "普通": 2,
    "晚成": 3,
    "超晚成": 4,
    "兩階段": 5,
    "特殊": 6,
}
PLAYER_SALARY_OFFSET = 0x0F28  # <I (uint32, 現年俸，單位：万円)
PLAYER_PREV_SALARY_OFFSET = 0x0F2C  # <I (uint32, 前年俸，單位：万円)

# 選秀候選池 (Draft Pool) 實機驗證常數（5 名已知選秀錨點 + 140 人完整池驗證）
DRAFT_POOL_TEAM_ID = 57  # 0x39 (raw[0xA16] == raw[0xA17] == 57)
DRAFT_ORIGIN_OFFSET = 0x0A2A  # 1=高中生, 2=大學生, 3=社會人士, 4=獨立聯盟
DRAFT_ORIGIN_MAP: dict[int, str] = {
    1: "高中生",
    2: "大學生",
    3: "社會人士",
    4: "獨立聯盟",
}

# 選秀會議遊戲內部元資料表（0xA0-stride，經實機 140/140 名選秀新秀與第一輪指名交叉驗證）
DRAFT_META_PTR_ADJUST = 0x08          # +0x00 <Q: prospect_addr + 0x08
DRAFT_META_PICKED_ROUND_OFFSET = 0x0C # +0x0C u8: 0xFF=未指名, 1..15=已於第N輪被指名
DRAFT_META_UNPICKED_VALUE = 0xFF
DRAFT_META_FUTURE_STAR_OFFSET = 0x18  # +0x18 <H: 遊戲內部未來★ (100..999)
DRAFT_META_TAG_OFFSET = 0x1C          # +0x1C <I: 選秀元資料標記值 (實機常見 1 / 5 / 6)
DRAFT_META_TAG_VALUE = 5
DRAFT_META_TAG_MIN = 1
DRAFT_META_TAG_MAX = 10
DRAFT_META_TOURNAMENT_OFFSET = 0x23   # +0x23 u8: 全國大賽實績代碼 (非0=大賽注目)
DRAFT_META_INTEREST_OFFSET = 0x26     # +0x26 u8: 球團關注標記 (非0=受球團關注)

# 新洋將球探池（球隊主動搜尋結果 10 槽位精簡結構，經實機 0x103AC1F28..0x103ACA238 驗證）
FOREIGN_SCOUT_STRIDE = 0xE90
FOREIGN_SCOUT_MAX_SLOTS = 10
FOREIGN_SCOUT_EMPTY_TEAM_ID = 66  # 0x42 (未初期化空槽)

# 休賽季補強市場池 (Offseason Market Pool: 旅外歸國 / 國內FA / 自由契約) 實機驗證常數
# 經實機 0x114E99188..0x114FA4368 (88人，含大谷翔平 0x114FA4368 + 8名FA宣言) 驗證
MARKET_POOL_STRIDE = 0x3120  # STRIDE (0x30D8) + 0x48 市場元資料尾段
MARKET_TYPE_OFFSET = 0x30E0  # <I: 1=國內FA, 2=國內自由契約, 3=洋將自由契約, 4=旅外歸國
MARKET_STATUS_OFFSET = 0x30EC  # <I: 市場狀態碼 (實機範圍 1..20)
MARKET_TYPE_DOMESTIC_FA = 1
MARKET_TYPE_FREE_DOMESTIC = 2
MARKET_TYPE_FREE_FOREIGN = 3
MARKET_TYPE_OVERSEAS_RETURN = 4
MARKET_TYPE_MAP: dict[int, str] = {
    MARKET_TYPE_DOMESTIC_FA: "DOMESTIC_FA",
    MARKET_TYPE_FREE_DOMESTIC: "FREE_AGENT",
    MARKET_TYPE_FREE_FOREIGN: "FREE_AGENT",
    MARKET_TYPE_OVERSEAS_RETURN: "OVERSEAS_RETURN",
}

# 自由合約談約表 (0x80-stride Negotiation Table，經 エスピノーザ ★425/Ask=22000 & ハーデン ★291/Ask=7200 實機驗證)
MARKET_NEG_ENTRY_STRIDE = 0x80
MARKET_NEG_PTR_OFFSET = 0x00  # <Q: player_market_record_addr + 0x08 (並鏡像於 +0x08, +0x10)
MARKET_NEG_PTR_ADJUST = 0x08
MARKET_NEG_STAR_OFFSET = 0x30  # <I: 畫面實機真實星等 (1..999)
MARKET_NEG_ASK_OFFSET = 0x5C  # <I: 選手固定期望年俸 Ask (万円)
TEAM_PITCHER_SLOT_TABLE_OFFSET = 0x0E4F88  # 相對於 team_base，17 個 8-byte 槽位 (<II: uid, meta)
TEAM_PITCHER_SLOT_COUNT = 17
TEAM_PITCHER_SLOT_LAYOUT: tuple[tuple[int, str, int], ...] = (
    (0, "SP", 0),
    (1, "SP", 1),
    (2, "SP", 2),
    (3, "SP", 3),
    (4, "SP", 4),
    (5, "SP", 5),
    (7, "RP", 0),
    (8, "RP", 1),
    (9, "RP", 2),
    (10, "RP", 3),
    (11, "RP", 4),
    (12, "RP", 5),
    (14, "SU", 0),
    (15, "SU", 1),
    (16, "CL", 0),
)

# 《職棒野球魂 2026》球員類型 (選手タイプ) 完整映射表
# 目前 memory_loader.py 尚未有經驗證的原始 Enum Offset，保留完整 ID 對照表；
# 當 player_type_id 為 None 時，由 core/classifier.py 依球員能力結構自動推斷。
PITCHER_PLAYER_TYPES: dict[int, str] = {
    0: "本格派",
    1: "速球派",
    2: "技巧派",
    3: "軟投派",
    4: "變則派",
    5: "耐力型",
}

BATTER_PLAYER_TYPES: dict[int, str] = {
    0: "平衡型",
    1: "巧打型",
    2: "重砲型",
    3: "俊足型",
    4: "守備型",
    5: "全能型",
    6: "打擊型",
}

# S～G 能力等第門檻（對應遊戲內 0..99 能力值與 GROWTH_BASE 分段）
GRADE_THRESHOLDS: tuple[tuple[int, str], ...] = (
    (90, "S"),
    (80, "A"),
    (70, "B"),
    (60, "C"),
    (50, "D"),
    (40, "E"),
    (20, "F"),
    (0, "G"),
)

# 遊戲等第配色：(徽章底色, 徽章字色)
GRADE_COLORS: dict[str, tuple[str, str]] = {
    "S": ("#db2777", "#ffffff"),  # 桃粉紅 (超一流)
    "A": ("#dc2626", "#ffffff"),  # 赤紅 (主力王牌)
    "B": ("#ea580c", "#ffffff"),  # 橘紅 (一軍先發)
    "C": ("#d97706", "#ffffff"),  # 琥珀橘 (聯盟平均)
    "D": ("#eab308", "#111827"),  # 亮黃 (及格輪換)
    "E": ("#16a34a", "#ffffff"),  # 翠綠 (待育成)
    "F": ("#0284c7", "#ffffff"),  # 天藍 (偏弱)
    "G": ("#4b5563", "#e5e7eb"),  # 灰 (無適性/極弱)
    "-": ("#334155", "#94a3b8"),  # 無資料
}


def rating_to_grade(value: int | float | None) -> str:
    """將 0..99 能力數值轉換為 S～G 遊戲等第。"""
    if value is None:
        return "-"
    for threshold, grade in GRADE_THRESHOLDS:
        if value >= threshold:
            return grade
    return "G"


def grade_colors(grade: str) -> tuple[str, str]:
    """回傳指定等第的 (底色, 文字色)。"""
    return GRADE_COLORS.get(grade.upper(), GRADE_COLORS["-"])


def format_grade_value(value: int | float | None, *, show_value: bool = True) -> str:
    """格式化為 'A 84' 或 'A'，供表格與摘要顯示。"""
    if value is None:
        return "-"
    grade = rating_to_grade(value)
    if not show_value:
        return grade
    return f"{grade}{int(round(value))}"

# 紅特 bitmask 對照表: (nibble_index, bit, key, label_zh)
RED_TRAIT_BIT_RULES: tuple[tuple[int, int, str, str], ...] = (
    (13, 1, "strikeout", "三振"),
    (16, 3, "bad_luck", "敗運"),
    (18, 1, "hr_prone", "一發"),
    (18, 2, "nervous", "抗壓弱"),
    (18, 3, "nervous", "抗壓弱"),
    (20, 0, "walks", "四球"),
    (20, 1, "walks", "四球"),
    (21, 0, "slow_starter", "慢熱"),
    (21, 1, "slow_starter", "慢熱"),
)

RED_TRAIT_LABELS: dict[str, str] = {
    key: label for _, _, key, label in RED_TRAIT_BIT_RULES
}

# 單筆球員記錄內建星等偏移量（年度星等陣列首項，經實機 789/789 球員驗證非零）
ACTUAL_STAR_OFFSET = 0xEEC
STAR_CANDIDATE_OFFSETS: tuple[int, ...] = (ACTUAL_STAR_OFFSET,)

# 12 球團實機即時星等表（0x54-stride 條目 / 0x1780-stride 球團區塊，經實機 789/789 球員與 5 名中日主力交叉驗證）
LIVE_STAR_ENTRY_STRIDE = 0x54
LIVE_STAR_TEAM_STRIDE = 0x1780
LIVE_STAR_VALUE_OFFSET = 0x00  # <I: 畫面實機即時星等 (1..999)
LIVE_STAR_UID_OFFSET = 0x08    # <I: player_uid (對齊 raw[0x08F8])
LIVE_STAR_GROWTH_F1_OFFSET = 0x0C  # <f: 成長階段倍率 f1 (經實機 19 名中日球員與全聯盟 716 人驗證)
LIVE_STAR_GROWTH_F2_OFFSET = 0x10  # <f: 成長階段倍率 f2 (>=1.25 成長期 / 0.85..1.25且f1>0.5 全盛期 / 其餘衰退期)
LIVE_STAR_TEAM_MAX_SLOTS = 72
LIVE_STAR_POOL_HINT_OFFSET = 0x36D1008  # 相對於季賽主 Pool 基底的常見位移提示（優先快速驗證，未命中則動態掃描）

# NPB 12 球團 ID 遊戲內真實順序 (raw[0xA16]，經 2026 實機全 12 隊主力球員交叉驗證)
TEAM_NAMES: dict[int, str] = {
    0: "巨人",
    1: "中日",
    2: "廣島",
    3: "養樂多",
    4: "橫濱DeNA",
    5: "阪神",
    6: "樂天",
    7: "日本火腿",
    8: "西武",
    9: "歐力士",
    10: "羅德",
    11: "軟銀",
}

# 常見球種 ID 對照表 (0..45)
PITCH_NAMES: dict[int, str] = {
    0: "直球",
    1: "二縫線",
    2: "伸卡快速球",
    3: "卡特球",
    4: "滑球",
    5: "高速滑球",
    6: "曲球",
    7: "慢速曲球",
    8: "彈指曲球",
    9: "滑曲球",
    10: "變速球",
    11: "圈指變速",
    12: "指叉球",
    13: "快速指叉",
    14: "伸卡球",
    15: "螺旋球",
    16: "噴射球",
    17: "高速噴射",
    18: "蝴蝶球",
    19: "縱向滑球",
    20: "縱向曲球",
    21: "掌心球",
    22: "沉球",
    23: "超慢曲球",
    24: "大曲球",
    25: "橫向滑球",
    26: "V滑球",
    27: "SFF",
    28: "切球",
    29: "魔球",
    30: "橫向指叉",
    31: "高速伸卡",
    32: "火球",
    33: "變形滑球",
    34: "內角切球",
    35: "外角滑球",
    36: "低角度伸卡",
    38: "特殊直球",
    39: "特殊滑球",
    40: "特殊曲球",
    41: "特殊指叉",
    42: "特殊變速",
    43: "特殊伸卡",
    44: "特殊噴射",
    45: "特殊變化球",
}

# Sabermetrics 常數
FIP_CONSTANT = 3.10
DEFAULT_SEASON_YEAR = 2026
