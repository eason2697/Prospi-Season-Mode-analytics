"""職棒野球魂 2026 常數與對照表 (pmanager 02 已驗證結構)。"""

from __future__ import annotations

PROCESS_NAME = "prospi-Win64-Shipping.exe"

# 記錄結構與步長
STRIDE = 0x30D8
FALLBACK_STRIDES = (0x1CB0, 0x2DB0, 0x3CA0)
REC_INNER = 0x1CB0
PLAYER_READ = 0x1400
GROWTH_BASE_OFFSET = 0xB014
GROWTH_OFFSET = GROWTH_BASE_OFFSET + 0x40
GROWTH_THRESHOLD_SIG_OFFSET = GROWTH_BASE_OFFSET + 0x118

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

# 自由合約談約表 (0x80-stride Negotiation Table，經實機驗證)
MARKET_NEG_ENTRY_STRIDE = 0x80
MARKET_NEG_PTR_OFFSET = 0x00  # <Q: player_market_record_addr + 0x08 (並鏡像於 +0x08, +0x10)
MARKET_NEG_PTR_ADJUST = 0x08
# 注意：2026 版談約表 +0x30 實測為年俸/報價欄位（單位：万円，如 550/600/900/1000+），不可當作星等覆寫 actual_star
MARKET_NEG_STAR_OFFSET = 0x30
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

# 紅特 bitmask 對照表 (nibble 11..27): (nibble_index, bit, key, label_zh)
RED_TRAIT_BIT_RULES: tuple[tuple[int, int, str, str], ...] = (
    (13, 1, "strikeout", "三振"),
    (14, 1, "hit_react_down", "擊球反應▼"),
    (14, 3, "bunt_dash_down", "短打衝刺▼"),
    (15, 3, "close_game_down", "拉鋸戰✕"),
    (16, 3, "bad_luck", "敗運"),
    (18, 1, "hr_prone", "一發"),
    (18, 2, "nervous", "抗壓弱"),
    (18, 3, "nervous", "抗壓弱"),
    (19, 3, "vs_runner_down", "對跑者✕"),
    (20, 0, "walks", "四球"),
    (20, 1, "walks", "四球"),
    (20, 2, "shoot_spin", "噴射球旋轉"),
    (20, 3, "shoot_spin", "噴射球旋轉"),
    (21, 0, "slow_starter", "慢熱"),
    (21, 1, "slow_starter", "慢熱"),
    (21, 3, "vel_unstable", "球速穩定✕"),
    (22, 0, "choke_near_win", "近勝情怯"),
    (22, 1, "choke_near_win", "近勝情怯"),
    (22, 3, "infield_hit_down", "內野安打✕"),
)

RED_TRAIT_LABELS: dict[str, str] = {
    key: label for _, _, key, label in RED_TRAIT_BIT_RULES
}

# 2026 版特殊能力 14 bytes (0x08..0x15 = 28 nibbles) 青特對照表 (移植自 prospi-pedit player.rs)
ABIL_BYTES = 14
ABIL_NIBBLES = ABIL_BYTES * 2
ABIL_LEVELS: tuple[str, ...] = ("D", "C", "B", "A", "", "G", "F", "E")

# 等級型青特 (nibble 0..10): bit3 == 0 對應等級能力名稱 (val & 7 in 1..3 => C/B/A)
ABIL_KNOWN: dict[int, str] = {
    0: "短打",
    1: "得分機會",
    2: "犀利度",
    3: "尾勁",
    4: "對危機",
    5: "快速投球",
    6: "抗壓性",
    7: "對左打者",
    8: "跑壘",
    9: "盜壘",
    10: "抗傷能力",
}

# 等級型青特 (nibble 0..10): bit3 == 1 對應正面青特名稱
ABIL_GRADED_BIT3: dict[int, str] = {
    0: "巧打型打者",
    1: "壞球追擊",
    2: "高速擊球",
    3: "機會創造者",
    4: "界外球纏鬥",
    5: "代打",
    6: "逆境",
    7: "觸身球",
    8: "出人意料",
    9: "安打高手",
    10: "滿壘男",
}

