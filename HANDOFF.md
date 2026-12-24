# Panasonic Smart App Local-First (TaiSEIA 101) — 開發交接文件

> 本文件用來在新電腦的全新 Antigravity 對話中無縫接續開發與實機測試。所有設計決策、commit 歷史、協定細節、參考專案調研筆記、驗證結果與待執行實驗皆彙整於此。
>
> **原始對話資訊（備查）**：
> - 主對話 ID：`7518fe2e-08f5-4280-9d9e-e82e5f13e244`
> - 本機 transcript（若需攜帶原始逐字紀錄）：`~/.gemini/antigravity/brain/7518fe2e-08f5-4280-9d9e-e82e5f13e244/.system_generated/logs/transcript.jsonl`
> - 本機當時的環境：macOS、Python `3.14.10`、目標 HA 最低版本 `2024.12.0`（見 `hacs.json`）

---

## 1. 專案背景與開發原則

- **Repository**：`https://github.com/cgjosephlee/panasonic_smart_app`（fork 自 `osk2/panasonic_smart_app`）
- **開發目標**：在盡可能保留原作者架構與程式風格的前提下，為台灣 Panasonic Smart App Home Assistant 整合加入 **Local-First TaiSEIA 101 (SAANET) 區網控制 + 雲端自動 Fallback**。
- **核心限制與風格**：
  - 嚴格遵循同目錄 [AGENTS.md](./AGENTS.md) 內的原則：**KISS、YAGNI、Fail-Fast、Let It Crash、Principle of Least Astonishment、Explicit is Better than Implicit、WYSIWYG、最小依賴（Native-First，零新增外部套件）、Avoid Test-Induced Design Damage**。
  - **零修改 HA 平台與實體檔案**：`entity.py`、`climate.py`、`switch.py`、`sensor.py`、`number.py`、`select.py`、`humidifier.py`、`binary_sensor.py`、`manifest.json` 全部維持不動。
  - **`smartApp/` 保持純 Python 標準庫**：不 import `homeassistant` 或第三方套件，確保單元測試可獨立執行。
  - **Commit 規範**：使用 **Conventional Commits**（`type(scope): description`），英文祈使句、簡潔可讀。
  - **分支隔離**：`AGENTS.md` 與 `HANDOFF.md` 只暫存在 `wip/handoff` 分支，**不要**混入 `feat/local-taiseia-control` 的正式功能 commit。

---

## 2. Git 分支狀態與完整 Commit 清單

### 分支結構
- `master`（`98272f7fd764950da626e6fb77d1fda164c2858c`）：上游基準，訊息 `Fix washing machine mode sensor IndexError on unknown mode (#190)`
- `feat/local-taiseia-control`（`12c1525169c552ad04e9ff5fb29ab8a0f6db8fe0`）：6 個乾淨的功能與測試 commits（**不包含** `AGENTS.md` 與 `HANDOFF.md`）
- `wip/handoff`：從 `feat/local-taiseia-control` 開出的暫存分支，額外多 1 個 commit 存放 `HANDOFF.md` 與 `AGENTS.md`

### `feat/local-taiseia-control` 上的 6 個 Commits（依時間順序）

| Hash | Commit Message | 異動檔案與摘要 |
| :--- | :--- | :--- |
| `7836af3` | `feat(local): add TaiSEIA client and SSDP discovery` | `3 files changed, 471 insertions(+)`：`smartApp/const.py` (+25)、`smartApp/local_discovery.py` (+136)、`smartApp/taiseia.py` (+310) |
| `419ac9f` | `feat(smartapp): prefer local control with cloud fallback` | `1 file changed, 201 insertions(+), 1 deletion(-)`：`smartApp/__init__.py` |
| `48e374b` | `feat(config): add local control options and device overrides` | `5 files changed, 106 insertions(+), 18 deletions(-)`：`__init__.py`、`config_flow.py`、`const.py`、`translations/en.json`、`translations/zh-Hant.json` |
| `8a1f31b` | `test(local): add TaiSEIA and local fallback unit tests` | `2 files changed, 622 insertions(+)`：`tests/test_local_control.py` (+357)、`tests/test_taiseia.py` (+265) |
| `f97cd9a` | `feat(local): fall back to UserGetGWIP for unmatched devices` | `4 files changed, 103 insertions(+), 5 deletions(-)`：`smartApp/urls.py` (+5)、`smartApp/const.py` (+1)、`smartApp/local_discovery.py` (+37)、`smartApp/__init__.py` (+65/-) |
| `12c1525` | `test(local): add UserGetGWIP discovery tests` | `1 file changed, 139 insertions(+), 1 deletion(-)`：`tests/test_local_control.py` |

