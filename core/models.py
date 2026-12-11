"""球員與進階數據資料模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from core.constants import DEFAULT_SEASON_YEAR, GS_GRADES, GS_TO_SCORE, PITCH_MAX_POWER, PITCH_NAMES


class PlayerCategory(str, Enum):
    PITCHER = "PITCHER"
    BATTER = "BATTER"
    TWO_WAY = "TWO_WAY"


class PitcherRole(str, Enum):
    SP = "SP"
    RP = "RP"
    SU = "SU"
    CL = "CL"
    NONE = "NONE"


@dataclass(slots=True)
class PitchSlot:
    pitch_id: int
    power: int
    control: int
    slot_index: Optional[int] = None

    @property
    def name(self) -> str:
        return PITCH_NAMES.get(self.pitch_id, f"球種#{self.pitch_id}")

    @property
    def power_grade(self) -> str:
        """將 0..63 球威數值依 8 等分 (power >> 3) 轉換為 G～S 等第。"""
        if 0 <= self.power <= PITCH_MAX_POWER:
            return GS_GRADES[self.power >> 3]
        return "-"

    @property
    def control_grade(self) -> str:
        if 0 <= self.control < len(GS_GRADES):
            return GS_GRADES[self.control]
        return "-"

    @property
    def control_score(self) -> int:
        if 0 <= self.control < len(GS_TO_SCORE):
            return GS_TO_SCORE[self.control]
        return max(0, min(99, self.control))


@dataclass(slots=True)
class PitcherStats:
    games: int = 0
    games_started: int = 0
    outs: int = 0
    cg: int = 0
    sho: int = 0
    qs: int = 0
    hqs: int = 0
    wins: int = 0
    losses: int = 0
    saves: int = 0
    holds: int = 0
    so: int = 0
    bb: int = 0
    hbp: int = 0
    wp: int = 0
    bf: int = 0
    hits: int = 0
    hr: int = 0
    runs: int = 0
    er: int = 0
    sb_att: int = 0
    sb_allowed: int = 0
    vs_r_ab: int = 0
    vs_r_h: int = 0
    risp_ab: int = 0
    risp_h: int = 0

    @property
    def ip(self) -> float:
        return self.outs / 3.0

    @property
    def ip_display(self) -> str:
        whole, rem = divmod(self.outs, 3)
        return f"{whole}.{rem}"

    @property
    def total_ab(self) -> int:
        return max(0, self.bf - self.bb - self.hbp)

    @property
    def vs_l_ab(self) -> int:
        return max(0, self.total_ab - self.vs_r_ab)

    @property
    def vs_l_h(self) -> int:
        return max(0, self.hits - self.vs_r_h)


@dataclass(slots=True, init=False)
class BatterStats:
    games: int = 0
    pa: int = 0
    bb: int = 0
    hr: int = 0
    hbp: int = 0
    rbi: int = 0
    so: int = 0
    singles: int = 0
    runs: int = 0
    doubles: int = 0
    triples: int = 0
    sh: int = 0
    sf: int = 0
    sb: int = 0
    cs: int = 0

    def __init__(
        self,
        games: int = 0,
        pa: int = 0,
        bb: int = 0,
        hr: int = 0,
        hbp: int = 0,
        rbi: int = 0,
        so: int = 0,
        singles: int = 0,
        runs: int = 0,
        doubles: int = 0,
        triples: int = 0,
        sh: int = 0,
        sf: int = 0,
        sb: int = 0,
        cs: int = 0,
        *,
        hits: Optional[int] = None,
    ) -> None:
        self.games = games
        self.pa = pa
        self.bb = bb
        self.hr = hr
        self.hbp = hbp
        self.rbi = rbi
        self.so = so
        self.runs = runs
        self.doubles = doubles
        self.triples = triples
        self.sh = sh
        self.sf = sf
        self.sb = sb
        self.cs = cs
        if singles == 0 and hits is not None and hits > 0:
            self.singles = max(0, hits - doubles - triples - hr)
        else:
            self.singles = singles

    @property
    def hits(self) -> int:
        return self.singles + self.doubles + self.triples + self.hr

    @property
    def ab(self) -> int:
        return max(0, self.pa - self.bb - self.hbp - self.sh - self.sf)

    @property
    def total_bases(self) -> int:
        return self.singles + 2 * self.doubles + 3 * self.triples + 4 * self.hr


@dataclass(slots=True)
class Player:
    name: str
    team_id: int
    main_position: str = "P"
    is_first_team: bool = True
    is_foreign: bool = False
    birth_year: int = 2000
    entry_year: int = 2020
    throws_left: bool = False
    bats_left: bool = False

    # 投球能力
    velocity: int = 120
    stamina: int = 20
    recovery: int = 50  # 回復力 (0x27)
    pitch_slots: list[PitchSlot] = field(default_factory=list)

    # 打擊 / 守備能力
    contact_r: int = 30
    contact_l: int = 30
    power: int = 30
    speed: int = 40
    arm: int = 40
    throwing: int = 40
    catching: int = 40
    catcher_lead: str = "E"
    fielding: dict[str, int] = field(default_factory=dict)

    # 星等、年俸與潛力
    actual_star: Optional[int] = None
    estimated_star: int = 0
    salary: int = 0  # 現年俸 (万円, 0x0F28)
    prev_salary: int = 0  # 前年俸 (万円, 0x0F2C)
    ask_salary: int = 0  # 自由合約期望年俸 Ask (万円, 0x80 談約表 +0x30)
    growth_ceilings: list[int] = field(default_factory=list)
    growth_curve_id: Optional[int] = None  # 0x0E60 & 0x07 (0=普通, 1=早熟, 2=晚成, 3=超晚成, 5=兩階段)
    growth_curve: str = ""  # 普通 / 早熟 / 晚成 / 超晚成 / 兩階段 / 特殊 / ""
    growth_stage: str = ""  # 成長期 / 全盛期 / 衰退期 / "" (由即時星等表 +0x0C/+0x10 判定)

    # 紅特與數據
    red_traits: list[str] = field(default_factory=list)
    blue_traits: list[str] = field(default_factory=list)
    pitcher_stats: PitcherStats = field(default_factory=PitcherStats)
    batter_stats: BatterStats = field(default_factory=BatterStats)

    # 記憶體位址與分類結果
    address: int = 0
    player_uid: int = 0  # 0x08F8: 遊戲內唯一球員 ID (uint32)
    draft_origin: str = ""  # 0x0A2A: 高中生 / 大學生 / 社會人士 / 獨立聯盟
    draft_future_star: Optional[int] = None  # 選秀會議遊戲內部未來★ (+0x18)
    draft_attention: bool = False  # 選秀會議大賽實績 / 球團關注注目標記 (+0x23 / +0x26)
    draft_meta_addr: int = 0  # 0xA0 選秀元資料條目位址（+0x0C 為未指名 0xFF / 已指名輪次）
    draft_picked_round: Optional[int] = None  # 若已於選秀會議中被指名，記錄指名輪次 (1..15)
    squad_flag_raw: int = 0
    pitcher_reg_flag: Optional[int] = None  # 0x139C: 0=一軍先發登錄, 1=一軍後援登錄
    roster_index: int = 0  # 0x13A5: 球團名單順序索引
    category: PlayerCategory = PlayerCategory.BATTER
    pitcher_role: PitcherRole = PitcherRole.NONE
    assigned_role: Optional[str] = None
    assigned_slot_order: Optional[int] = None  # 0x0E4F88 槽位表內實際順序 (SP 0..5 / RP 0..5 / SU 0..1 / CL 0)
    pitcher_aptitude: dict[str, str] = field(default_factory=dict)
    player_type_id: Optional[int] = None
    player_type: str = ""
    market_type: str = ""  # OVERSEAS_RETURN / DOMESTIC_FA / FREE_AGENT / ""
    market_status_raw: int = 0  # 0x30E0 原始市場狀態碼 (1=國內FA, 2/3=自由契約, 4=旅外歸國)
    origin_team_id: Optional[int] = None  # 原所屬 NPB 球團 ID (0..11; 旅外歸國為 None)
    fa_rank: str = ""  # A / B / C / ""
    pitcher_defense: int = 0  # 0x28: 投手守備適性
    pitch_traits: tuple[int, int, int] = (0, 0, 0)  # P+0x28 DWORD bits 22..30 (3-bit x 3)
    batting_style: int = 0  # 彈道風格索引 (0..6, 0xFF=未知)
    raw_abil: Optional[bytes] = None  # 0x08..0x15 原始 14 bytes 特能資料

    def age(self, season_year: int = DEFAULT_SEASON_YEAR) -> int:
        if self.birth_year <= 1900 or self.birth_year > season_year:
            return 0
        return season_year - self.birth_year

    def pro_years(self, season_year: int = DEFAULT_SEASON_YEAR) -> Optional[int]:
        """回傳入隊年數（當季入團為第 1 年）；若 entry_year 無效則回傳 None。"""
        if self.entry_year <= 1900 or self.entry_year > season_year + 2:
            return None
        return max(1, season_year - self.entry_year + 1)

    @property
    def avg_control(self) -> float:
        if not self.pitch_slots:
            return 0.0
        return sum(p.control_score for p in self.pitch_slots) / len(self.pitch_slots)

    @property
    def growth_ceiling(self) -> Optional[int]:
        valid = [v for v in self.growth_ceilings if 0 <= v <= 99]
        if not valid or all(v == 0 for v in valid):
            return None
        return int(round(sum(valid) / len(valid)))

    @property
    def display_star(self) -> str:
        if self.actual_star is not None:
            return str(self.actual_star)
        return f"~{self.estimated_star}"

    @property
    def sort_star(self) -> int:
        return self.actual_star if self.actual_star is not None else self.estimated_star


@dataclass(slots=True)
class LeagueContext:
    era: Optional[float] = None
    fip: Optional[float] = None
    whip: Optional[float] = None
    avg: Optional[float] = None
    obp: Optional[float] = None
    slg: Optional[float] = None
    ops: Optional[float] = None
    woba: Optional[float] = None


@dataclass(slots=True)
class PitcherMetrics:
    ip: float
    ip_display: str
    era: Optional[float]
    fip: Optional[float]
    whip: Optional[float]
    k_per_9: Optional[float]
    bb_per_9: Optional[float]
    k_bb: Optional[float]
    k_bb_pct: Optional[float]
    babip: Optional[float]
    qs_pct: Optional[float]
    split_tags: list[str] = field(default_factory=list)
    era_minus_fip: Optional[float] = None


@dataclass(slots=True)
class BatterMetrics:
    pa: int
    ab: int
    avg: Optional[float]
    obp: Optional[float]
    slg: Optional[float]
    ops: Optional[float]
    iso: Optional[float]
    bb_pct: Optional[float]
    k_pct: Optional[float]
    babip: Optional[float]
    woba: Optional[float]
    wrc_plus: Optional[float] = None
    tags: list[str] = field(default_factory=list)
