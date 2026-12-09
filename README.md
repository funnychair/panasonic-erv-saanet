# panasonic-erv-saanet

Panasonic 全熱交換器（ERV）**區網本地控制**，走松下台灣的 SAANET / TaiSEIA 介面，
不經雲端、不用原廠 App。提供 Home Assistant 的 MQTT climate 實體
（開關 / 換氣模式 / 風量），並可直接寫入裝置。

English: local LAN control for Panasonic ERV units through the SAANET (TaiSEIA)
HTTP/SOAP interface exposed by the CZ-T006 / CZ-T012 Wi-Fi modules. No cloud,
no vendor app; bridges into Home Assistant over MQTT discovery.

## 為什麼

松下模組的雲端路徑常常整個掉線（實測可連續 46 小時 `deviceOffline`，
但機器面板照常運作）。模組本身有區網介面（TCP 57223），只是官方只拿來做雲端通道。
本專案直接跟模組講話，狀態與控制都在家裡的網路上完成。

## 支援機種

在 **FY-25ZY1W + CZ-T012**（台灣，韌體 `SW_VER 2.0.3 (FIX_SSID) EMS_4`）實測：

| 功能 | register | 值 |
|--|--|--|
| 電源 | `0x00` | 0=OFF / 1=ON |
| 換氣模式 | `0x15` | 1=全熱換氣 / 2=普通換氣 |
| 風量 | `0x56` | 0=弱 / 1=強 |

同一顆模組也用在 CZ-T006 的機種上（冷氣、除濕機等），但 register 表不同，
本專案只實作 ERV 的三個欄位。

## 協定摘要

- `GET http://<module>:57223/device.xml` 可取得型號與 MAC
- `POST /SmartHome/Control`，SOAP `SetSaanet`，payload 是 16 進位 frame
- frame = `06 <type> <service> <hi> <lo> <xor>`，ERV 的 `type` = `0x0E`
- 讀取：`hi/lo` = `FF FF`；寫入：service 的最高位設 1，值放在 `hi/lo`
- 寫入成功＝模組回傳**完全相同**的 frame（ack）
- 讀取若回傳與請求相同，代表模組降級（不是有效值）

例：讀電源 `060E00FFFF08` → 回 `060E00000109`（電源 = 1）。
寫模式 `060E9500029F`（普通換氣）。

## 重要限制（實測）

模組的 HTTP 服務**很脆**：連續 2–4 個請求就會進入降級狀態（回 echo 或 timeout），
約 5–6 分鐘後自行恢復。因此本專案：

- 每個 register 間隔 `service_gap`（預設 15 秒）
- 一輪讀三個 register，成功後等 `poll_interval`（預設 900 秒）
- 有欄位失敗就 300 秒後補讀
- 寫入後一定**讀回驗證**才發布狀態

把 `service_gap` 調小或縮短 `poll_interval` 會讓模組更容易掉線。

其他實測行為：

- 閒置一段時間後的第一個請求常直接 timeout，agent 會自動重試一次（間隔 3 秒）
- **機器關機時，模式與風量的寫入會被忽略**（模組仍回 ack）。本專案寫入後一定讀回，
  驗證沒過就不會發布新狀態，並在 60 秒後重新對帳
- 寫入與讀取都可能遇到 `No route to host` 數秒，屬模組 Wi-Fi 層問題，重試即可

## 安裝

需求：Python 3.11+（只用標準庫）、一個 MQTT broker（Home Assistant 的 Mosquitto 即可）。

```bash
git clone https://github.com/funnychair/panasonic-erv-saanet.git
cd panasonic-erv-saanet
cp config.example.toml ~/.config/erv-local/config.toml
chmod 600 ~/.config/erv-local/config.toml
$EDITOR ~/.config/erv-local/config.toml
```

`config.toml` 內含 MQTT 密碼與內網位址，**已在 .gitignore 排除，不要 commit**。

先確認模組可以連：

```bash
curl -s http://<module>:57223/device.xml | head
```

前景測試：

```bash
python3 -m erv_saanet
```

## 安裝成 systemd 服務

```bash
make install-service
# 沒登入也要跑：
sudo loginctl enable-linger "$USER"
```

看 log：

```bash
journalctl --user -u erv-saanet -f
```

## Home Assistant

啟動後會自動出現一個 climate 實體（MQTT discovery）：

- 模式：`off` / `fan_only`
- preset：全熱換氣 / 普通換氣
- 風速：弱 / 強
- availability：`online` / `offline`

主題：

```
erv/<unit>/power        ON|OFF          (state, retained)
erv/<unit>/mode         全熱換氣|普通換氣
erv/<unit>/fan          弱|強
erv/<unit>/availability online|offline
erv/<unit>/set/power    ON|OFF          (command)
erv/<unit>/set/mode     全熱換氣|普通換氣
erv/<unit>/set/fan      弱|強
```

## 逆向模組埠（想用 ESP32 取代原廠模組時）

原廠模組與主板之間的那條線沒有公開文件。做法是**旁聽**，不是猜：

1. 先量電壓：VCC、GND、兩條資料線的 idle 準位（12V 不能直接進 ESP32）
2. 邏輯分析儀接 GND ＋ 兩條資料線（原廠模組照常插著運作，只是多掛探針）
3. 分別錄三段：面板按電源、切風量、切換氣模式
4. 解碼：

```bash
python3 tools/sniff_decode.py capture.csv            # 自動判斷 baud
python3 tools/sniff_decode.py capture.csv --baud 9600
```

輸出會列出每個 frame 的十六進位、frame 間隔，以及 XOR／sum 檢查碼候選，
方便比對 `A5 A5 5A 5A`（FY-25ZDP1C 已知的開頭）與確認 checksum 規則。

`tools/sniff_decode.py` 支援 PulseView/sigrok 匯出的 CSV（時間欄＋1～2 個數位通道），
測試見 `tests/test_sniff_decode.py`（用合成波形驗證 9600 8N1 解碼正確）。

這個 repo 只涵蓋 SAANET 這一層；模組埠的私有協定要靠上面的 capture 自己解。

## 測試

```bash
make test
```

## 免責

與 Panasonic 無任何關聯。修改家電控制介面有風險，請自行評估；
本專案只寫入三個已驗證的 register，且每次寫入都會讀回確認。