### 搬到新電腦的操作指令

**1. 原電腦推送兩個分支：**
```bash
git push -u origin feat/local-taiseia-control
git push -u origin wip/handoff
```
*(若不想推到 GitHub，也可用 `git bundle create panasonic_smart_app.bundle --all` 打包帶走。)*

**2. 新電腦拉回並還原乾淨開發狀態：**
```bash
git clone https://github.com/cgjosephlee/panasonic_smart_app.git
cd panasonic_smart_app
git fetch --all
git checkout feat/local-taiseia-control

# 從 wip/handoff 把 AGENTS.md 與 HANDOFF.md 取出到工作區（維持 untracked，不汙染功能分支）
git show wip/handoff:AGENTS.md > AGENTS.md
git show wip/handoff:HANDOFF.md > HANDOFF.md
```

**3. 在新電腦開新 Antigravity 對話的開場提示範例：**
> 請閱讀 `@HANDOFF.md` 與 `@AGENTS.md`，我們在 `feat/local-taiseia-control` 分支上繼續進行 Panasonic Smart App 的 Local-First 實機測試與實驗。

---

## 3. 已定案設計規格（`/grill-me` 共識 + `UserGetGWIP` 優化）

### 3.1 核心決策
- **預設模式**：`local_control = True`（預設開啟 **Local-First + 失敗自動 Fallback 雲端**）；設為 `False` 時退回純雲端，完全相容原作者既有行為。
- **適用家電範圍（v1）**：`LOCAL_SUPPORTED_DEVICE_TYPES = frozenset({1, 4, 8, 14})`
  - **啟用本地**：冷氣 (`1`)、除濕機 (`4`)、空氣清淨機 (`8`)、全熱交換器 ERV (`14`)
  - **維持雲端**：冰箱 (`2`，負溫編碼未驗證且多內建 Wi-Fi)、洗衣機 (`3`，日製機型可能走 `DeviceJPInfo` 雲端橋接)、智慧開關 (`17`，多迴路 `DeviceID > 1` 在 TaiSEIA PDU 內無對應欄位)
- **輪詢架構**：保留既有單一 `DataUpdateCoordinator` 與 `get_device_with_info()` 結構，不做雙 Coordinator 拆分，不動任何 entity/platform 檔案。

### 3.2 HA 設定介面（`config_flow.py` + 雙語翻譯）
- `ConfigFlow` 與 `OptionsFlow` **兩處皆提供**：
  - `local_control`（`bool`，預設 `True`）
  - `local_devices`（JSON 物件字串，如 `{"GWID": "192.168.1.50"}`；允許空字串或 `{}`）
- **Fail-Fast 驗證**（`parse_local_devices()`）：
  - 在 `_test_credentials(client)` **之前**驗證。
  - 非 JSON、非 dict（如 list）、空 key、非字串 key/value、空 host、host 含空白/CR/LF 一律丟 `ValueError`，表單顯示 `invalid_local_devices` 並保留使用者原本填寫的欄位值（含 `proxy`、`update_interval`、`local_control`、`local_devices`）。
  - 憑證測試用的暫存 `SmartApp` 一律傳入 `local_control=False`。
  - 通過驗證後以 dict 形式存入 `entry.data` / `entry.options`。
- **設定讀取優先序**：`entry.options` → `entry.data` → 預設值（`DEFAULT_LOCAL_CONTROL = True`、`{}`）。
- **翻譯檔案**：`translations/en.json` 與 `translations/zh-Hant.json` 的 `config.step.user.data`、`config.error`、`options.step.init.data`、`options.error` 皆已補齊。

