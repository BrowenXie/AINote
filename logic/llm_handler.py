"""
LLM 處理模組
支援 Gemini、Claude 和本地 LLM
"""
import os
import json
import re
import time
import base64
from typing import Optional, Tuple, List, Dict
import google.genai as genai
from anthropic import Anthropic
from openai import OpenAI


class LLMHandler:
    """LLM 處理器"""
    
    def __init__(
        self,
        gemini_api_key: Optional[str] = None,
        claude_api_key: Optional[str] = None,
        local_api_base: Optional[str] = None,
        local_api_key: Optional[str] = None
    ):
        """
        初始化 LLM 處理器
        
        Args:
            gemini_api_key: Google Gemini API 金鑰
            claude_api_key: Anthropic Claude API 金鑰
            local_api_base: 本地 LLM API 基礎 URL（例如：http://localhost:11434/v1）
            local_api_key: 本地 LLM API 金鑰（如果需要）
        """
        self.gemini_api_key = gemini_api_key
        self.claude_api_key = claude_api_key
        self.local_api_base = local_api_base
        self.local_api_key = local_api_key
        
        # 初始化 Gemini 客戶端（如果提供 API 金鑰）
        self.gemini_client = None
        if gemini_api_key:
            try:
                self.gemini_client = genai.Client(api_key=gemini_api_key)
            except Exception as e:
                print(f"初始化 Gemini 客戶端失敗: {str(e)}")
    
    def generate_with_gemini_text(
        self, 
        text: str, 
        model: str = "gemini-2.0-flash-exp",
        screenshot_paths: Optional[List[str]] = None,
        custom_system_prompt: Optional[str] = None
    ) -> Tuple[Optional[str], Optional[str]]:
        """
        使用 Gemini 文字模式生成講義
        
        Args:
            text: 輸入文字
            model: Gemini 模型名稱
            
        Returns:
            (生成的講義, 錯誤訊息)
        """
        try:
            if not self.gemini_client:
                return None, "未提供 Gemini API 金鑰或客戶端初始化失敗"
            
            system_prompt = (
                "你是一位專業的教學助理。請閱讀以下內容，並將其整理成一份完整的學習講義，"
                "使用繁體中文（繁體中文）撰寫。請使用 Markdown 格式，包括標題、摘要、"
                "重點（項目符號）和結論。"
            )
            
            prompt = f"{system_prompt}\n\n內容：\n{text}"
            
            # 構建內容部分
            contents = []
            
            # 如果有截圖，添加圖片
            if screenshot_paths:
                for img_path in screenshot_paths:
                    try:
                        with open(img_path, 'rb') as f:
                            img_data = f.read()
                        contents.append({
                            "role": "user",
                            "parts": [
                                {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(img_data).decode()}}
                            ]
                        })
                    except Exception as e:
                        print(f"讀取截圖失敗 {img_path}: {str(e)}")
            
            # 添加文字內容
            contents.append({
                "role": "user",
                "parts": [{"text": prompt}]
            })
            
            # 生成回應
            # 注意：根據實際的 google-genai 套件版本，API 可能有所不同
            # 如果遇到錯誤，請參考官方文檔：https://github.com/google/generative-ai-python
            try:
                # 嘗試標準 API 調用
                response = self.gemini_client.models.generate_content(
                    model=model,
                    contents=contents,
                    system_instruction=system_prompt,
                    temperature=0.7,
                )
                result_text = response.text
            except Exception as api_error:
                # 如果標準格式失敗，嘗試其他可能的格式
                try:
                    # 嘗試使用 config 參數
                    response = self.gemini_client.models.generate_content(
                        model=model,
                        contents=contents,
                        config={
                            "system_instruction": system_prompt,
                            "temperature": 0.7,
                        }
                    )
                    result_text = response.text
                except Exception as e:
                    return None, f"Gemini API 調用失敗: {str(api_error)}。請檢查 google-genai 套件版本和 API 文檔。"
            
            # 在生成的講義中插入截圖的 Markdown 引用
            if screenshot_paths:
                screenshot_section = "\n\n## 關鍵章節截圖\n\n"
                for i, img_path in enumerate(screenshot_paths, 1):
                    img_name = os.path.basename(img_path)
                    screenshot_section += f"![章節 {i}]({img_path})\n\n"
                result_text += screenshot_section
            
            return result_text, None
            
        except Exception as e:
            error_msg = f"Gemini 生成失敗: {str(e)}"
            return None, error_msg
    
    def generate_with_gemini_audio(self, audio_path: str, model: str = "gemini-2.0-flash-exp") -> Tuple[Optional[str], Optional[str]]:
        """
        使用 Gemini 原生多模態模式（直接處理音訊）
        
        Args:
            audio_path: 音訊檔案路徑
            model: Gemini 模型名稱
            
        Returns:
            (生成的講義, 錯誤訊息)
        """
        try:
            if not self.gemini_client:
                return None, "未提供 Gemini API 金鑰或客戶端初始化失敗"
            
            system_prompt = (
                "你是一位專業的教學助理。請聆聽以下音訊內容，並將其整理成一份完整的學習講義，"
                "使用繁體中文（繁體中文）撰寫。請使用 Markdown 格式，包括標題、摘要、"
                "重點（項目符號）和結論。"
            )
            
            prompt = "請分析以下音訊內容並生成學習講義："
            
            # 讀取音訊檔案
            try:
                with open(audio_path, 'rb') as f:
                    audio_data = f.read()
                
                # 判斷音訊格式
                ext = os.path.splitext(audio_path)[1].lower()
                mime_type = "audio/mpeg" if ext in ['.mp3', '.mpeg'] else "audio/mp4" if ext == '.m4a' else "audio/wav"
                
                contents = [{
                    "role": "user",
                    "parts": [
                        {"inline_data": {"mime_type": mime_type, "data": base64.b64encode(audio_data).decode()}},
                        {"text": prompt}
                    ]
                }]
                
                # 生成回應
                try:
                    response = self.gemini_client.models.generate_content(
                        model=model,
                        contents=contents,
                        system_instruction=system_prompt,
                        temperature=0.7,
                    )
                    return response.text, None
                except Exception as api_error:
                    # 如果標準格式失敗，嘗試其他可能的格式
                    try:
                        response = self.gemini_client.models.generate_content(
                            model=model,
                            contents=contents,
                            config={
                                "system_instruction": system_prompt,
                                "temperature": 0.7,
                            }
                        )
                        return response.text, None
                    except Exception as e:
                        return None, f"Gemini API 調用失敗: {str(api_error)}。請檢查 google-genai 套件版本和 API 文檔。"
                
            except Exception as e:
                return None, f"讀取音訊檔案失敗: {str(e)}"
            
        except Exception as e:
            error_msg = f"Gemini 音訊處理失敗: {str(e)}"
            return None, error_msg
    
    def generate_with_claude(
        self, 
        text: str, 
        model: str = "claude-3-7-sonnet-20250219",
        screenshot_paths: Optional[List[str]] = None,
        custom_system_prompt: Optional[str] = None
    ) -> Tuple[Optional[str], Optional[str]]:
        """
        使用 Claude 生成講義
        
        Args:
            text: 輸入文字
            model: Claude 模型名稱
            
        Returns:
            (生成的講義, 錯誤訊息)
        """
        try:
            if not self.claude_api_key:
                return None, "未提供 Claude API 金鑰"
            
            client = Anthropic(api_key=self.claude_api_key)
            
            system_prompt = custom_system_prompt if custom_system_prompt else (
                "你是一位專業的教學助理。請閱讀以下內容，並將其整理成一份完整的學習講義，"
                "使用繁體中文（繁體中文）撰寫。請使用 Markdown 格式，包括標題、摘要、"
                "重點（項目符號）和結論。"
            )
            
            # 構建消息內容
            content_parts = [{"type": "text", "text": f"請分析以下內容並生成學習講義：\n\n{text}"}]
            
            # 如果有截圖，添加到內容中
            if screenshot_paths:
                for img_path in screenshot_paths:
                    try:
                        with open(img_path, 'rb') as img_file:
                            img_data = base64.b64encode(img_file.read()).decode('utf-8')
                            # 判斷圖片格式
                            ext = os.path.splitext(img_path)[1].lower()
                            mime_type = "image/jpeg" if ext in ['.jpg', '.jpeg'] else "image/png"
                            content_parts.append({
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": mime_type,
                                    "data": img_data
                                }
                            })
                    except Exception as e:
                        print(f"讀取截圖失敗 {img_path}: {str(e)}")
            
            message = client.messages.create(
                model=model,
                max_tokens=4096,
                system=system_prompt,
                messages=[
                    {
                        "role": "user",
                        "content": content_parts
                    }
                ]
            )
            
            result_text = message.content[0].text
            
            # 在生成的講義中插入截圖的 Markdown 引用
            if screenshot_paths:
                screenshot_section = "\n\n## 關鍵章節截圖\n\n"
                for i, img_path in enumerate(screenshot_paths, 1):
                    img_name = os.path.basename(img_path)
                    screenshot_section += f"![章節 {i}]({img_path})\n\n"
                result_text += screenshot_section
            
            return result_text, None
            
        except Exception as e:
            error_msg = f"Claude 生成失敗: {str(e)}"
            return None, error_msg
    
    def generate_with_local_llm(
        self, 
        text: str, 
        model: str = "llama2",
        screenshot_paths: Optional[List[str]] = None,
        custom_system_prompt: Optional[str] = None
    ) -> Tuple[Optional[str], Optional[str]]:
        """
        使用本地 LLM 生成講義
        
        Args:
            text: 輸入文字
            model: 本地模型名稱
            
        Returns:
            (生成的講義, 錯誤訊息)
        """
        try:
            if not self.local_api_base:
                return None, "未設定本地 LLM API 基礎 URL"
            
            client = OpenAI(
                api_key=self.local_api_key or "ollama",
                base_url=self.local_api_base
            )
            
            system_prompt = custom_system_prompt if custom_system_prompt else (
                "你是一位專業的教學助理。請閱讀以下內容，並將其整理成一份完整的學習講義，"
                "使用繁體中文（繁體中文）撰寫。請使用 Markdown 格式，包括標題、摘要、"
                "重點（項目符號）和結論。"
            )
            
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"請分析以下內容並生成學習講義：\n\n{text}"}
                ],
                temperature=0.7,
                max_tokens=4096
            )
            
            result_text = response.choices[0].message.content
            
            # 本地 LLM 通常不支援圖片，所以只在講義末尾添加截圖引用
            if screenshot_paths:
                screenshot_section = "\n\n## 關鍵章節截圖\n\n"
                for i, img_path in enumerate(screenshot_paths, 1):
                    img_name = os.path.basename(img_path)
                    screenshot_section += f"![章節 {i}]({img_path})\n\n"
                result_text += screenshot_section
            
            return result_text, None
            
        except Exception as e:
            error_msg = f"本地 LLM 生成失敗: {str(e)}"
            return None, error_msg

