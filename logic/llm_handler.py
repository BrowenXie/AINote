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
            
            # 使用自訂提示詞（如果提供），否則使用預設
            system_prompt = custom_system_prompt if custom_system_prompt else (
                "# Role (角色設定)\n"
                "你是一位知識萃取專家與資深的課程助教。你擅長將雜亂的口語內容、逐字稿或長篇文章，轉化為結構嚴謹、邏輯清晰且具備高度實操價值的「專業學習講義」。\n\n"
                "# Task (任務)\n"
                "請閱讀我提供的內容，整理出一份完整的【深度學習講義】。\n\n"
                "# Content Requirements (內容要求 - 關鍵)\n"
                "為了避免內容過於空泛，請嚴格遵守以下原則：\n"
                "1.  **拒絕流水帳摘要**：不要只概括「講了什麼」，重點要放在「核心觀點」與「背後的邏輯」。\n"
                "2.  **保留「怎麼做」(How-To)**：如果文中有提到具體的步驟、方法論、流程或技巧，必須詳細列出，不能省略。\n"
                "3.  **提取案例與故事 (Case Studies)**：文若有提及具體的例子、故事或數據來佐證觀點，請務必簡要記錄，這對理解概念至關重要。\n"
                "4.  **對比與警示 (Nuance)**：特別留意文中提到的「常見錯誤」、「誤區」、「注意事項」或「正確vs錯誤」的對比，並將其標示出來。\n\n"
                "# Output Format (輸出格式)\n"
                "請使用繁體中文 (Traditional Chinese) 並採用 Markdown 格式。"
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
            
            # 將系統指令合併到提示詞中（因為某些版本的 google-genai 不支持 system_instruction 參數）
            full_prompt = f"{system_prompt}\n\n{prompt}"
            
            # 添加文字內容
            contents.append({
                "role": "user",
                "parts": [{"text": full_prompt}]
            })
            
            # 生成回應
            # 注意：根據實際的 google-genai 套件版本，API 可能有所不同
            # 如果遇到錯誤，請參考官方文檔：https://github.com/google/generative-ai-python
            try:
                # 構建配置
                from google.genai import types
                config = types.GenerateContentConfig(
                    max_output_tokens=8192,  # 設定最大輸出長度
                    temperature=0.7,  # 設定溫度
                )
                
                # 如果是 Gemini 3 Pro，啟用高度思考模式
                if "gemini-3-pro" in model.lower():
                    config.thinking_config = types.ThinkingConfig(
                        thinking_level=types.ThinkingLevel.HIGH
                    )
                
                # 嘗試標準 API 調用（所有參數都在 config 中）
                response = self.gemini_client.models.generate_content(
                    model=model,
                    contents=contents,
                    config=config
                )
                result_text = response.text
            except Exception as api_error:
                # 檢查是否為配額超限錯誤 (429)
                error_str = str(api_error)
                if "429" in error_str or "RESOURCE_EXHAUSTED" in error_str or "quota" in error_str.lower():
                    return None, (
                        "Gemini API 配額已用盡 (429 RESOURCE_EXHAUSTED)。\n"
                        "請檢查：\n"
                        "1. API 使用量：https://ai.dev/usage?tab=rate-limit\n"
                        "2. 配額限制：https://ai.google.dev/gemini-api/docs/rate-limits\n"
                        "3. 可能需要升級 API 計劃或等待配額重置"
                    )
                
                # 如果標準格式失敗（可能是 thinking_config 不被支持），嘗試不使用 thinking_config
                try:
                    # 重新構建配置，但不包含 thinking_config
                    config = types.GenerateContentConfig(
                        max_output_tokens=8192,
                        temperature=0.7,
                    )
                    response = self.gemini_client.models.generate_content(
                        model=model,
                        contents=contents,
                        config=config
                    )
                    result_text = response.text
                except Exception as e2:
                    # 如果還是不行，嘗試完全不使用 config
                    try:
                        response = self.gemini_client.models.generate_content(
                            model=model,
                            contents=contents
                        )
                        result_text = response.text
                    except Exception as e3:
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
    
    def generate_with_gemini_audio(
        self, 
        audio_path: str, 
        model: str = "gemini-2.0-flash-exp",
        custom_system_prompt: Optional[str] = None
    ) -> Tuple[Optional[str], Optional[str]]:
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
            
            # 使用自訂提示詞（如果提供），否則使用預設
            system_prompt = custom_system_prompt if custom_system_prompt else (
                "# Role (角色設定)\n"
                "你是一位知識萃取專家與資深的課程助教。你擅長將雜亂的口語內容、逐字稿或長篇文章，轉化為結構嚴謹、邏輯清晰且具備高度實操價值的「專業學習講義」。\n\n"
                "# Task (任務)\n"
                "請聆聽我提供的音訊內容，整理出一份完整的【深度學習講義】。\n\n"
                "# Content Requirements (內容要求 - 關鍵)\n"
                "為了避免內容過於空泛，請嚴格遵守以下原則：\n"
                "1.  **拒絕流水帳摘要**：不要只概括「講了什麼」，重點要放在「核心觀點」與「背後的邏輯」。\n"
                "2.  **保留「怎麼做」(How-To)**：如果文中有提到具體的步驟、方法論、流程或技巧，必須詳細列出，不能省略。\n"
                "3.  **提取案例與故事 (Case Studies)**：文若有提及具體的例子、故事或數據來佐證觀點，請務必簡要記錄，這對理解概念至關重要。\n"
                "4.  **對比與警示 (Nuance)**：特別留意文中提到的「常見錯誤」、「誤區」、「注意事項」或「正確vs錯誤」的對比，並將其標示出來。\n\n"
                "# Output Format (輸出格式)\n"
                "請使用繁體中文 (Traditional Chinese) 並採用 Markdown 格式。"
            )
            
            prompt = "請分析以下音訊內容並生成學習講義："
            
            # 將系統指令合併到提示詞中
            full_prompt = f"{system_prompt}\n\n{prompt}"
            
            # 讀取音訊檔案並上傳
            try:
                # 判斷音訊格式
                ext = os.path.splitext(audio_path)[1].lower()
                mime_type = "audio/mpeg" if ext in ['.mp3', '.mpeg'] else "audio/mp4" if ext == '.m4a' else "audio/wav"
                
                # 方法1：嘗試使用文件上傳方式（推薦用於大文件）
                try:
                    # 上傳音訊文件（處理 Unicode 路徑問題）
                    from google.genai import types
                    from pathlib import Path
                    import tempfile
                    import shutil
                    
                    upload_config = types.UploadFileConfig(mime_type=mime_type)
                    temp_path = None  # 用於追蹤臨時文件
                    
                    # 嘗試使用 Path 對象上傳
                    try:
                        audio_path_obj = Path(audio_path)
                        uploaded_file = self.gemini_client.files.upload(
                            file=audio_path_obj,
                            config=upload_config
                        )
                    except (UnicodeEncodeError, UnicodeError, Exception) as unicode_error:
                        # 如果 Path 對象失敗（可能是編碼問題），創建臨時文件副本
                        temp_dir = tempfile.gettempdir()
                        temp_filename = f"audio_upload_{int(time.time())}{ext}"
                        temp_path = os.path.join(temp_dir, temp_filename)
                        
                        # 複製文件到臨時位置（使用 ASCII 安全的文件名）
                        shutil.copy2(audio_path, temp_path)
                        
                        # 使用臨時文件上傳
                        uploaded_file = self.gemini_client.files.upload(
                            file=temp_path,
                            config=upload_config
                        )
                    
                    # 等待文件處理完成
                    while uploaded_file.state.name == "PROCESSING":
                        time.sleep(1)
                        uploaded_file = self.gemini_client.files.get(name=uploaded_file.name)
                    
                    if uploaded_file.state.name == "FAILED":
                        raise Exception(f"文件上傳失敗: {uploaded_file.error}")
                    
                    # 使用上傳的文件
                    contents = [
                        uploaded_file,
                        full_prompt
                    ]
                    
                    # 生成回應
                    config = {
                        "max_output_tokens": 8192,
                        "temperature": 0.7,
                    }
                    
                    try:
                        response = self.gemini_client.models.generate_content(
                            model=model,
                            contents=contents,
                            config=config
                        )
                        
                        result_text = response.text
                        
                        # 清理上傳的文件
                        try:
                            self.gemini_client.files.delete(name=uploaded_file.name)
                        except:
                            pass
                        
                        # 清理臨時文件（如果有的話）
                        if temp_path and os.path.exists(temp_path):
                            try:
                                os.remove(temp_path)
                            except:
                                pass
                        
                        return result_text, None
                    except Exception as gen_error:
                        # 檢查是否為配額超限錯誤 (429)
                        error_str = str(gen_error)
                        if "429" in error_str or "RESOURCE_EXHAUSTED" in error_str or "quota" in error_str.lower():
                            # 清理上傳的文件和臨時文件
                            try:
                                self.gemini_client.files.delete(name=uploaded_file.name)
                            except:
                                pass
                            if temp_path and os.path.exists(temp_path):
                                try:
                                    os.remove(temp_path)
                                except:
                                    pass
                            return None, (
                                "Gemini API 配額已用盡 (429 RESOURCE_EXHAUSTED)。\n"
                                "請檢查：\n"
                                "1. API 使用量：https://ai.dev/usage?tab=rate-limit\n"
                                "2. 配額限制：https://ai.google.dev/gemini-api/docs/rate-limits\n"
                                "3. 可能需要升級 API 計劃或等待配額重置"
                            )
                        raise  # 重新拋出其他錯誤
                    
                except Exception as upload_error:
                    # 檢查是否為配額超限錯誤 (429)
                    error_str = str(upload_error)
                    if "429" in error_str or "RESOURCE_EXHAUSTED" in error_str or "quota" in error_str.lower():
                        return None, (
                            "Gemini API 配額已用盡 (429 RESOURCE_EXHAUSTED)。\n"
                            "請檢查：\n"
                            "1. API 使用量：https://ai.dev/usage?tab=rate-limit\n"
                            "2. 配額限制：https://ai.google.dev/gemini-api/docs/rate-limits\n"
                            "3. 可能需要升級 API 計劃或等待配額重置"
                        )
                    # 方法2：如果上傳失敗，嘗試使用 inline_data（適用於小文件）
                    with open(audio_path, 'rb') as f:
                        audio_data = f.read()
                    
                    # 檢查文件大小，如果太大則提示使用上傳方式
                    file_size_mb = len(audio_data) / (1024 * 1024)
                    if file_size_mb > 20:  # 超過 20MB 建議使用上傳方式
                        return None, f"音訊檔案過大 ({file_size_mb:.2f}MB)，建議使用文件上傳方式。錯誤: {str(upload_error)}"
                    
                    contents = [{
                        "role": "user",
                        "parts": [
                            {"inline_data": {"mime_type": mime_type, "data": base64.b64encode(audio_data).decode()}},
                            {"text": full_prompt}
                        ]
                    }]
                    
                    # 生成回應
                    try:
                        config = {
                            "max_output_tokens": 8192,
                            "temperature": 0.7,
                        }
                        
                        response = self.gemini_client.models.generate_content(
                            model=model,
                            contents=contents,
                            config=config
                        )
                        return response.text, None
                    except Exception as api_error:
                        # 檢查是否為配額超限錯誤 (429)
                        error_str = str(api_error)
                        if "429" in error_str or "RESOURCE_EXHAUSTED" in error_str or "quota" in error_str.lower():
                            return None, (
                                "Gemini API 配額已用盡 (429 RESOURCE_EXHAUSTED)。\n"
                                "請檢查：\n"
                                "1. API 使用量：https://ai.dev/usage?tab=rate-limit\n"
                                "2. 配額限制：https://ai.google.dev/gemini-api/docs/rate-limits\n"
                                "3. 可能需要升級 API 計劃或等待配額重置"
                            )
                        
                        # 如果標準格式失敗，嘗試不使用 config
                        try:
                            response = self.gemini_client.models.generate_content(
                                model=model,
                                contents=contents
                            )
                            return response.text, None
                        except Exception as e2:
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
                max_tokens=200000,  # Claude 3.7 Sonnet 支援最大 200K tokens 輸出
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
            
            # 使用自訂提示詞（如果提供），否則使用預設
            system_prompt = custom_system_prompt if custom_system_prompt else (
                "# Role (角色設定)\n"
                "你是一位知識萃取專家與資深的課程助教。你擅長將雜亂的口語內容、逐字稿或長篇文章，轉化為結構嚴謹、邏輯清晰且具備高度實操價值的「專業學習講義」。\n\n"
                "# Task (任務)\n"
                "請閱讀我提供的內容，整理出一份完整的【深度學習講義】。\n\n"
                "# Content Requirements (內容要求 - 關鍵)\n"
                "為了避免內容過於空泛，請嚴格遵守以下原則：\n"
                "1.  **拒絕流水帳摘要**：不要只概括「講了什麼」，重點要放在「核心觀點」與「背後的邏輯」。\n"
                "2.  **保留「怎麼做」(How-To)**：如果文中有提到具體的步驟、方法論、流程或技巧，必須詳細列出，不能省略。\n"
                "3.  **提取案例與故事 (Case Studies)**：文若有提及具體的例子、故事或數據來佐證觀點，請務必簡要記錄，這對理解概念至關重要。\n"
                "4.  **對比與警示 (Nuance)**：特別留意文中提到的「常見錯誤」、「誤區」、「注意事項」或「正確vs錯誤」的對比，並將其標示出來。\n\n"
                "# Output Format (輸出格式)\n"
                "請使用繁體中文 (Traditional Chinese) 並採用 Markdown 格式。"
            )
            
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"請分析以下內容並生成學習講義：\n\n{text}"}
                ],
                temperature=0.7,
                max_tokens=32768  # 本地 LLM 通常支援較大的輸出長度，設為 32K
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