### 3.3 區網探索生命週期（懶載，無額外背景計時器）
- `local_control = False`：跳過所有探索與本地讀寫。
- `local_control = True`：在 `get_device_with_info()` 內，符合以下任一條件時執行一次完整探索：
  1. **首次更新**（`_last_local_discovery_at is None`）：`ssdp_search()` 與 `get_devices`、3 支報表 API **併發執行**；**在 `failed_reports` 檢查前先 `await ssdp_task`**，確保首次拋出 `PanasonicIncompleteUpdate` 時不會漏出未 awaited 的 task。
  2. **定期重探**：距上次探索滿 **30 分鐘**（`LOCAL_REDISCOVER_INTERVAL = 30 * 60`）。
  3. **故障重探**：發生本地傳輸錯誤（`_local_rediscover_needed = True`）且距上次探索已過 **60 秒冷卻**（`LOCAL_REDISCOVER_COOLDOWN = 60`）。
- 一般輪詢（未達上述條件）：不跑 SSDP、也不打 `UserGetGWIP`，保留仍存在於支援裝置清單的 `_local_clients` 並套用手動覆寫。

### 3.4 三層本地 IP 解析流程（依優先序）

僅針對四類支援家電（`1 / 4 / 8 / 14`）依序解析：

1. **Tier 1 — 手動覆寫 (`local_devices`)**
   - `normalize_mac_gwid()`：去掉 `:` / `-`、去空白、轉大寫，符合 `^[0-9A-F]{12}$` 者正規化為 12 碼大寫 hex。
   - `normalize_gwid_key()`：MAC GWID 使用正規化值；非 MAC（如內建 Wi-Fi 含 `+`/`/`/`=` 的 Base64 字串）做 `strip()` 並**保留大小寫**。
   - 命中的裝置直接建立 `TaiSeiaClient`，**略過 SSDP `/device.xml` probe 與 `UserGetGWIP`**。
2. **Tier 2 — SSDP `M-SEARCH` 自動探索（零雲端配額、不做全子網掃描）**
   - UDP IPv4 multicast `239.255.255.250:1900`、`IP_MULTICAST_TTL = 2`、timeout `3.0s`。
   - 2 個 Panasonic 專屬 Search Targets（刻意不送 `ssdp:all`，避免收雜訊）：
     - `urn:schemas-upnp-org:service:SwitchPower:1`
     - `urn:schemas-upnp-org:device:airconditonDevice:1`（原廠拼字確實是 `airconditon`）
   - 回應內文（轉小寫）須含 `LOCAL_SSDP_MARKERS = ("switchpower", "57223", "airconditon", "panasonic")` 之一，直接取 responder source IP（不解析 `LOCATION`）。
   - 對 `ssdp_hosts - override_hosts` 併發呼叫 `TaiSeiaClient(host, 0).fetch_device_endpoint()`（`GET /device.xml`），從 `<UDN>` 尾端抓 12 碼 MAC。
   - 配對邏輯隔離於 `match_device_for_endpoint(endpoint, devices_by_gwid)`，保留日後擴充非 MAC 自動配對的切入點。
   - 若環境不允許建立 UDP socket（`OSError`），僅記 debug log 並回傳空集合，優雅退回 Tier 3 / 雲端。
3. **Tier 3 — 雲端 `POST /api/UserGetGWIP`（極簡版，僅查 Tier 1 & 2 仍未配對的支援裝置）**
   - 呼叫 `POST https://ems2.panasonic.com.tw/api/UserGetGWIP`，header 帶 `cptoken`，JSON body `{"GWID": gwid}`，使用 `request(..., expect_json=False)` 保留純文字回應。
   - **採 YAGNI 極簡解析 `parse_gw_ip(raw)`**：僅 `raw.strip().strip('"').strip()` 後交由標準庫 `ipaddress.IPv4Address` 驗證，拒絕空值、無效 IPv4 與 `0.0.0.0`（`addr.is_unspecified`）；**不做猜測性的 JSON 欄位解析**。
   - 若回應非空但無法解析為 IPv4，`get_gw_ip()` 會記錄 debug log：`UserGetGWIP returned unexpected payload for <gwid>: <前200字>`，方便實機實驗直接看到真實格式。
   - 遇到 `PanasonicExceedRateLimit`（HTTP 429）立刻 `break`，中止剩餘裝置的 `UserGetGWIP` 查詢以免加劇限流。
   - 拿到合法 IPv4 後執行一次快速 TCP 探測 `is_local_port_open(ip, port=57223, timeout=3.0)`：
     - **埠有開** → 直接以雲端 `GWID` + `DeviceType` 建立 `TaiSeiaClient`（**不依賴 `/device.xml` MAC 配對**，理論上可直接支援內建 Wi-Fi Base64 GWID 機型與跨 VLAN）。
     - **埠不通** → 略過，該裝置維持走雲端（30 分鐘後重試）。

