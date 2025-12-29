"""
語音轉文字（STT）處理模組
支援本地 Whisper 和雲端 API
"""
import os
from typing import Optional, Tuple
from faster_whisper import WhisperModel
import openai
from openai import OpenAI


class STTHandler:
    """語音轉文字處理器"""
    
    def __init__(self, api_key: Optional[str] = None):
        """
        初始化 STT 處理器
        
        Args:
            api_key: OpenAI API 金鑰（用於雲端 API）
        """
        self.api_key = api_key
        self.local_model = None
    
    def transcribe_local_whisper(
        self,
        audio_path: str,
        model_size: str = "base",
        device: str = "cpu",
        language: Optional[str] = None
    ) -> Tuple[Optional[str], Optional[str]]:
        """
        使用本地 Whisper 模型進行轉錄
        
        Args:
            audio_path: 音訊檔案路徑
            model_size: 模型大小（tiny, base, small, medium, large-v2, large-v3）
            device: 設備（cpu, cuda）
            language: 語言代碼（例如：zh, en），None 為自動偵測
            
        Returns:
            (轉錄文字, 錯誤訊息)
        """
        try:
            # 初始化模型（如果尚未初始化或模型大小改變）
            if self.local_model is None:
                self.local_model = WhisperModel(
                    model_size,
                    device=device,
                    compute_type="int8" if device == "cpu" else "float16"
                )
            
            # 執行轉錄
            segments, info = self.local_model.transcribe(
                audio_path,
                language=language,
                beam_size=5
            )
            
            # 組合所有片段（支援流式輸出）
            text_parts = []
            for segment in segments:
                text_parts.append(segment.text)
            
            full_text = " ".join(text_parts)
            return full_text, None
        
    def transcribe_local_whisper_streaming(
        self,
        audio_path: str,
        model_size: str = "base",
        device: str = "cpu",
        language: Optional[str] = None,
        callback=None
    ):
        """
        使用本地 Whisper 模型進行流式轉錄（支援回調）
        
        Args:
            audio_path: 音訊檔案路徑
            model_size: 模型大小
            device: 設備
            language: 語言代碼
            callback: 回調函數，接收 (text_chunk, full_text)
        """
        try:
            if self.local_model is None:
                self.local_model = WhisperModel(
                    model_size,
                    device=device,
                    compute_type="int8" if device == "cpu" else "float16"
                )
            
            segments, info = self.local_model.transcribe(
                audio_path,
                language=language,
                beam_size=5
            )
            
            text_parts = []
            for segment in segments:
                text_parts.append(segment.text)
                full_text = " ".join(text_parts)
                if callback:
                    callback(segment.text, full_text)
            
            return " ".join(text_parts), None
        except Exception as e:
            error_msg = f"本地 Whisper 轉錄失敗: {str(e)}"
            return None, error_msg
            
        except Exception as e:
            error_msg = f"本地 Whisper 轉錄失敗: {str(e)}"
            return None, error_msg
    
    def transcribe_openai_api(self, audio_path: str, language: Optional[str] = None) -> Tuple[Optional[str], Optional[str]]:
        """
        使用 OpenAI Whisper API 進行轉錄
        
        Args:
            audio_path: 音訊檔案路徑
            language: 語言代碼（例如：zh, en），None 為自動偵測
            
        Returns:
            (轉錄文字, 錯誤訊息)
        """
        try:
            if not self.api_key:
                return None, "未提供 OpenAI API 金鑰"
            
            client = OpenAI(api_key=self.api_key)
            
            with open(audio_path, 'rb') as audio_file:
                transcript = client.audio.transcriptions.create(
                    model="whisper-1",
                    file=audio_file,
                    language=language,
                    response_format="text"
                )
            
            return transcript, None
            
        except Exception as e:
            error_msg = f"OpenAI API 轉錄失敗: {str(e)}"
            return None, error_msg
    
    def transcribe_groq_api(self, audio_path: str, api_key: str, language: Optional[str] = None) -> Tuple[Optional[str], Optional[str]]:
        """
        使用 Groq API 進行轉錄（如果支援）
        
        Args:
            audio_path: 音訊檔案路徑
            api_key: Groq API 金鑰
            language: 語言代碼
            
        Returns:
            (轉錄文字, 錯誤訊息)
        """
        try:
            # Groq 使用 OpenAI 相容格式
            client = OpenAI(
                api_key=api_key,
                base_url="https://api.groq.com/openai/v1"
            )
            
            with open(audio_path, 'rb') as audio_file:
                transcript = client.audio.transcriptions.create(
                    model="whisper-large-v3",
                    file=audio_file,
                    language=language,
                    response_format="text"
                )
            
            return transcript, None
            
        except Exception as e:
            error_msg = f"Groq API 轉錄失敗: {str(e)}"
            return None, error_msg
    
    def cleanup(self) -> None:
        """清理資源"""
        self.local_model = None

