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
    QCheckBox, QListWidget, QListWidgetItem, QStackedWidget, QSpinBox,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
    QSizePolicy, QScrollArea
)
from PySide6.QtCore import Qt, Signal, QThread, QSettings, QTimer, QMimeData
from PySide6.QtGui import QFont, QClipboard

from logic.video_handler import VideoHandler
from logic.stt_handler import STTHandler
from logic.llm_handler import LLMHandler
from logic.processing_thread import ProcessingThread
from logic.prompts import DEFAULT_SYSTEM_PROMPT
from utils import (
    validate_youtube_url, get_file_size_mb, parse_srt_content,
    check_ffmpeg_available, format_duration, sanitize_filename,
    ensure_directory
)


class MainWindow(QMainWindow):
    """主視窗類別"""
    
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Video2Handout - 影音轉講義助手")
        self.setGeometry(100, 100, 1800, 1100)  # 增大視窗以容納左右佈局
        
        # 初始化處理器
        self.video_handler = VideoHandler()
        self.stt_handler = None
        self.llm_handler = None
        self.processing_thread = None
        self.current_source_path = None  # 追蹤當前處理的檔案路徑
        
        # YouTube 批次列表數據
        self.youtube_batch_data = []  # 儲存 {url, title, status} 的列表
        
        # 剪貼簿監視
        self.clipboard = QApplication.clipboard()
        self.clipboard_timer = QTimer()
        self.clipboard_timer.timeout.connect(self.check_clipboard)
        self.last_clipboard_text = ""
        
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
        left_layout.setSpacing(8)  # 減少組件間距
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
        
        # 輸入區域
        youtube_input_group = QGroupBox("網址輸入")
        youtube_input_layout = QVBoxLayout()
        
        # 網址輸入框和按鈕
        input_row = QHBoxLayout()
        self.youtube_input = QLineEdit()
        self.youtube_input.setPlaceholderText("請輸入或貼上 YouTube 影片網址 (支援播放清單)...")
        self.youtube_input.returnPressed.connect(self.add_youtube_to_batch)  # 按 Enter 加入
        input_row.addWidget(self.youtube_input)
        
        self.add_youtube_batch_btn = QPushButton("加入")
        self.add_youtube_batch_btn.clicked.connect(self.add_youtube_to_batch)
        input_row.addWidget(self.add_youtube_batch_btn)
        youtube_input_layout.addLayout(input_row)
        
        # 剪貼簿監視選項
        clipboard_row = QHBoxLayout()
        self.clipboard_monitor_checkbox = QCheckBox("自動監視剪貼簿")
        self.clipboard_monitor_checkbox.setToolTip("當剪貼簿中有 YouTube 網址時自動加入批次列表")
        self.clipboard_monitor_checkbox.toggled.connect(self.toggle_clipboard_monitor)
        clipboard_row.addWidget(self.clipboard_monitor_checkbox)
        clipboard_row.addStretch()
        self.paste_from_clipboard_btn = QPushButton("從剪貼簿貼上")
        self.paste_from_clipboard_btn.clicked.connect(self.paste_from_clipboard)
        clipboard_row.addWidget(self.paste_from_clipboard_btn)
        youtube_input_layout.addLayout(clipboard_row)
        
        youtube_input_group.setLayout(youtube_input_layout)
        youtube_layout.addWidget(youtube_input_group)
        
        # 批次列表區域
        batch_group = QGroupBox("批次列表")
        batch_layout = QVBoxLayout()
        
        # 篩選和操作按鈕
        batch_controls = QHBoxLayout()
        self.youtube_filter_input = QLineEdit()
        self.youtube_filter_input.setPlaceholderText("搜尋影片標題或網址...")
        self.youtube_filter_input.textChanged.connect(self.filter_youtube_list)
        batch_controls.addWidget(QLabel("篩選："))
        batch_controls.addWidget(self.youtube_filter_input)
        batch_controls.addStretch()
        self.refresh_titles_btn = QPushButton("重新載入標題")
        self.refresh_titles_btn.clicked.connect(self.refresh_youtube_titles)
        batch_controls.addWidget(self.refresh_titles_btn)
        batch_layout.addLayout(batch_controls)
        
        # 使用表格顯示批次列表（顯示標題和網址）
        self.youtube_batch_table = QTableWidget()
        self.youtube_batch_table.setColumnCount(3)
        self.youtube_batch_table.setHorizontalHeaderLabels(["標題", "網址", "操作"])
        self.youtube_batch_table.horizontalHeader().setStretchLastSection(False)
        self.youtube_batch_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)  # 標題列自動拉伸
        self.youtube_batch_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)  # 網址列自動拉伸
        self.youtube_batch_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Fixed)  # 操作列固定寬度
        self.youtube_batch_table.setColumnWidth(2, 100)
        self.youtube_batch_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.youtube_batch_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        # 增大表格高度，使用最小高度而不是最大高度，讓它可以擴展
        self.youtube_batch_table.setMinimumHeight(450)
        self.youtube_batch_table.setMaximumHeight(800)  # 設置最大高度，但允許更大
        # 設置表格字體大小
        table_font = QFont()
        table_font.setPointSize(10)
        self.youtube_batch_table.setFont(table_font)
        # 設置行高，讓內容更易讀
        self.youtube_batch_table.verticalHeader().setDefaultSectionSize(35)
        # 設置表頭字體
        header_font = QFont()
        header_font.setPointSize(11)
        header_font.setBold(True)
        self.youtube_batch_table.horizontalHeader().setFont(header_font)
        batch_layout.addWidget(self.youtube_batch_table)
        
        # 批次列表操作按鈕
        batch_buttons = QHBoxLayout()
        self.remove_selected_youtube_btn = QPushButton("移除選中")
        self.remove_selected_youtube_btn.clicked.connect(self.remove_selected_youtube)
        batch_buttons.addWidget(self.remove_selected_youtube_btn)
        self.clear_youtube_batch_btn = QPushButton("清空列表")
        self.clear_youtube_batch_btn.clicked.connect(self.clear_youtube_batch)
        batch_buttons.addWidget(self.clear_youtube_batch_btn)
        batch_buttons.addStretch()
        self.youtube_count_label = QLabel("共 0 個影片")
        batch_buttons.addWidget(self.youtube_count_label)
        batch_layout.addLayout(batch_buttons)
        
        batch_group.setLayout(batch_layout)
        youtube_layout.addWidget(batch_group)
        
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
        self.batch_list.setMinimumHeight(150)
        self.batch_list.setMaximumHeight(300)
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
        
        # 設定區域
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
        
        # 批次儲存設定
        self.auto_save_batch_checkbox = QCheckBox("批次處理自動儲存 (預設開啟)")
        self.auto_save_batch_checkbox.setChecked(True)
        self.auto_save_batch_checkbox.setVisible(False) # 隱藏但保留邏輯
        advanced_layout.addRow("自動儲存：", self.auto_save_batch_checkbox)
        
        # 逐字稿儲存選項
        self.save_transcript_batch_checkbox = QCheckBox("批次處理同時儲存逐字稿 (.txt)")
        self.save_transcript_batch_checkbox.setChecked(True)
        advanced_layout.addRow("儲存逐字稿：", self.save_transcript_batch_checkbox)
        
        # 批次處理儲存格式選擇
        self.batch_save_format_combo = QComboBox()
        self.batch_save_format_combo.addItems(["Markdown (.md)", "DOC (.docx)", "PDF (.pdf)", "HTML (.html)"])
        self.batch_save_format_combo.setCurrentText("Markdown (.md)")
        advanced_layout.addRow("儲存格式：", self.batch_save_format_combo)

        # 影片/音訊下載目錄 (新增) - 簡化顯示
        self.download_dir_input = QLineEdit()
        self.download_dir_input.setPlaceholderText("留空則下載到系統暫存區...")
        download_dir_layout = QHBoxLayout()
        download_dir_layout.setContentsMargins(0, 0, 0, 0)
        download_dir_layout.addWidget(self.download_dir_input)
        self.browse_download_dir_button = QPushButton("瀏覽...")
        self.browse_download_dir_button.clicked.connect(self.browse_download_directory)
        download_dir_layout.addWidget(self.browse_download_dir_button)
        download_dir_widget = QWidget()
        download_dir_widget.setLayout(download_dir_layout)
        advanced_layout.addRow("下載目錄：", download_dir_widget)
        
        self.auto_save_dir_input = QLineEdit()
        self.auto_save_dir_input.setPlaceholderText("選擇自動儲存目錄...")
        auto_save_layout = QHBoxLayout()
        auto_save_layout.setContentsMargins(0, 0, 0, 0)
        auto_save_layout.addWidget(self.auto_save_dir_input)
        self.browse_save_dir_button = QPushButton("瀏覽...")
        self.browse_save_dir_button.clicked.connect(self.browse_save_directory)
        auto_save_layout.addWidget(self.browse_save_dir_button)
        auto_save_widget = QWidget()
        auto_save_widget.setLayout(auto_save_layout)
        advanced_layout.addRow("儲存目錄：", auto_save_widget)

        # 中斷點續傳
        self.resume_mode_checkbox = QCheckBox("啟用中斷點續傳")
        self.resume_mode_checkbox.setChecked(True)
        self.resume_mode_checkbox.setToolTip("如果逐字稿已存在，則跳過轉錄步驟")
        advanced_layout.addRow("續傳功能：", self.resume_mode_checkbox)
        
        # 提示詞修改 - 使用可折疊的子組
        prompt_group = QGroupBox("自訂提示詞（可選）")
        prompt_group.setCheckable(True)
        prompt_group.setChecked(False)  # 預設折疊
        prompt_layout = QVBoxLayout()
        self.custom_prompt_text = QTextEdit()
        self.custom_prompt_text.setPlainText(DEFAULT_SYSTEM_PROMPT)  # 顯示預設提示詞
        self.custom_prompt_text.setPlaceholderText("留空則使用預設提示詞")
        self.custom_prompt_text.setMinimumHeight(100)
        self.custom_prompt_text.setMaximumHeight(150)
        prompt_layout.addWidget(self.custom_prompt_text)
        prompt_group.setLayout(prompt_layout)
        advanced_layout.addRow("", prompt_group)
        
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

        # 取消按鈕
        self.cancel_button = QPushButton("取消處理")
        self.cancel_button.clicked.connect(self.cancel_processing)
        self.cancel_button.setEnabled(False)
        self.cancel_button.setStyleSheet("""
            QPushButton {
                background-color: #f44336;
                color: white;
                font-size: 14px;
                font-weight: bold;
                padding: 10px;
                border-radius: 5px;
            }
            QPushButton:hover {
                background-color: #d32f2f;
            }
            QPushButton:disabled {
                background-color: #cccccc;
            }
        """)
        left_layout.addWidget(self.cancel_button)
        
        # 狀態標籤（替代進度條）
        self.status_label = QLabel("就緒")
        self.status_label.setStyleSheet("color: #666; padding: 5px;")
        left_layout.addWidget(self.status_label)

        # 進度條
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        left_layout.addWidget(self.progress_bar)
        
        # 設置左側面板寬度（增大以容納更大的批次列表）
        left_panel.setMinimumWidth(750)
        left_panel.setMaximumWidth(900)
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
        
        right_layout.addLayout(output_buttons_layout)
        
        # 輸出內容
        self.output_text = QTextEdit()
        self.output_text.setReadOnly(True)
        right_layout.addWidget(self.output_text)
        
        # 逐字稿預覽（可摺疊或分頁）
        output_tabs = QTabWidget()
        
        # 講義預覽
        handout_tab = QWidget()
        handout_layout = QVBoxLayout()
        handout_layout.addWidget(self.output_text)
        handout_tab.setLayout(handout_layout)
        output_tabs.addTab(handout_tab, "講義內容")
        
        # 逐字稿預覽
        transcript_tab = QWidget()
        transcript_layout = QVBoxLayout()
        self.transcript_text = QTextEdit()
        self.transcript_text.setReadOnly(True)
        transcript_layout.addWidget(self.transcript_text)
        
        # 逐字稿匯出按鈕
        transcript_buttons_layout = QHBoxLayout()
        self.export_transcript_btn = QPushButton("匯出為 TXT")
        self.export_transcript_btn.clicked.connect(self.save_transcript_as_txt)
        self.export_transcript_btn.setEnabled(False)
        transcript_buttons_layout.addStretch()
        transcript_buttons_layout.addWidget(self.export_transcript_btn)
        transcript_layout.addLayout(transcript_buttons_layout)
        
        transcript_tab.setLayout(transcript_layout)
        output_tabs.addTab(transcript_tab, "原始逐字稿")
        
        # 截圖預覽
        screenshot_tab = QWidget()
        screenshot_layout = QVBoxLayout()
        self.screenshot_list = QListWidget()
        screenshot_layout.addWidget(self.screenshot_list)
        screenshot_tab.setLayout(screenshot_layout)
        output_tabs.addTab(screenshot_tab, "截圖列表")
        
        right_layout.addWidget(output_tabs)
        
        # 系統訊息輸出區域（放在右側下方）
        log_group = QGroupBox("系統訊息")
        log_layout = QVBoxLayout()
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setMinimumHeight(150)
        self.log_text.setMaximumHeight(300)
        # 設置日誌區域的大小策略，優先保持可見
        self.log_text.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        log_layout.addWidget(self.log_text)
        log_group.setLayout(log_layout)
        # 日誌區域始終可見
        log_group.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.MinimumExpanding)
        right_layout.addWidget(log_group)
        
        main_layout.addWidget(right_panel)

    def load_settings(self):
        """載入儲存的設定"""
        # 載入 API 金鑰
        self.gemini_key_input.setText(self.settings.value("gemini_api_key", ""))
        self.claude_key_input.setText(self.settings.value("claude_api_key", ""))
        self.openai_key_input.setText(self.settings.value("openai_api_key", ""))
        self.local_api_base_input.setText(self.settings.value("local_api_base", "http://localhost:11434/v1"))
        
        # 載入選擇的模型
        self.llm_provider_combo.setCurrentText(self.settings.value("llm_provider", "Gemini"))
        self.stt_method_combo.setCurrentText(self.settings.value("stt_method", "本地模型辨識 (Local Whisper)"))
        
        # 載入其他設定
        self.enable_screenshots_checkbox.setChecked(self.settings.value("enable_screenshots", False, type=bool))
        self.screenshot_interval_spin.setValue(self.settings.value("screenshot_interval", 60, type=int))
        self.screenshot_save_dir_input.setText(self.settings.value("screenshot_save_dir", ""))
        self.auto_save_dir_input.setText(self.settings.value("auto_save_dir", ""))
        self.download_dir_input.setText(self.settings.value("download_dir", ""))
        self.batch_save_format_combo.setCurrentText(self.settings.value("batch_save_format", "DOC (.docx)"))
        self.save_transcript_batch_checkbox.setChecked(self.settings.value("save_transcript_batch", True, type=bool))
        self.resume_mode_checkbox.setChecked(self.settings.value("resume_mode", True, type=bool))
        
        # 載入 Whisper 設定
        self.whisper_model_combo.setCurrentText(self.settings.value("whisper_model", "base"))
        self.whisper_device_combo.setCurrentText(self.settings.value("whisper_device", "自動偵測"))
        self.whisper_language_combo.setCurrentText(self.settings.value("whisper_language", "繁體中文 + 英文 (zh,en)"))

    def save_settings(self):
        """儲存設定"""
        self.settings.setValue("gemini_api_key", self.gemini_key_input.text())
        self.settings.setValue("claude_api_key", self.claude_key_input.text())
        self.settings.setValue("openai_api_key", self.openai_key_input.text())
        self.settings.setValue("local_api_base", self.local_api_base_input.text())
        
        self.settings.setValue("llm_provider", self.llm_provider_combo.currentText())
        self.settings.setValue("stt_method", self.stt_method_combo.currentText())
        
        self.settings.setValue("enable_screenshots", self.enable_screenshots_checkbox.isChecked())
        self.settings.setValue("screenshot_interval", self.screenshot_interval_spin.value())
        self.settings.setValue("screenshot_save_dir", self.screenshot_save_dir_input.text())
        self.settings.setValue("screenshot_save_dir", self.screenshot_save_dir_input.text())
        self.settings.setValue("auto_save_dir", self.auto_save_dir_input.text())
        self.settings.setValue("download_dir", self.download_dir_input.text())
        self.settings.setValue("batch_save_format", self.batch_save_format_combo.currentText())
        self.settings.setValue("save_transcript_batch", self.save_transcript_batch_checkbox.isChecked())
        self.settings.setValue("resume_mode", self.resume_mode_checkbox.isChecked())
        
        self.settings.setValue("whisper_model", self.whisper_model_combo.currentText())
        self.settings.setValue("whisper_device", self.whisper_device_combo.currentText())
        self.settings.setValue("whisper_language", self.whisper_language_combo.currentText())

    def check_dependencies(self):
        """檢查依賴項"""
        # 檢查 FFmpeg
        from utils import check_ffmpeg_available, check_ffprobe_available
        
        ffmpeg_ok, ffmpeg_err = check_ffmpeg_available()
        if not ffmpeg_ok:
            QMessageBox.warning(
                self, 
                "缺少 FFmpeg", 
                "未檢測到 FFmpeg。請安裝 FFmpeg 並將其加入系統 PATH，否則無法處理音訊和影片。\n\n"
                "Windows 用戶請下載 FFmpeg 並設定環境變數。"
            )
            self.log_message("警告: 未檢測到 FFmpeg")
            
        ffprobe_ok, ffprobe_err = check_ffprobe_available()
        if not ffprobe_ok:
            QMessageBox.warning(
                self, 
                "缺少 FFprobe", 
                "未檢測到 FFprobe（通常隨 FFmpeg 一起提供）。\n"
                "這會導致影片截圖功能無法正常運作。\n"
                "請確保 ffprobe.exe 也在您的系統 PATH 中。"
            )
            self.log_message("警告: 未檢測到 FFprobe，截圖功能將失效")

    def on_llm_provider_changed(self, text):
        """當 LLM 提供者改變時"""
        # 切換 API 金鑰輸入框
        if text == "Gemini":
            self.api_key_stack.setCurrentIndex(0)
            self.update_llm_models("Gemini")
        elif text == "Claude":
            self.api_key_stack.setCurrentIndex(1)
            self.update_llm_models("Claude")
        elif text == "本地 LLM":
            self.api_key_stack.setCurrentIndex(2)
            self.update_llm_models("Local")
            
    def update_llm_models(self, provider):
        """更新模型列表"""
        self.llm_model_combo.clear()
        if provider == "Gemini":
            self.llm_model_combo.addItems([
                "gemini-3-pro-preview",
                "gemini-3-flash-preview",
                "gemini-2.5-pro",
                "gemini-2.5-flash",
                "gemini-2.5-flash-lite",
                "gemini-2.0-flash-thinking-exp-1219",
                "gemini-2.0-pro-exp-02-05",
                "gemini-2.0-flash-exp",
                "gemini-1.5-pro",
                "gemini-1.5-flash"
            ])
        elif provider == "Claude":
            self.llm_model_combo.addItems([
                "claude-3-7-sonnet-20250219",
                "claude-3-5-sonnet-20241022",
                "claude-3-opus-20240229",
                "claude-3-haiku-20240307"
            ])
        elif provider == "Local":
            # 預設列表，實際會嘗試從 API 獲取
            self.llm_model_combo.addItems(["llama2", "mistral", "gemma"])
            # 嘗試自動偵測
            self.detect_ollama_models()

    def on_local_api_changed(self, text):
        """當本地 API 位址改變時"""
        # 可以添加即時驗證邏輯
        pass

    def detect_ollama_models(self):
        """偵測 Ollama 模型"""
        api_base = self.local_api_base_input.text()
        try:
            import requests
            # 嘗試 Ollama API
            tags_url = f"{api_base.replace('/v1', '')}/api/tags"
            response = requests.get(tags_url, timeout=2)
            if response.status_code == 200:
                models = [model['name'] for model in response.json().get('models', [])]
                if models:
                    self.llm_model_combo.clear()
                    self.llm_model_combo.addItems(models)
                    self.log_message(f"已偵測到 {len(models)} 個本地模型")
                    return
            
            # 嘗試 OpenAI 相容格式
            models_url = f"{api_base}/models"
            response = requests.get(models_url, timeout=2)
            if response.status_code == 200:
                data = response.json()
                models = [model['id'] for model in data.get('data', [])]
                if models:
                    self.llm_model_combo.clear()
                    self.llm_model_combo.addItems(models)
                    self.log_message(f"已偵測到 {len(models)} 個本地模型")
                    return
            
            self.log_message("未能自動偵測到模型，請確認服務已啟動")
            
        except Exception as e:
            self.log_message(f"偵測模型失敗: {str(e)}")

    def on_stt_method_changed(self, text):
        """當 STT 方式改變時"""
        if text == "本地模型辨識 (Local Whisper)":
            self.whisper_model_widget.setVisible(True)
            self.openai_key_widget.setVisible(False)
        elif text == "雲端 API 轉錄 (OpenAI)":
            self.whisper_model_widget.setVisible(False)
            self.openai_key_widget.setVisible(True)
        else:  # Gemini 原生多模態
            self.whisper_model_widget.setVisible(False)
            self.openai_key_widget.setVisible(False)

    def browse_local_file(self):
        """瀏覽本地檔案"""
        file_path, _ = QFileDialog.getOpenFileName(
            self, "選擇影片或音訊檔案", "", 
            "影音檔案 (*.mp4 *.mp3 *.wav *.m4a *.mkv *.flv *.webm);;所有檔案 (*.*)"
        )
        if file_path:
            self.local_file_input.setText(file_path)

    def browse_batch_files(self):
        """批次選擇檔案"""
        file_paths, _ = QFileDialog.getOpenFileNames(
            self, "選擇多個檔案", "", 
            "影音檔案 (*.mp4 *.mp3 *.wav *.m4a *.mkv *.flv *.webm);;所有檔案 (*.*)"
        )
        if file_paths:
            for path in file_paths:
                # 檢查是否已在列表中
                items = [self.batch_list.item(i).text() for i in range(self.batch_list.count())]
                if path not in items:
                    self.batch_list.addItem(path)
            
            # 如果只有一個檔案且輸入框為空，也填入輸入框
            if len(file_paths) == 1 and not self.local_file_input.text():
                self.local_file_input.setText(file_paths[0])

    def clear_batch_list(self):
        """清空批次列表"""
        self.batch_list.clear()

    def browse_screenshot_directory(self):
        """瀏覽截圖儲存目錄"""
        dir_path = QFileDialog.getExistingDirectory(self, "選擇截圖儲存目錄")
        if dir_path:
            self.screenshot_save_dir_input.setText(dir_path)

    def browse_save_directory(self):
        """瀏覽自動儲存目錄"""
        dir_path = QFileDialog.getExistingDirectory(self, "選擇自動儲存目錄")
        if dir_path:
            self.auto_save_dir_input.setText(dir_path)

    def browse_download_directory(self):
        """瀏覽下載目錄"""
        dir_path = QFileDialog.getExistingDirectory(self, "選擇影片/音訊下載目錄")
        if dir_path:
            self.download_dir_input.setText(dir_path)

    def add_youtube_to_batch(self, url: Optional[str] = None):
        """將 YouTube URL 加入批次列表 (支援播放清單擴展)"""
        if url is None:
            url = self.youtube_input.text().strip()
        
        if not url:
            return
        
        # 驗證 URL
        if not validate_youtube_url(url):
            QMessageBox.warning(self, "無效的網址", "請輸入有效的 YouTube 網址")
            return
        
        # 檢查是否已存在
        existing_urls = [item['url'] for item in self.youtube_batch_data]
        if url in existing_urls:
            QMessageBox.information(self, "提示", "該網址已在批次列表中")
            return
            
        # 檢查是否為播放清單 (list=)
        if "list=" in url:
            self.log_message(f"正在解析播放清單: {url} ...")
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                from utils import get_playlist_urls
                urls = get_playlist_urls(url)
                if urls:
                    count = 0
                    for video_url in urls:
                        if video_url not in existing_urls:
                            self._add_youtube_item(video_url, title="載入中...", status="pending")
                            count += 1
                    self.log_message(f"已從播放清單加入 {count} 個影片，正在載入標題...")
                    self.youtube_input.clear()
                    # 異步載入所有標題
                    self.refresh_youtube_titles()
                else:
                    self.log_message("無法從播放清單獲取影片，或清單為空")
            except Exception as e:
                 self.log_message(f"解析播放清單失敗: {str(e)}")
            finally:
                QApplication.restoreOverrideCursor()
        else:
            # 單個影片
            self._add_youtube_item(url, title="載入中...", status="pending")
            self.youtube_input.clear()
            self.log_message(f"已加入: {url}")
            # 異步載入標題
            self._load_video_title(url)
    
    def _add_youtube_item(self, url: str, title: str = "載入中...", status: str = "pending"):
        """添加 YouTube 項目到批次列表"""
        # 添加到數據列表
        item_data = {'url': url, 'title': title, 'status': status}
        self.youtube_batch_data.append(item_data)
        
        # 添加到表格
        row = self.youtube_batch_table.rowCount()
        self.youtube_batch_table.insertRow(row)
        
        # 標題列
        title_item = QTableWidgetItem(title)
        title_item.setData(Qt.UserRole, url)  # 儲存 URL 以便後續使用
        self.youtube_batch_table.setItem(row, 0, title_item)
        
        # 網址列（顯示縮短版本）
        url_display = url[:60] + "..." if len(url) > 60 else url
        url_item = QTableWidgetItem(url_display)
        url_item.setData(Qt.UserRole, url)  # 儲存完整 URL
        url_item.setToolTip(url)  # 滑鼠懸停顯示完整 URL
        self.youtube_batch_table.setItem(row, 1, url_item)
        
        # 操作列（刪除按鈕）
        remove_btn = QPushButton("刪除")
        remove_btn.clicked.connect(lambda checked, r=row: self._remove_youtube_row(r))
        self.youtube_batch_table.setCellWidget(row, 2, remove_btn)
        
        # 更新計數
        self._update_youtube_count()
    
    def _remove_youtube_row(self, row: int):
        """移除指定行的 YouTube 項目"""
        if row < 0 or row >= len(self.youtube_batch_data):
            return
        
        url = self.youtube_batch_data[row]['url']
        self.youtube_batch_table.removeRow(row)
        self.youtube_batch_data.pop(row)
        self._update_youtube_count()
        self.log_message(f"已移除: {url}")
    
    def _update_youtube_count(self):
        """更新 YouTube 批次列表計數"""
        count = len(self.youtube_batch_data)
        self.youtube_count_label.setText(f"共 {count} 個影片")
    
    def _load_video_title(self, url: str):
        """異步載入視頻標題"""
        def load_title():
            try:
                video_info = self.video_handler.get_video_info(url, is_youtube=True)
                if video_info and video_info.get('title'):
                    title = video_info['title']
                    # 更新對應行的標題
                    for i, item in enumerate(self.youtube_batch_data):
                        if item['url'] == url:
                            self.youtube_batch_data[i]['title'] = title
                            self.youtube_batch_data[i]['status'] = 'ready'
                            # 更新表格顯示
                            title_item = self.youtube_batch_table.item(i, 0)
                            if title_item:
                                title_item.setText(title)
                            break
            except Exception as e:
                self.log_message(f"載入標題失敗 ({url}): {str(e)}")
                # 如果失敗，使用 URL 作為標題
                for i, item in enumerate(self.youtube_batch_data):
                    if item['url'] == url:
                        from logic.video_handler import extract_youtube_id
                        v_id = extract_youtube_id(url)
                        self.youtube_batch_data[i]['title'] = f"無法載入標題 ({v_id})"
                        self.youtube_batch_data[i]['status'] = 'error'
                        title_item = self.youtube_batch_table.item(i, 0)
                        if title_item:
                            title_item.setText(self.youtube_batch_data[i]['title'])
                        break
        
        # 在背景執行（使用 QTimer 延遲執行，避免阻塞 UI）
        QTimer.singleShot(100, load_title)
    
    def refresh_youtube_titles(self):
        """重新載入所有 YouTube 視頻標題"""
        self.log_message("正在重新載入所有視頻標題...")
        for item in self.youtube_batch_data:
            if item['status'] != 'ready':
                self._load_video_title(item['url'])
    
    def filter_youtube_list(self, filter_text: str):
        """篩選 YouTube 批次列表"""
        filter_text = filter_text.lower()
        for row in range(self.youtube_batch_table.rowCount()):
            title_item = self.youtube_batch_table.item(row, 0)
            url_item = self.youtube_batch_table.item(row, 1)
            
            if title_item and url_item:
                title = title_item.text().lower()
                url = url_item.data(Qt.UserRole) or ""
                url_lower = url.lower()
                
                # 如果標題或網址包含篩選文字，顯示該行
                if filter_text in title or filter_text in url_lower:
                    self.youtube_batch_table.setRowHidden(row, False)
                else:
                    self.youtube_batch_table.setRowHidden(row, True)
    
    def remove_selected_youtube(self):
        """移除選中的 YouTube 項目"""
        selected_rows = set()
        for item in self.youtube_batch_table.selectedItems():
            selected_rows.add(item.row())
        
        if not selected_rows:
            QMessageBox.information(self, "提示", "請先選擇要移除的項目")
            return
        
        # 從後往前刪除，避免索引問題
        for row in sorted(selected_rows, reverse=True):
            self._remove_youtube_row(row)
    
    def clear_youtube_batch(self):
        """清空 YouTube 批次列表"""
        if len(self.youtube_batch_data) == 0:
            return
        
        reply = QMessageBox.question(
            self, "確認", 
            f"確定要清空批次列表嗎？共 {len(self.youtube_batch_data)} 個項目",
            QMessageBox.Yes | QMessageBox.No
        )
        
        if reply == QMessageBox.Yes:
            self.youtube_batch_table.setRowCount(0)
            self.youtube_batch_data.clear()
            self._update_youtube_count()
            self.log_message("已清空 YouTube 批次列表")
    
    def paste_from_clipboard(self):
        """從剪貼簿貼上並加入批次列表"""
        clipboard_text = self.clipboard.text().strip()
        if clipboard_text:
            # 檢查是否為 YouTube URL
            if validate_youtube_url(clipboard_text):
                self.youtube_input.setText(clipboard_text)
                self.add_youtube_to_batch()
            else:
                QMessageBox.warning(self, "提示", "剪貼簿中的內容不是有效的 YouTube 網址")
        else:
            QMessageBox.information(self, "提示", "剪貼簿為空")
    
    def toggle_clipboard_monitor(self, enabled: bool):
        """開啟/關閉剪貼簿監視"""
        if enabled:
            self.clipboard_timer.start(1000)  # 每秒檢查一次
            self.log_message("已啟用剪貼簿監視")
        else:
            self.clipboard_timer.stop()
            self.log_message("已停用剪貼簿監視")
    
    def check_clipboard(self):
        """檢查剪貼簿是否有新的 YouTube URL"""
        clipboard_text = self.clipboard.text().strip()
        
        # 檢查是否為新的 YouTube URL
        if (clipboard_text and 
            clipboard_text != self.last_clipboard_text and
            validate_youtube_url(clipboard_text)):
            
            # 檢查是否已在列表中
            existing_urls = [item['url'] for item in self.youtube_batch_data]
            if clipboard_text not in existing_urls:
                self.log_message(f"從剪貼簿自動加入: {clipboard_text}")
                self._add_youtube_item(clipboard_text, title="載入中...", status="pending")
                self._load_video_title(clipboard_text)
        
        self.last_clipboard_text = clipboard_text


    def log_message(self, message):
        """記錄訊息到日誌視窗"""
        self.log_text.append(message)
        # 滾動到底部
        scrollbar = self.log_text.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def update_status(self, status):
        """更新狀態標籤"""
        self.status_label.setText(status)

    def update_progress(self, value):
        """更新進度條"""
        self.progress_bar.setValue(value)

    def start_processing(self):
        """開始處理流程"""
        # 1. 驗證輸入
        input_sources = []
        is_youtube = False
        
        current_tab_index = self.input_tabs.currentIndex()
        if current_tab_index == 0:  # YouTube
            # 優先檢查 YouTube 批次列表（新表格）
            if len(self.youtube_batch_data) > 0:
                # 從表格數據中獲取所有 URL（只包含未隱藏的行）
                valid_urls = []
                for row in range(self.youtube_batch_table.rowCount()):
                    if not self.youtube_batch_table.isRowHidden(row):
                        if row < len(self.youtube_batch_data):
                            url = self.youtube_batch_data[row]['url']
                            if validate_youtube_url(url):
                                valid_urls.append(url)
                
                if not valid_urls:
                    QMessageBox.warning(self, "輸入錯誤", "批次列表中沒有有效的 YouTube 網址（可能被篩選隱藏）")
                    return
                
                # 確保所有標題都已載入（如果還在載入中，觸發載入）
                for url in valid_urls:
                    for item in self.youtube_batch_data:
                        if item['url'] == url and (item.get('title') == "載入中..." or not item.get('title')):
                            # 觸發標題載入
                            self._load_video_title(url)
                
                input_sources = valid_urls
            # 後備：檢查舊的批次列表（本地檔案標籤頁的批次列表）
            elif self.batch_list.count() > 0:
                batch_urls = [self.batch_list.item(i).text() for i in range(self.batch_list.count())]
                valid_urls = []
                for url in batch_urls:
                    if validate_youtube_url(url):
                        valid_urls.append(url)
                    else:
                        self.log_message(f"警告: 無效的 YouTube 網址已跳過: {url}")
                if not valid_urls:
                    QMessageBox.warning(self, "輸入錯誤", "批次列表中沒有有效的 YouTube 網址")
                    return
                input_sources = valid_urls
            else:
                url = self.youtube_input.text().strip()
                if not url:
                    QMessageBox.warning(self, "輸入錯誤", "請輸入 YouTube 網址或加入批次列表")
                    return
                if not validate_youtube_url(url):
                    QMessageBox.warning(self, "輸入錯誤", "無效的 YouTube 網址")
                    return
                input_sources = [url]
            is_youtube = True
        else:  # 本地檔案
            # 優先檢查批次列表
            if self.batch_list.count() > 0:
                input_sources = [self.batch_list.item(i).text() for i in range(self.batch_list.count())]
            else:
                file_path = self.local_file_input.text().strip()
                if not file_path:
                    QMessageBox.warning(self, "輸入錯誤", "請選擇本地檔案或加入批次列表")
                    return
                if not os.path.exists(file_path):
                    QMessageBox.warning(self, "輸入錯誤", "檔案不存在")
                    return
                input_sources = [file_path]
                self.current_source_path = file_path # 追蹤當前檔案
        
        # 2. 驗證設定
        llm_provider = self.llm_provider_combo.currentText()
        llm_model = self.llm_model_combo.currentText()
        stt_method = self.stt_method_combo.currentText()
        
        # 驗證 API 金鑰
        if llm_provider == "Gemini" and not self.gemini_key_input.text().strip():
            QMessageBox.warning(self, "設定錯誤", "請輸入 Gemini API 金鑰")
            return
        elif llm_provider == "Claude" and not self.claude_key_input.text().strip():
            QMessageBox.warning(self, "設定錯誤", "請輸入 Claude API 金鑰")
            return
        
        if stt_method == "雲端 API 轉錄 (OpenAI)" and not self.openai_key_input.text().strip():
            QMessageBox.warning(self, "設定錯誤", "請輸入 OpenAI API 金鑰")
            return
            
        # 3. 初始化處理器
        self.save_settings()  # 保存當前設定
        
        # 初始化 LLM Handler
        self.llm_handler = LLMHandler(
            gemini_api_key=self.gemini_key_input.text().strip(),
            claude_api_key=self.claude_key_input.text().strip(),
            local_api_base=self.local_api_base_input.text().strip(),
            local_api_key="ollama"  # 本地通常不需要 key，或由使用者輸入
        )
        
        # 初始化 STT Handler
        self.stt_handler = STTHandler(
            api_key=self.openai_key_input.text().strip()
        )
        
        # 4. 啟動處理執行緒
        self.process_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.save_md_button.setEnabled(False)
        self.save_doc_button.setEnabled(False)
        self.save_pdf_button.setEnabled(False)
        self.output_text.clear()
        self.transcript_text.clear()
        self.screenshot_list.clear()
        self.progress_bar.setValue(0)
        
        # 獲取其他參數
        whisper_lang_map = {
            "自動偵測": None,
            "繁體中文 (zh)": "zh",
            "英文 (en)": "en",
            "繁體中文 + 英文 (zh,en)": "zh"  # Whisper 主要語言設為中文
        }
        
        whisper_device_map = {
            "自動偵測": "cpu",  # 預設，會在執行緒中重新檢測
            "CPU": "cpu",
            "CUDA": "cuda"
        }
        
        # 創建並啟動執行緒
        self.processing_thread = ProcessingThread(
            video_handler=self.video_handler,
            stt_handler=self.stt_handler,
            llm_handler=self.llm_handler,
            input_sources=input_sources,
            is_youtube=is_youtube,
            stt_method=stt_method,
            llm_provider=llm_provider,
            llm_model=llm_model,
            enable_screenshots=self.enable_screenshots_checkbox.isChecked(),
            screenshot_interval=self.screenshot_interval_spin.value(),
            screenshot_save_dir=self.screenshot_save_dir_input.text().strip() or None,
            download_dir=self.download_dir_input.text().strip() or None,
            whisper_model_size=self.whisper_model_combo.currentText(),
            whisper_device=whisper_device_map.get(self.whisper_device_combo.currentText(), "cpu"),
            whisper_language=whisper_lang_map.get(self.whisper_language_combo.currentText()),
            custom_prompt=self.custom_prompt_text.toPlainText(),
            resume_mode=self.resume_mode_checkbox.isChecked()
        )
        
        # 連接信號
        self.processing_thread.log_signal.connect(self.log_message)
        self.processing_thread.status_signal.connect(self.update_status)
        self.processing_thread.progress_signal.connect(self.update_progress)
        self.processing_thread.finished_signal.connect(self.on_processing_finished)
        self.processing_thread.screenshots_signal.connect(self.on_screenshots_ready)
        self.processing_thread.transcript_signal.connect(self.on_transcript_ready)
        self.processing_thread.transcript_chunk_signal.connect(self.on_transcript_chunk)
        self.processing_thread.batch_finished_signal.connect(self.on_batch_item_finished)
        
        self.processing_thread.start()

    def cancel_processing(self):
        """取消處理"""
        if self.processing_thread and self.processing_thread.isRunning():
            self.processing_thread.cancel()
            self.cancel_button.setEnabled(False)
            self.status_label.setText("正在取消...")

    def on_processing_finished(self, result, success):
        """處理完成回調"""
        self.process_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self.progress_bar.setValue(100 if success else 0)
        
        if success:
            self.output_text.setMarkdown(result)
            self.save_md_button.setEnabled(True)
            self.save_doc_button.setEnabled(True)
            self.save_pdf_button.setEnabled(True)
            self.export_transcript_btn.setEnabled(True) # 啟用逐字稿匯出
            self.update_status("處理完成！")
            QMessageBox.information(self, "完成", "講義生成完成！")
        else:
            self.update_status("處理失敗")
            QMessageBox.critical(self, "錯誤", f"處理失敗：{result}")

    def on_screenshots_ready(self, screenshot_paths):
        """截圖完成回調"""
        self.screenshot_list.clear()
        for path in screenshot_paths:
            item = QListWidgetItem(os.path.basename(path))
            item.setData(Qt.UserRole, path)  # 儲存完整路徑
            self.screenshot_list.addItem(item)

    def on_transcript_ready(self, text):
        """逐字稿完成回調"""
        self.transcript_text.setText(text)

    def on_transcript_chunk(self, text):
        """逐字稿片段回調"""
        self.transcript_text.setText(text)
        # 滾動到底部
        scrollbar = self.transcript_text.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def on_batch_item_finished(self, source, result, transcript, success):
        """批次項目完成回調"""
        # 更新當前處理的路徑，使後續手動儲存按鈕預設在此目錄
        self.current_source_path = source
        
        # 批次處理必定自動儲存 (不論 checkbox 狀態)
        if success:
            # 決定儲存目錄
            save_dir = self.auto_save_dir_input.text().strip()
            if not save_dir:
                if "http" in source:
                    # 如果是 URL，優先使用下載目錄，否則用 Downloads
                    save_dir = self.download_dir_input.text().strip() or str(Path.home() / "Downloads")
                else:
                    # 如果是本地檔案，預設儲存在與影片相同的目錄
                    save_dir = os.path.dirname(source)
                
            ensure_directory(save_dir)
            
            # 決定檔名
            if "http" in source:
                # 優先從批次列表中獲取已保存的標題，避免再次調用 API 導致錯配
                video_title = None
                for item in self.youtube_batch_data:
                    if item['url'] == source:
                        title = item.get('title', '')
                        # 只使用已完全載入的標題（不是"載入中..."或"無法載入標題"）
                        if title and title != "載入中..." and not title.startswith("無法載入標題"):
                            video_title = title
                            break
                
                if video_title:
                    # 使用已保存的標題生成檔名（最可靠的方法）
                    from datetime import datetime
                    clean_title = sanitize_filename(video_title)
                    date_str = datetime.now().strftime("%Y%m%d")
                    filename = f"yt講義-{clean_title}_{date_str}"
                    # 確保檔名不會太長
                    if len(filename) > 200:
                        filename = filename[:200]
                else:
                    # 如果批次列表中沒有有效的標題，使用 API（但這可能導致錯配）
                    # 這種情況應該很少發生，因為標題應該在處理前就已經載入
                    self.log_message(f"警告: 無法從批次列表獲取標題 ({source[:50]}...)，將調用 API 獲取（可能導致錯配）")
                    filename = self.get_youtube_filename(source)
            else:
                filename = sanitize_filename(Path(source).stem)
            
            format_ext = self.batch_save_format_combo.currentText().split('(')[1].replace(')', '')
            save_path = os.path.normpath(os.path.join(save_dir, f"{filename}{format_ext}"))
            
            try:
                # 確保目錄存在
                if not os.path.exists(save_dir):
                    os.makedirs(save_dir, exist_ok=True)
                
                if format_ext == ".md":
                    with open(save_path, 'w', encoding='utf-8') as f:
                        f.write(result)
                elif format_ext == ".docx":
                    # 使用 DOCX 匯出邏輯
                    self.perform_save_as_doc(save_path, result)
                
                self.log_message(f"已自動儲存講義: {save_path}")
                
                # 是否同時儲存逐字稿
                if self.save_transcript_batch_checkbox.isChecked() and transcript:
                    transcript_path = os.path.normpath(os.path.join(save_dir, f"{filename}.txt"))
                    with open(transcript_path, 'w', encoding='utf-8') as f:
                        f.write(transcript)
                    self.log_message(f"已自動儲存逐字稿: {transcript_path}")
                
            except Exception as e:
                self.log_message(f"自動儲存失敗: {str(e)}")
                import traceback
                self.log_message(traceback.format_exc())

    def perform_save_as_doc(self, file_path, md_text):
        """執行儲存為 Word 的實際邏輯 (改進版 Markdown 解析)"""
        from docx import Document
        from docx.shared import Pt, RGBColor, Inches
        import re
        
        doc = Document()
        
        # 設定基礎樣式（可選）
        style = doc.styles['Normal']
        font = style.font
        font.name = 'Microsoft JhengHei'  # 使用微軟正黑體
        font.size = Pt(12)
        
        def add_formatted_text(paragraph, text):
            # 處理粗體 **text**
            parts = re.split(r'(\*\*.*?\*\*)', text)
            for part in parts:
                if part.startswith('**') and part.endswith('**'):
                    run = paragraph.add_run(part[2:-2])
                    run.bold = True
                else:
                    paragraph.add_run(part)

        lines = md_text.split('\n')
        i = 0
        while i < len(lines):
            line = lines[i].strip()
            
            if not line:
                i += 1
                continue
            
            # 檢測 Markdown 表格（以 | 開頭或包含多個 |）
            if line.startswith('|') or ('|' in line and line.count('|') >= 2):
                # 檢查下一行是否為表格分隔符（包含 :--- 或 ---）
                if i + 1 < len(lines):
                    next_line = lines[i + 1].strip()
                    # 檢查是否為分隔符行（包含多個 - 或 :---）
                    is_separator = (next_line.startswith('|') and 
                                   (':---' in next_line or '---' in next_line or 
                                    re.match(r'^\|[\s\-:]+?\|', next_line)))
                    
                    if is_separator:
                        # 這是一個表格，開始解析
                        table_rows = []
                        # 讀取表頭
                        header_cells = [cell.strip() for cell in line.split('|')]
                        # 移除首尾空元素（如果有的話）
                        if header_cells and not header_cells[0]:
                            header_cells = header_cells[1:]
                        if header_cells and not header_cells[-1]:
                            header_cells = header_cells[:-1]
                        table_rows.append(header_cells)
                        
                        # 跳過分隔符行
                        i += 2
                        
                        # 讀取表格數據行
                        while i < len(lines):
                            data_line = lines[i].strip()
                            # 檢查是否為表格數據行
                            if data_line.startswith('|') or ('|' in data_line and data_line.count('|') >= 2):
                                # 檢查是否為分隔符行
                                if not (':---' in data_line or re.match(r'^\|[\s\-:]+?\|', data_line)):
                                    row_cells = [cell.strip() for cell in data_line.split('|')]
                                    # 移除首尾空元素
                                    if row_cells and not row_cells[0]:
                                        row_cells = row_cells[1:]
                                    if row_cells and not row_cells[-1]:
                                        row_cells = row_cells[:-1]
                                    
                                    if row_cells and any(cell for cell in row_cells):  # 確保不是空行
                                        table_rows.append(row_cells)
                                    else:
                                        break
                                else:
                                    break
                            else:
                                break
                            i += 1
                        
                        # 創建 Word 表格
                        if len(table_rows) > 0:
                            # 確定列數（使用最大列數）
                            num_cols = max(len(row) for row in table_rows) if table_rows else 0
                            if num_cols > 0:
                                table = doc.add_table(rows=len(table_rows), cols=num_cols)
                                # 嘗試使用表格樣式，如果不存在則使用預設
                                try:
                                    table.style = 'Light Grid Accent 1'
                                except:
                                    pass  # 如果樣式不存在，使用預設樣式
                                
                                for row_idx, row_data in enumerate(table_rows):
                                    for col_idx in range(num_cols):
                                        cell = table.rows[row_idx].cells[col_idx]
                                        # 清除預設段落
                                        cell.paragraphs[0].clear()
                                        if col_idx < len(row_data):
                                            cell_text = row_data[col_idx]
                                            # 處理粗體等格式
                                            add_formatted_text(cell.paragraphs[0], cell_text)
                                        else:
                                            cell.paragraphs[0].add_run('')
                                
                                # 跳過已處理的行，繼續處理下一行
                                continue
                
            if line.startswith('# '):
                doc.add_heading(line[2:].strip(), level=0)
            elif line.startswith('## '):
                doc.add_heading(line[3:].strip(), level=1)
            elif line.startswith('### '):
                doc.add_heading(line[4:].strip(), level=2)
            elif line.startswith('#### '):
                doc.add_heading(line[5:].strip(), level=3)
            elif line.startswith('- ') or line.startswith('* '):
                p = doc.add_paragraph(style='List Bullet')
                add_formatted_text(p, line[2:].strip())
            elif line.startswith('1. '): # 簡單的有序列表支援
                 p = doc.add_paragraph(style='List Number')
                 add_formatted_text(p, line[3:].strip())
            elif line.startswith('> '): # 引用
                p = doc.add_paragraph(style='Quote')
                add_formatted_text(p, line[2:].strip())
            elif line.startswith('![') and '](' in line: # 圖片
                # 簡單提取圖片描述和路徑
                try:
                    match = re.match(r'!\[(.*?)\]\((.*?)\)', line)
                    if match:
                        img_path = match.group(2)
                        if os.path.exists(img_path):
                            doc.add_picture(img_path, width=Inches(6))
                        else:
                             doc.add_paragraph(f"[圖片: {match.group(1)} - 檔案不存在]")
                except:
                    doc.add_paragraph(line)
            else:
                p = doc.add_paragraph()
                add_formatted_text(p, line)
            
            i += 1
        
        try:
            doc.save(file_path)
        except Exception as e:
            raise Exception(f"儲存 Word 檔案失敗: {str(e)}")

    def get_youtube_filename(self, url: str) -> str:
        """
        獲取 YouTube 視頻的檔名（使用視頻標題）
        
        Args:
            url: YouTube URL
            
        Returns:
            格式化的檔名（不含擴展名）：yt講義-{標題}_{日期}
        """
        from datetime import datetime
        try:
            # 獲取視頻資訊
            video_info = self.video_handler.get_video_info(url, is_youtube=True)
            if video_info and video_info.get('title'):
                title = video_info['title']
            else:
                # 如果獲取失敗，使用視頻ID作為後備
                from logic.video_handler import extract_youtube_id
                title = extract_youtube_id(url)
            
            # 清理標題（移除不合法字元）
            clean_title = sanitize_filename(title)
            
            # 獲取當前日期（格式：YYYYMMDD）
            date_str = datetime.now().strftime("%Y%m%d")
            
            # 組合檔名：yt講義-{標題}_{日期}
            filename = f"yt講義-{clean_title}_{date_str}"
            
            # 確保檔名不會太長（Windows 限制約 255 字符）
            if len(filename) > 200:  # 保留一些空間給擴展名
                filename = filename[:200]
            
            return filename
        except Exception as e:
            # 如果出錯，使用視頻ID作為後備
            from logic.video_handler import extract_youtube_id
            from datetime import datetime
            v_id = extract_youtube_id(url)
            date_str = datetime.now().strftime("%Y%m%d")
            return f"yt講義-{sanitize_filename(v_id)}_{date_str}"
    
    def get_default_save_path(self, extension, default_name="handout"):
        """獲取預設的儲存路徑 (處理 URL 與本地檔案的不同)"""
        source = self.current_source_path
        
        if not source:
             return None
             
        if "http" in source:
            # 優先使用下載目錄，否則用 Downloads
            save_dir = self.download_dir_input.text().strip() or str(Path.home() / "Downloads")
            # 使用視頻標題生成檔名
            filename = self.get_youtube_filename(source)
        else:
            save_dir = os.path.dirname(source)
            filename = sanitize_filename(Path(source).stem)
            
        return os.path.normpath(os.path.join(save_dir, f"{filename}{extension}"))

    def save_as_markdown(self):
        """儲存為 Markdown"""
        if not self.output_text.toPlainText():
            return

        file_path = self.get_default_save_path(".md")
        if not file_path:
            file_path, _ = QFileDialog.getSaveFileName(self, "儲存講義", "handout.md", "Markdown Files (*.md)")
        
        if not file_path: return

        try:
            ensure_directory(os.path.dirname(file_path))
            with open(file_path, 'w', encoding='utf-8') as f:
                f.write(self.output_text.toPlainText())
            self.log_message(f"講義已儲存至: {file_path}")
            if not self.processing_thread or not self.processing_thread.isRunning():
                QMessageBox.information(self, "成功", f"檔案已儲存：\n{file_path}")
        except Exception as e:
            QMessageBox.critical(self, "錯誤", f"儲存失敗: {str(e)}")

    def save_as_doc(self):
        """儲存為 Word"""
        if not self.output_text.toPlainText():
            return

        file_path = self.get_default_save_path(".docx")
        if not file_path:
             file_path, _ = QFileDialog.getSaveFileName(self, "儲存為 Word 講義", "handout.docx", "Word Files (*.docx)")
        
        if not file_path: return

        try:
            ensure_directory(os.path.dirname(file_path))
            self.perform_save_as_doc(file_path, self.output_text.toPlainText())
            self.log_message(f"Word 講義已儲存至: {file_path}")
            if not self.processing_thread or not self.processing_thread.isRunning():
                QMessageBox.information(self, "成功", f"Word 檔案已儲存：\n{file_path}")
        except Exception as e:
            QMessageBox.critical(self, "錯誤", f"Word 匯出失敗: {str(e)}")

    def save_transcript_as_txt(self):
        """儲存逐字稿為 TXT"""
        if not self.transcript_text.toPlainText():
            QMessageBox.warning(self, "警告", "沒有逐字稿內容可供匯出")
            return

        file_path = self.get_default_save_path(".txt", "transcript")
        if not file_path:
            file_path, _ = QFileDialog.getSaveFileName(self, "匯出逐字稿", "transcript.txt", "Text Files (*.txt)")
            
        if not file_path: return

        try:
            ensure_directory(os.path.dirname(file_path))
            with open(file_path, 'w', encoding='utf-8') as f:
                f.write(self.transcript_text.toPlainText())
            self.log_message(f"逐字稿已儲存至: {file_path}")
            if not self.processing_thread or not self.processing_thread.isRunning():
                QMessageBox.information(self, "成功", f"逐字稿已匯出：\n{file_path}")
        except Exception as e:
            QMessageBox.critical(self, "錯誤", f"匯出失敗: {str(e)}")

    def save_as_pdf(self):
        """儲存為 PDF"""
        QMessageBox.information(self, "提示", "PDF 匯出功能開發中，請先使用 Word 匯出後另存為 PDF")


if __name__ == "__main__":
    # 禁用 huggingface_hub 的符號連結警告
    os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
    
    # 設置高 DPI 支援
    os.environ["QT_FONT_DPI"] = "96"
    
    app = QApplication(sys.argv)
    
    # 設定應用程式樣式
    app.setStyle("Fusion")
    
    # 全域字體設定 - 加大字體
    font = QFont()
    font.setPointSize(12)  # 設定為 12pt
    app.setFont(font)
    
    window = MainWindow()
    window.show()
    
    sys.exit(app.exec())