### 3.5 TaiSEIA 101 協定實作與錯誤降級語意
- **端點**：TCP `57223`、`POST /SmartHome/Control`（UPnP SOAP `urn:schemas-upnp-org:service:SwitchPower:1#SetSaanet`）、`GET /device.xml`。
- **傳輸層**（[taiseia.py](./custom_components/panasonic_smart_app/smartApp/taiseia.py)）：
  - 使用純標準庫 **`asyncio.open_connection`**（不用 `aiohttp` / `http.client`），因為 CZ-T006 / CZ-T007 內嵌 HTTP 伺服器會回傳**不合標準的裸 LF（`\n` / `\n\n`）換行**，嚴格 parser 會直接報錯。
  - 偵測最早出現的 `b"\r\n\r\n"` 或 `b"\n\n"` 切開標頭與 body。
  - 解析 `Content-Length`（避免 keep-alive 連線卡到 timeout 才結束）與 `Transfer-Encoding: chunked`（支援 CRLF 與裸 LF）。
  - HTTP 狀態碼 ≥ 400 時丟 `TaiSeiaCommandRejected`。
  - Timeout `LOCAL_REQUEST_TIMEOUT = 5.0` 秒。
- **PDU 格式（6 bytes）**：`[0x06, typeId, serviceId, dataHi, dataLo, xor]`
  - 寫入時 `serviceId` 的最高位設為 1（`0x80 | (service & 0x7F)`）；讀取時清為 0（`service & 0x7F`）。
  - 最後 1 byte 為前 5 bytes XOR 校驗。
- **讀取狀態（`ALL_STATES`）**：
  - 送 `[0x06, 0x00, 0x08, 0xFF, 0xFF, 0x0E]`。
  - 解析 `(sid, hi, lo)` 三元組為無號 16-bit 整數。
  - 依 `DEVICE_STATUS_CODES[device_type]` 過濾，略過 `None` 與無效值 `0xFFFF`（`TAISEIA_INVALID_VALUE`），key 格式化為大寫 `0xXX`。
  - 若目標狀態碼清單非空但交集為空 → 丟 `TaiSeiaCommandRejected` → fallback 回雲端 `get_device_info()` 且**保留**本地 client。
- **寫入指令（`set_command(auth, command, value, deviceId=1)`）**：
  - 僅當 `deviceId == 1` 且 `auth` 對應裝置有本地 client 時嘗試本地寫入。
  - **相容既有呼叫端的 `+ 0x80` 混用習慣**：專案既有平台有的送預先 OR 過的十進位/十六進位（如 `128`/`129`/`130`/`132`/`135`/`136`/`139`/`140`/`142`/`143`/`153`/`154`/`155`/`159`/`213`/`0x91`/`0x80+0x0D`），有的送原始代碼（如 `3`/`5`/`21`/`23`/`24`/`30`/`86`/`0`）。本地層統一先做 `raw_command = int(command, 0) if isinstance(command, str) else int(command)` 再 `service = raw_command & 0x7F`，最後交給 `make_pdu(..., write=True)` 統一加 `0x80`。
  - 本地寫入成功直接回傳 `True`（對齊 `switch.py`/`select.py` 的 `command_succeeded is not True` 檢查）。
- **兩類失敗嚴格區分（`_handle_local_failure`）**：
  - **`TaiSeiaCommandRejected`**（`FFFFFFFFFFFF`、不支援服務 `0x7F`、hex/長度/XOR 校驗錯誤、缺少 `<RetSaanetValue>`、HTTP ≥ 400、非數值 `command`/`value`、空 `ALL_STATES` 交集）→ **保留本地 client**，僅該筆改走雲端。
  - **傳輸錯誤**（`OSError`、`TimeoutError` 等）→ **移除該裝置本地 client**、該筆改走雲端，並設 `_local_rediscover_needed = True`（冷卻 60 秒後於下一輪輪詢重探）。

---

## 4. 程式碼檔案結構總覽

