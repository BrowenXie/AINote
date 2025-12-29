# Video2Handout - 影音轉講義助手

一個功能強大的桌面應用程式，可將 YouTube 影片或本地影片/音訊檔案轉換為結構化的學習講義。

## 功能特色

- 🎥 **多種輸入來源**：支援 YouTube 網址和本地影片/音訊檔案
- 🎯 **智能字幕處理**：自動偵測並下載 YouTube 字幕，無需語音辨識
- 🗣️ **多種語音轉文字方式**：
  - 本地 Whisper 模型（快速且離線）
  - 雲端 OpenAI Whisper API
  - Gemini 原生多模態（直接處理音訊）
- 🤖 **多種 AI 模型支援**：
  - Google Gemini (2.0 Flash Exp, 1.5 Pro/Flash) - 使用最新的 `google-genai` 套件
  - Anthropic Claude (3.7 Sonnet, 3.5 Sonnet/Opus)
  - 本地 LLM（Ollama/LM Studio）
- 📝 **繁體中文輸出**：自動生成繁體中文 Markdown 格式講義
- 💾 **多種匯出格式**：支援 Markdown 格式儲存

## 系統需求

- Python 3.10 或更高版本
- FFmpeg（用於音訊處理）
- 至少 4GB RAM（使用本地 Whisper 時）

## 安裝步驟

### 1. 安裝 FFmpeg

**Windows:**
- 下載 FFmpeg 並解壓縮
- 將 FFmpeg 的 `bin` 目錄加入系統 PATH

**macOS:**
```bash
brew install ffmpeg
```

**Linux:**
```bash
sudo apt-get install ffmpeg
```

### 2. 安裝 Python 依賴

```bash
pip install -r requirements.txt
```

### 3. 設定 API 金鑰（可選）

根據您要使用的服務，設定對應的 API 金鑰：

- **Gemini**: 在 [Google AI Studio](https://makersuite.google.com/app/apikey) 取得 API 金鑰
  - **注意**: 本專案使用新的 `google-genai` 套件（已棄用舊的 `google-generativeai`）
  - 支援最新的 Gemini 2.0 和 3.0 系列模型
- **Claude**: 在 [Anthropic Console](https://console.anthropic.com/) 取得 API 金鑰
  - 支援最新的 Claude 3.7 Sonnet 模型
- **OpenAI**: 在 [OpenAI Platform](https://platform.openai.com/api-keys) 取得 API 金鑰（用於 STT）

### 4. 本地 LLM 設定（可選）

如果您要使用本地 LLM（如 Ollama）：

1. 安裝並啟動 Ollama
2. 下載模型：`ollama pull llama2`
3. 在應用程式中設定本地 API 位址：`http://localhost:11434/v1`

## 使用方法

### 啟動應用程式

```bash
python main.py
```

### 基本流程

1. **選擇輸入來源**：
   - 在「YouTube 網址」標籤頁輸入 YouTube 影片網址
   - 或在「本地檔案上傳」標籤頁選擇本地影片/音訊檔案

2. **設定 API 金鑰**：
   - 根據選擇的 AI 模型，輸入對應的 API 金鑰

3. **選擇處理方式**：
   - **轉錄方式**：選擇語音轉文字的方法
   - **AI 模型**：選擇要使用的 LLM 提供者
   - **模型版本**：選擇具體的模型版本

4. **開始處理**：
   - 點擊「開始處理」按鈕
   - 查看處理日誌了解進度

5. **儲存結果**：
   - 處理完成後，點擊「儲存為 Markdown」儲存講義

## 處理流程說明

### YouTube 影片處理

1. **優先檢查字幕**：自動偵測是否有可用字幕（手動或自動）
2. **下載字幕**：如果有字幕，直接下載並解析為文字
3. **下載音訊**：如果沒有字幕，下載音訊進行語音辨識

### 本地檔案處理

1. **提取音訊**：使用 FFmpeg 從影片中提取音訊
2. **語音辨識**：根據選擇的方式進行語音轉文字
3. **生成講義**：使用 AI 模型生成結構化講義

### Gemini 原生多模態模式

- 直接上傳音訊檔案給 Gemini 處理
- 跳過語音辨識步驟，由 Gemini 直接分析音訊內容
- 僅在選擇 Gemini 作為 LLM 提供者時可用

## 注意事項

- **檔案大小限制**：
  - 雲端 STT API 建議檔案大小 < 25MB
  - Gemini 原生多模態支援最大 2GB 的檔案

- **API 費用**：
  - 使用雲端 API 可能會產生費用
  - 建議先查看各服務的定價方案

- **處理時間**：
  - 本地 Whisper 處理速度取決於硬體效能
  - 雲端 API 通常較快但需要網路連線

## 專案結構

```
AINote/
├── main.py                 # 主程式和 GUI
├── utils.py                # 工具函數
├── requirements.txt        # Python 依賴
├── logic/
│   ├── __init__.py
│   ├── video_handler.py    # 影片處理邏輯
│   ├── stt_handler.py      # 語音轉文字處理
│   └── llm_handler.py      # LLM 處理邏輯
└── README.md              # 說明文件
```

## 疑難排解

### FFmpeg 未找到

確保 FFmpeg 已正確安裝並加入系統 PATH。在終端機執行 `ffmpeg -version` 確認。

### API 金鑰錯誤

檢查 API 金鑰是否正確輸入，並確認帳戶有足夠的額度。

### 下載失敗

- 檢查網路連線
- 確認 YouTube 網址是否有效
- 某些地區可能需要 VPN

### 記憶體不足

使用本地 Whisper 時，如果記憶體不足，可以：
- 使用較小的模型（如 `tiny` 或 `base`）
- 關閉其他應用程式
- 使用雲端 API 替代

## 授權

本專案為開源軟體，歡迎自由使用和修改。

## 貢獻

歡迎提交 Issue 和 Pull Request！

## 更新日誌

### v1.1.0
- **重大更新**: 遷移到新的 `google-genai` 套件（棄用舊的 `google-generativeai`）
- 更新 Gemini 模型到最新版本（Gemini 2.0 Flash Exp, Gemini 1.5 Pro 等）
- 更新 Claude 模型到最新版本（Claude 3.7 Sonnet）
- 更新所有依賴套件到最新版本
- 添加批次處理功能
- 添加關鍵章節截圖功能（實驗性）

### v1.0.0
- 初始版本發布
- 支援 YouTube 和本地檔案
- 支援多種 STT 和 LLM 選項
- 繁體中文介面和輸出

