"""記憶體二進位記錄解析器單元測試 (pmanager 02 已驗證結構)。"""

from __future__ import annotations

from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from core.constants import (
    ACTUAL_STAR_OFFSET,
    DRAFT_POOL_TEAM_ID,
    FOREIGN_SCOUT_STRIDE,
    GROWTH_OFFSET,
    GROWTH_THRESHOLD_SIG_OFFSET,
    GROWTH_THRESHOLDS,
    LIVE_STAR_ENTRY_STRIDE,
    LIVE_STAR_POOL_HINT_OFFSET,
    LIVE_STAR_TEAM_STRIDE,
    LIVE_STAR_UID_OFFSET,
    LIVE_STAR_VALUE_OFFSET,
    MARKET_POOL_STRIDE,
    MARKET_TYPE_OFFSET,
    PITCH_EMPTY_ID,
    PITCH_NAMES,
    PLAYER_READ,
    STAR_CANDIDATE_OFFSETS,
    STRIDE,
    TEAM_NAMES,
)
from core.models import PitcherRole, Player, PlayerCategory
from data_source.memory_loader import (
    DEFAULT_SCAN_LOG_PATH,
    MEM_COMMIT,
    MEM_PRIVATE,
    MemoryLoadError,
    PRIMARY_HEAP_END,
    PRIMARY_HEAP_START,
    WRITABLE_PROTECTS,
    ProspiMemoryLoader,
    _ball_sig_ok,
    _extract_blue_traits,
    _is_valid_name,
    _pick_actual_star,
    detect_season_year,
    detect_user_team_id,
    is_valid_growth_signature,
    load_last_team_id,
    parse_draft_record,
    parse_foreign_scout_record,
    parse_growth_ceilings,
    parse_market_record,
    parse_player_record,
    save_last_team_id,
)


