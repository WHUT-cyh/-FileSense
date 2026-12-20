"""
FileSense · 文件扫描器
扫描本地目录，提取元数据 + 文本摘要 + MD5
"""
import os
import hashlib
from pathlib import Path

# 文本类文件（可提取内容摘要）
TEXT_EXTENSIONS = {'.txt', '.md', '.pdf', '.doc', '.docx', '.ppt', '.pptx', '.xls', '.xlsx',
                   '.csv', '.json', '.py', '.js', '.html', '.css', '.java', '.c', '.cpp'}
IMAGE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.svg'}
ARCHIVE_EXTENSIONS = {'.zip', '.rar', '.7z', '.tar', '.gz'}
CODE_EXTENSIONS = {'.py', '.js', '.html', '.css', '.java', '.c', '.cpp', '.go', '.rs', '.ts'}


def get_file_hash(path: str, chunk_size=8192):
    """计算文件 MD5（大文件分块读取）"""
    h = hashlib.md5()
    try:
        with open(path, 'rb') as f:
            while True:
                chunk = f.read(chunk_size)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()
    except (PermissionError, OSError):
        return None


def extract_excerpt(path: str, max_chars=500):
    """提取文本文件前 N 字符作为内容摘要"""
    ext = Path(path).suffix.lower()
    if ext not in TEXT_EXTENSIONS:
        return ""
    try:
        if ext == '.pdf':
            # 简单方案：PDF 用文件名 + 扩展名占位，实际项目用 PyPDF2
            return f"[PDF文档] {Path(path).stem}"
        with open(path, 'r', encoding='utf-8', errors='ignore') as f:
            return f.read(max_chars)
    except (PermissionError, OSError):
        return ""


def get_file_type(ext: str):
    """根据扩展名粗分类（DeepSeek 失败时的降级方案）"""
    ext = ext.lower()
    if ext in IMAGE_EXTENSIONS:
        return "图片"
    if ext in ARCHIVE_EXTENSIONS:
        return "压缩包"
    if ext in CODE_EXTENSIONS:
        return "代码"
    if ext in {'.doc', '.docx', '.ppt', '.pptx', '.xls', '.xlsx', '.pdf'}:
        return "办公文档"
    if ext in {'.exe', '.msi', '.dmg', '.pkg'}:
        return "安装包"
    if ext in {'.mp4', '.avi', '.mkv', '.mov'}:
        return "视频"
    if ext in {'.mp3', '.wav', '.flac', '.aac'}:
        return "音频"
    return "其他"


def scan_directory(directory: str, progress_callback=None):
    """
    扫描目录，返回文件列表
    progress_callback(current, total, current_path) 用于 UI 进度
    """
    files = []
    dir_path = Path(directory)

    if not dir_path.exists():
        return files, f"目录不存在: {directory}"

    # 先统计总数
    total = sum(1 for _ in dir_path.rglob('*') if _.is_file())
    if total == 0:
        return files, "目录为空"

    scanned = 0
    for item in dir_path.rglob('*'):
        if item.is_file():
            scanned += 1
            try:
                stat = item.stat()
                ext = item.suffix.lower()
                excerpt = extract_excerpt(str(item))
                file_hash = get_file_hash(str(item))

                files.append({
                    'path': str(item),
                    'name': item.name,
                    'extension': ext,
                    'size': stat.st_size,
                    'mtime': stat.st_mtime,
                    'excerpt': excerpt,
                    'hash': file_hash,
                    'fallback_category': get_file_type(ext),
                })
            except (PermissionError, OSError):
                continue

            if progress_callback:
                progress_callback(scanned, total, item.name)

    return files, None