### 新增檔案（功能分支）
- `custom_components/panasonic_smart_app/smartApp/taiseia.py`：`TaiSeiaCommandRejected`、`LocalDeviceEndpoint`、`xor_checksum`、`make_pdu`、`status_key`、`parse_all_states`、`xml_tag`、`mac_from_udn`、`_find_header_end`、`_decode_chunked`、`TaiSeiaClient`（`_http_request`、`_do_http_request`、`set_saanet`、`fetch_all_states`、`write`、`fetch_device_endpoint`）
- `custom_components/panasonic_smart_app/smartApp/local_discovery.py`：`normalize_mac_gwid`、`normalize_gwid_key`、`parse_local_devices`、`format_local_devices`、`match_device_for_endpoint`、`parse_gw_ip`、`is_local_port_open`、`_SSDPProtocol`、`ssdp_search`
- `tests/test_taiseia.py`：10 個測試（含真實 loopback TCP server 驗證裸 LF keep-alive、chunked、SOAP 封包、`/device.xml` 與 8 種拒收 subtests）
- `tests/test_local_control.py`：21 個測試（helper、Tier 1/2/3、不支援機型隔離、Base64 GWID、`local_control=False`、空 `ALL_STATES`、位元遮罩正規化、`deviceId != 1` 繞過、拒收 vs 傳輸錯誤、冷卻/週期、`PanasonicIncompleteUpdate` 不漏 task、`is_local_port_open` loopback、429 中止查詢、純文字 `get_gw_ip` 與異常 payload debug log）

### 修改檔案（功能分支）
- `custom_components/panasonic_smart_app/const.py`：新增 `CONF_LOCAL_CONTROL`、`CONF_LOCAL_DEVICES`、`DEFAULT_LOCAL_CONTROL = True`
- `custom_components/panasonic_smart_app/__init__.py`：依 `options -> data -> default` 讀取並傳給 `SmartApp(...)`
- `custom_components/panasonic_smart_app/config_flow.py`：`ConfigFlow` 與 `OptionsFlow` 支援並驗證 `local_control` 與 `local_devices`
- `custom_components/panasonic_smart_app/translations/en.json`、`zh-Hant.json`：補齊雙語標籤與 `invalid_local_devices` 錯誤文字
- `custom_components/panasonic_smart_app/smartApp/const.py`：新增 `LOCAL_*` 與 `TAISEIA_*` 常數（含 `LOCAL_PORT_PROBE_TIMEOUT = 3.0`、`LOCAL_SUPPORTED_DEVICE_TYPES = frozenset({1, 4, 8, 14})`）
- `custom_components/panasonic_smart_app/smartApp/urls.py`：新增 `get_gw_ip()`（`/UserGetGWIP`）
- `custom_components/panasonic_smart_app/smartApp/__init__.py`：新增 `local_control` / `local_devices` 參數、`_is_local_supported_device`、`_should_run_ssdp`、`_apply_manual_local_clients`、`_update_local_clients`（含 Tier 1→2→3）、`_get_local_client`、`_handle_local_failure`、`_fetch_device_info_local`、`get_gw_ip`、`request(..., expect_json=True)`，並接入 `get_device_with_info()` 與 `set_command()`

### 刻意未動檔案
- `entity.py`、`climate.py`、`switch.py`、`sensor.py`、`number.py`、`select.py`、`humidifier.py`、`binary_sensor.py`、`refrigerator.py`、`manifest.json`、`commands/command_list.json`、`tests/test_refrigerator.py`

### 既有程式觀察到的既有瑕疵（與本功能無關，僅備註）
- `climate.py` L195 / L197：`async_set_preset_mode` 漏寫 `await`（既有程式碼，未動）。
- `sensor.py`：部分舊感測器仍使用舊版 `state` / `unit_of_measurement`；較新感測器（如 `PanasonicCO2FootprintSensor`、`PanasonicRefOpenDoorSensor`、冰箱感測器）使用 `native_value` / `native_unit_of_measurement`。

---

## 5. 參考專案調研筆記

