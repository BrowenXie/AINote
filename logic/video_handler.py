"""
影片處理模組
處理 YouTube 和本地影片/音訊檔案
"""
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Optional, Tuple, Dict, List
import yt_dlp
import ffmpeg

from utils import validate_youtube_url, get_file_size_mb, ensure_directory, sanitize_filename


def extract_youtube_id(url: str) -> str:
    """
    從 YouTube URL 提取視頻 ID
    
    Args:
        url: YouTube URL
        
    Returns:
        視頻 ID
    """
    import re
    # 支援多種 YouTube URL 格式
    patterns = [
        r'(?:v=|\/)([0-9A-Za-z_-]{11}).*',  # 標準格式
        r'(?:embed\/)([0-9A-Za-z_-]{11})',  # embed 格式
        r'(?:v\/)([0-9A-Za-z_-]{11})',  # v/ 格式
    ]
    for pattern in patterns:
        match = re.search(pattern, url)
        if match:
            return match.group(1)
    # 如果都沒匹配到，嘗試取最後11個字符
    return url[-11:] if len(url) >= 11 else url


class VideoHandler:
    """處理影片和音訊的類別"""
    
    def __init__(self, temp_dir: str = "temp"):
        """
        初始化影片處理器
        
        Args:
            temp_dir: 臨時檔案目錄
        """
        self.temp_dir = temp_dir
        ensure_directory(temp_dir)
    
    def download_youtube_subtitles(self, url: str, output_dir: Optional[str] = None) -> Optional[str]:
        """
        下載 YouTube 字幕（優先手動字幕，其次自動字幕）
        
        Args:
            url: YouTube 網址
            output_dir: 輸出目錄（如果指定，會保存字幕文件；如果為 None，只返回內容）
            
        Returns:
            字幕文字內容，如果失敗則返回 None
        """
        try:
            video_id = extract_youtube_id(url)
            
            # 如果指定了輸出目錄，使用該目錄；否則使用臨時目錄
            if output_dir:
                ensure_directory(output_dir)
                subtitle_path = os.path.join(output_dir, f"{sanitize_filename(video_id)}.srt")
                use_temp = False
            else:
                tmpdir = tempfile.mkdtemp()
                subtitle_path = os.path.join(tmpdir, f"{sanitize_filename(video_id)}.srt")
                use_temp = True
            
            ydl_opts = {
                'writesubtitles': True,
                'writeautomaticsub': True,  # 如果沒有手動字幕，使用自動字幕
                'subtitleslangs': ['zh-TW', 'zh', 'en', 'en-US', 'en-GB'],
                'subtitlesformat': 'srt',
                'skip_download': True,
                'outtmpl': subtitle_path.replace('.srt', '.%(ext)s'),
                'quiet': True,
                'no_warnings': True,
            }
            
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
                
                # 尋找下載的字幕檔案
                subtitle_files = list(Path(os.path.dirname(subtitle_path)).glob('*.srt'))
                if subtitle_files:
                    # 讀取第一個找到的字幕檔案
                    subtitle_file = subtitle_files[0]
                    with open(subtitle_file, 'r', encoding='utf-8') as f:
                        content = f.read()
                    
                    # 如果指定了輸出目錄，將文件移動到正確位置（使用相同的文件名）
                    if output_dir and subtitle_file.name != os.path.basename(subtitle_path):
                        import shutil
                        shutil.move(str(subtitle_file), subtitle_path)
                    
                    return content
                
                return None
        except Exception as e:
            print(f"下載字幕失敗: {str(e)}")
            return None
    
    def check_youtube_subtitles_available(self, url: str) -> bool:
        """
        檢查 YouTube 影片是否有可用字幕
        
        Args:
            url: YouTube 網址
            
        Returns:
            是否有可用字幕
        """
        try:
            ydl_opts = {
                'listsubtitles': True,
                'skip_download': True,
                'quiet': True,
                'no_warnings': True,
            }
            
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)
                subtitles = info.get('subtitles', {})
                automatic_captions = info.get('automatic_captions', {})
                
                # 檢查是否有任何字幕
                return bool(subtitles) or bool(automatic_captions)
        except Exception as e:
            print(f"檢查字幕時發生錯誤: {str(e)}")
            return False
    
    def download_youtube_audio(self, url: str, output_format: str = 'mp3', output_dir: Optional[str] = None) -> Optional[str]:
        """
        下載 YouTube 音訊
        
        Args:
            url: YouTube 網址
            output_format: 輸出格式（mp3, m4a）
            output_dir: 輸出目錄 (若為 None 使用 temp_dir)
        """
        try:
            target_dir = output_dir if output_dir else self.temp_dir
            if output_dir: ensure_directory(output_dir)
            video_id = extract_youtube_id(url)
            output_path = os.path.join(target_dir, f"{sanitize_filename(video_id)}.{output_format}")
            
            ydl_opts = {
                'format': 'bestaudio/best',
                'outtmpl': output_path.replace(f'.{output_format}', '.%(ext)s'),
                'postprocessors': [{
                    'key': 'FFmpegExtractAudio',
                    'preferredcodec': output_format,
                    'preferredquality': '192',
                }],
                'quiet': True,
                'no_warnings': True,
            }
            
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([url])
                
                # 尋找實際生成的檔案
                base_path = output_path.replace(f'.{output_format}', '')
                for ext in [output_format, 'm4a', 'webm', 'opus']:
                    potential_path = f"{base_path}.{ext}"
                    if os.path.exists(potential_path):
                        return potential_path
                
                return None
        except Exception as e:
            print(f"下載音訊失敗: {str(e)}")
            return None
    
    def extract_audio_from_video(self, video_path: str, output_format: str = 'mp3', output_dir: Optional[str] = None) -> Optional[str]:
        """
        從本地影片檔案提取音訊
        
        Args:
            video_path: 影片檔案路徑
            output_format: 輸出音訊格式（mp3, wav）
            output_dir: 輸出目錄
        """
        try:
            target_dir = output_dir if output_dir else self.temp_dir
            if output_dir: ensure_directory(output_dir)
            
            output_path = os.path.join(
                target_dir,
                f"audio_{Path(video_path).stem}.{output_format}"
            )
            
            # 使用 ffmpeg-python 提取音訊
            stream = ffmpeg.input(video_path)
            stream = ffmpeg.output(stream, output_path, acodec='libmp3lame' if output_format == 'mp3' else 'pcm_s16le')
            ffmpeg.run(stream, overwrite_output=True, quiet=True)
            
            if os.path.exists(output_path):
                return output_path
            return None
        except Exception as e:
            print(f"提取音訊失敗: {str(e)}")
            return None
    
    def get_video_info(self, url_or_path: str, is_youtube: bool = False) -> Optional[Dict]:
        """
        獲取影片資訊
        
        Args:
            url_or_path: YouTube URL 或本地檔案路徑
            is_youtube: 是否為 YouTube URL
            
        Returns:
            影片資訊字典
        """
        try:
            if is_youtube:
                ydl_opts = {
                    'quiet': True,
                    'no_warnings': True,
                }
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(url_or_path, download=False)
                    return {
                        'title': info.get('title', '未知標題'),
                        'duration': info.get('duration', 0),
                        'uploader': info.get('uploader', '未知上傳者'),
                    }
            else:
                # 本地檔案資訊
                # 檢查檔案是否存在
                if not os.path.exists(url_or_path):
                    print(f"檔案不存在: {url_or_path}")
                    return None
                
                # 檢查是否為有效影片檔案
                if not os.path.isfile(url_or_path):
                    print(f"不是有效檔案: {url_or_path}")
                    return None
                
                probe = ffmpeg.probe(url_or_path)
                video_stream = next((s for s in probe['streams'] if s['codec_type'] == 'video'), None)
                audio_stream = next((s for s in probe['streams'] if s['codec_type'] == 'audio'), None)
                
                duration = float(probe['format'].get('duration', 0))
                
                return {
                    'title': Path(url_or_path).name,
                    'duration': duration,
                    'uploader': '本地檔案',
                }
        except Exception as e:
            import traceback
            print(f"獲取影片資訊失敗: {str(e)}")
            print(f"詳細錯誤資訊: {traceback.format_exc()}")
            return None
    
    def download_youtube_video(self, url: str, output_format: str = 'mp4', output_dir: Optional[str] = None) -> Optional[str]:
        """
        下載 YouTube 影片（用於截圖）
        
        Args:
            url: YouTube 網址
            output_format: 輸出格式（mp4）
            output_dir: 輸出目錄
        """
        try:
            target_dir = output_dir if output_dir else self.temp_dir
            if output_dir: ensure_directory(output_dir)
            
            video_id = extract_youtube_id(url)
            output_path = os.path.join(target_dir, f"{sanitize_filename(video_id)}.{output_format}")
            
            ydl_opts = {
                'format': 'best[height<=720]',  # 下載較低解析度以節省空間和時間
                'outtmpl': output_path.replace(f'.{output_format}', '.%(ext)s'),
                'quiet': True,
                'no_warnings': True,
            }
            
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([url])
                
                # 尋找實際生成的檔案
                base_path = output_path.replace(f'.{output_format}', '')
                for ext in [output_format, 'webm', 'mkv', 'flv']:
                    potential_path = f"{base_path}.{ext}"
                    if os.path.exists(potential_path):
                        return potential_path
                
                return None
        except Exception as e:
            print(f"下載影片失敗: {str(e)}")
            return None
    
    def extract_frame_at_time(self, video_path: str, timestamp: float, output_path: Optional[str] = None) -> Optional[str]:
        """
        在指定時間點提取影片畫面
        
        Args:
            video_path: 影片檔案路徑
            timestamp: 時間戳（秒）
            output_path: 輸出圖片路徑，如果為 None 則自動生成
            
        Returns:
            截圖檔案路徑，如果失敗則返回 None
        """
        try:
            # 檢查檔案是否存在
            if not os.path.exists(video_path):
                print(f"提取畫面失敗: 檔案不存在 - {video_path}")
                return None
            
            if output_path is None:
                output_path = os.path.join(
                    self.temp_dir,
                    f"screenshot_{Path(video_path).stem}_{int(timestamp)}.jpg"
                )
            
            # 使用 ffmpeg 提取畫面
            stream = ffmpeg.input(video_path, ss=timestamp)
            stream = ffmpeg.output(stream, output_path, vframes=1, qscale=2)
            ffmpeg.run(stream, overwrite_output=True, quiet=True)
            
            if os.path.exists(output_path):
                return output_path
            return None
        except FileNotFoundError as e:
            print(f"提取畫面失敗: 檔案不存在 - {str(e)}")
            return None
        except Exception as e:
            print(f"提取畫面失敗: {str(e)}")
            return None
    
    def extract_frames_at_timestamps(self, video_path: str, timestamps: List[float]) -> List[str]:
        """
        在多個時間點提取影片畫面
        
        Args:
            video_path: 影片檔案路徑
            timestamps: 時間戳列表（秒）
            
        Returns:
            截圖檔案路徑列表
        """
        screenshot_paths = []
        for timestamp in timestamps:
            screenshot_path = self.extract_frame_at_time(video_path, timestamp)
            if screenshot_path:
                screenshot_paths.append(screenshot_path)
        return screenshot_paths
    
    def detect_key_chapters_from_srt(self, srt_content: str, video_duration: float, num_chapters: int = 5) -> List[float]:
        """
        從 SRT 字幕中檢測關鍵章節時間點
        
        Args:
            srt_content: SRT 字幕內容
            video_duration: 影片總長度（秒）
            num_chapters: 要提取的章節數量
            
        Returns:
            關鍵時間戳列表（秒）
        """
        import re
        
        timestamps = []
        lines = srt_content.split('\n')
        
        # 解析 SRT 格式，提取時間戳
        for i, line in enumerate(lines):
            if '-->' in line:
                # 提取開始時間
                match = re.search(r'(\d{2}):(\d{2}):(\d{2}),(\d{3})', line)
                if match:
                    hours = int(match.group(1))
                    minutes = int(match.group(2))
                    seconds = int(match.group(3))
                    milliseconds = int(match.group(4))
                    total_seconds = hours * 3600 + minutes * 60 + seconds + milliseconds / 1000.0
                    timestamps.append(total_seconds)
        
        # 如果沒有找到時間戳，使用均勻分佈
        if not timestamps:
            interval = video_duration / (num_chapters + 1)
            return [interval * (i + 1) for i in range(num_chapters)]
        
        # 去重並排序
        timestamps = sorted(list(set(timestamps)))
        
        # 選擇關鍵時間點（均勻分佈或基於字幕密度）
        if len(timestamps) <= num_chapters:
            return timestamps[:num_chapters]
        
        # 均勻選擇時間點
        selected = []
        step = len(timestamps) // num_chapters
        for i in range(num_chapters):
            idx = min(i * step, len(timestamps) - 1)
            selected.append(timestamps[idx])
        
        return selected
    
    def extract_frames_at_interval(
        self, 
        video_path: str, 
        interval: float, 
        video_duration: float,
        save_dir: Optional[str] = None,
        filename_prefix: Optional[str] = None
    ) -> List[str]:
        """
        按時間間隔定時截圖
        
        Args:
            video_path: 影片檔案路徑
            interval: 截圖間隔（秒）
            video_duration: 影片總長度（秒）
            save_dir: 儲存目錄（如果為None則使用temp_dir）
            filename_prefix: 檔名前綴（例如：video_P1, video_P2）
            
        Returns:
            截圖檔案路徑列表
        """
        timestamps = []
        current_time = interval  # 從第一個間隔開始
        while current_time < video_duration:
            timestamps.append(current_time)
            current_time += interval
        
        # 如果指定了儲存目錄，使用自訂檔名
        if save_dir:
            os.makedirs(save_dir, exist_ok=True)
            screenshot_paths = []
            for idx, timestamp in enumerate(timestamps, 1):
                if filename_prefix:
                    output_path = os.path.join(
                        save_dir,
                        f"{filename_prefix}_P{idx}.jpg"
                    )
                else:
                    output_path = os.path.join(
                        save_dir,
                        f"screenshot_{Path(video_path).stem}_{int(timestamp)}.jpg"
                    )
                screenshot_path = self.extract_frame_at_time(video_path, timestamp, output_path)
                if screenshot_path:
                    screenshot_paths.append(screenshot_path)
            return screenshot_paths
        else:
            return self.extract_frames_at_timestamps(video_path, timestamps)
    
    def detect_key_chapters_uniform(self, video_duration: float, num_chapters: int = 5) -> List[float]:
        """
        均勻分佈檢測關鍵章節時間點
        
        Args:
            video_duration: 影片總長度（秒）
            num_chapters: 要提取的章節數量
            
        Returns:
            關鍵時間戳列表（秒）
        """
        if video_duration <= 0:
            return []
        
        interval = video_duration / (num_chapters + 1)
        return [interval * (i + 1) for i in range(num_chapters)]
    
    def cleanup_temp_files(self) -> None:
        """清理臨時檔案"""
        try:
            for file in Path(self.temp_dir).glob('*'):
                if file.is_file():
                    file.unlink()
        except Exception as e:
            print(f"清理臨時檔案時發生錯誤: {str(e)}")

