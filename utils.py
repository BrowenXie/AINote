"""
工具函數模組
提供通用輔助函數
"""
import os
import re
from pathlib import Path
from typing import Optional, Tuple


def validate_youtube_url(url: str) -> bool:
    """
    驗證 YouTube URL 是否有效
    
    Args:
        url: YouTube 網址
        
    Returns:
        是否為有效的 YouTube URL
    """
    youtube_pattern = re.compile(
        r'(https?://)?(www\.)?(youtube|youtu|youtube-nocookie)\.(com|be)/'
        r'(watch\?v=|embed/|v/|.+\?v=)?([^&=%\?]{11})'
    )
    return bool(youtube_pattern.match(url))


def get_file_size_mb(file_path: str) -> float:
    """
    獲取檔案大小（MB）
    
    Args:
        file_path: 檔案路徑
        
    Returns:
        檔案大小（MB）
    """
    if not os.path.exists(file_path):
        return 0.0
    size_bytes = os.path.getsize(file_path)
    return size_bytes / (1024 * 1024)


def ensure_directory(directory: str) -> None:
    """
    確保目錄存在，不存在則創建
    
    Args:
        directory: 目錄路徑
    """
    Path(directory).mkdir(parents=True, exist_ok=True)


def sanitize_filename(filename: str) -> str:
    """
    清理檔案名稱，移除不合法字元
    
    Args:
        filename: 原始檔案名稱
        
    Returns:
        清理後的檔案名稱
    """
    # 移除不合法字元
    invalid_chars = '<>:"/\\|?*'
    for char in invalid_chars:
        filename = filename.replace(char, '_')
    return filename.strip()


def parse_srt_content(srt_content: str) -> str:
    """
    解析 SRT 字幕內容為純文字
    
    Args:
        srt_content: SRT 格式的字幕內容
        
    Returns:
        純文字內容
    """
    lines = srt_content.split('\n')
    text_lines = []
    
    for line in lines:
        line = line.strip()
        # 跳過序號和時間戳
        if not line or line.isdigit() or '-->' in line:
            continue
        text_lines.append(line)
    
    return '\n'.join(text_lines)


def check_ffmpeg_available() -> Tuple[bool, Optional[str]]:
    """
    檢查 FFmpeg 是否可用
    
    Returns:
        (是否可用, 錯誤訊息)
    """
    try:
        import subprocess
        result = subprocess.run(
            ['ffmpeg', '-version'],
            capture_output=True,
            text=True,
            timeout=5
        )
        if result.returncode == 0:
            return True, None
        else:
            return False, "FFmpeg 未正確安裝"
    except FileNotFoundError:
        return False, "找不到 FFmpeg，請確保已安裝並加入 PATH"
    except Exception as e:
        return False, f"檢查 FFmpeg 時發生錯誤: {str(e)}"


def check_ffprobe_available() -> Tuple[bool, Optional[str]]:
    """
    檢查 ffprobe 是否可用
    
    Returns:
        (是否可用, 錯誤訊息)
    """
    try:
        import subprocess
        result = subprocess.run(
            ['ffprobe', '-version'],
            capture_output=True,
            text=True,
            timeout=5
        )
        if result.returncode == 0:
            return True, None
        else:
            return False, "ffprobe 未正確安裝"
    except FileNotFoundError:
        return False, "找不到 ffprobe，請確保已安裝並加入 PATH"
    except Exception as e:
        return False, f"檢查 ffprobe 時發生錯誤: {str(e)}"


def format_duration(seconds: float) -> str:
    """
    格式化時間長度為可讀字串
    
    Args:
        seconds: 秒數
        
    Returns:
        格式化後的時間字串（例如：01:23:45）
    """
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    else:
        return f"{minutes:02d}:{secs:02d}"


def get_playlist_urls(playlist_url: str) -> list:
    """
    從 YouTube 播放清單獲取所有影片 URL
    
    Args:
        playlist_url: 播放清單網址
        
    Returns:
        影片網址列表
    """
    import yt_dlp
    
    try:
        ydl_opts = {
            'extract_flat': True,  # 不下載，只提取資訊
            'quiet': True,
            'no_warnings': True,
        }
        
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(playlist_url, download=False)
            
            if 'entries' in info:
                urls = []
                for entry in info['entries']:
                    if entry and 'url' in entry:
                        urls.append(entry['url'])
                    elif entry and 'id' in entry:
                        urls.append(f"https://www.youtube.com/watch?v={entry['id']}")
                return urls
            else:
                return []
    except Exception as e:
        print(f"解析播放清單失敗: {str(e)}")
        return []