### 5.1 `https://github.com/tasict/homebridge-panasonic-smart-app`
- **雲端 API 完全相同**：`https://ems2.panasonic.com.tw/api`、`APP_TOKEN = "D8CBFF4C-2824-4342-B22D-189166FEF503"`、`USER_AGENT = "okhttp/4.9.1"`，核心 5 支端點一致。
- **解開的協定謎團**：HA 舊程式中 `set_command` 神秘的 `+ 128`（`0x80`），正是 **TaiSEIA 101 的 Write Flag（bit 7 = 1）**；雲端 `CommandList` 內早已標註 `"ProtocalType": "SAA"` / `"SAANET"`。
- **重要踩坑**：CZ-T006/T007 的 HTTP 回應為**裸 LF（`\n`）**，Node 版因此改用原生 `http.request` + `insecureHTTPParser: true`（我們對應採用 `asyncio.open_connection`）。
- **版本限制參考**：該專案 v2.1.1 記錄部分新款內建 Wi-Fi 機型 `GWID` 含 `+`/`/`/`=`（非 12 碼 MAC），因此它的純 MAC 配對無法匹配（我們已保留手動覆寫非 MAC GWID，並加上 Tier 3 `UserGetGWIP` 待實測驗證）。
- **其他可借鏡但暫未導入的點**：`TokenStore`（持久化 session 3 天內免重登，降低手機 App 被踢登出機率）、雙優先權請求佇列（使用者指令插隊於背景輪詢前）、子網 TCP 57223 掃描（我們選擇改用 `UserGetGWIP` 取代暴力掃描）。

### 5.2 `https://github.com/n71154plus/panasonic_taiseia_local`
- **最大亮點（已採納極簡版）**：`POST /api/UserGetGWIP`（body `{"GWID": gwid}`，header `CPToken`）。公開網路查無官方文件，幾乎只有此專案使用；該專案的 `parse_gw_ip_payload()` 猜測了 7 種 JSON dict key（`"IP"`, `"Ip"`, `"ip"`, `"GWIP"`, `"GwIP"`, `"Host"`, `"host"`）且重複 `json.loads`，我們依 YAGNI 僅保留純/引號 IPv4 解析 + debug log 觀察真實格式。
- **重要實機行為警告（待實驗 B 驗證）**：該專案宣稱冷氣開啟「乾燥防霉」（`0x17`，或 UX/VX 機型 `0x56`）後，**本地送 `0x00 = 0` 不會啟動正式乾燥防霉**（送 `0x00 = 2/3` 會被拒收），必須走 EMS 雲端關機才會執行；因此該專案預設採 `hybrid`（讀本地、寫雲端）。**此點尚未經我們自己實機驗證，已暫緩等待實驗 B**。
- **其他實戰經驗備忘**：
  - **CZ-T006 效能偏弱**：該專案全域併發上限 2、timeout 12s、重試 3 次（我們目前 `get_device_with_info` 循序讀天然併發 1、timeout 5s、0 重試）。
  - **`ALL_STATES` 偶發漏欄位**：部分除濕機（如 F-YV32MH）空品暫存器（PM2.5 `0x53`、PM1.0 `0x56`、PM Level `0x52`、異味 `0x51`）不會出現在 `ALL_STATES`，需單筆 Read PDU 才讀得到。
  - **PIOT-V2 模組差異**：部分模組拒絕 `REG_REGISTER`（`0x00`）但正常回應 `0x04`（類型）、`0x06`（機型）、`0x07`（服務清單）、`0x08`（`ALL_STATES`）。我們由雲端取得裝置與指令清單，暫不受影響。
  - **EMS HTTP 417 純文字**：實機遇過 `此CPToken已經逾時` 以純文字（非 JSON `StateMsg`）回傳。
  - **SSDP 多送 `ssdp:all`**：可提高部分韌體探索率，但雜訊較多；目前維持 2 個專屬 ST 並靠 `UserGetGWIP` 補底。
- **我們目前實作較穩的地方**：我們使用 `asyncio.open_connection` 容忍裸 LF 回應，比 `panasonic_taiseia_local` 直接使用 `aiohttp` 更免疫 CZ-T006/T007 非標準 HTTP 回應。

---

## 6. 單元測試與驗證現況

最新驗證狀態（對應 `feat/local-taiseia-control` @ `12c1525`）：
- **總計 35 個測試全部通過**：`Ran 35 tests in 0.074s, OK`
  - `tests/test_refrigerator.py`：4 tests
  - `tests/test_taiseia.py`：10 tests（含 8 個 rejection subtests）
  - `tests/test_local_control.py`：21 tests
- **已知執行環境細節**：
  - `test_taiseia.py` 與 `test_local_control.py::test_is_local_port_open` 會開啟 `127.0.0.1` loopback TCP socket，若在阻擋 localhost socket 的沙盒內執行會出現 `PermissionError: [Errno 1] Operation not permitted`；在一般終端機（或允許 bypass sandbox）即可正常通過。
  - `test_taiseia.py::test_fetch_all_states_bare_lf_keep_alive` 已使用 `try/finally: release.set()` 避免 `addAsyncCleanup` LIFO 與 `server.wait_closed()` 互等死結。

