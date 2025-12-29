"""
Video2Handout (影音轉講義助手) - 主程式
將影片轉換為學習講義的桌面應用程式
"""
import sys
import os
import json
from pathlib import Path
from typing import Optional, Tuple
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QTabWidget, QLineEdit, QPushButton, QTextEdit, QLabel, QComboBox,
    QFileDialog, QMessageBox, QProgressBar, QGroupBox, QFormLayout,
    QCheckBox, QListWidget, QListWidgetItem, QStackedWidget, QSpinBox
)
from PySide6.QtCore import Qt, Signal, QThread, QSettings
from PySide6.QtGui import QFont

from logic.video_handler import VideoHandler
from logic.stt_handler import STTHandler
from logic.llm_handler import LLMHandler
from utils import (
    validate_youtube_url, get_file_size_mb, parse_srt_content,
    check_ffmpeg_available, format_duration
)


class ProcessingThread(QThread):
    """處理執行緒，用於非阻塞處理"""
    log_signal = Signal(str)
    status_signal = Signal(str)  # 狀態文字
    finished_signal = Signal(str, bool)  # (結果, 是否成功)
    screenshots_signal = Signal(list)  # 截圖路徑列表
    transcript_signal = Signal(str)  # 逐字稿內容（增量更新）
    transcript_chunk_signal = Signal(str)  # 逐字稿片段（用於流式顯示）
    handout_chunk_signal = Signal(str)  # 講義片段（用於流式顯示）
    batch_progress_signal = Signal(int, int)  # (當前, 總數)
    batch_finished_signal = Signal(str, str, str, bool)  # (來源, 講義結果, 逐字稿, 是否成功)
    llm_status_signal = Signal(str)  # LLM 生成狀態
    
    def __init__(
        self,
        video_handler: VideoHandler,
        stt_handler: STTHandler,
        llm_handler: LLMHandler,
        input_sources: list,  # 改為列表以支援批次處理
        is_youtube: bool,
        stt_method: str,
        llm_provider: str,
        llm_model: str,
        enable_screenshots: bool = False,
        screenshot_interval: int = 60,
        screenshot_save_dir: Optional[str] = None,
        whisper_model_size: str = "base",
        whisper_device: str = "cpu",
        whisper_language: Optional[str] = None,
        custom_prompt: Optional[str] = None
    ):
        super().__init__()
        self.video_handler = video_handler
        self.stt_handler = stt_handler
        self.llm_handler = llm_handler
        self.input_sources = input_sources if isinstance(input_sources, list) else [input_sources]
        self.is_youtube = is_youtube
        self.stt_method = stt_method
        self.llm_provider = llm_provider
        self.llm_model = llm_model
        self.enable_screenshots = enable_screenshots
        self.screenshot_interval = screenshot_interval
        self.screenshot_save_dir = screenshot_save_dir
        self.whisper_model_size = whisper_model_size
        self.whisper_device = whisper_device
        self.whisper_language = whisper_language
        self.custom_prompt = custom_prompt
    
    def process_single_item(self, input_source: str) -> Tuple[Optional[Tuple[str, list, str]], bool, Optional[str]]:
        """
        處理單個輸入項目
        
        Returns:
            ((結果文字, 截圖路徑列表, 逐字稿), 是否成功, 錯誤訊息) 或 (None, False, 錯誤訊息)
        """
        try:
            # 步驟 1: 處理輸入
            transcript_text = None
            audio_path = None
            video_path = None
            srt_content = None
            video_duration = 0
            screenshot_paths = []
            current_screenshots = []  # 儲存當前項目的截圖路徑
            
            if self.is_youtube:
                # YouTube 處理
                self.log_signal.emit(f"正在檢查 YouTube 字幕: {input_source}")
                has_subtitles = self.video_handler.check_youtube_subtitles_available(input_source)
                
                if has_subtitles:
                    self.log_signal.emit("發現字幕，正在下載...")
                    srt_content = self.video_handler.download_youtube_subtitles(input_source)
                    if srt_content:
                        transcript_text = parse_srt_content(srt_content)
                        self.log_signal.emit("字幕下載完成，已解析為文字")
                        # 發送逐字稿信號
                        self.transcript_signal.emit(transcript_text)
                        
                        # 獲取影片資訊以用於截圖
                        if self.enable_screenshots:
                            video_info = self.video_handler.get_video_info(input_source, is_youtube=True)
                            if video_info:
                                video_duration = video_info.get('duration', 0)
                    else:
                        self.log_signal.emit("字幕下載失敗，改為下載音訊...")
                        audio_path = self.video_handler.download_youtube_audio(input_source)
                else:
                    self.log_signal.emit("未發現字幕，正在下載音訊...")
                    audio_path = self.video_handler.download_youtube_audio(input_source)
                
                # 如果需要截圖，下載影片
                if self.enable_screenshots and not video_path:
                    self.log_signal.emit("正在下載影片以提取截圖...")
                    video_path = self.video_handler.download_youtube_video(input_source)
                    if video_path:
                        video_info = self.video_handler.get_video_info(input_source, is_youtube=True)
                        if video_info:
                            video_duration = video_info.get('duration', 0)
            else:
                # 本地檔案處理
                # 先檢查檔案是否存在
                if not os.path.exists(input_source):
                    error_msg = f"檔案不存在: {input_source}"
                    self.log_signal.emit(f"錯誤: {error_msg}")
                    return None, False, error_msg
                
                if not os.path.isfile(input_source):
                    error_msg = f"不是有效檔案: {input_source}"
                    self.log_signal.emit(f"錯誤: {error_msg}")
                    return None, False, error_msg
                
                video_path = input_source  # 本地檔案本身就是影片
                self.log_signal.emit("正在提取音訊...")
                self.status_signal.emit("正在提取音訊...")
                audio_path = self.video_handler.extract_audio_from_video(input_source)
                if not audio_path:
                    error_msg = "音訊提取失敗，請檢查檔案格式或 FFmpeg 是否正確安裝"
                    self.log_signal.emit(f"錯誤: {error_msg}")
                    return None, False, error_msg
                
                # 獲取影片資訊（用於截圖）
                if self.enable_screenshots:
                    # 確保使用正確的檔案路徑
                    if video_path and os.path.exists(video_path):
                        video_info = self.video_handler.get_video_info(video_path, is_youtube=False)
                        if video_info:
                            video_duration = video_info.get('duration', 0)
                        else:
                            # 如果獲取失敗，嘗試使用原始路徑
                            self.log_signal.emit("警告: 無法獲取影片資訊，將跳過截圖功能")
                            self.enable_screenshots = False
                            video_duration = 0
                    else:
                        # 檔案路徑無效
                        self.log_signal.emit(f"警告: 影片檔案不存在 ({video_path})，將跳過截圖功能")
                        self.enable_screenshots = False
                        video_duration = 0
            
            # 提取截圖（如果需要）- 改為時間間隔定時截圖（獨立運作）
            if self.enable_screenshots and video_path and os.path.exists(video_path) and video_duration > 0:
                self.log_signal.emit(f"正在按 {self.screenshot_interval} 秒間隔提取截圖...")
                self.status_signal.emit(f"正在提取截圖（間隔 {self.screenshot_interval} 秒）...")
                
                # 確定儲存目錄和檔名前綴
                save_dir = self.screenshot_save_dir if self.screenshot_save_dir else None
                filename_prefix = None
                
                # 批次處理時，為每個檔案創建子資料夾或使用檔名前綴
                is_batch = len(self.input_sources) > 1
                if save_dir:
                    from utils import sanitize_filename
                    if is_batch:
                        # 批次處理：為每個檔案創建子資料夾
                        if self.is_youtube:
                            file_id = sanitize_filename(input_source[-11:])
                        else:
                            file_id = sanitize_filename(Path(input_source).stem)
                        save_dir = os.path.join(save_dir, file_id)
                        os.makedirs(save_dir, exist_ok=True)
                        filename_prefix = file_id  # 使用檔案名作為前綴
                    else:
                        # 非批次處理：使用檔名前綴
                        if self.is_youtube:
                            filename_prefix = sanitize_filename(input_source[-11:])
                        else:
                            filename_prefix = Path(input_source).stem
                
                screenshot_paths = self.video_handler.extract_frames_at_interval(
                    video_path, 
                    self.screenshot_interval, 
                    video_duration,
                    save_dir=save_dir,
                    filename_prefix=filename_prefix
                )
                current_screenshots = screenshot_paths.copy()  # 保存當前截圖
                self.log_signal.emit(f"已提取 {len(screenshot_paths)} 張截圖")
                if save_dir:
                    self.log_signal.emit(f"截圖已儲存至: {save_dir}")
                self.status_signal.emit(f"已提取 {len(screenshot_paths)} 張截圖")
            
            # 步驟 2: 語音轉文字（如果需要）
            if transcript_text is None:
                if self.llm_provider == "Gemini" and self.stt_method == "Gemini 原生多模態":
                    # 跳過 STT，直接使用 Gemini 處理音訊
                    if not audio_path:
                        error_msg = "無法使用 Gemini 原生多模態：音訊檔案不存在"
                        self.log_signal.emit(f"錯誤: {error_msg}")
                        return None, False, error_msg
                    
                    self.log_signal.emit("使用 Gemini 原生多模態處理音訊...")
                    
                    result, error = self.llm_handler.generate_with_gemini_audio(
                        audio_path, self.llm_model, self.custom_prompt
                    )
                    
                    if error:
                        error_msg = f"LLM 生成失敗: {error}"
                        self.log_signal.emit(f"錯誤: {error_msg}")
                        return None, False, error_msg
                    
                    return (result, [], ""), True, None  # 返回結果、空截圖列表和空逐字稿（Gemini原生多模態沒有逐字稿）
                else:
                    # 需要進行 STT
                    if not audio_path:
                        error_msg = "無法進行語音辨識：音訊檔案不存在"
                        self.log_signal.emit(f"錯誤: {error_msg}")
                        return None, False, error_msg
                    
                    self.log_signal.emit(f"正在進行語音辨識 ({self.stt_method})...")
                    self.status_signal.emit(f"正在進行語音辨識 ({self.stt_method})...")
                    
                    if self.stt_method == "本地模型辨識 (Local Whisper)":
                        # 使用流式轉錄
                        def transcript_callback(chunk, full_text):
                            self.transcript_chunk_signal.emit(full_text)
                        
                        transcript_text, error = self.stt_handler.transcribe_local_whisper_streaming(
                            audio_path, 
                            model_size=self.whisper_model_size,
                            device=self.whisper_device,
                            language=self.whisper_language,
                            callback=transcript_callback
                        )
                    elif self.stt_method == "雲端 API 轉錄 (OpenAI)":
                        transcript_text, error = self.stt_handler.transcribe_openai_api(audio_path)
                        # OpenAI API 不支援流式，直接發送完整結果
                        if transcript_text:
                            self.transcript_signal.emit(transcript_text)
                    else:
                        error = f"不支援的 STT 方法: {self.stt_method}"
                        transcript_text = None
                    
                    if error or not transcript_text:
                        error_msg = f"語音辨識失敗: {error if error else '未獲得轉錄結果'}"
                        self.log_signal.emit(f"錯誤: {error_msg}")
                        return None, False, error_msg
                    
                    self.log_signal.emit(f"語音辨識完成，共 {len(transcript_text)} 字元")
                    self.status_signal.emit("語音辨識完成")
                    # 發送完整逐字稿信號
                    self.transcript_signal.emit(transcript_text)
            
            # 步驟 3: 生成講義
            self.log_signal.emit(f"AI 正在撰寫講義 ({self.llm_provider})...")
            self.llm_status_signal.emit("正在連接 AI 模型...")
            
            # 使用自訂提示詞或預設提示詞
            system_prompt = self.custom_prompt if self.custom_prompt else None
            
            if self.llm_provider == "Gemini":
                self.llm_status_signal.emit("正在發送請求到 Gemini...")
                result, error = self.llm_handler.generate_with_gemini_text(
                    transcript_text, self.llm_model, 
                    screenshot_paths if self.enable_screenshots else None,
                    system_prompt
                )
            elif self.llm_provider == "Claude":
                self.llm_status_signal.emit("正在發送請求到 Claude...")
                result, error = self.llm_handler.generate_with_claude(
                    transcript_text, self.llm_model, 
                    screenshot_paths if self.enable_screenshots else None,
                    system_prompt
                )
            elif self.llm_provider == "本地 LLM":
                self.llm_status_signal.emit("正在發送請求到本地 LLM...")
                result, error = self.llm_handler.generate_with_local_llm(
                    transcript_text, self.llm_model, 
                    screenshot_paths if self.enable_screenshots else None,
                    system_prompt
                )
            else:
                error = f"不支援的 LLM 提供者: {self.llm_provider}"
                result = None
            
            if error or not result:
                error_msg = f"LLM 生成失敗: {error if error else '未獲得生成結果'}"
                self.log_signal.emit(f"錯誤: {error_msg}")
                return None, False, error_msg
            
            # 發送截圖信號
            if current_screenshots:
                self.screenshots_signal.emit(current_screenshots)
            
            # 返回結果、截圖和逐字稿
            return (result, current_screenshots, transcript_text or ""), True, None
            
        except Exception as e:
            error_msg = f"處理過程中發生異常: {str(e)}"
            import traceback
            self.log_signal.emit(f"錯誤: {error_msg}")
            self.log_signal.emit(f"詳細錯誤: {traceback.format_exc()}")
            return None, False, error_msg
    
    def run(self):
        """執行處理流程（支援批次處理）"""
        try:
            total_items = len(self.input_sources)
            self.log_signal.emit(f"開始批次處理，共 {total_items} 個項目...")
            
            all_results = []
            
            for idx, input_source in enumerate(self.input_sources, 1):
                self.log_signal.emit(f"\n處理項目 {idx}/{total_items}: {input_source}")
                self.batch_progress_signal.emit(idx, total_items)
                
                result_data, success, error_msg = self.process_single_item(input_source)
                
                if success and result_data:
                    if isinstance(result_data, tuple):
                        if len(result_data) >= 3:
                            result, screenshots, transcript = result_data
                        elif len(result_data) == 2:
                            result, screenshots = result_data
                            transcript = ""
                        else:
                            result = result_data[0] if result_data else ""
                            screenshots = []
                            transcript = ""
                    else:
                        result = result_data
                        screenshots = []
                        transcript = ""
                    all_results.append((input_source, result, screenshots, transcript))
                    self.batch_finished_signal.emit(input_source, result, transcript, True)
                else:
                    error_display = error_msg if error_msg else f"處理失敗: {input_source}"
                    self.log_signal.emit(f"✗ 失敗: {input_source} - {error_display}")
                    self.batch_finished_signal.emit(input_source, error_display, "", False)
            
            # 合併所有結果
            if all_results:
                final_result = "# 批次處理結果\n\n"
                all_screenshots = []
                for idx, item in enumerate(all_results, 1):
                    if len(item) >= 4:
                        source, result, screenshots, transcript = item
                    elif len(item) == 3:
                        source, result, screenshots = item
                        transcript = ""
                    else:
                        source, result = item[:2]
                        screenshots = []
                        transcript = ""
                    final_result += f"# 項目 {idx}: {source}\n\n{result}\n\n---\n\n"
                    all_screenshots.extend(screenshots)
                self.finished_signal.emit(final_result, True)
                self.screenshots_signal.emit(all_screenshots)
            else:
                self.finished_signal.emit("所有項目處理失敗", False)
                self.screenshots_signal.emit([])
                
        except Exception as e:
            self.finished_signal.emit(f"批次處理過程中發生錯誤: {str(e)}", False)


