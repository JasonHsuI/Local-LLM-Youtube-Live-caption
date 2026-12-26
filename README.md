# 本地 YouTube 直播雙語字幕

Chrome Manifest V3 插件 + Windows Native Messaging companion，以本地
Whisper 辨識日文或英文，再透過本機 Ollama 翻譯成繁體中文。

## 第一版功能

- 點擊插件後只擷取當時指定的 **一個 YouTube 觀看分頁**，不擷取麥克風、
  其他分頁或整台電腦的系統音訊。
- 切換分頁仍繼續辨識原分頁；關閉分頁、離開原影片或影片結束時停止。
- 擷取同時將原音訊接回喇叭／耳機。
- 辨識語言可選日文（預設）、英文、自動（日文／英文），下次開始辨識生效。
- 可關閉的容易幻聽詞句過濾（預設開啟）：攔截單獨出現的
  「ご視聴ありがとうございました」與「次回予告」，
  不顯示原文、不送翻譯、不加入紀錄或翻譯上下文；真實說出的同一句也會隱藏。
- 上方日文或英文原文、下方繁中翻譯；長句自動換行。
- **穩定模式（預設）**：串流人聲 VAD 判斷約 0.55 秒非人聲停頓後送出辨識，
  持續發言最長約 8 秒切段；先顯示確認的原文，再補上中文。
- **暫時雙語模式（可選）**：發言約 1.5 秒後嘗試產生第一份預覽，
  後續約每 1.5 秒用累積音訊重辨識及翻譯；停頓後用最終雙語字幕整段替換。
  暫時結果以同一字幕 ID／遞增版本更新，影片上不另外顯示修正提示；
  控制視窗仍提供模式說明，啟動、停止與錯誤提示保留。
- 字體大小、背景不透明度、上／中／下位置，以及兩種字幕的獨立顯示切換。
- 全域詞彙表：指定翻譯或保留原文，最多 100 筆；只影響翻譯，不作為 ASR 提示。
- 翻譯參考最近 4 句原文；不翻譯或顯示重複的前文。
- 翻譯上下文與字幕紀錄只保留最終版，暫時字幕不當作新句子累積。
- 暫時與最終翻譯統一使用本地 OpenCC `s2tw` 校正台灣繁體字形，
  減少模型輸出的簡繁混雜；不做台灣詞彙替換，原文不轉換。
- 獨立控制視窗中的字幕紀錄只存在記憶體，保留最近 2,000 句。
  關閉控制視窗即清除紀錄；**關閉視窗不會停止正在辨識的分頁**。
- 紀錄更新只捲動紀錄區，不會拉動整個設定頁；只有接近紀錄底部時追蹤最新字幕，
  往上閱讀舊紀錄時保留閱讀位置，回到底部即恢復追蹤。
- 停止辨識或直播結束後保留畫面最後字幕。
- 隨時可按「清除畫面字幕」移除影片上的字幕與提示，包括啟動中、停止中、
  錯誤或沒有字幕的情況；不停止辨識、不刪除控制視窗的字幕紀錄。
  清除後的狀態更新與原字幕翻譯不會重現提示；下一份新字幕或重新開始辨識時恢復顯示。
- 明確顯示模型、連線、擷取與處理過載錯誤，提供重新啟動功能。

目前支援日文／英文辨識，不包含其他來源語言、匯出字幕、說話者辨識或多分頁並行。

## 架構

```text
指定 YouTube 分頁
    ↓ chrome.tabCapture
offscreen document
    ├─ 原音訊 → AudioContext.destination → 喇叭／耳機
    └─ AudioWorklet → 單聲道 16 kHz PCM16
                ↓ Chrome Native Messaging（stdio）
Windows Python companion（Chrome 自動啟動）
    ├─ 串流 Silero 人聲 VAD → 停頓切段／累積預覽 → Whisper 日文／英文辨識
    └─ Ollama http://127.0.0.1:11434 → 繁中翻譯
                ↓
YouTube 播放器內的 Shadow DOM 字幕 + 控制視窗紀錄
```