### 驗證指令
```bash
python3 -m unittest discover -s tests -v

python3 -m json.tool custom_components/panasonic_smart_app/translations/en.json > /dev/null
python3 -m json.tool custom_components/panasonic_smart_app/translations/zh-Hant.json > /dev/null

python3 -m py_compile \
  custom_components/panasonic_smart_app/const.py \
  custom_components/panasonic_smart_app/__init__.py \
  custom_components/panasonic_smart_app/config_flow.py \
  custom_components/panasonic_smart_app/smartApp/const.py \
  custom_components/panasonic_smart_app/smartApp/urls.py \
  custom_components/panasonic_smart_app/smartApp/taiseia.py \
  custom_components/panasonic_smart_app/smartApp/local_discovery.py \
  custom_components/panasonic_smart_app/smartApp/__init__.py \
  tests/test_taiseia.py \
  tests/test_local_control.py
```

---

## 7. 待執行的實機測試與實驗計畫

### 實驗 A：本機電腦端直接探測（不需動 HA）

確認電腦與冷氣在**同一個區網 / VLAN**，在專案根目錄執行：

**A1. SSDP 探索 + `/device.xml` + `ALL_STATES`：**
```bash
PYTHONPATH=custom_components/panasonic_smart_app python3 -c '
import asyncio
from smartApp.local_discovery import ssdp_search
from smartApp.taiseia import TaiSeiaClient

async def main():
    hosts = await ssdp_search()
    print("SSDP hosts:", hosts)
    for host in sorted(hosts):
        client = TaiSeiaClient(host, 1)
        print(host, "endpoint:", await client.fetch_device_endpoint())
        print(host, "states:", await client.fetch_all_states())

asyncio.run(main())
'
```

**A2. 內建 Wi-Fi 機型完整 `/device.xml` 與 `57223` 探測（研究 GWID mapping）：**
```bash
PYTHONPATH=custom_components/panasonic_smart_app python3 -c '
import asyncio
from smartApp.local_discovery import is_local_port_open
from smartApp.taiseia import TaiSeiaClient

async def main():
    ip = "192.168.1.50"  # 換成路由器查到的冷氣 IP
    print("port 57223 open:", await is_local_port_open(ip))
    client = TaiSeiaClient(ip, 1)
    print(await client._http_request("/device.xml", "GET", {}))
    print("states:", await client.fetch_all_states())

asyncio.run(main())
'
```

**A3. 單筆本地寫入（例如設溫 `26`°C）：**
```bash
PYTHONPATH=custom_components/panasonic_smart_app python3 -c '
import asyncio
from smartApp.taiseia import TaiSeiaClient

async def main():
    client = TaiSeiaClient("192.168.1.50", 1)  # 換成實際 IP
    await client.write(0x03, 26)
    print("after write:", await client.fetch_all_states())

asyncio.run(main())
'
```

**A4. 實測 `POST /api/UserGetGWIP` 真實回傳格式（建議重點觀察 MAC 與非 MAC 內建 Wi-Fi 機型）：**
```bash
PYTHONPATH=custom_components/panasonic_smart_app python3 -c '
import asyncio, getpass, aiohttp
from smartApp import SmartApp
from smartApp import urls

async def main():
    user = input("Smart App 帳號: ")
    pw = getpass.getpass("Smart App 密碼: ")
    async with aiohttp.ClientSession() as session:
        app = SmartApp(session, user, pw, local_control=False)
        await app.login()
        devices = await app.get_devices()
        for d in devices:
            gwid = d.get("GWID", "")
            raw = await app.request(
                method="POST",
                headers={"cptoken": app._cp_token},
                endpoint=urls.get_gw_ip(),
                data={"GWID": gwid},
                expect_json=False,
            )
            dtype = d.get("DeviceType")
            print(d.get("NickName"), f"type={dtype}", f"gwid={gwid!r}", f"raw={raw!r}")

asyncio.run(main())
'
```
*注意：記錄實際的 `raw` 格式（純 IP、引號 IP、JSON 物件、`0.0.0.0` 或錯誤字串），確認 `parse_gw_ip()` 是否符合真實情況。*

