# Prospi Analytics — 職棒野球魂 2026 GM 戰情與進階數據分析

專為 **PC 版《職棒野球魂 2026》（`prospi-Win64-Shipping.exe`）** 打造的桌面端即時記憶體分析與 GM 決策輔助工具。  
透過唯讀方式掃描遊戲記憶體中的全聯盟球員與季賽數據，提供進階棒球數據（Sabermetrics）、全守位陣容深度戰情室，以及完整的休賽季球團管理與球探雷達。

> [!NOTE]
> 本工具**僅進行唯讀記憶體讀取**，不會寫入或修改任何遊戲記憶體數值。

---

## 核心功能

### 1. 戰情室總覽（War Room）
- **空間棒球場鑽石配置**：直覺檢視外野（LF / CF / RF）、內野（3B / SS / 2B / 1B）、本壘（C / DH）與中央投手丘（SP / RP / SU / CL）的先發與輪值配置。
- **全守位深度檢視**：快速瀏覽各守位一軍主力、一軍板凳與二軍農場候補名單，以及守位適性評級。

### 2. 數據分析室（Sabermetrics Analytics）
- **投手進階數據表**：計算並展示 ERA、FIP、WHIP 等投球進階指標、球種庫與狀態／紅特標籤。
- **野手進階數據表**：計算並展示 AVG、OBP、SLG、OPS、wOBA、wRC+ 等全聯盟脈絡化打擊指標。
- **高效能表格操作**：支援欄位點擊排序、條件式列著色（頂尖表現／運氣差／警戒）、一二軍與條件篩選，以及球員詳細能力檢視。

### 3. 球隊內部管理（Team Management）
- **契約更改 / 戰力外診斷**：依球員星等、年齡與本季實戰產出估算合理年俸與性價比，輔助續約與戰力外決策。
- **FA 28 人保護名單與搶人**：考量守位稀缺性、潛力與實戰價值自動產出保護名單建議，並分析對手球團可能遺漏的補償人選。
- **春季キャンプ育成方針**：依陣容與球員特性產生春訓育成建議。

### 4. 全聯盟球探雷達（Scouting Radar）
- **選秀會議（Draft Board）**：即時掃描並同步選秀池（Live Draft Board），結合本隊守位需求評分與排序。
- **海外歸國 / FA 補強評估**：比對市場候選人與現有陣容的即時戰力升級幅度。
- **自由合約談約（Free Agents）** 與 **新外國人選手獲得（洋將球探）**：依即戰力或農場潛力模式篩選高 CP 值補強目標。

### 5. LLM 友善陣容匯出（`.txt`）
- 支援一鍵將目前選定球團的完整陣容輸出為結構化純文字檔（依 `SP / RP / SU / CL / C / 1B / 2B / 3B / SS / LF / CF / RF` 分組），包含基礎資訊、投打守各項能力值、球種庫、適性、特殊能力與本季進階數據，方便直接交由大型語言模型（LLM）進行陣容健檢與交易建議。

---

## 系統需求與安裝

- **作業系統**：Windows 10 / 11（64-bit，記憶體讀取依賴 Windows API 與 `pymem`）
- **Python 版本**：Python 3.10 以上（建議 3.11+）
- **相依套件**：
  - `pymem >= 1.13.1`
  - `customtkinter >= 5.2.2`

### 安裝步驟

```powershell
# 1. 複製或進入專案目錄
cd d:\Games\prospi_analytics

# 2. （建議）建立並啟用虛擬環境
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 3. 安裝相依套件
pip install -r requirements.txt
```

---

## 快速開始

1. 先啟動《職棒野球魂 2026》並進入ペナント（季賽）存檔畫面。
2. 啟動應用程式：

```powershell
python main.py
```

- 程式啟動後會自動嘗試掃描全聯盟記憶體，並比對 Multi-Pool 定位最新季賽存檔庫與玩家球團。
- 若遇到權限不足無法附加遊戲處理程序，請以**系統管理員身分**開啟終端機再執行 `python main.py`。
- **離線體驗**：即使未開啟遊戲，也可點擊頂部工具列的 **「載入範例資料」** 按鈕，使用內建模擬資料瀏覽所有介面與功能。

---

## 專案結構

```text
prospi_analytics/
├── main.py                     # 應用程式進入點
├── requirements.txt            # Python 套件相依清單
├── ARCHITECTURE_NOTES.md       # 架構設計、記憶體掃描復盤與開發守則
├── data_source/
│   └── memory_loader.py        # Windows 記憶體掃描與二進位解析核心（唯讀）
├── core/
│   ├── constants.py            # 遊戲記憶體偏移、球團 ID、守位與評級常數表
│   ├── models.py               # Player、LeagueContext 等純領域資料模型
│   ├── classifier.py           # 投手/野手/二刀流與 SP/RP/CL 角色分類引擎
│   ├── sabermetrics.py         # 進階棒球數據（wOBA、wRC+、FIP 等）計算引擎
│   ├── depth_chart.py          # 鑽石球場各守位與投手輪值深度引擎
│   ├── offseason_engine.py     # 休賽季 GM 決策引擎（契約、保護名單、選秀、FA/洋將）
│   └── roster_exporter.py      # LLM 分析專用球隊陣容 .txt 匯出引擎
├── ui/
│   ├── app.py                  # CustomTkinter 主視窗、側邊欄與數據分析室
│   ├── war_room.py             # 戰情室總覽（鑽石球場配置與守位深度面板）
│   ├── offseason_views.py      # 球隊內部管理與全聯盟球探雷達介面
│   └── components.py           # 共用深色主題配色、可拖曳分割視窗與表格元件
├── tests/                      # 單元測試與效能測試
└── logs/                       # 執行期產生的掃描日誌與個人偏好（不納入版控）
```

---

## 架構設計與開發守則

本專案採用嚴格的**單向資料流**設計，隔離底層記憶體操作與上層分析／介面邏輯：

```text
data_source/  ──▶  core/models.py  ──▶  core/（分析與決策引擎）  ──▶  ui/
```

- 上層分析與 UI 模組僅消費 `Player` 等領域模型，不直接操作記憶體位址或匯入 `pymem`。
- 若欲修改記憶體解析邏輯或擴充欄位，請務必先詳閱 [ARCHITECTURE_NOTES.md](ARCHITECTURE_NOTES.md) 中的工程復盤與三大防呆鐵律。

---

## 執行測試

專案使用 Python 內建 `unittest` 框架撰寫測試：

```powershell
python -m unittest discover -s tests -v
```

---

## 疑難排解

- **掃描不到球員或人數異常**：請優先檢視 `logs/memory_scan.log`，確認 Multi-Pool 偵測位址、推算年份、各球團人數與掃描耗時。
- **無法開啟遊戲處理程序**：請確認遊戲行程名稱為 `prospi-Win64-Shipping.exe`，並嘗試以系統管理員身分執行。