class MainWindow(QMainWindow):
    """主視窗類別"""
    
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Video2Handout - 影音轉講義助手")
        self.setGeometry(100, 100, 1400, 900)  # 增大視窗以容納左右佈局
        
        # 初始化處理器
        self.video_handler = VideoHandler()
        self.stt_handler = None
        self.llm_handler = None
        self.processing_thread = None
        self.current_source_path = None  # 追蹤當前處理的檔案路徑
        
        # 設定儲存
        self.settings = QSettings("Video2Handout", "Settings")
        
        self.init_ui()
        self.load_settings()  # 載入儲存的設定
        self.check_dependencies()
        
        # 初始化時設置正確的顯示
        self.on_llm_provider_changed(self.llm_provider_combo.currentText())
        self.on_stt_method_changed(self.stt_method_combo.currentText())
    
    def init_ui(self):
        """初始化使用者介面"""
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        
        # 主佈局：水平分佈（左側設定，右側輸出）
        main_layout = QHBoxLayout()
        central_widget.setLayout(main_layout)
        
        # 左側面板 - 設定區域
        left_panel = QWidget()
        left_layout = QVBoxLayout()
        left_panel.setLayout(left_layout)
        
        # 標題
        title_label = QLabel("Video2Handout - 影音轉講義助手")
        title_font = QFont()
        title_font.setPointSize(16)
        title_font.setBold(True)
        title_label.setFont(title_font)
        title_label.setAlignment(Qt.AlignCenter)
        left_layout.addWidget(title_label)
        
        # 輸入區域
        input_group = QGroupBox("輸入來源")
        input_layout = QVBoxLayout()
        
        self.input_tabs = QTabWidget()
        
        # YouTube 標籤頁
        youtube_tab = QWidget()
        youtube_layout = QVBoxLayout()
        youtube_layout.addWidget(QLabel("YouTube 網址："))
        self.youtube_input = QLineEdit()
        self.youtube_input.setPlaceholderText("請輸入 YouTube 影片網址...")
        youtube_layout.addWidget(self.youtube_input)
        youtube_tab.setLayout(youtube_layout)
        self.input_tabs.addTab(youtube_tab, "YouTube 網址")
        
        # 本地檔案標籤頁
        local_tab = QWidget()
        local_layout = QVBoxLayout()
        local_layout.addWidget(QLabel("本地檔案："))
        local_file_layout = QHBoxLayout()
        self.local_file_input = QLineEdit()
        self.local_file_input.setPlaceholderText("請選擇影片或音訊檔案...")
        self.browse_button = QPushButton("瀏覽...")
        self.browse_button.clicked.connect(self.browse_local_file)
        self.browse_batch_button = QPushButton("批次選擇...")
        self.browse_batch_button.clicked.connect(self.browse_batch_files)
        local_file_layout.addWidget(self.local_file_input)
        local_file_layout.addWidget(self.browse_button)
        local_file_layout.addWidget(self.browse_batch_button)
        local_layout.addLayout(local_file_layout)
        
        # 批次處理列表
        local_layout.addWidget(QLabel("批次處理列表："))
        self.batch_list = QListWidget()
        self.batch_list.setMaximumHeight(100)
        local_layout.addWidget(self.batch_list)
        
        batch_buttons_layout = QHBoxLayout()
        self.clear_batch_button = QPushButton("清空列表")
        self.clear_batch_button.clicked.connect(self.clear_batch_list)
        batch_buttons_layout.addWidget(self.clear_batch_button)
        batch_buttons_layout.addStretch()
        local_layout.addLayout(batch_buttons_layout)
        
        local_tab.setLayout(local_layout)
        self.input_tabs.addTab(local_tab, "本地檔案上傳")
        
        input_layout.addWidget(self.input_tabs)
        input_group.setLayout(input_layout)
        left_layout.addWidget(input_group)
        
        # 設定區域 - 使用標籤頁組織
        settings_group = QGroupBox("設定")
        settings_layout = QVBoxLayout()
        
        # 使用標籤頁組織設定
        settings_tabs = QTabWidget()
        
        # AI 模型設定標籤頁
        ai_tab = QWidget()
        ai_layout = QFormLayout()
        
        self.llm_provider_combo = QComboBox()
        self.llm_provider_combo.addItems(["Gemini", "Claude", "本地 LLM"])
        self.llm_provider_combo.currentTextChanged.connect(self.on_llm_provider_changed)
        ai_layout.addRow("AI 模型：", self.llm_provider_combo)
        
        self.llm_model_combo = QComboBox()
        self.update_llm_models("Gemini")
        ai_layout.addRow("模型版本：", self.llm_model_combo)
        
        # API 金鑰堆疊（根據選擇的模型顯示對應的金鑰輸入）
        self.api_key_stack = QStackedWidget()
        
        # Gemini 金鑰頁
        gemini_key_widget = QWidget()
        gemini_key_layout = QVBoxLayout()
        self.gemini_key_input = QLineEdit()
        self.gemini_key_input.setPlaceholderText("輸入 Gemini API 金鑰")
        self.gemini_key_input.setEchoMode(QLineEdit.Password)
        gemini_key_layout.addWidget(QLabel("Gemini API 金鑰："))
        gemini_key_layout.addWidget(self.gemini_key_input)
        gemini_key_widget.setLayout(gemini_key_layout)
        self.api_key_stack.addWidget(gemini_key_widget)
        
        # Claude 金鑰頁
        claude_key_widget = QWidget()
        claude_key_layout = QVBoxLayout()
        self.claude_key_input = QLineEdit()
        self.claude_key_input.setPlaceholderText("輸入 Claude API 金鑰")
        self.claude_key_input.setEchoMode(QLineEdit.Password)
        claude_key_layout.addWidget(QLabel("Claude API 金鑰："))
        claude_key_layout.addWidget(self.claude_key_input)
        claude_key_widget.setLayout(claude_key_layout)
        self.api_key_stack.addWidget(claude_key_widget)
        
        # 本地 LLM 設定頁
        local_llm_widget = QWidget()
        local_llm_layout = QVBoxLayout()
        self.local_api_base_input = QLineEdit()
        self.local_api_base_input.setText("http://localhost:11434/v1")  # 預先填入預設值
        self.local_api_base_input.textChanged.connect(self.on_local_api_changed)
        local_llm_layout.addWidget(QLabel("本地 LLM API 位址："))
        
        # API 位址和偵測按鈕水平排列
        api_base_layout = QHBoxLayout()
        api_base_layout.addWidget(self.local_api_base_input)
        self.detect_ollama_button = QPushButton("自動偵測")
        self.detect_ollama_button.clicked.connect(self.detect_ollama_models)
        api_base_layout.addWidget(self.detect_ollama_button)
        api_base_widget = QWidget()
        api_base_widget.setLayout(api_base_layout)
        local_llm_layout.addWidget(api_base_widget)
        
        local_llm_widget.setLayout(local_llm_layout)
        self.api_key_stack.addWidget(local_llm_widget)
        
        ai_layout.addRow("", self.api_key_stack)
        ai_tab.setLayout(ai_layout)
        settings_tabs.addTab(ai_tab, "AI 模型")
        
        # 轉錄設定標籤頁
        stt_tab = QWidget()
        stt_layout = QFormLayout()
        
        self.stt_method_combo = QComboBox()
        self.stt_method_combo.addItems([
            "本地模型辨識 (Local Whisper)",
            "雲端 API 轉錄 (OpenAI)",
            "Gemini 原生多模態"
        ])
        self.stt_method_combo.currentTextChanged.connect(self.on_stt_method_changed)
        stt_layout.addRow("轉錄方式：", self.stt_method_combo)
        
        # 本地 Whisper 模型選擇（僅在選擇本地模型時顯示）
        self.whisper_model_widget = QWidget()
        whisper_model_layout = QVBoxLayout()
        self.whisper_model_combo = QComboBox()
        self.whisper_model_combo.addItems(["tiny", "base", "small", "medium", "large-v2", "large-v3"])
        self.whisper_model_combo.setCurrentText("base")
        whisper_model_layout.addWidget(QLabel("Whisper 模型大小："))
        whisper_model_layout.addWidget(self.whisper_model_combo)
        
        # GPU 加速選項
        self.whisper_device_combo = QComboBox()
        self.whisper_device_combo.addItems(["自動偵測", "CPU", "CUDA"])
        self.whisper_device_combo.setCurrentText("自動偵測")
        whisper_model_layout.addWidget(QLabel("運算設備："))
        whisper_model_layout.addWidget(self.whisper_device_combo)
        
        # 語言選擇
        self.whisper_language_combo = QComboBox()
        self.whisper_language_combo.addItems([
            "自動偵測",
            "繁體中文 (zh)",
            "英文 (en)",
            "繁體中文 + 英文 (zh,en)"
        ])
        self.whisper_language_combo.setCurrentText("繁體中文 + 英文 (zh,en)")
        whisper_model_layout.addWidget(QLabel("辨識語言："))
        whisper_model_layout.addWidget(self.whisper_language_combo)
        
        # 顯示模型位置
        try:
            from faster_whisper import WhisperModel
            import os
            cache_dir = os.path.expanduser("~/.cache/huggingface/hub")
            model_path_label = QLabel(f"模型儲存位置：{cache_dir}")
            model_path_label.setWordWrap(True)
            model_path_label.setStyleSheet("color: gray; font-size: 10px;")
            whisper_model_layout.addWidget(model_path_label)
        except:
            pass
        
        self.whisper_model_widget.setLayout(whisper_model_layout)
        self.whisper_model_widget.setVisible(False)
        stt_layout.addRow("", self.whisper_model_widget)
        
        # OpenAI API 金鑰（僅在選擇雲端API時顯示）
        self.openai_key_widget = QWidget()
        openai_key_layout = QVBoxLayout()
        self.openai_key_input = QLineEdit()
        self.openai_key_input.setPlaceholderText("輸入 OpenAI API 金鑰（用於 STT）")
        self.openai_key_input.setEchoMode(QLineEdit.Password)
        openai_key_layout.addWidget(QLabel("OpenAI API 金鑰："))
        openai_key_layout.addWidget(self.openai_key_input)
        self.openai_key_widget.setLayout(openai_key_layout)
        self.openai_key_widget.setVisible(False)
        stt_layout.addRow("", self.openai_key_widget)
        
        stt_tab.setLayout(stt_layout)
        settings_tabs.addTab(stt_tab, "轉錄設定")
        
        # 進階設定標籤頁
        advanced_tab = QWidget()
        advanced_layout = QFormLayout()
        
        self.enable_screenshots_checkbox = QCheckBox("啟用定時截圖")
        self.enable_screenshots_checkbox.setToolTip("按時間間隔自動截圖")
        advanced_layout.addRow("截圖功能：", self.enable_screenshots_checkbox)
        
        # 截圖間隔設定（秒）
        screenshot_interval_layout = QHBoxLayout()
        screenshot_interval_layout.addWidget(QLabel("截圖間隔："))
        self.screenshot_interval_spin = QSpinBox()
        self.screenshot_interval_spin.setMinimum(10)
        self.screenshot_interval_spin.setMaximum(600)
        self.screenshot_interval_spin.setValue(60)
        self.screenshot_interval_spin.setSuffix(" 秒")
        screenshot_interval_layout.addWidget(self.screenshot_interval_spin)
        screenshot_interval_layout.addStretch()
        screenshot_interval_widget = QWidget()
        screenshot_interval_widget.setLayout(screenshot_interval_layout)
        advanced_layout.addRow("", screenshot_interval_widget)
        
        # 截圖儲存目錄（可選，留空則使用臨時目錄）
        self.screenshot_save_dir_input = QLineEdit()
        self.screenshot_save_dir_input.setPlaceholderText("留空則使用臨時目錄（非批次處理時可選擇儲存）...")
        screenshot_save_layout = QHBoxLayout()
        screenshot_save_layout.addWidget(self.screenshot_save_dir_input)
        self.browse_screenshot_dir_button = QPushButton("瀏覽...")
        self.browse_screenshot_dir_button.clicked.connect(self.browse_screenshot_directory)
        screenshot_save_layout.addWidget(self.browse_screenshot_dir_button)
        screenshot_save_widget = QWidget()
        screenshot_save_widget.setLayout(screenshot_save_layout)
        advanced_layout.addRow("截圖儲存目錄：", screenshot_save_widget)
        
        # 批次處理自動儲存
        self.auto_save_batch_checkbox = QCheckBox("批次處理時自動儲存")
        self.auto_save_batch_checkbox.setToolTip("批次處理完成後自動儲存每個結果")
        advanced_layout.addRow("自動儲存：", self.auto_save_batch_checkbox)
        
        # 批次處理儲存格式選擇
        self.batch_save_format_combo = QComboBox()
        self.batch_save_format_combo.addItems(["Markdown (.md)", "DOC (.docx)", "PDF (.pdf)", "HTML (.html)"])
        self.batch_save_format_combo.setCurrentText("Markdown (.md)")
        advanced_layout.addRow("儲存格式：", self.batch_save_format_combo)
        
        self.auto_save_dir_input = QLineEdit()
        self.auto_save_dir_input.setPlaceholderText("選擇自動儲存目錄...")
        auto_save_layout = QHBoxLayout()
        auto_save_layout.addWidget(self.auto_save_dir_input)
        self.browse_save_dir_button = QPushButton("瀏覽...")
        self.browse_save_dir_button.clicked.connect(self.browse_save_directory)
        auto_save_layout.addWidget(self.browse_save_dir_button)
        auto_save_widget = QWidget()
        auto_save_widget.setLayout(auto_save_layout)
        advanced_layout.addRow("儲存目錄：", auto_save_widget)
        
        # 提示詞修改
        default_prompt = """# Role (角色設定)
你是一位知識萃取專家與資深的課程助教。你擅長將雜亂的口語內容、逐字稿或長篇文章，轉化為結構嚴謹、邏輯清晰且具備高度實操價值的「專業學習講義」。

# Task (任務)
請閱讀我提供的內容，整理出一份完整的【深度學習講義】。

# Content Requirements (內容要求 - 關鍵)
為了避免內容過於空泛，請嚴格遵守以下原則：
1.  **拒絕流水帳摘要**：不要只概括「講了什麼」，重點要放在「核心觀點」與「背後的邏輯」。
2.  **保留「怎麼做」(How-To)**：如果文中有提到具體的步驟、方法論、流程或技巧，必須詳細列出，不能省略。
3.  **提取案例與故事 (Case Studies)**：文若有提及具體的例子、故事或數據來佐證觀點，請務必簡要記錄，這對理解概念至關重要。
4.  **對比與警示 (Nuance)**：特別留意文中提到的「常見錯誤」、「誤區」、「注意事項」或「正確vs錯誤」的對比，並將其標示出來。

# Output Format (輸出格式)
請使用繁體中文 (Traditional Chinese) 並採用 Markdown 格式：

## [課程/文章標題]

### 1. 核心觀念 (Core Concepts)
* 提煉出最核心的底層邏輯或理論。

### 2. 關鍵實操與方法 (Methodology & Actions)
* 具體的執行步驟。
* **重點技巧**（請使用粗體）。

### 3. 案例分析與佐證 (Examples)
* 講師提到的具體案例或故事，以及該案例想要傳達的重點。

### 4. 常見誤區與注意事項 (Warnings & Pitfalls)
* 紅線、錯誤示範或需要特別小心的細節。

### 5. 總結與行動建議 (Takeaways)
* 學員看完後馬上可以做的一件事。

---
**請開始處理以下內容：**
[在此貼上您的文本]"""
        advanced_layout.addRow(QLabel("自訂提示詞："))
        self.custom_prompt_text = QTextEdit()
        self.custom_prompt_text.setPlainText(default_prompt)  # 顯示預設提示詞
        self.custom_prompt_text.setPlaceholderText("留空則使用預設提示詞")
        self.custom_prompt_text.setMaximumHeight(100)
        advanced_layout.addRow("", self.custom_prompt_text)
        
        advanced_tab.setLayout(advanced_layout)
        settings_tabs.addTab(advanced_tab, "進階設定")
        
        settings_layout.addWidget(settings_tabs)
        settings_group.setLayout(settings_layout)
        left_layout.addWidget(settings_group)
        
        # 開始處理按鈕
        self.process_button = QPushButton("開始處理")
        self.process_button.clicked.connect(self.start_processing)
        self.process_button.setStyleSheet("""
            QPushButton {
                background-color: #4CAF50;
                color: white;
                font-size: 14px;
                font-weight: bold;
                padding: 10px;
                border-radius: 5px;
            }
            QPushButton:hover {
                background-color: #45a049;
            }
            QPushButton:disabled {
                background-color: #cccccc;
            }
        """)
        left_layout.addWidget(self.process_button)
        
        # 狀態標籤（替代進度條）
        self.status_label = QLabel("就緒")
        self.status_label.setStyleSheet("color: #666; padding: 5px;")
        left_layout.addWidget(self.status_label)
        
        # 系統訊息輸出區域（放在左側下方）
        log_group = QGroupBox("系統訊息")
        log_layout = QVBoxLayout()
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setMaximumHeight(200)
        log_layout.addWidget(self.log_text)
        log_group.setLayout(log_layout)
        left_layout.addWidget(log_group)
        
        # 設置左側面板寬度
        left_panel.setMaximumWidth(600)
        main_layout.addWidget(left_panel)
        
        # 右側面板 - 輸出區域
        right_panel = QWidget()
        right_layout = QVBoxLayout()
        right_panel.setLayout(right_layout)
        
        # 輸出區域標題
        output_title = QLabel("生成的講義")
        output_title_font = QFont()
        output_title_font.setPointSize(14)
        output_title_font.setBold(True)
        output_title.setFont(output_title_font)
        right_layout.addWidget(output_title)
        
        # 儲存按鈕
        output_buttons_layout = QHBoxLayout()
        self.save_md_button = QPushButton("儲存為 Markdown")
        self.save_md_button.clicked.connect(self.save_as_markdown)
        self.save_md_button.setEnabled(False)
        output_buttons_layout.addWidget(self.save_md_button)
        
        self.save_doc_button = QPushButton("儲存為 DOC")
        self.save_doc_button.clicked.connect(self.save_as_doc)
        self.save_doc_button.setEnabled(False)
        output_buttons_layout.addWidget(self.save_doc_button)
        
        self.save_pdf_button = QPushButton("儲存為 PDF")
        self.save_pdf_button.clicked.connect(self.save_as_pdf)
        self.save_pdf_button.setEnabled(False)
        output_buttons_layout.addWidget(self.save_pdf_button)
        
        self.save_html_button = QPushButton("儲存為 HTML")
        self.save_html_button.clicked.connect(self.save_as_html)
        self.save_html_button.setEnabled(False)
        output_buttons_layout.addWidget(self.save_html_button)
        
        output_buttons_layout.addStretch()
        right_layout.addLayout(output_buttons_layout)
        
        # 輸出區域使用標籤頁
        output_tabs = QTabWidget()
        
        # 講義標籤頁
        handout_tab = QWidget()
        handout_layout = QVBoxLayout()
        self.output_text = QTextEdit()
        self.output_text.setReadOnly(True)
        handout_layout.addWidget(self.output_text)
        handout_tab.setLayout(handout_layout)
        output_tabs.addTab(handout_tab, "生成的講義")
        
        # 逐字稿標籤頁
        transcript_tab = QWidget()
        transcript_layout = QVBoxLayout()
        transcript_buttons_layout = QHBoxLayout()
        self.save_transcript_button = QPushButton("儲存逐字稿")
        self.save_transcript_button.clicked.connect(self.save_transcript)
        self.save_transcript_button.setEnabled(False)
        transcript_buttons_layout.addWidget(self.save_transcript_button)
        
        self.copy_transcript_button = QPushButton("一鍵複製")
        self.copy_transcript_button.clicked.connect(self.copy_transcript)
        self.copy_transcript_button.setEnabled(False)
        transcript_buttons_layout.addWidget(self.copy_transcript_button)
        transcript_buttons_layout.addStretch()
        transcript_layout.addLayout(transcript_buttons_layout)
        self.transcript_text = QTextEdit()
        self.transcript_text.setReadOnly(True)
        transcript_layout.addWidget(self.transcript_text)
        transcript_tab.setLayout(transcript_layout)
        output_tabs.addTab(transcript_tab, "逐字稿/字幕")
        
        # 截圖標籤頁
        screenshot_tab = QWidget()
        screenshot_layout = QVBoxLayout()
        self.screenshot_list = QListWidget()
        self.screenshot_list.setViewMode(QListWidget.IconMode)
        self.screenshot_list.setResizeMode(QListWidget.Adjust)
        screenshot_layout.addWidget(self.screenshot_list)
        screenshot_tab.setLayout(screenshot_layout)
        output_tabs.addTab(screenshot_tab, "截圖預覽")
        
        right_layout.addWidget(output_tabs)
        
        # 將右側面板添加到主佈局（主佈局已在開頭設定為 QHBoxLayout）
        # 設置左側面板寬度
        left_panel.setMaximumWidth(600)
        main_layout.addWidget(left_panel)
        main_layout.addWidget(right_panel, stretch=1)
    
    def update_llm_models(self, provider: str):
        """更新 LLM 模型選項"""
        self.llm_model_combo.clear()
        
        if provider == "Gemini":
            self.llm_model_combo.addItems([
                "gemini-3-pro-preview",
                "gemini-2.0-flash-exp",
                "gemini-1.5-pro",
                "gemini-1.5-flash",
                "gemini-1.5-pro-latest",
                "gemini-pro"
            ])
        elif provider == "Claude":
            self.llm_model_combo.addItems([
                "claude-3-7-sonnet-20250219",
                "claude-3-5-sonnet-20241022",
                "claude-3-opus-20240229",
                "claude-3-sonnet-20240229",
                "claude-3-haiku-20240307"
            ])
        else:  # 本地 LLM
            self.llm_model_combo.addItems([
                "llama3.1",
                "llama3",
                "llama2",
                "mistral",
                "mixtral",
                "codellama",
                "phi3"
            ])
    
    def on_llm_provider_changed(self, provider: str):
        """當 LLM 提供者改變時"""
        self.update_llm_models(provider)
        
        # 切換對應的 API 金鑰輸入
        if provider == "Gemini":
            self.api_key_stack.setCurrentIndex(0)
        elif provider == "Claude":
            self.api_key_stack.setCurrentIndex(1)
        else:  # 本地 LLM
            self.api_key_stack.setCurrentIndex(2)
    
    def on_stt_method_changed(self, method: str):
        """當轉錄方式改變時"""
        # 只有在選擇雲端 API 時才顯示 OpenAI 金鑰輸入
        self.openai_key_widget.setVisible(method == "雲端 API 轉錄 (OpenAI)")
        # 只有在選擇本地模型時才顯示 Whisper 模型選擇
        self.whisper_model_widget.setVisible(method == "本地模型辨識 (Local Whisper)")
    
    def on_local_api_changed(self, text: str):
        """當本地 API 位址改變時，自動偵測模型"""
        # 如果選擇本地 LLM，自動嘗試偵測
        if self.llm_provider_combo.currentText() == "本地 LLM":
            # 延遲自動偵測，避免每次輸入都觸發
            from PySide6.QtCore import QTimer
            if not hasattr(self, '_auto_detect_timer'):
                self._auto_detect_timer = QTimer()
                self._auto_detect_timer.setSingleShot(True)
                self._auto_detect_timer.timeout.connect(self.auto_detect_ollama_if_needed)
            self._auto_detect_timer.stop()
            self._auto_detect_timer.start(1000)  # 1秒後自動偵測
    
    def auto_detect_ollama_if_needed(self):
        """自動偵測 Ollama（如果需要）"""
        api_base = self.local_api_base_input.text().strip()
        if api_base and ("localhost" in api_base or "127.0.0.1" in api_base or "ollama" in api_base.lower()):
            # 自動嘗試偵測，但不顯示錯誤訊息
            try:
                import requests
                if not api_base.startswith("http"):
                    api_base = f"http://{api_base}"
                ollama_base = api_base.replace("/v1", "").rstrip("/")
                response = requests.get(f"{ollama_base}/api/tags", timeout=2)
                if response.status_code == 200:
                    data = response.json()
                    models = [model["name"] for model in data.get("models", [])]
                    if models:
                        self.llm_model_combo.clear()
                        common_models = ["llama3.1", "llama3", "llama2", "mistral", "mixtral", "phi3", "codellama"]
                        sorted_models = []
                        for cm in common_models:
                            for m in models:
                                if cm in m.lower() and m not in sorted_models:
                                    sorted_models.append(m)
                        for m in models:
                            if m not in sorted_models:
                                sorted_models.append(m)
                        self.llm_model_combo.addItems(sorted_models)
                        self.log_message(f"自動偵測到 {len(models)} 個 Ollama 模型")
            except:
                pass  # 靜默失敗，不顯示錯誤
    
    def detect_ollama_models(self):
        """自動偵測 Ollama 可用的模型"""
        api_base = self.local_api_base_input.text().strip()
        if not api_base:
            api_base = "http://localhost:11434"
        
        # 確保 URL 格式正確
        if not api_base.startswith("http"):
            api_base = f"http://{api_base}"
        if not api_base.endswith("/v1"):
            api_base = api_base.rstrip("/")
        
        self.log_message("正在偵測 Ollama 模型...")
        
        try:
            import requests
            # 使用 Ollama 的 list API
            ollama_base = api_base.replace("/v1", "")
            response = requests.get(f"{ollama_base}/api/tags", timeout=5)
            
            if response.status_code == 200:
                data = response.json()
                models = [model["name"] for model in data.get("models", [])]
                
                if models:
                    # 更新模型列表
                    self.llm_model_combo.clear()
                    # 優先顯示常見的模型
                    common_models = ["llama3.1", "llama3", "llama2", "mistral", "mixtral", "phi3", "codellama"]
                    sorted_models = []
                    for cm in common_models:
                        for m in models:
                            if cm in m.lower() and m not in sorted_models:
                                sorted_models.append(m)
                    # 添加其他模型
                    for m in models:
                        if m not in sorted_models:
                            sorted_models.append(m)
                    
                    self.llm_model_combo.addItems(sorted_models)
                    self.log_message(f"偵測到 {len(models)} 個模型：{', '.join(sorted_models[:5])}...")
                    QMessageBox.information(
                        self,
                        "偵測成功",
                        f"已偵測到 {len(models)} 個 Ollama 模型\n已更新模型列表"
                    )
                else:
                    self.log_message("未偵測到任何模型")
                    QMessageBox.warning(self, "偵測失敗", "未偵測到任何 Ollama 模型\n請確保 Ollama 已啟動並下載了模型")
            else:
                raise Exception(f"HTTP {response.status_code}")
                
        except Exception as e:
            self.log_message(f"偵測失敗: {str(e)}")
            QMessageBox.warning(
                self,
                "偵測失敗",
                f"無法連接到 Ollama API：{str(e)}\n\n"
                "請確認：\n"
                "1. Ollama 已啟動\n"
                "2. API 位址正確（預設：http://localhost:11434/v1）\n"
                "3. 已下載模型（使用 ollama pull <model_name>）"
            )
    
    def browse_local_file(self):
        """瀏覽本地檔案"""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "選擇影片或音訊檔案",
            "",
            "媒體檔案 (*.mp4 *.avi *.mov *.mkv *.mp3 *.wav *.m4a *.flac);;所有檔案 (*.*)"
        )
        if file_path:
            self.local_file_input.setText(file_path)
            
            # 本地檔案不檢查25MB限制，因為可以使用本地Whisper
            # 只有在使用雲端API時才需要檢查
            stt_method = self.stt_method_combo.currentText()
            if stt_method == "雲端 API 轉錄 (OpenAI)":
                size_mb = get_file_size_mb(file_path)
                if size_mb > 25:
                    QMessageBox.warning(
                        self,
                        "檔案大小警告",
                        f"檔案大小為 {size_mb:.2f} MB，超過 25 MB。\n"
                        "使用雲端 API 轉錄可能會失敗，建議使用本地 Whisper。"
                    )
    
    def browse_batch_files(self):
        """批次選擇檔案"""
        file_paths, _ = QFileDialog.getOpenFileNames(
            self,
            "批次選擇影片或音訊檔案",
            "",
            "媒體檔案 (*.mp4 *.avi *.mov *.mkv *.mp3 *.wav *.m4a *.flac);;所有檔案 (*.*)"
        )
        if file_paths:
            for file_path in file_paths:
                # 檢查是否已存在
                existing_items = [self.batch_list.item(i).text() for i in range(self.batch_list.count())]
                if file_path not in existing_items:
                    self.batch_list.addItem(file_path)
            
            self.log_message(f"已添加 {len(file_paths)} 個檔案到批次處理列表")
    
    def clear_batch_list(self):
        """清空批次處理列表"""
        self.batch_list.clear()
        self.log_message("已清空批次處理列表")
    
    def check_dependencies(self):
        """檢查依賴項"""
        ffmpeg_available, error = check_ffmpeg_available()
        if not ffmpeg_available:
            self.log_message(f"警告: {error}")
    
    def log_message(self, message: str):
        """記錄訊息到日誌"""
        self.log_text.append(message)
        # 自動滾動到底部
        self.log_text.verticalScrollBar().setValue(
            self.log_text.verticalScrollBar().maximum()
        )
    
    def validate_inputs(self) -> Tuple[bool, str]:
        """驗證輸入"""
        # 檢查輸入來源
        if self.input_tabs.currentIndex() == 0:  # YouTube
            youtube_url = self.youtube_input.text().strip()
            batch_count = self.batch_list.count()
            
            # 允許單個 URL 或批次處理
            if not youtube_url and batch_count == 0:
                return False, "請輸入 YouTube 網址或選擇批次處理檔案"
            if youtube_url and not validate_youtube_url(youtube_url):
                return False, "無效的 YouTube 網址"
        else:  # 本地檔案
            local_file = self.local_file_input.text().strip()
            batch_count = self.batch_list.count()
            
            # 允許單個檔案或批次處理
            if not local_file and batch_count == 0:
                return False, "請選擇本地檔案或使用批次處理"
            if local_file and not os.path.exists(local_file):
                return False, "檔案不存在"
            
            # 驗證批次處理列表中的檔案
            for i in range(batch_count):
                file_path = self.batch_list.item(i).text()
                if not os.path.exists(file_path):
                    return False, f"批次處理列表中的檔案不存在: {file_path}"
        
        # 檢查 LLM 設定
        llm_provider = self.llm_provider_combo.currentText()
        if llm_provider == "Gemini":
            if not self.gemini_key_input.text().strip():
                return False, "請輸入 Gemini API 金鑰"
        elif llm_provider == "Claude":
            if not self.claude_key_input.text().strip():
                return False, "請輸入 Claude API 金鑰"
        else:  # 本地 LLM
            api_base = self.local_api_base_input.text().strip()
            if not api_base:
                return False, "請輸入本地 LLM API 位址"
        
        # 檢查 STT 設定
        stt_method = self.stt_method_combo.currentText()
        if stt_method == "雲端 API 轉錄 (OpenAI)":
            if not self.openai_key_input.text().strip():
                return False, "使用 OpenAI STT 需要 API 金鑰"
        
        return True, ""
    
    def start_processing(self):
        """開始處理"""
        # 驗證輸入
        is_valid, error_msg = self.validate_inputs()
        if not is_valid:
            QMessageBox.warning(self, "輸入錯誤", error_msg)
            return
        
        # 禁用按鈕
        self.process_button.setEnabled(False)
        self.save_md_button.setEnabled(False)
        self.save_doc_button.setEnabled(False)
        self.save_pdf_button.setEnabled(False)
        self.save_html_button.setEnabled(False)
        self.status_label.setText("就緒")
        self.log_text.clear()
        self.output_text.clear()
        
        # 獲取輸入（支援批次處理）
        is_youtube = self.input_tabs.currentIndex() == 0
        input_sources = []
        
        if is_youtube:
            youtube_url = self.youtube_input.text().strip()
            if youtube_url:
                input_sources.append(youtube_url)
        else:
            local_file = self.local_file_input.text().strip()
            if local_file:
                input_sources.append(local_file)
        
        # 添加批次處理列表中的檔案
        batch_count = self.batch_list.count()
        for i in range(batch_count):
            file_path = self.batch_list.item(i).text()
            if file_path not in input_sources:
                input_sources.append(file_path)
        
        if not input_sources:
            QMessageBox.warning(self, "輸入錯誤", "請選擇至少一個輸入來源")
            self.process_button.setEnabled(True)
            return
        
        # 記錄當前處理的來源（用於預設檔名）
        if len(input_sources) == 1:
            self.current_source_path = input_sources[0]
        else:
            self.current_source_path = None  # 批次處理時不設定單一來源
        
        # 初始化處理器
        stt_method = self.stt_method_combo.currentText()
        openai_key = self.openai_key_input.text().strip() if stt_method == "雲端 API 轉錄 (OpenAI)" else None
        
        self.stt_handler = STTHandler(api_key=openai_key)
        
        llm_provider = self.llm_provider_combo.currentText()
        gemini_key = self.gemini_key_input.text().strip() if llm_provider == "Gemini" else None
        claude_key = self.claude_key_input.text().strip() if llm_provider == "Claude" else None
        local_api_base = self.local_api_base_input.text().strip() if llm_provider == "本地 LLM" else None
        
        self.llm_handler = LLMHandler(
            gemini_api_key=gemini_key,
            claude_api_key=claude_key,
            local_api_base=local_api_base
        )
        
        # 獲取截圖設定
        enable_screenshots = self.enable_screenshots_checkbox.isChecked()
        screenshot_interval = self.screenshot_interval_spin.value()
        screenshot_save_dir = self.screenshot_save_dir_input.text().strip() or None
        
        # 獲取 Whisper 設定
        whisper_model_size = self.whisper_model_combo.currentText() if stt_method == "本地模型辨識 (Local Whisper)" else "base"
        
        # 獲取 GPU 設備設定
        device_text = self.whisper_device_combo.currentText()
        if device_text == "自動偵測":
            # 自動偵測 CUDA 是否可用
            try:
                import torch
                whisper_device = "cuda" if torch.cuda.is_available() else "cpu"
            except:
                whisper_device = "cpu"
        elif device_text == "CUDA":
            whisper_device = "cuda"
        else:
            whisper_device = "cpu"
        
        # 獲取語言設定
        language_text = self.whisper_language_combo.currentText()
        whisper_language = None
        if language_text == "繁體中文 (zh)":
            whisper_language = "zh"
        elif language_text == "英文 (en)":
            whisper_language = "en"
        elif language_text == "繁體中文 + 英文 (zh,en)":
            # Whisper 不直接支援多語言，但可以設為 None 讓它自動偵測（通常能處理中英混合）
            whisper_language = None  # 自動偵測，通常能處理中英混合
        
        # 獲取自訂提示詞
        custom_prompt = self.custom_prompt_text.toPlainText().strip()
        if not custom_prompt:
            custom_prompt = None
        
        # 儲存設定
        self.save_settings()
        
        # 創建並啟動處理執行緒
        self.processing_thread = ProcessingThread(
            self.video_handler,
            self.stt_handler,
            self.llm_handler,
            input_sources,
            is_youtube,
            stt_method,
            llm_provider,
            self.llm_model_combo.currentText(),
            enable_screenshots,
            screenshot_interval,
            screenshot_save_dir,
            whisper_model_size,
            whisper_device,
            whisper_language,
            custom_prompt
        )
        
        self.processing_thread.log_signal.connect(self.log_message)
        self.processing_thread.status_signal.connect(self.update_status)
        self.processing_thread.batch_progress_signal.connect(self.on_batch_progress)
        self.processing_thread.batch_finished_signal.connect(self.on_batch_item_finished)
        self.processing_thread.finished_signal.connect(self.on_processing_finished)
        self.processing_thread.screenshots_signal.connect(self.display_screenshots)
        self.processing_thread.transcript_signal.connect(self.display_transcript)
        self.processing_thread.llm_status_signal.connect(self.on_llm_status_update)
        
        self.processing_thread.start()
    
    def update_status(self, status: str):
        """更新狀態標籤"""
        self.status_label.setText(status)
    
    def on_batch_progress(self, current: int, total: int):
        """批次處理進度回調"""
        self.status_label.setText(f"批次處理進度: {current}/{total}")
        self.log_message(f"批次處理進度: {current}/{total}")
    
    def on_batch_item_finished(self, source: str, result: str, transcript: str, success: bool):
        """批次處理單個項目完成回調"""
        if success:
            self.log_message(f"✓ 完成: {source}")
            # 如果啟用自動儲存，為每個項目單獨儲存（講義和逐字稿）
            if self.auto_save_batch_checkbox.isChecked():
                self.auto_save_single_item(source, result, transcript)
        else:
            self.log_message(f"✗ 失敗: {source} - {result}")
    
    def on_processing_finished(self, result: str, success: bool):
        """處理完成回調"""
        self.process_button.setEnabled(True)
        
        if success:
            self.output_text.setPlainText(result)
            self.save_md_button.setEnabled(True)
            self.save_doc_button.setEnabled(True)
            self.save_pdf_button.setEnabled(True)
            self.save_html_button.setEnabled(True)
            
            self.log_message("處理完成！")
            
            # 批次處理自動儲存（只儲存最終合併結果，單個項目已在 on_batch_item_finished 中儲存）
            if self.auto_save_batch_checkbox.isChecked() and len(self.processing_thread.input_sources) > 1:
                # 批次處理時，每個項目已經單獨儲存，這裡可以選擇是否儲存合併結果
                pass  # 如果需要合併結果，可以取消註解下面這行
                # self.auto_save_batch_results(result)
        else:
            QMessageBox.critical(self, "處理失敗", result)
            self.log_message(f"錯誤: {result}")
    
    def display_screenshots(self, screenshot_paths: list):
        """顯示截圖"""
        self.screenshot_list.clear()
        if not screenshot_paths:
            return
        
        try:
            from PySide6.QtGui import QPixmap
            from PySide6.QtWidgets import QListWidgetItem
            
            for img_path in screenshot_paths:
                if os.path.exists(img_path):
                    pixmap = QPixmap(img_path)
                    if not pixmap.isNull():
                        # 縮放圖片以適應列表
                        scaled_pixmap = pixmap.scaled(200, 150, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                        item = QListWidgetItem()
                        item.setIcon(scaled_pixmap)
                        item.setText(os.path.basename(img_path))
                        item.setData(Qt.UserRole, img_path)  # 儲存完整路徑
                        self.screenshot_list.addItem(item)
        except Exception as e:
            self.log_message(f"顯示截圖時發生錯誤: {str(e)}")
    
    def display_transcript(self, transcript: str):
        """顯示逐字稿（完整）"""
        self.transcript_text.setPlainText(transcript)
        self.save_transcript_button.setEnabled(True)
        self.copy_transcript_button.setEnabled(True)
    
    def append_transcript_chunk(self, full_text: str):
        """追加逐字稿片段（流式顯示）"""
        self.transcript_text.setPlainText(full_text)
        self.save_transcript_button.setEnabled(True)
        self.copy_transcript_button.setEnabled(True)
        # 自動滾動到底部
        cursor = self.transcript_text.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.transcript_text.setTextCursor(cursor)
    
    def copy_transcript(self):
        """複製逐字稿到剪貼簿"""
        content = self.transcript_text.toPlainText()
        if not content:
            QMessageBox.warning(self, "警告", "沒有逐字稿可複製")
            return
        
        from PySide6.QtWidgets import QApplication
        clipboard = QApplication.clipboard()
        clipboard.setText(content)
        QMessageBox.information(self, "成功", "逐字稿已複製到剪貼簿")
    
    def append_handout_chunk(self, chunk: str):
        """追加講義片段（流式顯示）"""
        current_text = self.output_text.toPlainText()
        self.output_text.setPlainText(current_text + chunk)
        # 自動滾動到底部
        cursor = self.output_text.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.output_text.setTextCursor(cursor)
    
    def browse_screenshot_directory(self):
        """瀏覽截圖儲存目錄"""
        directory = QFileDialog.getExistingDirectory(
            self,
            "選擇截圖儲存目錄",
            ""
        )
        if directory:
            self.screenshot_save_dir_input.setText(directory)
    
    def load_settings(self):
        """載入儲存的設定（如果沒有設定檔則使用預設值）"""
        try:
            # 載入 LLM 設定
            llm_provider = self.settings.value("llm_provider", "Gemini")
            if llm_provider and llm_provider in ["Gemini", "Claude", "本地 LLM"]:
                index = self.llm_provider_combo.findText(llm_provider)
                if index >= 0:
                    self.llm_provider_combo.setCurrentIndex(index)
            
            llm_model = self.settings.value("llm_model", "")
            if llm_model:
                index = self.llm_model_combo.findText(llm_model)
                if index >= 0:
                    self.llm_model_combo.setCurrentIndex(index)
            
            # 載入 API 金鑰（加密儲存，這裡簡化處理）
            gemini_key = self.settings.value("gemini_key", "")
            if gemini_key:
                self.gemini_key_input.setText(gemini_key)
            
            claude_key = self.settings.value("claude_key", "")
            if claude_key:
                self.claude_key_input.setText(claude_key)
            
            local_api_base = self.settings.value("local_api_base", "http://localhost:11434/v1")
            if local_api_base:
                self.local_api_base_input.setText(local_api_base)
            
            # 載入 STT 設定
            stt_method = self.settings.value("stt_method", "本地模型辨識 (Local Whisper)")
            if stt_method:
                index = self.stt_method_combo.findText(stt_method)
                if index >= 0:
                    self.stt_method_combo.setCurrentIndex(index)
            
            whisper_model = self.settings.value("whisper_model", "base")
            if whisper_model:
                index = self.whisper_model_combo.findText(whisper_model)
                if index >= 0:
                    self.whisper_model_combo.setCurrentIndex(index)
            
            whisper_device = self.settings.value("whisper_device", "自動偵測")
            if whisper_device:
                index = self.whisper_device_combo.findText(whisper_device)
                if index >= 0:
                    self.whisper_device_combo.setCurrentIndex(index)
            
            whisper_language = self.settings.value("whisper_language", "繁體中文 + 英文 (zh,en)")
            if whisper_language:
                index = self.whisper_language_combo.findText(whisper_language)
                if index >= 0:
                    self.whisper_language_combo.setCurrentIndex(index)
            
            openai_key = self.settings.value("openai_key", "")
            if openai_key:
                self.openai_key_input.setText(openai_key)
        except Exception as e:
            # 如果載入設定失敗，使用預設值（不顯示錯誤，靜默處理）
            pass
    
    def save_settings(self):
        """儲存當前設定"""
        try:
            # 儲存 LLM 設定
            self.settings.setValue("llm_provider", self.llm_provider_combo.currentText())
            self.settings.setValue("llm_model", self.llm_model_combo.currentText())
            self.settings.setValue("gemini_key", self.gemini_key_input.text())
            self.settings.setValue("claude_key", self.claude_key_input.text())
            self.settings.setValue("local_api_base", self.local_api_base_input.text())
            
            # 儲存 STT 設定
            self.settings.setValue("stt_method", self.stt_method_combo.currentText())
            self.settings.setValue("whisper_model", self.whisper_model_combo.currentText())
            self.settings.setValue("whisper_device", self.whisper_device_combo.currentText())
            self.settings.setValue("whisper_language", self.whisper_language_combo.currentText())
            self.settings.setValue("openai_key", self.openai_key_input.text())
            
            self.settings.sync()  # 立即寫入
        except Exception as e:
            # 如果儲存失敗，靜默處理（不影響正常使用）
            pass
    
    def save_transcript(self):
        """儲存逐字稿"""
        content = self.transcript_text.toPlainText()
        if not content:
            QMessageBox.warning(self, "警告", "沒有逐字稿可儲存")
            return
        
        # 生成預設檔名
        default_filename = self._get_default_filename("_transcript.txt")
        
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "儲存逐字稿",
            default_filename,
            "文字檔案 (*.txt);;所有檔案 (*.*)"
        )
        
        if file_path:
            try:
                with open(file_path, 'w', encoding='utf-8') as f:
                    f.write(content)
                QMessageBox.information(self, "成功", "逐字稿已儲存")
            except Exception as e:
                QMessageBox.critical(self, "錯誤", f"儲存失敗: {str(e)}")
    
    def auto_save_batch_results(self, result: str):
        """批次處理自動儲存結果"""
        save_dir = self.auto_save_dir_input.text().strip()
        if not save_dir or not os.path.exists(save_dir):
            self.log_message("自動儲存目錄未設定或不存在，跳過自動儲存")
            return
        
        try:
            import time
            timestamp = time.strftime("%Y%m%d_%H%M%S")
            format_text = self.batch_save_format_combo.currentText()
            
            # 根據選擇的格式儲存
            if "Markdown" in format_text:
                file_path = os.path.join(save_dir, f"batch_result_{timestamp}.md")
                with open(file_path, 'w', encoding='utf-8') as f:
                    f.write(result)
                self.log_message(f"已自動儲存: {file_path}")
            elif "DOC" in format_text:
                file_path = os.path.join(save_dir, f"batch_result_{timestamp}.docx")
                self._save_as_doc_internal(result, file_path)
            elif "PDF" in format_text:
                file_path = os.path.join(save_dir, f"batch_result_{timestamp}.pdf")
                self._save_as_pdf_internal(result, file_path)
            elif "HTML" in format_text:
                file_path = os.path.join(save_dir, f"batch_result_{timestamp}.html")
                self._save_as_html_internal(result, file_path)
        except Exception as e:
            self.log_message(f"自動儲存失敗: {str(e)}")
    
    def auto_save_single_item(self, source: str, result: str, transcript: str = ""):
        """批次處理中單個項目的自動儲存（講義和逐字稿）"""
        save_dir = self.auto_save_dir_input.text().strip()
        if not save_dir or not os.path.exists(save_dir):
            self.log_message("⚠ 自動儲存目錄未設定或不存在，跳過自動儲存")
            return
        
        try:
            from utils import sanitize_filename
            from pathlib import Path
            
            # 從來源路徑提取檔名
            if source.startswith("http"):
                # YouTube URL，使用時間戳
                import time
                filename_base = f"youtube_{time.strftime('%Y%m%d_%H%M%S')}"
            else:
                # 本地檔案，使用原始檔名
                filename_base = Path(source).stem
                filename_base = sanitize_filename(filename_base)
            
            format_text = self.batch_save_format_combo.currentText()
            
            # 儲存講義
            try:
                if "Markdown" in format_text:
                    file_path = os.path.join(save_dir, f"{filename_base}.md")
                    with open(file_path, 'w', encoding='utf-8') as f:
                        f.write(result)
                    self.log_message(f"✓ 已儲存講義: {file_path}")
                elif "DOC" in format_text:
                    file_path = os.path.join(save_dir, f"{filename_base}.docx")
                    self._save_as_doc_internal(result, file_path)
                    self.log_message(f"✓ 已儲存講義: {file_path}")
                elif "PDF" in format_text:
                    file_path = os.path.join(save_dir, f"{filename_base}.pdf")
                    self._save_as_pdf_internal(result, file_path)
                    self.log_message(f"✓ 已儲存講義: {file_path}")
                elif "HTML" in format_text:
                    file_path = os.path.join(save_dir, f"{filename_base}.html")
                    self._save_as_html_internal(result, file_path)
                    self.log_message(f"✓ 已儲存講義: {file_path}")
            except Exception as e:
                self.log_message(f"✗ 儲存講義失敗 ({source}): {str(e)}")
            
            # 儲存逐字稿（如果有）
            if transcript and transcript.strip():
                try:
                    transcript_path = os.path.join(save_dir, f"{filename_base}_transcript.txt")
                    with open(transcript_path, 'w', encoding='utf-8') as f:
                        f.write(transcript)
                    self.log_message(f"✓ 已儲存逐字稿: {transcript_path}")
                except Exception as e:
                    self.log_message(f"✗ 儲存逐字稿失敗 ({source}): {str(e)}")
        except Exception as e:
            self.log_message(f"✗ 自動儲存失敗 ({source}): {str(e)}")
    
    def _get_default_filename(self, extension: str) -> str:
        """生成預設檔名（基於當前處理的檔案）"""
        if self.current_source_path:
            from utils import sanitize_filename
            from pathlib import Path
            
            if self.current_source_path.startswith("http"):
                # YouTube URL，使用時間戳
                import time
                return f"youtube_{time.strftime('%Y%m%d_%H%M%S')}{extension}"
            else:
                # 本地檔案，使用原始檔名
                filename_base = Path(self.current_source_path).stem
                filename_base = sanitize_filename(filename_base)
                return f"{filename_base}{extension}"
        else:
            # 沒有來源檔案，使用時間戳
            import time
            return f"handout_{time.strftime('%Y%m%d_%H%M%S')}{extension}"
    
    def save_as_markdown(self):
        """儲存為 Markdown"""
        content = self.output_text.toPlainText()
        if not content:
            QMessageBox.warning(self, "警告", "沒有內容可儲存")
            return
        
        # 生成預設檔名
        default_filename = self._get_default_filename(".md")
        
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "儲存 Markdown 檔案",
            default_filename,
            "Markdown 檔案 (*.md);;所有檔案 (*.*)"
        )
        
        if file_path:
            try:
                with open(file_path, 'w', encoding='utf-8') as f:
                    f.write(content)
                QMessageBox.information(self, "成功", "檔案已儲存")
            except Exception as e:
                QMessageBox.critical(self, "錯誤", f"儲存失敗: {str(e)}")
    
    def browse_save_directory(self):
        """瀏覽自動儲存目錄"""
        directory = QFileDialog.getExistingDirectory(
            self,
            "選擇自動儲存目錄",
            ""
        )
        if directory:
            self.auto_save_dir_input.setText(directory)
    
    def on_llm_status_update(self, status: str):
        """LLM 狀態更新回調"""
        self.log_message(f"狀態: {status}")
    
    def save_as_doc(self):
        """儲存為 DOC"""
        content = self.output_text.toPlainText()
        if not content:
            QMessageBox.warning(self, "警告", "沒有內容可儲存")
            return
        
        # 生成預設檔名
        default_filename = self._get_default_filename(".docx")
        
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "儲存 DOC 檔案",
            default_filename,
            "Word 檔案 (*.docx);;所有檔案 (*.*)"
        )
        
        if file_path:
            try:
                from docx import Document
                from docx.shared import Inches
                import re
                
                doc = Document()
                
                # 解析 Markdown 並轉換為 DOC
                lines = content.split('\n')
                for line in lines:
                    line = line.strip()
                    if not line:
                        doc.add_paragraph()
                        continue
                    
                    # 標題
                    if line.startswith('# '):
                        doc.add_heading(line[2:], level=1)
                    elif line.startswith('## '):
                        doc.add_heading(line[3:], level=2)
                    elif line.startswith('### '):
                        doc.add_heading(line[4:], level=3)
                    # 列表
                    elif line.startswith('- ') or line.startswith('* '):
                        doc.add_paragraph(line[2:], style='List Bullet')
                    elif re.match(r'^\d+\. ', line):
                        doc.add_paragraph(re.sub(r'^\d+\. ', '', line), style='List Number')
                    # 普通段落
                    else:
                        doc.add_paragraph(line)
                
                doc.save(file_path)
                QMessageBox.information(self, "成功", "檔案已儲存")
            except ImportError:
                QMessageBox.critical(
                    self,
                    "錯誤",
                    "需要安裝 python-docx 套件\n\n"
                    "請執行：pip install python-docx"
                )
            except Exception as e:
                QMessageBox.critical(self, "錯誤", f"儲存失敗: {str(e)}")
    
    def _save_as_doc_internal(self, content: str, file_path: str):
        """內部 DOC 儲存方法（用於批次處理）"""
        try:
            from docx import Document
            import re
            
            doc = Document()
            lines = content.split('\n')
            for line in lines:
                line = line.strip()
                if not line:
                    doc.add_paragraph()
                    continue
                if line.startswith('# '):
                    doc.add_heading(line[2:], level=1)
                elif line.startswith('## '):
                    doc.add_heading(line[3:], level=2)
                elif line.startswith('### '):
                    doc.add_heading(line[4:], level=3)
                elif line.startswith('- ') or line.startswith('* '):
                    doc.add_paragraph(line[2:], style='List Bullet')
                elif re.match(r'^\d+\. ', line):
                    doc.add_paragraph(re.sub(r'^\d+\. ', '', line), style='List Number')
                else:
                    doc.add_paragraph(line)
            doc.save(file_path)
            self.log_message(f"已自動儲存 DOC: {file_path}")
        except Exception as e:
            self.log_message(f"自動儲存 DOC 失敗: {str(e)}")
    
    def save_as_html(self):
        """儲存為 HTML"""
        content = self.output_text.toPlainText()
        if not content:
            QMessageBox.warning(self, "警告", "沒有內容可儲存")
            return
        
        # 生成預設檔名
        default_filename = self._get_default_filename(".html")
        
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "儲存 HTML 檔案",
            default_filename,
            "HTML 檔案 (*.html);;所有檔案 (*.*)"
        )
        
        if file_path:
            try:
                import markdown
                
                # 轉換 Markdown 為 HTML
                html_content = markdown.markdown(content, extensions=['extra', 'codehilite'])
                
                # 添加 HTML 模板
                full_html = f"""<!DOCTYPE html>
<html lang="zh-TW">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>學習講義</title>
    <style>
        body {{
            font-family: "Microsoft YaHei", "微軟雅黑", Arial, sans-serif;
            max-width: 800px;
            margin: 0 auto;
            padding: 20px;
            line-height: 1.6;
        }}
        h1, h2, h3 {{
            color: #333;
            margin-top: 1.5em;
        }}
        code {{
            background-color: #f4f4f4;
            padding: 2px 4px;
            border-radius: 3px;
        }}
        pre {{
            background-color: #f4f4f4;
            padding: 10px;
            border-radius: 5px;
            overflow-x: auto;
        }}
        img {{
            max-width: 100%;
            height: auto;
        }}
    </style>
</head>
<body>
{html_content}
</body>
</html>"""
                
                with open(file_path, 'w', encoding='utf-8') as f:
                    f.write(full_html)
                QMessageBox.information(self, "成功", "檔案已儲存")
            except ImportError:
                QMessageBox.critical(
                    self,
                    "錯誤",
                    "需要安裝 markdown 套件\n\n"
                    "請執行：pip install markdown"
                )
            except Exception as e:
                QMessageBox.critical(self, "錯誤", f"儲存失敗: {str(e)}")
    
    def _save_as_html_internal(self, content: str, file_path: str):
        """內部 HTML 儲存方法（用於批次處理）"""
        try:
            import markdown
            html_content = markdown.markdown(content, extensions=['extra', 'codehilite'])
            full_html = f"""<!DOCTYPE html>
<html lang="zh-TW">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>學習講義</title>
    <style>
        body {{
            font-family: "Microsoft YaHei", "微軟雅黑", Arial, sans-serif;
            max-width: 800px;
            margin: 0 auto;
            padding: 20px;
            line-height: 1.6;
        }}
        h1, h2, h3 {{
            color: #333;
            margin-top: 1.5em;
        }}
        code {{
            background-color: #f4f4f4;
            padding: 2px 4px;
            border-radius: 3px;
        }}
        pre {{
            background-color: #f4f4f4;
            padding: 10px;
            border-radius: 5px;
            overflow-x: auto;
        }}
        img {{
            max-width: 100%;
            height: auto;
        }}
    </style>
</head>
<body>
{html_content}
</body>
</html>"""
            with open(file_path, 'w', encoding='utf-8') as f:
                f.write(full_html)
            self.log_message(f"已自動儲存 HTML: {file_path}")
        except Exception as e:
            self.log_message(f"自動儲存 HTML 失敗: {str(e)}")
    
    def save_as_pdf(self):
        """儲存為 PDF"""
        content = self.output_text.toPlainText()
        if not content:
            QMessageBox.warning(self, "警告", "沒有內容可儲存")
            return
        
        # 生成預設檔名
        default_filename = self._get_default_filename(".pdf")
        
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "儲存 PDF 檔案",
            default_filename,
            "PDF 檔案 (*.pdf);;所有檔案 (*.*)"
        )
        
        if file_path:
            try:
                import markdown
                from weasyprint import HTML, CSS
                from io import StringIO
                
                # 轉換 Markdown 為 HTML
                html_content = markdown.markdown(content, extensions=['extra', 'codehilite'])
                
                # 添加 HTML 模板
                full_html = f"""<!DOCTYPE html>
<html lang="zh-TW">
<head>
    <meta charset="UTF-8">
    <style>
        @page {{
            size: A4;
            margin: 2cm;
        }}
        body {{
            font-family: "Microsoft YaHei", "微軟雅黑", Arial, sans-serif;
            line-height: 1.6;
        }}
        h1, h2, h3 {{
            color: #333;
            margin-top: 1.5em;
        }}
        code {{
            background-color: #f4f4f4;
            padding: 2px 4px;
        }}
        pre {{
            background-color: #f4f4f4;
            padding: 10px;
            page-break-inside: avoid;
        }}
        img {{
            max-width: 100%;
            height: auto;
        }}
    </style>
</head>
<body>
{html_content}
</body>
</html>"""
                
                HTML(string=full_html).write_pdf(file_path)
                QMessageBox.information(self, "成功", "PDF 檔案已儲存")
            except ImportError as e:
                QMessageBox.critical(
                    self,
                    "錯誤",
                    f"需要安裝以下套件：\n\n"
                    f"pip install markdown weasyprint\n\n"
                    f"詳細錯誤：{str(e)}"
                )
            except Exception as e:
                QMessageBox.critical(self, "錯誤", f"儲存失敗: {str(e)}")
    
    def _save_as_pdf_internal(self, content: str, file_path: str):
        """內部 PDF 儲存方法（用於批次處理）"""
        try:
            import markdown
            from weasyprint import HTML
            html_content = markdown.markdown(content, extensions=['extra', 'codehilite'])
            full_html = f"""<!DOCTYPE html>
<html lang="zh-TW">
<head>
    <meta charset="UTF-8">
    <style>
        @page {{
            size: A4;
            margin: 2cm;
        }}
        body {{
            font-family: "Microsoft YaHei", "微軟雅黑", Arial, sans-serif;
            line-height: 1.6;
        }}
        h1, h2, h3 {{
            color: #333;
            margin-top: 1.5em;
        }}
        code {{
            background-color: #f4f4f4;
            padding: 2px 4px;
        }}
        pre {{
            background-color: #f4f4f4;
            padding: 10px;
            page-break-inside: avoid;
        }}
        img {{
            max-width: 100%;
            height: auto;
        }}
    </style>
</head>
<body>
{html_content}
</body>
</html>"""
            HTML(string=full_html).write_pdf(file_path)
            self.log_message(f"已自動儲存 PDF: {file_path}")
        except Exception as e:
            self.log_message(f"自動儲存 PDF 失敗: {str(e)}")


def main():
    """主函數"""
    app = QApplication(sys.argv)
    
    # 設定應用程式樣式
    app.setStyle('Fusion')
    
    window = MainWindow()
    window.show()
    
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