def _set_nibble(buf: bytearray, nibble_idx: int, value: int) -> None:
    byte_off = 0x08 + (nibble_idx // 2)
    if nibble_idx % 2 == 0:
        buf[byte_off] = (buf[byte_off] & 0xF0) | (value & 0x0F)
    else:
        buf[byte_off] = (buf[byte_off] & 0x0F) | ((value & 0x0F) << 4)


def _make_valid_pitch_block() -> bytearray:
    """建立符合 pmanager 02 規則的 12 槽球種區塊：
    - slot 5 (offset 15) 不可為空
    - power <= 63, control <= 7
    - 空槽 (37) power=0, control=0，且前半空槽 (slot < 6) 必須鏡像至 slot + 6
    """
    b = bytearray(36)
    for slot in range(12):
        b[slot * 3] = PITCH_EMPTY_ID
        b[slot * 3 + 1] = 0
        b[slot * 3 + 2] = 0
    # slot 0 (直球), slot 5 (第6槽不可為空: 滑球), slot 11 (空槽鏡像以外的有效球種: 指叉)
    b[0:3] = bytes((0, 58, 6))
    b[15:18] = bytes((4, 52, 5))
    b[33:36] = bytes((12, 50, 5))
    # slot 1..4 皆空，其鏡像 slot 7..10 亦皆空；slot 6 為空 (不影響 slot 0)
    return b


class TestMemoryParser(unittest.TestCase):
    def _build_base_record(self) -> bytearray:
        buf = bytearray(PLAYER_READ)
        # 預設 0x08..0x16 全 0，bitmask 紅特皆為 False
        buf[0x30:0x54] = _make_valid_pitch_block()
        # 球速 140 (60) / 體力 50
        struct.pack_into("<H", buf, 0x29, (60 & 0x7F) | ((50 & 0x7F) << 7))
        # 基本資料
        buf[0xA16] = 2  # 阪神
        buf[0xA17] = 2
        struct.pack_into("<H", buf, 0xA18, 1998)
        struct.pack_into("<H", buf, 0xA20, 2017)
        struct.pack_into("<H", buf, 0xA30, 0 << 3)
        buf[0x1394] = 1
        return buf

    def test_team_names_order(self) -> None:
        self.assertEqual(TEAM_NAMES[0], "巨人")
        self.assertEqual(TEAM_NAMES[1], "中日")
        self.assertEqual(TEAM_NAMES[2], "廣島")
        self.assertEqual(TEAM_NAMES[5], "阪神")
        self.assertEqual(TEAM_NAMES[6], "樂天")
        self.assertEqual(TEAM_NAMES[7], "日本火腿")
        self.assertEqual(TEAM_NAMES[8], "西武")
        self.assertEqual(TEAM_NAMES[9], "歐力士")
        self.assertEqual(TEAM_NAMES[10], "羅德")
        self.assertEqual(TEAM_NAMES[11], "軟銀")

    def test_ball_sig_pmanager02_rules(self) -> None:
        valid = _make_valid_pitch_block()
        self.assertTrue(_ball_sig_ok(bytes(valid)))

        # 全 0 失敗 (b[15]==0 OK 但無空槽)
        self.assertFalse(_ball_sig_ok(bytes(36)))

        # 第 6 槽 (b[15]) 為空槽 37 -> 失敗
        empty_slot5 = bytearray(valid)
        empty_slot5[15:18] = bytes((PITCH_EMPTY_ID, 0, 0))
        self.assertFalse(_ball_sig_ok(bytes(empty_slot5)))

        # power > 63 -> 失敗
        bad_power = bytearray(valid)
        bad_power[1] = 64
        self.assertFalse(_ball_sig_ok(bytes(bad_power)))

        # control > 7 -> 失敗
        bad_control = bytearray(valid)
        bad_control[2] = 8
        self.assertFalse(_ball_sig_ok(bytes(bad_control)))

        # 空槽 (37) 但 power/control 非 0 -> 失敗
        dirty_empty = bytearray(valid)
        dirty_empty[3:6] = bytes((PITCH_EMPTY_ID, 1, 0))
        self.assertFalse(_ball_sig_ok(bytes(dirty_empty)))

        # 違反鏡像空槽規則：slot 1 空，但 slot 7 非空 -> 失敗
        broken_mirror = bytearray(valid)
        broken_mirror[21:24] = bytes((6, 40, 4))  # slot 7 非空，但 slot 1 為空
        self.assertFalse(_ball_sig_ok(bytes(broken_mirror)))

    def test_name_filter_blocks_system_strings(self) -> None:
        for bad in ("igiCert", "PlatinumG2P", ";:=", "#abc", "RootCA", "a.com", "X", "12345"):
            self.assertFalse(_is_valid_name(bad), f"不應通過假陽性字串: {bad}")
        for good in ("大谷 翔平", "山本 由伸", "村上 宗隆", "T.Austin", "R.Osuna"):
            self.assertTrue(_is_valid_name(good), f"應通過合法姓名: {good}")

    def test_growth_ceiling_exp_conversion(self) -> None:
        # 對應 THRESHOLDS=[51000,30000,16000,8000,4000,2000,400,0] -> [90,80,70,60,50,40,20,0]
        raw = struct.pack("<10i", 51000, 30000, 16000, 8000, 4000, 2000, 400, 0, 99999, -5)
        converted = parse_growth_ceilings(raw)
        self.assertEqual(converted, [90, 80, 70, 60, 50, 40, 20, 0])

        # 前 8 個 int32 全為 0 -> 回傳空串列，UI 顯示 '-'
        all_zero = struct.pack("<10i", 0, 0, 0, 0, 0, 0, 0, 0, 12345, 67890)
        self.assertEqual(parse_growth_ceilings(all_zero), [])
        p_zero = Player(name="測試 零潛力", team_id=1, growth_ceilings=[0, 0, 0, 0, 0, 0, 0, 0])
        self.assertIsNone(p_zero.growth_ceiling)

    def test_primary_heap_bounds(self) -> None:
        self.assertEqual(PRIMARY_HEAP_START, 0x100000000)
        self.assertEqual(PRIMARY_HEAP_END, 0x170000000)

    def test_fragment_anchor_replaced_by_full_team_block(self) -> None:
        """同一 Pool 內若 team_id=11 先掃到 6 人碎片，遇到 >30 人完整名單應覆蓋替換。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = Path(tmpdir) / "logs" / "memory_scan.log"
            base = 0x111800000
            frag_offset = 0x0
            full_offset = 0x400000  # 與碎片相隔 4MB (同一個 32MB Pool 內)
            total_size = full_offset + 40 * STRIDE
            mem = bytearray(total_size)

            # 6 人碎片 (team_id=11)
            for idx in range(6):
                b = self._build_base_record()
                b[0xA16] = 11
                b[0xA17] = 11
                struct.pack_into("<H", b, 0xA18, 2004)
                b[0x1394] = 2
                name = f"碎片\x00火腿{chr(0x30A2 + idx)}\x00".encode("utf-8")
                b[0x914 : 0x914 + len(name)] = name
                off = frag_offset + idx * STRIDE
                mem[off : off + PLAYER_READ] = b

            # 35 人完整名單 (team_id=11)
            for idx in range(35):
                b = self._build_base_record()
                b[0xA16] = 11
                b[0xA17] = 11
                struct.pack_into("<H", b, 0xA18, 2012 if idx == 0 else 2000)
                b[0x1394] = 1 if idx < 20 else 2
                name = f"主力\x00火腿{chr(0x30A2 + idx)}\x00".encode("utf-8")
                b[0x914 : 0x914 + len(name)] = name
                off = full_offset + idx * STRIDE
                mem[off : off + PLAYER_READ] = b

            loader = ProspiMemoryLoader(
                log_path=log_path,
                prefs_path=Path(tmpdir) / "logs" / "user_prefs.json",
            )
            loader._pm = type("DummyPM", (), {"process_id": 9999})()

            def fake_safe_read(addr: int, size: int):
                if base <= addr < base + total_size:
                    rel = addr - base
                    if rel + size <= total_size:
                        return bytes(mem[rel : rel + size])
                return None

            with (
                patch.object(loader, "_iter_writable_regions", return_value=[(base, total_size)]),
                patch.object(loader, "_safe_read", side_effect=fake_safe_read),
            ):
                res = loader.load_teams_with_detection([11])

            self.assertEqual(len(res.players), 35)
            self.assertEqual(res.detected_season_year, 2030)
            self.assertTrue(all(p.name.startswith("主力") for p in res.players))

    def test_parse_two_way_record_offsets(self) -> None:
        buf = self._build_base_record()

        # bitmask 紅特:
        # (13, 1)=strikeout -> bit 1 (0x2)
        # (18, 1)=hr_prone + (18, 2)=nervous -> bits 1,2 (0x6)
        # (20, 0)=walks -> bit 0 (0x1)
        _set_nibble(buf, 13, 1 << 1)
        _set_nibble(buf, 18, (1 << 1) | (1 << 2))
        _set_nibble(buf, 20, 1 << 0)

        # 守備適性 0x18..0x1F (C..RF)
        buf[0x18:0x20] = bytes((10, 40, 0, 0, 0, 55, 45, 65))
        # 打擊能力 0x20..0x26
        buf[0x20:0x27] = bytes((82, 78, 95, 85, 88, 80, 66))
        # 球速 160 -> 80, 體力 82 -> pack into 0x29 (<H)
        struct.pack_into("<H", buf, 0x29, (80 & 0x7F) | ((82 & 0x7F) << 7))
        # 捕手引導 0x2C: grade index 5 -> "B"
        buf[0x2C] = 5 << 4

        # 姓名 0x914..0x954
        name_bytes = "大谷\x00翔平\x00".encode("utf-8")
        buf[0x914 : 0x914 + len(name_bytes)] = name_bytes

        # 基本資料
        buf[0xA14] = 0x10  # is_foreign = True
        buf[0xA16] = 11    # 日本火腿
        buf[0xA17] = 11
        struct.pack_into("<H", buf, 0xA18, 1994)  # birth_year
        buf[0xA1F] = 0x01 | (1 << 1)  # throws_left=True, bats_left=True
        struct.pack_into("<H", buf, 0xA20, 2013)  # entry_year
        struct.pack_into("<H", buf, 0xA30, 0 << 3)  # main_position = P
        buf[0x1394] = 1  # 一軍

        # 實際星等僅讀取單一固定偏移量 ACTUAL_STAR_OFFSET (0xEEC)，相鄰偏移量雜訊不可干擾
        struct.pack_into("<H", buf, ACTUAL_STAR_OFFSET, 347)
        struct.pack_into("<H", buf, 0xEF4, 536)
        struct.pack_into("<H", buf, 0xEEE, 508)

        # 投手數據
        struct.pack_into("<H", buf, 0x10DE, 20)
        struct.pack_into("<H", buf, 0x103C, 20)
        struct.pack_into("<H", buf, 0x10DA, 360)
        struct.pack_into("<H", buf, 0x105C, 15)
        struct.pack_into("<H", buf, 0x1036, 150)
        struct.pack_into("<H", buf, 0x1028, 30)
        struct.pack_into("<H", buf, 0x1030, 4)
        struct.pack_into("<H", buf, 0x1034, 480)
        struct.pack_into("<H", buf, 0x102E, 90)
        struct.pack_into("<H", buf, 0x102A, 10)
        struct.pack_into("<H", buf, 0x102C, 32)
        struct.pack_into("<I", buf, 0x1020, (250 & 0x7FF) | ((45 & 0x3FF) << 12))
        struct.pack_into("<I", buf, 0x1024, (60 & 0x7FF) | ((10 & 0x3FF) << 12))

        # 野手數據 (已驗證 Offset: 0x1064..0x1082 + 0x10CC)
        struct.pack_into("<H", buf, 0x10CC, 130)  # games
        struct.pack_into("<H", buf, 0x1064, 98)   # rbi
        struct.pack_into("<H", buf, 0x1066, 28)   # doubles
        struct.pack_into("<H", buf, 0x1068, 40)   # hr
        struct.pack_into("<H", buf, 0x106A, 102)  # runs
        struct.pack_into("<H", buf, 0x106C, 135)  # so
        struct.pack_into("<H", buf, 0x106E, 4)    # triples
        struct.pack_into("<H", buf, 0x1070, 73)   # singles
        struct.pack_into("<H", buf, 0x1072, 70)   # bb
        struct.pack_into("<H", buf, 0x1074, 550)  # pa
        struct.pack_into("<H", buf, 0x1076, 2)    # sh
        struct.pack_into("<H", buf, 0x1078, 5)    # sf
        struct.pack_into("<H", buf, 0x107A, 22)   # sb
        struct.pack_into("<H", buf, 0x107C, 26)   # sb_att -> cs=4
        struct.pack_into("<H", buf, 0x1082, 6)    # hbp

        # 潛力上限經驗值: 8 個 51000 -> 每項 90 -> 平均 90
        growth_raw = struct.pack("<10i", 51000, 51000, 51000, 51000, 51000, 51000, 51000, 51000, 0, 0)

        player = parse_player_record(bytes(buf), address=0x105000000, growth_raw=growth_raw)
        self.assertIsNotNone(player)
        assert player is not None

        self.assertEqual(player.name, "大谷 翔平")
        self.assertTrue(player.is_foreign)
        self.assertEqual(player.team_id, 11)
        self.assertEqual(player.birth_year, 1994)
        self.assertTrue(player.throws_left)
        self.assertTrue(player.bats_left)
        self.assertTrue(player.is_first_team)
        self.assertEqual(player.squad_flag_raw, 1)
        self.assertEqual(player.velocity, 160)
        self.assertEqual(player.stamina, 82)
        self.assertEqual(player.catcher_lead, "B")
        self.assertEqual(len(player.pitch_slots), 3)
        self.assertEqual(player.pitch_slots[0].control_grade, "A")
        self.assertEqual(player.actual_star, 347)
        self.assertTrue(90 <= player.estimated_star <= 999)
        self.assertEqual(player.growth_ceiling, 90)
        self.assertEqual(player.red_traits, ["strikeout", "hr_prone", "nervous", "walks"])
        self.assertEqual(player.category, PlayerCategory.TWO_WAY)
        self.assertEqual(player.pitcher_role, PitcherRole.SP)

        # 驗證分項與衍生對左打數據
        self.assertEqual(player.pitcher_stats.vs_l_ab, 196)
        self.assertEqual(player.pitcher_stats.vs_l_h, 45)

        # 驗證野手真實 Offset、總安打與打數推算
        bs = player.batter_stats
        self.assertEqual(bs.games, 130)
        self.assertEqual(bs.rbi, 98)
        self.assertEqual(bs.doubles, 28)
        self.assertEqual(bs.hr, 40)
        self.assertEqual(bs.runs, 102)
        self.assertEqual(bs.so, 135)
        self.assertEqual(bs.triples, 4)
        self.assertEqual(bs.singles, 73)
        self.assertEqual(bs.bb, 70)
        self.assertEqual(bs.pa, 550)
        self.assertEqual(bs.sh, 2)
        self.assertEqual(bs.sf, 5)
        self.assertEqual(bs.sb, 22)
        self.assertEqual(bs.cs, 4)
        self.assertEqual(bs.hbp, 6)
        self.assertEqual(bs.hits, bs.singles + bs.doubles + bs.triples + bs.hr)
        self.assertEqual(bs.hits, 145)
        self.assertEqual(bs.ab, bs.pa - bs.bb - bs.hbp - bs.sh - bs.sf)
        self.assertEqual(bs.ab, 467)

    def test_first_team_flag_and_fallback(self) -> None:
        buf = self._build_base_record()
        name_bytes = "山田 哲人\x00".encode("utf-8")
        buf[0x914 : 0x914 + len(name_bytes)] = name_bytes
        buf[0xA16] = 4  # 養樂多
        buf[0xA17] = 1
        buf[0x1394] = 2  # 明確二軍，優先於 0xA17
        p1 = parse_player_record(bytes(buf))
        assert p1 is not None
        self.assertFalse(p1.is_first_team)
        self.assertEqual(p1.squad_flag_raw, 2)

        buf[0x1394] = 0  # 無效值 -> fallback raw[0xA17] == 1
        p2 = parse_player_record(bytes(buf))
        assert p2 is not None
        self.assertTrue(p2.is_first_team)
        self.assertEqual(p2.squad_flag_raw, 0)

    def test_detect_season_year_and_user_team_id(self) -> None:
        players: list[Player] = []
        # 球團 0：只有 10 一軍 + 5 二軍（不完整）
        for i in range(10):
            players.append(Player(name=f"巨人一{i}", team_id=0, birth_year=2002, squad_flag_raw=1))
        for i in range(5):
            players.append(Player(name=f"巨人二{i}", team_id=0, birth_year=2008, squad_flag_raw=2))

        # 球團 2 (阪神)：28 一軍 + 42 二軍 = 70 人，100% 精確狀態
        for i in range(28):
            players.append(Player(name=f"阪神一{i}", team_id=2, birth_year=2000, squad_flag_raw=1))
        for i in range(42):
            players.append(Player(name=f"阪神二{i}", team_id=2, birth_year=2009, squad_flag_raw=2))

        self.assertEqual(detect_season_year(players), 2009 + 18)
        self.assertEqual(detect_user_team_id(players), 2)

    def test_default_scan_log_path(self) -> None:
        self.assertEqual(DEFAULT_SCAN_LOG_PATH.name, "memory_scan.log")
        self.assertEqual(DEFAULT_SCAN_LOG_PATH.parent.name, "logs")

    def test_memory_scan_log_summary_and_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = Path(tmpdir) / "logs" / "memory_scan.log"

            # 建立模擬單一區段記憶體：team_id=2 (阪神) 有 20 一軍 + 20 二軍 + 1 筆無效姓名異常記錄
            region_base = 0x105000000
            region_size = 45 * STRIDE
            mem = bytearray(region_size)
            anchor = region_base
            for idx in range(40):
                buf = self._build_base_record()
                buf[0xA16] = 2
                buf[0xA17] = 2
                struct.pack_into("<H", buf, 0xA18, 2000 + (idx % 9))
                buf[0x1394] = 1 if idx < 20 else 2
                kana = chr(0x30A2 + idx)
                name_bytes = f"阪神\x00選手{kana}\x00".encode("utf-8")
                buf[0x914 : 0x914 + len(name_bytes)] = name_bytes
                off = idx * STRIDE
                mem[off : off + PLAYER_READ] = buf

            # 第 41 筆：球團/出生年/球種皆合法，但姓名欄位留空 -> 觸發解析異常 Log
            bad_off = 40 * STRIDE
            bad_addr = region_base + bad_off
            bad_buf = self._build_base_record()
            bad_buf[0xA16] = 2
            bad_buf[0xA17] = 2
            mem[bad_off : bad_off + PLAYER_READ] = bad_buf

            loader = ProspiMemoryLoader(
                log_path=log_path,
                prefs_path=Path(tmpdir) / "logs" / "user_prefs.json",
            )
            loader._pm = type("DummyPM", (), {"process_id": 4321})()
            chunk_reads: list[tuple[int, int]] = []

            def fake_safe_read(addr: int, size: int):
                if addr == region_base and size == region_size:
                    chunk_reads.append((addr, size))
                if region_base <= addr < region_base + region_size:
                    rel = addr - region_base
                    if rel + size <= region_size:
                        return bytes(mem[rel : rel + size])
                return None

            # 包含過小區段與合法第一階段優先熱區 (inferred_year=2026 -> 命中季賽提前結束，不進第二階段)
            with (
                patch.object(
                    loader,
                    "_iter_writable_regions",
                    return_value=[
                        (0x101000000, 0x100),
                        (region_base, region_size),
                    ],
                ) as mock_regions,
                patch.object(loader, "_safe_read", side_effect=fake_safe_read),
            ):
                players = loader.load_teams()

            self.assertEqual(len(players), 40)
            # 確認單次掃描：整個區段只讀取 1 次，且第一階段命中季賽即略過第二階段
            self.assertEqual(len(chunk_reads), 1)
            self.assertEqual(mock_regions.call_count, 1)

            self.assertTrue(log_path.exists())
            content = log_path.read_text(encoding="utf-8")

            # 1. 程序連線結果、第一/二階段、候選/選定 Pool、推算球季年份與耗時
            self.assertIn("程序連線成功", content)
            self.assertIn("PID=4321", content)
            self.assertIn("第一階段優先熱區掃描開始: 區段數量=1", content)
            self.assertIn("第二階段備援掃描: 略過", content)
            self.assertIn("候選 Pool #1:", content)
            self.assertIn("選定季賽 Pool #1:", content)
            self.assertIn("推算球季年份: 2026", content)
            self.assertIn("elapsed_sec=", content)
            # 2. 球團摘要與找不到 Anchor 的 WARNING
            self.assertIn(
                f"team_id=2 (廣島) anchor=0x{anchor:X} stride=0x{STRIDE:X} 總人數=40 (一軍=20, 二軍=20)",
                content,
            )
            self.assertIn("[WARNING] 球團掃描: team_id=0 (巨人) 找不到 Anchor", content)
            # 3. 自動偵測玩家球團結果與判定依據
            self.assertIn("自動偵測玩家球團: detected_team_id=2 (廣島)", content)
            self.assertIn("依據=[有效潛力=0, 0x1394一軍=20, 二軍=20, last_team_id=None]", content)
            # 4. 僅記錄異常位址與訊息，不逐筆印正常球員
            self.assertIn(f"addr=0x{bad_addr:X}", content)
            self.assertIn("姓名解析失敗或未通過驗證", content)
            self.assertNotIn("阪神 選手ア", content)

            # 驗證再次呼叫 load_teams() 會以 mode="w" 覆寫舊 Log
            loader_fail = ProspiMemoryLoader(log_path=log_path)
            with patch.object(loader_fail, "connect", side_effect=MemoryLoadError("遊戲未開啟")):
                with self.assertRaises(MemoryLoadError):
                    loader_fail.load_teams()

            overwritten = log_path.read_text(encoding="utf-8")
            self.assertIn("程序連線失敗", overwritten)
            self.assertIn("遊戲未開啟", overwritten)
            self.assertNotIn("PID=4321", overwritten)

    def test_multi_pool_selects_2030_season_save_over_2025_static_pool(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = Path(tmpdir) / "logs" / "memory_scan.log"

            # Pool 1 (低位址): 2025 靜態預設庫 (max birth_year=2007 -> 2025, 0 局數/打席, 0 潛力)
            pool1_base = 0x154000000
            pool1_size = 6 * STRIDE
            mem1 = bytearray(pool1_size)
            for idx in range(3):
                b = self._build_base_record()
                b[0xA16] = 1  # 中日
                b[0xA17] = 1
                struct.pack_into("<H", b, 0xA18, 2005 + idx)  # max 2007 -> 2025
                name = f"靜態\x00中日{chr(0x30A2 + idx)}\x00".encode("utf-8")
                b[0x914 : 0x914 + len(name)] = name
                off = idx * STRIDE
                mem1[off : off + PLAYER_READ] = b

            # Pool 2 (高位址，相隔 > 0x2000000): 2030 季賽存檔庫 (含 2012 出生新秀 -> 2030, 有打席與潛力)
            pool2_base = 0x180000000
            pool2_size = 12 * STRIDE + GROWTH_THRESHOLD_SIG_OFFSET + 64
            mem2 = bytearray(pool2_size)
            growth_blob = struct.pack("<10i", 30000, 30000, 30000, 30000, 30000, 30000, 30000, 30000, 0, 0)
            growth_sig = struct.pack("<8i", *GROWTH_THRESHOLDS)

            # team_id=1 (中日，玩家球團，有潛力值與累積打席)
            for idx in range(3):
                b = self._build_base_record()
                b[0xA16] = 1
                b[0xA17] = 1
                struct.pack_into("<H", b, 0xA18, 2010 + idx)  # max 2012 -> 2030
                struct.pack_into("<H", b, 0x1074, 120)  # PA=120
                name = f"季賽\x00中日{chr(0x30A2 + idx)}\x00".encode("utf-8")
                b[0x914 : 0x914 + len(name)] = name
                off = idx * STRIDE
                mem2[off : off + PLAYER_READ] = b
                mem2[off + GROWTH_OFFSET : off + GROWTH_OFFSET + 40] = growth_blob
                mem2[off + GROWTH_THRESHOLD_SIG_OFFSET : off + GROWTH_THRESHOLD_SIG_OFFSET + 32] = growth_sig

            # team_id=0 (巨人，AI 球團，無潛力值)
            for idx in range(3):
                b = self._build_base_record()
                b[0xA16] = 0
                b[0xA17] = 0
                struct.pack_into("<H", b, 0xA18, 2006 + idx)
                struct.pack_into("<H", b, 0x1074, 80)
                name = f"季賽\x00巨人{chr(0x30A2 + idx)}\x00".encode("utf-8")
                b[0x914 : 0x914 + len(name)] = name
                off = (idx + 5) * STRIDE
                mem2[off : off + PLAYER_READ] = b

            loader = ProspiMemoryLoader(
                log_path=log_path,
                prefs_path=Path(tmpdir) / "logs" / "user_prefs.json",
            )
            loader._pm = type("DummyPM", (), {"process_id": 7777})()

            def fake_safe_read(addr: int, size: int):
                if pool1_base <= addr < pool1_base + pool1_size:
                    rel = addr - pool1_base
                    if rel + size <= pool1_size:
                        return bytes(mem1[rel : rel + size])
                if pool2_base <= addr < pool2_base + pool2_size:
                    rel = addr - pool2_base
                    if rel + size <= pool2_size:
                        return bytes(mem2[rel : rel + size])
                return None

            with (
                patch.object(
                    loader,
                    "_iter_writable_regions",
                    return_value=[(pool1_base, pool1_size), (pool2_base, pool2_size)],
                ) as mock_regions,
                patch.object(loader, "_safe_read", side_effect=fake_safe_read),
            ):
                res = loader.load_teams_with_detection()

            self.assertEqual(mock_regions.call_count, 1)
            self.assertEqual(res.detected_season_year, 2030)
            self.assertEqual(res.detected_team_id, 1)
            self.assertEqual(len(res.players), 6)
            self.assertTrue(all(p.name.startswith("季賽") for p in res.players))

            content = log_path.read_text(encoding="utf-8")
            self.assertIn("第二階段備援掃描: 略過", content)
            self.assertIn("共評估 2 個有效候選 Pool", content)
            self.assertIn("候選 Pool #1:", content)
            self.assertIn("候選 Pool #2:", content)
            self.assertIn("選定季賽 Pool #2:", content)
            self.assertIn("推算年份=2030", content)
            self.assertIn("detected_team_id=1 (中日)", content)

    def test_detect_user_team_prioritizes_growth_ceiling(self) -> None:
        players: list[Player] = []
        # 球團 2 (阪神)：0x1394 一軍/二軍完整，但無潛力值 (AI 隊)
        for i in range(25):
            players.append(Player(name=f"阪神一{i}", team_id=2, birth_year=2000, squad_flag_raw=1))
        for i in range(35):
            players.append(Player(name=f"阪神二{i}", team_id=2, birth_year=2005, squad_flag_raw=2))
        # 球團 1 (中日)：有 0xB014+0x40 有效非零潛力值 (玩家隊)
        for i in range(25):
            players.append(
                Player(
                    name=f"中日一{i}",
                    team_id=1,
                    birth_year=2000,
                    squad_flag_raw=1,
                    growth_ceilings=[80, 75, 70, 65, 60, 55, 50, 45],
                )
            )
        for i in range(35):
            players.append(
                Player(
                    name=f"中日二{i}",
                    team_id=1,
                    birth_year=2012,
                    squad_flag_raw=2,
                    growth_ceilings=[70, 65, 60, 55, 50, 45, 40, 35],
                )
            )

        self.assertEqual(detect_user_team_id(players), 1)

    def test_user_prefs_tiebreaker(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            prefs_path = Path(tmpdir) / "logs" / "user_prefs.json"
            self.assertIsNone(load_last_team_id(prefs_path))
            save_last_team_id(1, prefs_path)
            self.assertEqual(load_last_team_id(prefs_path), 1)

            # 0 (巨人) 與 1 (中日) 完全平手：皆無潛力值且一軍 29 / 二軍 41
            players: list[Player] = []
            for tid in (0, 1):
                for i in range(29):
                    players.append(Player(name=f"T{tid}A{i}", team_id=tid, birth_year=2000, squad_flag_raw=1))
                for i in range(41):
                    players.append(Player(name=f"T{tid}B{i}", team_id=tid, birth_year=2005, squad_flag_raw=2))

            self.assertEqual(detect_user_team_id(players, preferred_team_id=1), 1)

    def test_parse_and_walk_accepts_full_pitch_slots_without_ball_sig(self) -> None:
        buf = self._build_base_record()
        # 填滿 12 槽位（無空槽且違反鏡像），同時塞入 1 個越界槽位 (power=64) 測試單槽過濾
        full_pitches = bytearray(36)
        for slot in range(12):
            full_pitches[slot * 3] = slot  # 0..11 皆合法 bid
            full_pitches[slot * 3 + 1] = 40
            full_pitches[slot * 3 + 2] = 5
        full_pitches[33:36] = bytes((12, 64, 5))  # slot 11 power=64 越界，應僅跳過此槽
        buf[0x30:0x54] = full_pitches
        name_bytes = "新秀\x00太郎\x00".encode("utf-8")
        buf[0x914 : 0x914 + len(name_bytes)] = name_bytes
        buf[0xA16] = 1
        buf[0xA17] = 1
        struct.pack_into("<H", buf, 0xA18, 2012)

        # _ball_sig_ok 仍嚴格把關 Anchor（此區塊無空槽且含越界 -> False）
        self.assertFalse(_ball_sig_ok(bytes(full_pitches)))

        # parse_player_record 應正常解析，並僅過濾掉越界的 slot 11 (保留 11 球種)
        player = parse_player_record(bytes(buf), address=0x111500000)
        self.assertIsNotNone(player)
        assert player is not None
        self.assertEqual(player.name, "新秀 太郎")
        self.assertEqual(player.birth_year, 2012)
        self.assertEqual(len(player.pitch_slots), 11)

        # _walk_team_block 走訪時也不可被 _ball_sig_ok 踢掉
        anchor = 0x11148B340
        anchor_buf = self._build_base_record()
        anchor_buf[0xA16] = 1
        anchor_buf[0xA17] = 1
        anchor_name = "主力\x00選手\x00".encode("utf-8")
        anchor_buf[0x914 : 0x914 + len(anchor_name)] = anchor_name

        records = {
            anchor: bytes(anchor_buf),
            anchor + STRIDE: bytes(buf),
        }
        loader = ProspiMemoryLoader()
        with patch.object(loader, "_safe_read", side_effect=lambda a, s: records[a][:s] if a in records else None):
            walked = loader._walk_team_block(anchor, 1, STRIDE)

        self.assertEqual(len(walked), 2)
        self.assertEqual(detect_season_year(walked), 2030)

    def test_parse_market_record_preserves_two_way_overseas_returnee(self) -> None:
        from core.constants import (
            DRAFT_POOL_TEAM_ID,
            MARKET_POOL_STRIDE,
            MARKET_STATUS_OFFSET,
            MARKET_TYPE_OFFSET,
            MARKET_TYPE_OVERSEAS_RETURN,
        )
        from data_source.memory_loader import parse_market_record

        buf = bytearray(MARKET_POOL_STRIDE)
        buf[0x30:0x54] = _make_valid_pitch_block()
        # 回復力 D57 (0x27), 球速 162 (82) / 體力 A81，再保留 0x2A 低 6 bits 寫入 SP ◎ (raw=7 << 6)
        buf[0x27] = 57
        struct.pack_into("<H", buf, 0x29, (82 & 0x7F) | ((81 & 0x7F) << 7))
        apt_word = (buf[0x2A] & 0x3F) | (7 << 6)
        struct.pack_into("<H", buf, 0x2A, apt_word)
        # 打擊能力與外野守備
        buf[0x1F] = 48  # RF
        buf[0x20] = 30  # contact_r
        buf[0x21] = 47  # contact_l
        buf[0x22] = 62  # power
        buf[0x23] = 75  # speed
        # 紅特: strikeout (nibble 13, bit 1)
        _set_nibble(buf, 13, 1 << 1)
        # 姓名、旅外歸國 (tid=57, orig_tid=7)、出生年 1994
        name_bytes = "大谷\x00翔平\x00".encode("utf-8")
        buf[0x914 : 0x914 + len(name_bytes)] = name_bytes
        buf[0xA16] = DRAFT_POOL_TEAM_ID
        buf[0xA17] = 7
        struct.pack_into("<H", buf, 0xA18, 1994)
        struct.pack_into("<H", buf, 0xA20, 2013)
        struct.pack_into("<H", buf, 0xA30, 0 << 3)
        struct.pack_into("<H", buf, ACTUAL_STAR_OFFSET, 536)
        struct.pack_into("<I", buf, 0x0F28, 32000)
        # 同時寫入投手數據與野手數據，驗證互不覆寫
        struct.pack_into("<H", buf, 0x10DA, 360)  # 120 IP
        struct.pack_into("<H", buf, 0x1036, 150)  # SO
        struct.pack_into("<H", buf, 0x1074, 500)  # PA
        struct.pack_into("<H", buf, 0x1068, 35)   # HR
        # 市場元資料尾段
        struct.pack_into("<I", buf, MARKET_TYPE_OFFSET, MARKET_TYPE_OVERSEAS_RETURN)
        struct.pack_into("<I", buf, MARKET_STATUS_OFFSET, 14)

        player = parse_market_record(bytes(buf), address=0x114FA4368)
        self.assertIsNotNone(player)
        assert player is not None
        self.assertEqual(player.name, "大谷 翔平")
        self.assertEqual(player.market_type, "OVERSEAS_RETURN")
        self.assertEqual(player.market_status_raw, MARKET_TYPE_OVERSEAS_RETURN)
        # 旅外歸國無現役 NPB 球團，不可誤歸為原隊/羅德/火腿
        self.assertIsNone(player.origin_team_id)
        self.assertEqual(player.category, PlayerCategory.TWO_WAY)
        self.assertEqual(player.pitcher_role, PitcherRole.SP)
        self.assertEqual(player.pitcher_aptitude["SP"], "◎")
        self.assertEqual(player.velocity, 162)
        self.assertEqual(player.stamina, 81)
        self.assertEqual(player.recovery, 57)
        self.assertEqual((player.contact_r, player.contact_l, player.power, player.speed), (30, 47, 62, 75))
        self.assertEqual(player.fielding["RF"], 48)
        self.assertEqual(player.pitcher_stats.outs, 360)
        self.assertEqual(player.pitcher_stats.so, 150)
        self.assertEqual(player.batter_stats.pa, 500)
        self.assertEqual(player.batter_stats.hr, 35)
        self.assertIn("strikeout", player.red_traits)
        self.assertEqual(player.actual_star, 536)
        self.assertEqual(player.salary, 32000)

    def test_actual_star_single_offset_and_live_star_table_enrichment(self) -> None:
        # 1. 驗證 STAR_CANDIDATE_OFFSETS 僅含單一 ACTUAL_STAR_OFFSET，不再保留多偏移量猜測列表
        self.assertEqual(STAR_CANDIDATE_OFFSETS, (ACTUAL_STAR_OFFSET,))

        buf = bytearray(PLAYER_READ)
        # 僅在相鄰偏移量 0xEF4 寫入數值，ACTUAL_STAR_OFFSET 留 0 -> 必須回傳 None
        struct.pack_into("<H", buf, 0xEF4, 536)
        self.assertIsNone(_pick_actual_star(bytes(buf), 536))

        # ACTUAL_STAR_OFFSET 超出 1..999 -> 回傳 None
        struct.pack_into("<H", buf, ACTUAL_STAR_OFFSET, 1000)
        self.assertIsNone(_pick_actual_star(bytes(buf), 500))

        # ACTUAL_STAR_OFFSET 為合法 1..999 -> 無視估算距離直接回傳
        struct.pack_into("<H", buf, ACTUAL_STAR_OFFSET, 347)
        self.assertEqual(_pick_actual_star(bytes(buf), 900), 347)

        # 2. 驗證 0x54-stride / 0x1780 team-stride 實機即時星等表覆寫邏輯
        pool_base = 0x100440C10
        table_base = pool_base + LIVE_STAR_POOL_HINT_OFFSET
        table_buf = bytearray(15 * LIVE_STAR_TEAM_STRIDE)

        # team slot 3 (中日) 放入 モイネロ(uid=100454, ★483) 與 大谷(uid=100898, ★347)
        t_off = 3 * LIVE_STAR_TEAM_STRIDE
        struct.pack_into("<I", table_buf, t_off + LIVE_STAR_VALUE_OFFSET, 483)
        struct.pack_into("<I", table_buf, t_off + LIVE_STAR_UID_OFFSET, 100454)
        struct.pack_into("<I", table_buf, t_off + LIVE_STAR_ENTRY_STRIDE + LIVE_STAR_VALUE_OFFSET, 347)
        struct.pack_into("<I", table_buf, t_off + LIVE_STAR_ENTRY_STRIDE + LIVE_STAR_UID_OFFSET, 100898)

        p1 = Player(name="モイネロ リバン", team_id=1, address=pool_base + 0x3E7C90, player_uid=100454, actual_star=485)
        p2 = Player(name="大谷 翔平", team_id=1, address=pool_base + 0x3E7C90 + STRIDE, player_uid=100898, actual_star=536)

        loader = ProspiMemoryLoader()

        def fake_safe_read(addr: int, size: int):
            if table_base <= addr < table_base + len(table_buf):
                rel = addr - table_base
                return bytes(table_buf[rel : min(len(table_buf), rel + size)])
            return None

        with patch.object(loader, "_safe_read", side_effect=fake_safe_read):
            matched = loader._enrich_live_stars(
                [p1, p2],
                [(pool_base, 0x10000000)],
                pool_base,
            )

        self.assertEqual(matched, 2)
        self.assertEqual(p1.actual_star, 483)
        self.assertEqual(p2.actual_star, 347)

    def test_sync_draft_pool_in_place_and_reallocation_fallback(self) -> None:
        from core.constants import DRAFT_POOL_TEAM_ID

        # 建立兩筆選秀候選記錄
        def make_draft_buf(name_raw: bytes, by: int, tid: int = DRAFT_POOL_TEAM_ID) -> bytes:
            b = bytearray(0xA20)
            b[0x914 : 0x914 + len(name_raw)] = name_raw
            b[0xA16] = tid
            b[0xA17] = tid
            struct.pack_into("<H", b, 0xA18, by)
            return bytes(b)

        addr1 = 0x115C7D128
        addr2 = 0x115C80238
        p1 = Player(name="芹田 琉希", team_id=DRAFT_POOL_TEAM_ID, birth_year=2005, address=addr1)
        p2 = Player(name="沼尻 凜太朗", team_id=DRAFT_POOL_TEAM_ID, birth_year=2013, address=addr2)

        loader = ProspiMemoryLoader()
        loader._pm = type("DummyPM", (), {"process_id": 1234})()

        # 情境 A：原地偵測（p1 已被挑走改為 team_id=1，p2 仍在選秀池 team_id=57）
        mem_in_place = {
            addr1: make_draft_buf("芹田\x00琉希\x00".encode("utf-8"), 2005, tid=1),
            addr2: make_draft_buf("沼尻\x00凜太朗\x00".encode("utf-8"), 2013, tid=DRAFT_POOL_TEAM_ID),
        }
        with patch.object(loader, "_safe_read", side_effect=lambda a, s: mem_in_place.get(a)):
            rem, removed = loader.sync_draft_pool([p1, p2], season_year=2031)
        self.assertEqual([p.name for p in rem], ["沼尻 凜太朗"])
        self.assertEqual([p.name for p in removed], ["芹田 琉希"])

        # 情境 B：全數原位址被釋放 -> 備援重掃同屆池，更新位址並移除已選新秀
        p2_moved = Player(name="沼尻 凜太朗", team_id=DRAFT_POOL_TEAM_ID, birth_year=2013, address=0x116000000)
        with (
            patch.object(loader, "_safe_read", return_value=bytes(0xA20)),
            patch.object(loader, "load_draft_pool", return_value=[p2_moved]),
        ):
            rem_b, removed_b = loader.sync_draft_pool([p1, p2], season_year=2031)
        self.assertEqual([p.name for p in rem_b], ["沼尻 凜太朗"])
        self.assertEqual(rem_b[0].address, 0x116000000)
        self.assertEqual([p.name for p in removed_b], ["芹田 琉希"])

        # 情境 C：離開選秀畫面（備援重掃抓到不同屆靜態池，交集為 0）-> 保留現有名單不誤清空
        unrelated = Player(name="其他\x00選手", team_id=DRAFT_POOL_TEAM_ID, birth_year=2004, address=0x1031F7A90)
        with (
            patch.object(loader, "_safe_read", return_value=bytes(0xA20)),
            patch.object(loader, "load_draft_pool", return_value=[unrelated]),
        ):
            rem_c, removed_c = loader.sync_draft_pool([p1, p2], season_year=2031)
        self.assertEqual(len(rem_c), 2)
        self.assertEqual(removed_c, [])

    def test_load_foreign_scout_pool_prefers_0xe90_scout_table_and_excludes_wbc(self) -> None:
        from core.constants import (
            DRAFT_POOL_TEAM_ID,
            FOREIGN_SCOUT_EMPTY_TEAM_ID,
            FOREIGN_SCOUT_STRIDE,
        )
        from data_source.memory_loader import parse_foreign_scout_record

        # 建立模擬記憶體：
        # Region 1 (0x103AC0000): 球隊主動搜尋 10 槽位表 (stride=0xE90, 2 名真洋將 + 8 格 tid=66 未初期化)
        r1_base = 0x103AC0000
        r1 = bytearray(10 * FOREIGN_SCOUT_STRIDE)
        for idx, (nm, by, vel, sta) in enumerate(
            [("ダットン\x00ダグラス\x00", 1999, 155, 72), ("バイロン\x00アダム\x00", 1997, 152, 68)]
        ):
            off = idx * FOREIGN_SCOUT_STRIDE
            r1[off + 0x30 : off + 0x54] = _make_valid_pitch_block()
            struct.pack_into("<H", r1, off + 0x29, ((vel - 80) & 0x7F) | ((sta & 0x7F) << 7))
            nb = nm.encode("utf-8")
            r1[off + 0x914 : off + 0x914 + len(nb)] = nb
            r1[off + 0xA14] = 0x10
            r1[off + 0xA16] = DRAFT_POOL_TEAM_ID
            r1[off + 0xA17] = DRAFT_POOL_TEAM_ID
            struct.pack_into("<H", r1, off + 0xA18, by)
            struct.pack_into("<H", r1, off + 0xA30, 0 << 3)
        for idx in range(2, 10):
            off = idx * FOREIGN_SCOUT_STRIDE
            nb = "未初期化\x00".encode("utf-8")
            r1[off + 0x914 : off + 0x914 + len(nb)] = nb
            r1[off + 0xA16] = FOREIGN_SCOUT_EMPTY_TEAM_ID
            r1[off + 0xA17] = FOREIGN_SCOUT_EMPTY_TEAM_ID
            struct.pack_into("<H", r1, off + 0xA18, 2008)

        # Region 2 (0x155860000): 靜態 WBC 國家隊庫 (tid=32..40, 20 名外籍球員) + 樣板 "プロスピ" (tid=57)
        r2_base = 0x155860000
        r2 = bytearray(22 * STRIDE)
        for idx in range(20):
            off = idx * STRIDE
            r2[off + 0x30 : off + 0x54] = _make_valid_pitch_block()
            nb = f"ソ\x00ヒョン{chr(0x30A2 + idx)}\x00".encode("utf-8")
            r2[off + 0x914 : off + 0x914 + len(nb)] = nb
            r2[off + 0xA14] = 0x10
            r2[off + 0xA16] = 32 + (idx % 8)
            r2[off + 0xA17] = 32 + (idx % 8)
            struct.pack_into("<H", r2, off + 0xA18, 1998)
        # 樣板記錄 "プロスピ" (tid=57) 必須被過濾
        tpl_off = 20 * STRIDE
        nb_tpl = "プロスピ\x00".encode("utf-8")
        r2[tpl_off + 0x914 : tpl_off + 0x914 + len(nb_tpl)] = nb_tpl
        r2[tpl_off + 0xA14] = 0x10
        r2[tpl_off + 0xA16] = DRAFT_POOL_TEAM_ID
        r2[tpl_off + 0xA17] = DRAFT_POOL_TEAM_ID
        struct.pack_into("<H", r2, tpl_off + 0xA18, 1999)

        # 單筆解析驗證：0xE90 精簡記錄可正常解析且不越界讀 actual_star/salary；WBC tid=32 應回傳 None
        p_compact = parse_foreign_scout_record(bytes(r1[:FOREIGN_SCOUT_STRIDE]), address=r1_base)
        self.assertIsNotNone(p_compact)
        assert p_compact is not None
        self.assertEqual(p_compact.name, "ダットン ダグラス")
        self.assertIsNone(p_compact.actual_star)
        self.assertEqual(p_compact.salary, 0)
        self.assertIsNone(parse_foreign_scout_record(bytes(r2[:PLAYER_READ]), address=r2_base))

        # 完整載入驗證：必須選中 Region 1 的 2 名球隊主動搜尋洋將，排除 Region 2 的 20 名 WBC 球員與樣板
        loader = ProspiMemoryLoader()
        loader._pm = type("DummyPM", (), {"process_id": 5555})()

        def fake_safe_read(addr: int, size: int):
            if r1_base <= addr < r1_base + len(r1):
                rel = addr - r1_base
                return bytes(r1[rel : min(len(r1), rel + size)])
            if r2_base <= addr < r2_base + len(r2):
                rel = addr - r2_base
                return bytes(r2[rel : min(len(r2), rel + size)])
            return None

        with (
            patch.object(
                loader,
                "_iter_writable_regions",
                return_value=[(r1_base, len(r1)), (r2_base, len(r2))],
            ),
            patch.object(loader, "_safe_read", side_effect=fake_safe_read),
        ):
            pool = loader.load_foreign_scout_pool(season_year=2031)

        self.assertEqual([p.name for p in pool], ["ダットン ダグラス", "バイロン アダム"])
        self.assertTrue(all(p.market_type == "FOREIGN_SCOUT" for p in pool))

    def test_load_draft_pool_merges_split_heap_clusters_and_syncs_picked_via_meta(self) -> None:
        from core.constants import (
            DRAFT_META_FUTURE_STAR_OFFSET,
            DRAFT_META_PICKED_ROUND_OFFSET,
            DRAFT_META_PTR_ADJUST,
            DRAFT_META_TAG_OFFSET,
            DRAFT_META_UNPICKED_VALUE,
            DRAFT_POOL_TEAM_ID,
        )

        # 建立模擬記憶體：
        # Region 1 (0x103900000): 2 名主區塊新秀 + 全部 4 份 0xA0 元資料表 (含 tag=1/5/6 與 1 名已指名)
        # Region 2 (0x114CA0000): 相距 > 0x600000 的另外 2 名分散堆積區新秀 (含 1 名已於第 1 輪被指名)
        # Region 3 (0x1031F0000): 無元資料表的靜態樣板新秀 (應被排除)
        r1_base = 0x103900000
        r2_base = 0x114CA0000
        r3_base = 0x1031F0000

        r1 = bytearray(0x20000)
        r2 = bytearray(0x10000)
        r3 = bytearray(0x10000)

        def write_prospect(buf: bytearray, off: int, name: str, birth_year: int) -> None:
            buf[off + 0x30 : off + 0x54] = _make_valid_pitch_block()
            nb = name.encode("utf-8") + b"\x00"
            buf[off + 0x914 : off + 0x914 + len(nb)] = nb
            buf[off + 0xA16] = DRAFT_POOL_TEAM_ID
            buf[off + 0xA17] = DRAFT_POOL_TEAM_ID
            struct.pack_into("<H", buf, off + 0xA18, birth_year)
            struct.pack_into("<H", buf, off + 0xA30, 0 << 3)

        p1_addr = r1_base + 0x1000
        p2_addr = r1_base + 0x5000
        p3_addr = r2_base + 0x1000
        p4_addr = r2_base + 0x5000
        tpl_addr = r3_base + 0x1000

        write_prospect(r1, 0x1000, "主區未選一", 2016)
        write_prospect(r1, 0x5000, "主區未選二", 2015)
        write_prospect(r2, 0x1000, "跨區未選三", 2014)
        write_prospect(r2, 0x5000, "跨區已選四", 2013)
        write_prospect(r3, 0x1000, "靜態樣板五", 2012)

        # 在 Region 1 的 0x10000 處寫入 4 份 0xA0 元資料條目（對應 p1..p4，不涵蓋靜態樣板）
        meta_specs = [
            (0x10000, p1_addr, DRAFT_META_UNPICKED_VALUE, 460, 6),
            (0x100A0, p2_addr, DRAFT_META_UNPICKED_VALUE, 420, 1),
            (0x10140, p3_addr, DRAFT_META_UNPICKED_VALUE, 395, 5),
            (0x101E0, p4_addr, 1, 470, 6),  # 第 1 輪已被指名
        ]
        for m_off, p_addr, picked_val, f_star, tag_val in meta_specs:
            struct.pack_into("<Q", r1, m_off, p_addr + DRAFT_META_PTR_ADJUST)
            r1[m_off + DRAFT_META_PICKED_ROUND_OFFSET] = picked_val
            struct.pack_into("<H", r1, m_off + DRAFT_META_FUTURE_STAR_OFFSET, f_star)
            struct.pack_into("<I", r1, m_off + DRAFT_META_TAG_OFFSET, tag_val)

        loader = ProspiMemoryLoader()
        loader._pm = type("DummyPM", (), {"process_id": 6666})()

        def fake_safe_read(addr: int, size: int):
            for base, buf in ((r1_base, r1), (r2_base, r2), (r3_base, r3)):
                if base <= addr < base + len(buf):
                    rel = addr - base
                    return bytes(buf[rel : min(len(buf), rel + size)])
            return None

        with (
            patch.object(
                loader,
                "_iter_writable_regions",
                return_value=[(r1_base, len(r1)), (r2_base, len(r2)), (r3_base, len(r3))],
            ),
            patch.object(loader, "_safe_read", side_effect=fake_safe_read),
        ):
            pool = loader.load_draft_pool(season_year=2034)
            # 1. 合併跨區 3 位未指名新秀，自動排除已選的「跨區已選四」與無元資料的「靜態樣板五」
            self.assertEqual(
                {p.name for p in pool},
                {"主區未選一", "主區未選二", "跨區未選三"},
            )
            self.assertTrue(all(p.draft_meta_addr != 0 for p in pool))
            self.assertTrue(all(p.draft_future_star is not None for p in pool))

            # 2. 模擬「跨區未選三」剛被第一輪挑走：本體 team_id 仍維持 57，僅 meta+0x0C 由 0xFF 改為 0x01
            r1[0x10140 + DRAFT_META_PICKED_ROUND_OFFSET] = 1
            remaining, removed = loader.sync_draft_pool(pool, season_year=2034)
            self.assertEqual({p.name for p in remaining}, {"主區未選一", "主區未選二"})
            self.assertEqual([p.name for p in removed], ["跨區未選三"])
            self.assertEqual(removed[0].draft_picked_round, 1)

    def test_load_draft_pool_finds_meta_in_same_large_region_beyond_32mb_window(self) -> None:
        """回歸測試：靜態複本叢集與即時選秀物件同在單一超大區段內且相距 > 32MB 時，仍須命中元資料表並正常同步。"""
        from core.constants import (
            DRAFT_META_FUTURE_STAR_OFFSET,
            DRAFT_META_PICKED_ROUND_OFFSET,
            DRAFT_META_PTR_ADJUST,
            DRAFT_META_TAG_OFFSET,
            DRAFT_META_UNPICKED_VALUE,
            DRAFT_POOL_TEAM_ID,
        )

        # 單一 256MB 區段：低位 0x103000000 放 3 名靜態複本（成為 best_pool），
        # 高位 0x10C000000（相距 144MB > ±32MB）放 2 名即時選秀物件與 0xA0 元資料表
        reg_base = 0x100000000
        reg_size = 0x10000000

        static_base = 0x103000000
        static_buf = bytearray(0x10000)

        live_base = 0x10C000000
        live_buf = bytearray(0x20000)

        def write_prospect(buf: bytearray, off: int, name: str, birth_year: int) -> None:
            buf[off + 0x30 : off + 0x54] = _make_valid_pitch_block()
            nb = name.encode("utf-8") + b"\x00"
            buf[off + 0x914 : off + 0x914 + len(nb)] = nb
            buf[off + 0xA16] = DRAFT_POOL_TEAM_ID
            buf[off + 0xA17] = DRAFT_POOL_TEAM_ID
            struct.pack_into("<H", buf, off + 0xA18, birth_year)
            struct.pack_into("<H", buf, off + 0xA30, 0 << 3)

        # 靜態複本有 3 人（比即時叢集人數多，確保 best_pool 會選到靜態複本）
        write_prospect(static_buf, 0x1000, "即時新秀甲", 2004)
        write_prospect(static_buf, 0x4000, "即時新秀乙", 2005)
        write_prospect(static_buf, 0x7000, "靜態多餘丙", 2003)

        # 即時物件在 144MB 之外（同一個 256MB 區段內）
        live_p1_addr = live_base + 0x4000
        live_p2_addr = live_base + 0x8000
        write_prospect(live_buf, 0x4000, "即時新秀甲", 2004)
        write_prospect(live_buf, 0x8000, "即時新秀乙", 2005)

        # 0xA0 元資料表位於即時物件旁 (0x10C001000)，其中乙已於第 1 輪被挑走
        meta_specs = [
            (0x1000, live_p1_addr, DRAFT_META_UNPICKED_VALUE, 430, 5),
            (0x10A0, live_p2_addr, 1, 480, 5),
        ]
        for m_off, p_addr, picked_val, f_star, tag_val in meta_specs:
            struct.pack_into("<Q", live_buf, m_off, p_addr + DRAFT_META_PTR_ADJUST)
            live_buf[m_off + DRAFT_META_PICKED_ROUND_OFFSET] = picked_val
            struct.pack_into("<H", live_buf, m_off + DRAFT_META_FUTURE_STAR_OFFSET, f_star)
            struct.pack_into("<I", live_buf, m_off + DRAFT_META_TAG_OFFSET, tag_val)

        loader = ProspiMemoryLoader()
        loader._pm = type("DummyPM", (), {"process_id": 7777})()

        def fake_safe_read(addr: int, size: int):
            end = addr + size
            # 檢查是否與 static_buf 或 live_buf 重疊；未重疊區塊回傳 None 加速稀疏掃描
            for b_base, buf in ((static_base, static_buf), (live_base, live_buf)):
                b_end = b_base + len(buf)
                if addr < b_end and end > b_base:
                    out = bytearray(size)
                    ov_s = max(addr, b_base)
                    ov_e = min(end, b_end)
                    out[ov_s - addr : ov_e - addr] = buf[ov_s - b_base : ov_e - b_base]
                    return bytes(out)
            return None

        with (
            patch.object(
                loader,
                "_iter_writable_regions",
                return_value=[(reg_base, reg_size)],
            ),
            patch.object(loader, "_safe_read", side_effect=fake_safe_read),
        ):
            pool = loader.load_draft_pool(season_year=2025)
            # 應命中 live_buf 元資料表、排除已指名「即時新秀乙」與靜態複本，僅保留未指名的「即時新秀甲」
            self.assertEqual([p.name for p in pool], ["即時新秀甲"])
            self.assertEqual(pool[0].address, live_p1_addr)
            self.assertEqual(pool[0].draft_meta_addr, live_base + 0x1000)
            self.assertEqual(pool[0].draft_future_star, 430)

            # 模擬「即時新秀甲」在第 2 輪被選走 -> sync_draft_pool 立即偵測並刪去
            live_buf[0x1000 + DRAFT_META_PICKED_ROUND_OFFSET] = 2
            remaining, removed = loader.sync_draft_pool(pool, season_year=2025)
            self.assertEqual(remaining, [])
            self.assertEqual([p.name for p in removed], ["即時新秀甲"])
            self.assertEqual(removed[0].draft_picked_round, 2)

    def test_growth_curve_and_stage_parsing(self) -> None:
        from core.constants import (
            LIVE_STAR_GROWTH_F1_OFFSET,
            LIVE_STAR_GROWTH_F2_OFFSET,
            PLAYER_GROWTH_CURVE_OFFSET,
        )
        from data_source.memory_loader import classify_growth_stage, parse_growth_curve

        # 1. 驗證 0x0E60 低 3 bits 成長曲線對照表（含高位旗標遮罩）
        cases = [
            (0x00, 0, "普通"),
            (0x40, 0, "普通"),
            (0x01, 1, "早熟"),
            (0x11, 1, "早熟"),
            (0x02, 2, "晚成"),
            (0x03, 3, "超晚成"),
            (0x45, 5, "兩階段"),
        ]
        for raw_byte, exp_id, exp_name in cases:
            buf = self._build_base_record()
            name_bytes = "測試\x00選手\x00".encode("utf-8")
            buf[0x914 : 0x914 + len(name_bytes)] = name_bytes
            buf[0xA16] = 1
            struct.pack_into("<H", buf, 0xA18, 2005)
            buf[PLAYER_GROWTH_CURVE_OFFSET] = raw_byte
            cid, cname = parse_growth_curve(bytes(buf))
            self.assertEqual((cid, cname), (exp_id, exp_name))
            player = parse_player_record(bytes(buf), address=0x100850000)
            self.assertIsNotNone(player)
            assert player is not None
            self.assertEqual(player.growth_curve_id, exp_id)
            self.assertEqual(player.growth_curve, exp_name)

        # 2. 驗證成長倍率 -> 成長階段分類
        self.assertEqual(classify_growth_stage(1.10, 1.43), "成長期")
        self.assertEqual(classify_growth_stage(0.77, 1.43), "成長期")
        self.assertEqual(classify_growth_stage(0.99, 1.30), "成長期")
        self.assertEqual(classify_growth_stage(1.00, 1.10), "全盛期")
        self.assertEqual(classify_growth_stage(0.90, 1.00), "全盛期")
        self.assertEqual(classify_growth_stage(0.70, 0.90), "全盛期")
        self.assertEqual(classify_growth_stage(0.45, 0.90), "衰退期")
        self.assertEqual(classify_growth_stage(0.35, 0.81), "衰退期")
        self.assertEqual(classify_growth_stage(0.30, 0.72), "衰退期")
        self.assertEqual(classify_growth_stage(0.0, 0.0), "")

        # 3. 驗證 _enrich_live_stars 同步填入 growth_stage
        pool_base = 0x100440C10
        table_base = pool_base + LIVE_STAR_POOL_HINT_OFFSET
        table_buf = bytearray(15 * LIVE_STAR_TEAM_STRIDE)
        t_off = 2 * LIVE_STAR_TEAM_STRIDE
        entries = [
            (0, 100101, 360, 1.10, 1.43, "成長期"),
            (1, 100102, 416, 0.70, 0.90, "全盛期"),
            (2, 100103, 369, 0.30, 0.72, "衰退期"),
        ]
        players = []
        for slot, uid, star, f1, f2, _ in entries:
            e_off = t_off + slot * LIVE_STAR_ENTRY_STRIDE
            struct.pack_into("<I", table_buf, e_off + LIVE_STAR_VALUE_OFFSET, star)
            struct.pack_into("<I", table_buf, e_off + LIVE_STAR_UID_OFFSET, uid)
            struct.pack_into("<ff", table_buf, e_off + LIVE_STAR_GROWTH_F1_OFFSET, f1, f2)
            players.append(
                Player(name=f"測試{slot}", team_id=1, address=pool_base + slot * STRIDE, player_uid=uid)
            )

        loader = ProspiMemoryLoader()

        def fake_safe_read(addr: int, size: int):
            if table_base <= addr < table_base + len(table_buf):
                rel = addr - table_base
                return bytes(table_buf[rel : min(len(table_buf), rel + size)])
            return None

        with patch.object(loader, "_safe_read", side_effect=fake_safe_read):
            matched = loader._enrich_live_stars(players, [(pool_base, 0x10000000)], pool_base)

        self.assertEqual(matched, 3)
        for p, (_, _, star, _, _, exp_stage) in zip(players, entries):
            self.assertEqual(p.actual_star, star)
            self.assertEqual(p.growth_stage, exp_stage)

    def test_iter_writable_regions_excludes_executable_and_non_private(self) -> None:
        """驗證 _iter_writable_regions 僅接受純資料可寫 (0x04/0x08) 且 MEM_PRIVATE (0x20000) 區段。"""
        import ctypes

        self.assertEqual(WRITABLE_PROTECTS, frozenset({0x04, 0x08}))
        self.assertNotIn(0x40, WRITABLE_PROTECTS)
        self.assertNotIn(0x80, WRITABLE_PROTECTS)

        # 模擬 6 個區段：RW+PRIVATE (通過), WC+PRIVATE (通過), RWX+PRIVATE (排除),
        # EWC+PRIVATE (排除), RW+MEM_IMAGE (排除), RW+MEM_MAPPED (排除)
        mock_regions = [
            (0x100000000, 0x10000, MEM_COMMIT, 0x04, MEM_PRIVATE),
            (0x100010000, 0x10000, MEM_COMMIT, 0x08, MEM_PRIVATE),
            (0x100020000, 0x10000, MEM_COMMIT, 0x40, MEM_PRIVATE),  # Denuvo .xcode RWX
            (0x100030000, 0x10000, MEM_COMMIT, 0x80, MEM_PRIVATE),  # EWC
            (0x100040000, 0x10000, MEM_COMMIT, 0x04, 0x1000000),    # MEM_IMAGE
            (0x100050000, 0x10000, MEM_COMMIT, 0x04, 0x40000),      # MEM_MAPPED
        ]
        idx = {"i": 0}

        def fake_vqe(_handle, _addr_ptr, mbi_ptr, mbi_size):
            i = idx["i"]
            if i >= len(mock_regions):
                return 0
            base, size, state, protect, rtype = mock_regions[i]
            idx["i"] = i + 1
            mbi = mbi_ptr._obj
            mbi.BaseAddress = base
            mbi.RegionSize = size
            mbi.State = state
            mbi.Protect = protect
            mbi.Type = rtype
            return mbi_size

        class DummyKernel32:
            def __init__(self) -> None:
                self.VirtualQueryEx = fake_vqe

        loader = ProspiMemoryLoader()
        loader._pm = type("DummyPM", (), {"process_handle": 1})()

        with patch.object(ctypes, "windll", type("DummyWinDLL", (), {"kernel32": DummyKernel32()})()):
            got = list(loader._iter_writable_regions(0x100000000, 0x100060000))

        self.assertEqual(got, [(0x100000000, 0x10000), (0x100010000, 0x10000)])

    def test_growth_threshold_signature_validation(self) -> None:
        """驗證 address + 0xB014 + 0x118 成長門檻簽章：吻合才解析，不吻合回傳空串列。"""
        growth_raw = struct.pack("<10i", 51000, 30000, 16000, 8000, 4000, 2000, 400, 0, 0, 0)
        valid_sig = struct.pack("<8i", *GROWTH_THRESHOLDS)
        bad_sig = struct.pack("<8i", 51000, 30000, 16000, 8000, 4000, 2000, 400, 1)

        self.assertTrue(is_valid_growth_signature(valid_sig))
        self.assertFalse(is_valid_growth_signature(bad_sig))
        self.assertFalse(is_valid_growth_signature(b"\x00" * 16))
        self.assertEqual(parse_growth_ceilings(growth_raw, threshold_sig_raw=valid_sig), [90, 80, 70, 60, 50, 40, 20, 0])
        self.assertEqual(parse_growth_ceilings(growth_raw, threshold_sig_raw=bad_sig), [])

        # 驗證 ProspiMemoryLoader._read_growth_raw 行為
        base = 0x101000000
        loader = ProspiMemoryLoader()

        def fake_read_ok(addr: int, size: int):
            if addr == base + GROWTH_THRESHOLD_SIG_OFFSET and size == 32:
                return valid_sig
            if addr == base + GROWTH_OFFSET and size == 40:
                return growth_raw
            return None

        def fake_read_bad(addr: int, size: int):
            if addr == base + GROWTH_THRESHOLD_SIG_OFFSET and size == 32:
                return bad_sig
            if addr == base + GROWTH_OFFSET and size == 40:
                return growth_raw
            return None

        with patch.object(loader, "_safe_read", side_effect=fake_read_ok):
            self.assertEqual(parse_growth_ceilings(loader._read_growth_raw(base)), [90, 80, 70, 60, 50, 40, 20, 0])
        with patch.object(loader, "_safe_read", side_effect=fake_read_bad):
            self.assertIsNone(loader._read_growth_raw(base))
            self.assertEqual(parse_growth_ceilings(loader._read_growth_raw(base)), [])

    def test_blue_traits_and_pitch_names_2026(self) -> None:
        """驗證 2026 版青特（等級型 bit3 切換 + 變體型 bitmask）與球種名稱表。"""
        # 驗證 2026 實機球種名稱更新
        self.assertEqual(PITCH_NAMES[36], "原創球種")
        self.assertEqual(PITCH_NAMES[38], "真滑球")
        self.assertEqual(PITCH_NAMES[39], "自然噴射球")
        self.assertEqual(PITCH_NAMES[40], "慢速魔球")
        self.assertEqual(PITCH_NAMES[41], "強力曲球")
        self.assertEqual(PITCH_NAMES[42], "螺旋指叉球")
        self.assertEqual(PITCH_NAMES[43], "變速指叉球")

        buf = self._build_base_record()
        buf[0xA16] = 1
        buf[0xA17] = 1
        struct.pack_into("<H", buf, 0xA18, 2002)
        name_bytes = "青特\x00測試\x00".encode("utf-8")
        buf[0x914 : 0x914 + len(name_bytes)] = name_bytes
        # 等級型 nibble 0..10:
        # n0 = 0x0B (bit3=1, grade=3=A) -> 短打A + 巧打型打者
        # n1 = 0x02 (bit3=0, grade=2=B) -> 得分機會B
        # n10 = 0x08 (bit3=1, grade=0=D) -> 滿壘男 (D 為中性不萃取抗傷能力)
        # n6 = 0x07 (bit3=0, grade=7=E) -> 負面等級不應進入 blue_traits
        _set_nibble(buf, 0, 0x0B)
        _set_nibble(buf, 1, 0x02)
        _set_nibble(buf, 6, 0x07)
        _set_nibble(buf, 10, 0x08)

        # 變體型 nibble 11..27:
        # n11: bit2 (對變化球○) + bit3 (對直球○)
        # n12: bit1 (威壓感[野手]) + bit2 (廣角打法)
        # n13: bit1 (三振 - 紅特，必須排除於 blue_traits)
        # n24: bit2 (守備職人) + bit3 (奪三振)
        # n27: bit2 (大場面) + bit3 (哥吉拉)
        _set_nibble(buf, 11, (1 << 2) | (1 << 3))
        _set_nibble(buf, 12, (1 << 1) | (1 << 2))
        _set_nibble(buf, 13, 1 << 1)
        _set_nibble(buf, 24, (1 << 2) | (1 << 3))
        _set_nibble(buf, 27, (1 << 2) | (1 << 3))

        expected_blues = [
            "短打A",
            "巧打型打者",
            "得分機會B",
            "滿壘男",
            "對變化球○",
            "對直球○",
            "威壓感[野手]",
            "廣角打法",
            "守備職人",
            "奪三振",
            "大場面",
            "哥吉拉",
        ]
        self.assertEqual(_extract_blue_traits(bytes(buf)), expected_blues)

        # 1. parse_player_record
        p_main = parse_player_record(bytes(buf))
        self.assertIsNotNone(p_main)
        assert p_main is not None
        self.assertEqual(p_main.blue_traits, expected_blues)
        self.assertIn("抗壓性E", p_main.red_traits)
        self.assertIn("strikeout", p_main.red_traits)
        self.assertNotIn("三振", p_main.blue_traits)
        self.assertNotIn("抗壓性E", p_main.blue_traits)

        # 驗證擴充變體型負面紅特 (擊球反應▼ / 對跑者✕ / 近勝情怯)
        neg_buf = bytearray(buf)
        _set_nibble(neg_buf, 14, 1 << 1)  # 擊球反應▼
        _set_nibble(neg_buf, 19, 1 << 3)  # 對跑者✕
        _set_nibble(neg_buf, 22, 1 << 0)  # 近勝情怯
        p_neg = parse_player_record(bytes(neg_buf))
        self.assertIsNotNone(p_neg)
        assert p_neg is not None
        self.assertIn("hit_react_down", p_neg.red_traits)
        self.assertIn("vs_runner_down", p_neg.red_traits)
        self.assertIn("choke_near_win", p_neg.red_traits)

        # 2. parse_draft_record
        draft_buf = bytearray(buf)
        draft_buf[0xA16] = DRAFT_POOL_TEAM_ID
        draft_buf[0xA17] = DRAFT_POOL_TEAM_ID
        struct.pack_into("<H", draft_buf, 0xA18, 2008)
        p_draft = parse_draft_record(bytes(draft_buf))
        self.assertIsNotNone(p_draft)
        assert p_draft is not None
        self.assertEqual(p_draft.blue_traits, expected_blues)

        # 3. parse_foreign_scout_record
        scout_buf = bytearray(draft_buf[:FOREIGN_SCOUT_STRIDE])
        scout_buf[0xA14] = 0x10
        p_scout = parse_foreign_scout_record(bytes(scout_buf))
        self.assertIsNotNone(p_scout)
        assert p_scout is not None
        self.assertEqual(p_scout.blue_traits, expected_blues)

        # 4. parse_market_record
        mkt_buf = bytearray(MARKET_POOL_STRIDE)
        mkt_buf[:PLAYER_READ] = buf
        struct.pack_into("<I", mkt_buf, MARKET_TYPE_OFFSET, 1)  # DOMESTIC_FA
        p_mkt = parse_market_record(bytes(mkt_buf))
        self.assertIsNotNone(p_mkt)
        assert p_mkt is not None
        self.assertEqual(p_mkt.blue_traits, expected_blues)

    def test_attach_free_agent_ask_salaries_preserves_star_when_low_salary(self) -> None:
        """驗證談約表 +0x30 為年俸（如 600/900 万円）時，不可誤覆寫自由契約球員的 actual_star。"""
        from core.constants import (
            MARKET_NEG_ASK_OFFSET,
            MARKET_NEG_ENTRY_STRIDE,
            MARKET_NEG_PTR_ADJUST,
            MARKET_NEG_STAR_OFFSET,
        )

        p_low = Player(
            name="筒井 大斗",
            team_id=7,
            main_position="SS",
            actual_star=245,
            estimated_star=245,
            salary=900,
            address=0x114E99188,
            market_type="FREE_AGENT",
        )
        p_high = Player(
            name="中川 虎大",
            team_id=6,
            main_position="RF",
            actual_star=360,
            estimated_star=358,
            salary=11000,
            address=0x114E9C2A8,
            market_type="FREE_AGENT",
        )

        table_base = 0x118000000
        table_buf = bytearray(MARKET_NEG_ENTRY_STRIDE * 2)
        for idx, (player, ask_val) in enumerate(((p_low, 900), (p_high, 11000))):
            off = idx * MARKET_NEG_ENTRY_STRIDE
            ptr = player.address + MARKET_NEG_PTR_ADJUST
            struct.pack_into("<QQQ", table_buf, off, ptr, ptr, ptr)
            # 模擬 2026 實機：+0x30 與 +0x5C 皆為年俸（低薪 900 万円落在 1..999 範圍內）
            struct.pack_into("<I", table_buf, off + MARKET_NEG_STAR_OFFSET, ask_val)
            struct.pack_into("<I", table_buf, off + MARKET_NEG_ASK_OFFSET, ask_val)

        loader = ProspiMemoryLoader()
        loader._pm = type("DummyPM", (), {"process_id": 7777})()

        def fake_safe_read(addr: int, size: int):
            if table_base <= addr < table_base + len(table_buf):
                rel = addr - table_base
                return bytes(table_buf[rel : min(len(table_buf), rel + size)])
            return None

        with (
            patch.object(loader, "_iter_writable_regions", return_value=[(table_base, len(table_buf))]),
            patch.object(loader, "_safe_read", side_effect=fake_safe_read),
        ):
            matched = loader._attach_free_agent_ask_salaries([p_low, p_high])

        self.assertEqual(matched, 2)
        self.assertEqual(p_low.ask_salary, 900)
        self.assertEqual(p_low.actual_star, 245)
        self.assertEqual(p_high.ask_salary, 11000)
        self.assertEqual(p_high.actual_star, 360)


if __name__ == "__main__":
    unittest.main()