插件與 companion **沒有另開 HTTP/WebSocket 監聽埠**。Native host 只接受
此插件的固定 origin；翻譯只連 `127.0.0.1:11434`，不使用系統 HTTP proxy。每次翻譯前檢查 Ollama 模型 metadata，拒絕 cloud／remote
模型及無法確認本地權重的模型，避免 localhost 上的 Ollama 將字幕轉送雲端。

設定與詞彙表存於 `chrome.storage.local`。音訊、字幕及翻譯不寫入磁碟、不送雲端。
首次下載 Python 套件、Whisper 模型與 Ollama 模型需要網路，
但推論不需要外部 API。Whisper 啟動只讀取已下載的模型，不會偷偷下載模型。

## 環境需求

- Windows 10／11，Chrome 116 以上。
- **64 位元 Python 3.12**；32 位元 Python 不支援此 GPU 管線。
- NVIDIA GPU 與近期驅動。本版固定 CUDA 推論，失敗時會報錯，不會靜默退回 CPU。
- Ollama 已安裝並在本機執行。
- 足夠磁碟空間：CUDA/cuDNN 套件與 Whisper 模型合計約數 GB，另加 Ollama 模型。

目前驗證環境：RTX 5090 32 GB、Python 3.12.1、
faster-whisper 1.2.1、CTranslate2 4.9.0、PyAV 16.1.0。
安裝器會在專案自己的 `.venv` 安裝 CUDA 12/cuDNN 9 DLL，
不改動現有 CUDA Toolkit。PyAV 限制在 17 以下以相容此版本 faster-whisper。

### 預設模型