# 變體型正面青特 bitmask (nibble 11..27): (nibble_index, bit, label_zh)
# 已排除 RED_TRAIT_BIT_RULES 與負面減益 bit (▼ / ✕ / 噴射球旋轉 / 近勝情怯)
BLUE_TRAIT_BIT_RULES: tuple[tuple[int, int, str], ...] = (
    (11, 0, "致勝一擊"),
    (11, 1, "全力的致勝一擊"),
    (11, 2, "對變化球○"),
    (11, 3, "對直球○"),
    (12, 0, "存在感"),
    (12, 1, "威壓感[野手]"),
    (12, 2, "廣角打法"),
    (12, 3, "拉打型打者"),
    (13, 0, "纏鬥"),
    (13, 2, "連續開轟"),
    (13, 3, "再來一發"),
    (14, 0, "擊球反應○"),
    (14, 2, "短打衝刺○"),
    (15, 0, "雷射肩"),
    (15, 1, "高速雷射肩"),
    (15, 2, "拉鋸戰"),
    (16, 0, "飛球型投手"),
    (16, 1, "滾地球型投手"),
    (16, 2, "援護○"),
    (17, 0, "存在感"),
    (17, 1, "威壓感[投手]"),
    (17, 2, "牽制○"),
    (17, 3, "牽制◎"),
    (18, 0, "逃遁球"),
    (19, 0, "出手"),
    (19, 1, "狂野球"),
    (19, 2, "對跑者○"),
    (21, 2, "球速穩定○"),
    (22, 2, "內野安打○"),
    (23, 0, "午場比賽"),
    (23, 1, "晚場比賽"),
    (23, 2, "推打"),
    (23, 3, "再見英雄"),
    (24, 0, "第一球"),
    (24, 1, "死守本壘"),
    (24, 2, "守備職人"),
    (24, 3, "奪三振"),
    (25, 0, "變換檔位"),
    (25, 1, "攻擊內角"),
    (25, 2, "緊急登板○"),
    (25, 3, "漸入佳境"),
    (26, 0, "藏球"),
    (26, 1, "力量分配"),
    (26, 2, "頭部滑壘"),
    (26, 3, "神之手"),
    (27, 0, "盜壘頭部滑壘"),
    (27, 1, "衝回本壘"),
    (27, 2, "大場面"),
    (27, 3, "哥吉拉"),
)

# 球種方向分類區間 (min_id, max_id, dir_index; 5=直球系)
BALL_DIR_RANGES: tuple[tuple[int, int, int], ...] = (
    (0, 3, 5),
    (4, 7, 0),
    (8, 13, 1),
    (14, 22, 2),
    (23, 32, 3),
    (33, 35, 4),
    (38, 40, 5),
    (41, 41, 1),
    (42, 42, 2),
    (43, 43, 3),
)

# 野手彈道原始位元對照表: (raw[0x2C] & 0x80 != 0, raw[0x2D] & 0x03) -> style_index
BATTING_STYLE_RAW_MAP: dict[tuple[bool, int], int] = {
    (False, 0): 0,  # 滾地球型
    (True, 0): 1,   # 低仰角
    (True, 1): 2,   # 中仰角
    (False, 2): 3,  # 高仰角
    (False, 1): 4,  # 平飛球強襲
    (True, 2): 5,   # 力量型打者
    (False, 3): 6,  # 全壘打藝術家
}
BATTING_STYLE_NAMES: tuple[str, ...] = (
    "滾地球型",
    "低仰角",
    "中仰角",
    "高仰角",
    "平飛球強襲",
    "力量型打者",
    "全壘打藝術家",
)
BATTING_STYLE_UNKNOWN = 0xFF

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
    36: "原創球種",
    38: "真滑球",
    39: "自然噴射球",
    40: "慢速魔球",
    41: "強力曲球",
    42: "螺旋指叉球",
    43: "變速指叉球",
    44: "特殊噴射",
    45: "特殊變化球",
}

# Sabermetrics 常數
FIP_CONSTANT = 3.10
DEFAULT_SEASON_YEAR = 2026
