"""
處理執行緒模組
負責執行耗時的處理任務，如影片下載、轉錄和講義生成
"""
import os
import traceback
from pathlib import Path
from typing import Optional, Tuple, List

from PySide6.QtCore import QThread, Signal

from logic.video_handler import VideoHandler
from logic.stt_handler import STTHandler
from logic.llm_handler import LLMHandler
from utils import parse_srt_content, sanitize_filename


class ProcessingThread(QThread):
    """處理執行緒，用於非阻塞處理"""
    log_signal = Signal(str)
    status_signal = Signal(str)  # 狀態文字
    progress_signal = Signal(int) # 進度百分比 (0-100)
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
        download_dir: Optional[str] = None,
        whisper_model_size: str = "base",
        whisper_device: str = "cpu",
        whisper_language: Optional[str] = None,
        custom_prompt: Optional[str] = None,
        resume_mode: bool = True  # 新增：是否啟用中斷點續傳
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
        self.download_dir = download_dir
        self.whisper_model_size = whisper_model_size
        self.whisper_device = whisper_device
        self.whisper_language = whisper_language
        self.custom_prompt = custom_prompt
        self.resume_mode = resume_mode
        self._is_cancelled = False

    def cancel(self):
        """取消處理"""
        self._is_cancelled = True
        self.log_signal.emit("正在取消處理...")
    
    def process_single_item(self, input_source: str) -> Tuple[Optional[Tuple[str, list, str]], bool, Optional[str]]:
        """
        處理單個輸入項目
        
        Returns:
            ((結果文字, 截圖路徑列表, 逐字稿), 是否成功, 錯誤訊息) 或 (None, False, 錯誤訊息)
        """
        try:
            if self._is_cancelled:
                return None, False, "使用者取消處理"

            # 步驟 1: 處理輸入
            self.progress_signal.emit(10)
            transcript_text = None
            audio_path = None
            video_path = None
            srt_content = None
            video_duration = 0
            screenshot_paths = []
            current_screenshots = []  # 儲存當前項目的截圖路徑
            
            # 決定基本檔名（用於儲存逐字稿與截圖）
            if self.is_youtube:
                filename_base = sanitize_filename(input_source[-11:])
            else:
                filename_base = sanitize_filename(Path(input_source).stem)

            # 檢查是否存在已保存的逐字稿 (Resume Capability)
            transcript_save_path = None
            if self.resume_mode:
                # 優先檢查輸出目錄，其次檢查 temp 目錄
                # 這裡假設 temp 目錄在 video_handler 中定義
                temp_transcript_path = os.path.join(self.video_handler.temp_dir, f"transcript_{filename_base}.txt")
                
                if os.path.exists(temp_transcript_path):
                    self.log_signal.emit(f"發現已存在的逐字稿: {temp_transcript_path}")
                    try:
                        with open(temp_transcript_path, 'r', encoding='utf-8') as f:
                            transcript_text = f.read()
                        if transcript_text and len(transcript_text) > 0:
                            self.log_signal.emit("已載入現有逐字稿，跳過轉錄步驟")
                            self.transcript_signal.emit(transcript_text)
                            # 如果有逐字稿，我們可能還需要音訊或影片資訊來做截圖，但可以跳過 STT
                    except Exception as e:
                        self.log_signal.emit(f"讀取現有逐字稿失敗: {str(e)}，將重新轉錄")
                        transcript_text = None
                
                transcript_save_path = temp_transcript_path

            if self.is_youtube:
                # YouTube 處理
                self.log_signal.emit(f"正在檢查 YouTube 字幕: {input_source}")
                has_subtitles = self.video_handler.check_youtube_subtitles_available(input_source)
                
                if has_subtitles and transcript_text is None: # 如果已經有逐字稿就不需要下載字幕
                    self.log_signal.emit("發現字幕，正在下載...")
                    srt_content = self.video_handler.download_youtube_subtitles(input_source, output_dir=self.download_dir)
                    if srt_content:
                        transcript_text = parse_srt_content(srt_content)
                        self.log_signal.emit("字幕下載完成，已解析為文字")
                        # 發送逐字稿信號
                        self.transcript_signal.emit(transcript_text)
                        
                        # 保存逐字稿
                        if transcript_save_path:
                            try:
                                with open(transcript_save_path, 'w', encoding='utf-8') as f:
                                    f.write(transcript_text)
                            except Exception as e:
                                self.log_signal.emit(f"警告: 無法儲存逐字稿備份: {str(e)}")
                        
                        # 獲取影片資訊以用於截圖
                        if self.enable_screenshots:
                            video_info = self.video_handler.get_video_info(input_source, is_youtube=True)
                            if video_info:
                                video_duration = video_info.get('duration', 0)
                    else:
                        self.log_signal.emit("字幕下載失敗，改為下載音訊...")
                        if not audio_path: # 避免重複下載
                             audio_path = self.video_handler.download_youtube_audio(input_source, output_dir=self.download_dir)
                elif transcript_text is None:
                    self.log_signal.emit("未發現字幕，正在下載音訊...")
                    audio_path = self.video_handler.download_youtube_audio(input_source, output_dir=self.download_dir)
                
                # 如果需要截圖，下載影片 (即使有逐字稿，如果需要截圖還是要下載影片)
                if self.enable_screenshots and not video_path:
                    self.log_signal.emit("正在下載影片以提取截圖...")
                    video_path = self.video_handler.download_youtube_video(input_source, output_dir=self.download_dir)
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
                
                if transcript_text is None:
                    self.log_signal.emit("正在提取音訊...")
                    self.status_signal.emit("正在提取音訊...")
                    audio_path = self.video_handler.extract_audio_from_video(input_source, output_dir=self.download_dir)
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
            
            if self._is_cancelled: return None, False, "使用者取消處理"
            self.progress_signal.emit(30)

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
                    if is_batch:
                        # 批次處理：為每個檔案創建子資料夾
                        if self.is_youtube:
                            file_id = filename_base
                        else:
                            file_id = filename_base
                        save_dir = os.path.join(save_dir, file_id)
                        os.makedirs(save_dir, exist_ok=True)
                        filename_prefix = file_id  # 使用檔案名作為前綴
                    else:
                        # 非批次處理：使用檔名前綴
                        filename_prefix = filename_base
                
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
            
            if self._is_cancelled: return None, False, "使用者取消處理"
            self.progress_signal.emit(50)

            # 步驟 2: 語音轉文字（如果需要）
            if transcript_text is None:
                if self.llm_provider == "Gemini" and self.stt_method == "Gemini 原生多模態":
                    # 跳過 STT，直接使用 Gemini 處理音訊
                    if not audio_path:
                        error_msg = "無法使用 Gemini 原生多模態：音訊檔案不存在"
                        self.log_signal.emit(f"錯誤: {error_msg}")
                        return None, False, error_msg
                    
                    self.log_signal.emit("使用 Gemini 原生多模態處理音訊...")
                    self.progress_signal.emit(60)
                    
                    result, error = self.llm_handler.generate_with_gemini_audio(
                        audio_path, self.llm_model, self.custom_prompt
                    )
                    
                    if error:
                        error_msg = f"LLM 生成失敗: {error}"
                        self.log_signal.emit(f"錯誤: {error_msg}")
                        return None, False, error_msg
                    
                    self.progress_signal.emit(100)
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
                            if self._is_cancelled: raise Exception("使用者取消處理")
                            self.transcript_chunk_signal.emit(full_text)
                        
                        try:
                            transcript_text, error = self.stt_handler.transcribe_local_whisper_streaming(
                                audio_path, 
                                model_size=self.whisper_model_size,
                                device=self.whisper_device,
                                language=self.whisper_language,
                                callback=transcript_callback
                            )
                        except Exception as e:
                            if "使用者取消處理" in str(e):
                                return None, False, "使用者取消處理"
                            raise e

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
                    
                    # 保存逐字稿
                    if transcript_save_path:
                        try:
                            with open(transcript_save_path, 'w', encoding='utf-8') as f:
                                f.write(transcript_text)
                            self.log_signal.emit(f"逐字稿已備份至: {transcript_save_path}")
                        except Exception as e:
                            self.log_signal.emit(f"警告: 無法儲存逐字稿備份: {str(e)}")

            if self._is_cancelled: return None, False, "使用者取消處理"
            self.progress_signal.emit(70)
            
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
            
            self.progress_signal.emit(100)
            # 返回結果、截圖和逐字稿
            return (result, current_screenshots, transcript_text or ""), True, None
            
        except Exception as e:
            error_msg = f"處理過程中發生異常: {str(e)}"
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
                if self._is_cancelled:
                    self.log_signal.emit("批次處理已取消")
                    break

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
            
            if self._is_cancelled:
                self.finished_signal.emit("處理已取消", False)
                return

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