- ASR：`large-v3-turbo`，下載
  [MIT 授權的 CTranslate2 轉換模型](https://huggingface.co/dropbox-dash/faster-whisper-large-v3-turbo)，
  存在 `companion\models\large-v3-turbo`。
- 翻譯：`qwen2.5:14b`。可在控制視窗改成另一個**已安裝**的 Ollama 模型，
  下次開始辨識生效。

### TranslateGemma 翻譯

控制視窗的「Ollama 模型」下拉選單起初提供 `qwen2.5:14b`、
`translategemma:12b`、`translategemma:27b` 三個建議值。
按「讀取 Ollama 模型」會透過 companion 向本機 Ollama 的 `/api/tags`
讀取已安裝模型，取代本次視窗的選單；不自動查詢、下載或切換模型，
也不啟動 Whisper 或中斷正在執行的辨識。必須已安裝 companion 並啟動 Ollama。
查詢失敗會顯示錯誤並保留原清單；沒有模型時會顯示下載提示。
清單不持久保存，重新開啟視窗可再次讀取，既有模型名稱與未儲存輸入不會被覆蓋。
清單中的模型不一定適合文字翻譯；開始辨識時仍會檢查本地權重並拒絕雲端模型。
也可選「其他模型」，在下方模型名稱欄輸入其他已安裝的模型。
選擇後按「儲存並套用設定」，停止並重新開始辨識即可生效；不自動更改既有模型設定。
尚未安裝時可執行 `ollama pull translategemma:12b` 或
`ollama pull translategemma:27b`。

TranslateGemma 使用單一 user 訊息的專用翻譯提示與純文字回應，
不沿用 Qwen 的 system 訊息／JSON 輸出格式。
提示依當句的來源語言指定日文或英文翻成台灣繁體中文，
前文只作參考、只提供當句相關的詞彙表；
兩種模型都共用本地字形校正、暫時字幕及最終版上下文管理。
OpenCC 使用 `s2tw`，避免 `s2t` 將「吃飯」轉成「喫飯」；
這仍是字形轉換，不會將「軟件」換成「軟體」。

建議先試 **12b**。本機短句測試暖機後約 0.7–1.1 秒；
27b 約 1.5 秒起，亦曾出現約 14 秒的請求，初次請求約 17 秒。
這些數字只包含翻譯，不能代表直播端到端延遲，也未包含 Whisper 同時工作的負載。
暫時翻譯逾時仍維持 8 秒，27b 載入或較慢的請求可能無法產生該次預覽，
最終翻譯則使用既有 90 秒逾時設定。詞彙表及「不翻譯前文」是模型指令，
實測成功不代表所有句子都必然遵守；ASR 的誤辨也不會因更換翻譯模型而消失。

## 安裝

### 推薦：引導式安裝（分享給其他 Windows 使用者）

下載 repository ZIP（私人 repository 需要先獲得存取權），解壓縮到固定位置，
例如 `C:\LocalLiveSubtitles`。不要直接從 ZIP 內執行，也不要安裝後搬動資料夾。
在 PowerShell 執行：

```powershell
Set-Location 'C:\LocalLiveSubtitles'
powershell -ExecutionPolicy Bypass -File .\scripts\Setup.ps1
```

腳本會：

1. 檢查 Windows 與 NVIDIA GPU／驅動，顯示 GPU、顯示記憶體與驅動版本。
   沒有可用 NVIDIA 驅動時停止並提供官方下載連結，不自動安裝驅動。
2. 檢查 Chrome 116 以上、64 位元 Python 3.12、Ollama 本機服務。
   缺少軟體時，先詢問是否透過 Windows `winget` 安裝；
   沒有 `winget` 時提供官方下載連結，安裝後重新執行腳本。
   Ollama 已安裝但未啟動時，請使用者從開始功能表啟動，不擅自啟停背景服務。
3. 提供翻譯模型選單，可輸入 `1,2` 等多個選項：
   - `1`：TranslateGemma `translategemma:4b`，下載約 3.3 GB，較小的模型。
   - `2`：TranslateGemma `translategemma:12b`，下載約 8 GB，建議先試。
   - `3`：TranslateGemma `translategemma:27b`，下載約 17 GB，較耗顯示記憶體。
4. 經確認後建立／修復專案自己的 `.venv`、安裝 Whisper／CUDA／OpenCC 等依賴，
   並註冊目前使用者的 Native Messaging host。
5. 檢查 Whisper 權重及 Silero VAD 是否可載入；缺少或損壞時，經確認下載／修復
   `large-v3-turbo`。Whisper 是 Python companion 使用的模型，不是另一個需要常駐的程式。
6. 只下載所選的缺少模型，每次下載前詢問，完成後確認 Ollama 回報已安裝且權重在本機，
   拒絕 cloud／remote 模型。模型下載期間可能長時間沒有進度文字，請等候終端結果。
7. 測試真正的 Whisper CUDA 啟動，最後列出 Chrome 手動載入步驟。

**模型下載大小不等於最低 VRAM**；Whisper 與翻譯模型還需要同時工作的空間。
GPU／驅動檢查通過也不保證翻譯速度能跟上直播。安裝腳本不會自動改動插件既有模型設定，
請在控制視窗選擇已下載模型、儲存並重新開始辨識。
各步驟失敗或取消會停止，不會顯示虛假的安裝成功；已完成的安裝／下載保留，
修正問題後可重新執行。軟體安裝器可能依 Windows 設定顯示授權或權限提示，
Native Messaging 註冊本身只寫入 HKCU，不需要管理員權限。

只檢查、不安裝或下載（仍會在本機載入 Whisper／VAD 驗證完整性）：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\Setup.ps1 -CheckOnly
```

不指定模型時列出三個模型，只要至少一個可用即可；指定模型時要求全部存在。
有必要元件缺少或驗證失敗時以非零退出碼結束。指定 Python 與模型：

```powershell
.\scripts\Setup.ps1 `
  -Python 'C:\Users\YOUR_USER\AppData\Local\Programs\Python\Python312\python.exe' `
  -Models 'translategemma:4b','translategemma:12b'

.\scripts\Setup.ps1 -CheckOnly -Models 'translategemma:12b'
```

PowerShell 5.1 的 `powershell -File` 不方便傳遞模型陣列；
需要多個模型時請在 PowerShell 內用上面的 `.\scripts\Setup.ps1` 呼叫，
或直接使用引導選單。`ExecutionPolicy Bypass` 只套用此次程序，不永久變更執行原則。

### 手動安裝（已有必要軟體時）

在 PowerShell 切到解壓縮後的專案目錄：

```powershell
Set-Location 'C:\LocalLiveSubtitles'
powershell -ExecutionPolicy Bypass -File .\scripts\Install.ps1
powershell -ExecutionPolicy Bypass -File .\scripts\Download-Model.ps1
```

安裝腳本預設使用 `py -3.12`。需要指定另一個 64 位元 Python 時：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\Install.ps1 `
  -Python 'C:\Users\YOUR_USER\AppData\Local\Programs\Python\Python312\python.exe'
```

安裝器只註冊目前使用者的原生訊息 host，不需要管理員權限：

```text
HKCU\Software\Google\Chrome\NativeMessagingHosts\com.local.live_subtitles
```

不要在安裝後直接移動專案目錄；需要搬移時，先從舊位置卸載，再於新位置安裝。

確認 Ollama 正在執行且模型已安裝：

```powershell
ollama list
# 只有缺少此模型時才執行：
ollama pull qwen2.5:14b
```

### 載入 Chrome 插件

1. 打開 `chrome://extensions`。
2. 啟用「開發人員模式」。
3. 點「載入未封裝項目」，選擇專案的 **`extension` 資料夾**。
4. 插件 ID 應為 `lkpcfdojeppglfkcffphgpiapmgkmilo`，由公開 manifest key 固定，
   與 native host 的允許 origin 一致。不要刪除 manifest 的 `key`。
5. 將插件釘選至工具列。
6. 重新整理已經開著的 YouTube 分頁，讓 content script 載入。

已完成 companion、模型下載與 native host 註冊的電腦，可直接載入插件。
其他電腦仍需各自安裝；Chrome 插件本身不包含 Whisper、Ollama 或模型。

### 分享與版本控制

分享原始碼即可，不要複製 `.venv`、模型權重、快取或本機產生的
`companion\native-host.json`／`companion\native-host.cmd`。
這些檔案以及 `.vscode` 個人資料已排除於 Git；安裝時會在對方電腦重新建立。
`.private-local` 若存在，只供本機保留私人備份，不納入 Git，也不要放入分享的 ZIP。
版本控制內的測試詞彙使用虛構資料。
私人 repository 需要邀請協作者後才可 clone／下載。

## 使用

1. 打開 `https://www.youtube.com/watch?v=...` 的日文或英文直播／影片。
2. 點插件工具列按鈕（或 `Ctrl+Shift+Y`；若有快捷鍵衝突可在
   `chrome://extensions/shortcuts` 修改）。
3. 控制視窗開啟，Chrome 自動啟動 companion；等待狀態變成「正在辨識」及本次的語言。
   模型載入期間仍保持播放聲音，但不補辨識啟動前的音訊。
4. 字幕出現在播放器內。要調整樣式或詞彙，按「儲存並套用設定」。
5. 停止後可在控制視窗重新啟動同一個分頁。改辨識另一個分頁時，
   先停止，再到新的 YouTube 分頁點工具列按鈕。
6. 關閉控制視窗清除字幕紀錄；若仍在辨識，點插件可重新開啟控制視窗。
   沒有開啟控制視窗時不累積歷史紀錄，但影片上仍顯示字幕。

離開原影片會停止辨識，不會自動跟著 YouTube 推薦影片或自動播放切換來源。
一般暫停、緩衝及無人說話不會自動當作直播結束。

### 辨識語言

控制視窗的「辨識語言」可選 **日文／英文／自動（日文／英文）**。
按「儲存並套用設定」後，停止並重新開始辨識才套用新語言；
本次使用的語言顯示在模式說明旁，修改設定不會中途切換正在辨識的工作。
舊設定沒有語言欄位時仍使用日文，無須下載新 Whisper 模型或重裝 companion。

手動模式直接告訴 Whisper 原文語言。自動模式則對每個有效片段與累積預覽，
比較 Whisper 的日文／英文語言機率，選較高者後再辨識，
不會自動切換成其他語言。前一句是日文不會鎖住下一句，也不把翻譯結果當辨識提示。
原文字幕的語言隨辨識結果而變；Ollama 翻譯提示使用同一判斷結果，
Qwen 及 TranslateGemma 都支援此流程，最近 4 句最終原文可含兩種語言。

自動判斷需要額外推論。極短詞語、名字、口音、雜音，
或同一句同時混用日文及英文，都可能判斷錯誤；
同一句預覽與最終版也可能重新判斷成不同語言並整段替換。
這不是逐詞語言切換或雙說話者辨識；直播主要使用單一語言時，建議手動選定較穩定。

### 字幕模式與切句

控制視窗的「字幕模式」可選穩定或暫時雙語。按「儲存並套用設定」後，
**更換模式在下次開始辨識生效**；視窗會另外顯示本次實際使用的模式。
現有設定沒有此欄位時自動維持穩定模式。字體、位置、顯示開關與詞彙表仍可即時套用。

兩種模式都會在切段前使用套件內建的 **Silero VAD** 判斷人聲，
不是把「有聲音」當作「仍在講話」。VAD 每 32 ms 分析一次，維持串流狀態，
以不同的開始／結束機率門檻避免截掉較輕的語尾。
Chrome 音訊約每 250 ms 傳送一批，因此停頓判斷之後仍會有傳送與辨識／翻譯時間。

短句不用等到 1.5 秒預覽門檻或 8 秒上限才結算。
但 VAD 判斷的是人聲停頓，**不能保證語意上是一個完整句子**：
句中停頓可能切開，有歌聲的音樂、遊戲角色台詞、多人重疊仍可能算成人聲。
沒有添加人聲分離／降噪模型，也不會修改你聽到的原音訊。

暫時模式的原文與繁中均可能整段改寫，尤其句尾或來源語言判斷改變時。
它會增加 GPU／LLM 負載，並不是降噪功能。暫時翻譯同樣只使用本機 Ollama，
不把未確認的原文加入後續上下文。

排程最多保留一個執行中／已排程的預覽與一份最新待處理預覽，
舊的待處理預覽會合併，**最終片段優先**。已開始的推論不強制中斷，
但過期結果不會覆蓋最終字幕或另一個較新的片段。
暫時翻譯請求逾時上限為 8 秒；真正的模型、VAD 或翻譯錯誤仍會明確報錯並停止，
不以虛構字幕或雲端備援假裝成功。

停止辨識會結算尚未送出的有效人聲片段，停止前的排隊預覽不再顯示；
無須等待最後確認結果完成，即可使用「清除畫面字幕」移除畫面上的字幕與提示。

## 詞彙表

例如：

| 原文詞彙 | 模式 | 指定繁中 |
|---|---|---|
| 配信 | 指定翻譯 | 直播 |
| 推し | 保留原文 | 不用填 |
| 特定遊戲角色名 | 指定翻譯 | 自訂角色名稱 |
| SuperChat | 指定翻譯 | 超級留言 |

只把本句出現的規則送給 Ollama。規則以結構化資料與明確提示傳入，
不是對整句做粗暴的文字取代。**LLM 仍可能沒有完全遵循用詞**，
尤其是原文辨識錯誤、重疊詞彙或語義模糊時；需要用實際直播持續檢查。
儲存後套用到之後送入處理的片段，已完成的字幕不回溯改寫。
日文與英文共用同一份詞彙表，英文規則依辨識文字的大小寫精確比對。

詞彙表不再傳入 Whisper 的 `initial_prompt`，避免背景音效誤觸人聲偵測時，
模型把自訂人名／詞彙補成沒有說出的原文。這也表示詞彙表不會改善語音辨識的
人名拼寫，只會影響辨識後的翻譯。原文沒有正確辨識出詞彙時，翻譯規則未必能套用。
VAD 與辨識信心過濾仍保留，但不能保證排除所有遊戲音效或遊戲角色台詞。
辨識啟用逐詞時間戳，讓 faster-whisper 的 `hallucination_silence_threshold=1.0`
真正執行靜音附近的可疑詞語過濾；這不是特定句子的黑名單，
逐詞對齊會增加一些辨識運算，
也不能保證排除所有幻覺；遊戲音效或極短／模糊的人聲仍需實際驗收。

### 容易幻聽的詞句過濾

控制視窗的「過濾容易幻聽的詞句（單獨字幕）」**預設開啟**，
目前清單包含「ご視聴ありがとうございました」與「次回予告」。
儲存設定後，下次開始辨識生效；取消勾選可恢復顯示這些詞句。
這是明確的句子過濾，不是已能區分真實人聲與幻覺的保證，
也不會改善其他 ASR 誤辨或雜音。

當整個辨識片段除空白、常見日文／英文句讀標點外，
只有清單中的其中一個詞句時，跳過原文字幕與翻譯，
不加入紀錄或確認的上下文。暫時與最終版都使用同一規則；
如果較早的預覽已顯示其他文字，最終版符合過濾條件時會清除該份預覽。
**主播真的說出這些單獨詞句也會被隱藏**，需要顯示時請關閉選項。
「皆さん、ご視聴ありがとうございました」或「ご視聴ありがとうございました。また明日」
或「次回予告を見ます」等含其他內容的片段會保留，不做局部文字刪除；
英文「Thank you for watching」也不封鎖。

### 繁體字形校正

模型輸出後以 OpenCC `s2tw` 本地轉換，再送到畫面與紀錄，
例如「游戏已经開始」轉成「遊戲已經開始」。「软件」會變成「軟件」，
不額外改成「軟體」；它校正字形，不重新翻譯語意。

本句涉及的詞彙表規則中，「保留原文」的原詞與「指定翻譯」的目標詞，
若在模型輸出中原樣出現，就跳過字形轉換。因此自訂詞彙可優先維持原樣，
即使使用者刻意指定簡體字也不會改寫。這不是強制修復模型未遵循的詞彙。
未加入詞彙表的日文漢字名稱仍可能轉成中文繁體字形；
常看的角色、人名可加入「保留原文」。原文字幕與先前已產生的紀錄不變。

更新此功能時，停止辨識後安裝新增依賴，再重新啟動辨識：

```powershell
.\.venv\Scripts\python.exe -m pip install -r .\companion\requirements.txt
```

不必重新下載 ASR／Ollama 模型，字形校正不需要網路或額外 LLM 推論。

## 驗證

安裝開發測試依賴：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\Install.ps1 -Dev
```

單元測試與語法／lint：

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
.\.venv\Scripts\ruff.exe check companion tests tests_browser
npm run check
npm test
```

JavaScript 使用原生 ES modules，不需要打包或 npm 執行依賴。

真實 GPU 與 Ollama 測試：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\Test-Pipeline.ps1
```

此腳本用 Windows **離線日文語音合成**建立暫存音訊，再跑：

1. 真實 Whisper GPU 辨識 + Ollama 翻譯，檢查日文、繁中字形與詞彙規則。
2. 真實子程序的長度標頭／JSON native messaging 管線，
   檢查原文、翻譯與停止事件。
3. 日文混合本機生成的持續音樂與短促音效，測量 VAD 判斷人聲結束後的送出延遲；
   也檢查純背景訊號不產生語音片段。
4. 依實際播放速度輸入日文音訊，驗證真正的暫時日文／繁中與較新版本的最終替換。

需要已安裝日文 Windows 語音；暫存 WAV 使用後即刪除。

Chrome 整合測試：

```powershell
# 基本 UI 測試；只下載測試瀏覽器，不處理真實直播：
powershell -ExecutionPolicy Bypass -File .\scripts\Test-Browser.ps1

# 已安裝 native host、模型與日文／英文 Windows 語音時：
$env:LOCAL_NATIVE_INTEGRATION = '1'
powershell -ExecutionPolicy Bypass -File .\scripts\Test-Browser.ps1
```

測試使用隔離的 Chrome for Testing profile 與本地生成的測試頁／音訊，
不接觸你的既有 Chrome profile，也不向 YouTube 上傳音訊。
完整測試會透過 Chrome DevTools 正式觸發 extension action，實際執行 tabCapture，
驗證「另一個分頁播放音訊時擷取結果仍為靜音」、
「指定分頁播放時取得非零 PCM 並產生雙語字幕」與關閉視窗清除紀錄。
穩定與暫時雙語模式分別在隔離 profile 測試日文、英文及自動辨識兩種語言，
驗證只有最終版進入紀錄、更換模式與語言在下次開始生效、
清除畫面不刪紀錄，以及噪音背景下的短句顯示。
Native Messaging 測試工具也可接受英文測試音訊：
`.\.venv\Scripts\python.exe -m companion.native_smoke <WAV路徑> --language en`；
自動模式使用 `--language auto`，暫時模式加 `--preview`。
此工具的音訊需含「game」或「ゲーム」，以檢查原文與「遊戲」翻譯。
DevTools 的 unsafe extension debugging 旗標只用於隔離測試瀏覽器。

### 已驗證的效能範例

RTX 5090 上約 6.88 秒的本地日文測試音訊：

- 模型載入：約 1.42 秒。
- Whisper 辨識：約 0.52 秒。
- Ollama 翻譯：約 0.36 秒（模型已熱身）。

串流 VAD 改版後，日文混合本機合成音樂／音效的測試中，
從 VAD 判定最後人聲到送出片段約 **0.62～0.78 秒**，不含 Whisper／Ollama 推論。
背景 RMS 約 0.0128（高於舊音量門檻 0.003），純背景測試沒有產生語音片段。
這是可重現的合成測試，不代表所有遊戲、歌聲或多人對話都能正確排除。

這不是直播延遲保證；直播還包含等待停頓、最長 8 秒切段、
冷啟動、排程、背景音樂及多人重疊等因素。

## 目前限制與手動驗收

- 真實直播的辨識準確度與切句品質仍需觀看時驗證。串流人聲 VAD 已取代
  切段前的音量門檻，Whisper 辨識時仍使用 VAD 過濾；有歌聲的音樂、
  極低音量或多人同時講話仍可能誤辨識。
- 持續發言超過約 8 秒會切段，可能切斷日文句尾；暫時模式會修正本段預覽，
  但不回溯改寫先前已確認的字幕。
- 同時等待／處理的最終辨識片段超過 3 個時，明確停止並提示換較小模型或重試，
  不默默丟棄最終片段，也不無限制堆積延遲。較舊的待處理預覽則會合併至最新版本。
- 原文字幕會先出現，尚無譯文時畫面與紀錄顯示 `...`。
  同一段已有暫時譯文時，更新原文或確認最終版會先保留現有譯文，
  等新翻譯完成後直接替換，不再閃回等待文字。
  新的一段不沿用上一段譯文；字幕紀錄仍只保存最終翻譯，不把保留顯示的舊譯文當成最終版。
- 請手動檢查 YouTube 劇院模式、全螢幕、耳機音訊、暫停／續播、
  真實直播結束與雜訊較多的內容。自動測試不等同於完整真實直播驗收。
- 目前只支援標準 `www.youtube.com/watch` 頁，不支援嵌入播放器、Shorts 或其他網站。

## 故障排除

- **Native host 找不到／連線中斷**：重新執行 `Install.ps1`，
  確認插件 ID 未改、專案未搬移。host 日誌寫入 stderr，不污染 stdout 的二進位協定。
- **模型不存在**：執行 `Download-Model.ps1`；失敗時會報錯，不會退回其他模型。
- **Ollama 連線失敗**：先啟動 Ollama 桌面程式，確認 `ollama list` 有所選模型。
- **CUDA/cuDNN 錯誤**：更新 NVIDIA 驅動，重新安裝專案依賴。不要用 32 位元 Python。
- **字幕元件未就緒**：重新整理 YouTube 分頁再點插件。
- **測試擷取到靜音**：Playwright 的預設 `--mute-audio` 會影響測試擷取，
  本專案瀏覽器測試已移除此預設參數；完整測試會實際播放短暫的測試語音。

## 卸載

先停止辨識／關閉插件，再執行：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\Uninstall.ps1
```

此命令只移除本安裝的 native host 註冊與生成的 launcher／manifest，
不刪除 `.venv`、模型或其他程式。最後在 `chrome://extensions` 移除插件。