### 實驗 B：乾燥防霉「雲端關機 vs 本地關機」訊號差異實驗
1. 在冷氣開啟「乾燥防霉」（`0x17` 或 UX/VX 機型的 `0x56`）並維持運轉（冷氣/除濕模式）。
2. **對照組（原廠 App 雲端關機）**：
   - 可用 `mitmproxy` / `Proxyman` 觀察 App 按關機時實際發了什麼 EMS API 請求與參數（是不是單純 `DeviceSetCommand?DeviceID=1&CommandType=128&Value=0` 或有額外參數/多筆請求？）。
   - 同時每 1~2 秒跑一次本地 `fetch_all_states()` 記錄 `0x00`、`0x01`、`0x17`/`0x56` 等暫存器變化與機體是否進入乾燥吹風。
3. **實驗組（本地關機 `await client.write(0x00, 0)`）**：
   - 重複同樣條件，觀察冷氣機體是否啟動乾燥防霉，並比較暫存器變化。
4. 根據結果決定是否維持寫入 Local-First、新增混合模式、或僅在乾燥防霉開啟時將關機路由至雲端。

### 實驗 C：Home Assistant 端到端驗收
- **部署**：
  - Docker 測試 HA：**務必使用 `--network=host`**，否則收不到 UDP `239.255.255.250:1900` SSDP multicast。
  - 既有 HA：備份 `config/custom_components/panasonic_smart_app/` 後覆蓋並重啟。
- **Debug Log**：
  ```yaml
  logger:
    default: info
    logs:
      custom_components.panasonic_smart_app: debug
  ```
- **判讀方式**：
  - **走本地**：不再出現該裝置的 `DeviceGetInfo` / `DeviceSetCommand` 雲端請求 log，控制延遲明顯下降（無雲端 `@delay` 2 秒間隔）。
  - **走 fallback**：出現 `Local get_device_info/set_command refused/failed for '<裝置名>' (...); falling back to cloud.`。
  - **`UserGetGWIP` 格式不符**：出現 `UserGetGWIP returned unexpected payload for <gwid>: ...`。
- **驗收清單**：
  1. `local_control` 預設開啟 + SSDP 首輪即走本地
  2. 冷氣開關 / 調溫 / 模式 / 風量 / nanoeX 控制與狀態同步
  3. Tier 3 `UserGetGWIP` 針對未配對或內建 Wi-Fi 機型的實測結果
  4. `OptionsFlow` 填入無效 JSON（如 `{bad`）是否正確攔截並保留輸入值；填入真實 `{"GWID": "IP"}` 是否覆寫成功
  5. 故意填入無效 IP（如 `{"<GWID>": "192.168.1.254"}`）確認逾時後自動 fallback 雲端且 60 秒後可重探
  6. 關閉 `local_control` 確認完整切回純雲端；確認冰箱 / 洗衣機 / 智慧開關不受影響維持雲端

---

## 8. 刻意延後／待實測後決定的事項（YAGNI）

1. **內建 Wi-Fi 機型 `GWID` 自動配對**：先看 `UserGetGWIP` 是否已足以解決；若不行且實驗 A2 找到規律，擴充 `match_device_for_endpoint()`。
2. **分離雲端低頻輪詢與本地高頻輪詢**：目前保留原作者單一 Coordinator 結構；若之後把 `update_interval` 調快（如 15~30 秒），須先將 `get_devices` 與 3 支月報表改為低頻快取，避免打爆雲端配額（HTTP 429）。
3. **CZ-T006 逾時與短重試調參**：若實測偶發 `5.0s` timeout 頻繁 fallback，再調大 `LOCAL_REQUEST_TIMEOUT` 或補 1 次短重試。
4. **`ALL_STATES` 漏欄位補查**：若實測發現特定感測器（如除濕機 PM2.5 `0x53` / PM1.0 `0x56`）在本地變 `unavailable`，再補單筆 Read PDU。
5. **乾燥防霉關機策略**：待實驗 B 結論出爐後決定。
6. **Session Token 持久化**：可參考 Homebridge 專案 `TokenStore`，降低 HA 重啟時把手機 App 踢登出的機率。
7. **`UserGetGWIP` 格式調整**：待實驗 A4 確認實際回傳格式後決定是否需要調整 `parse_gw_ip()`。
