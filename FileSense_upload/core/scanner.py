"""
FileSense · 文件扫描器
扫描本地目录，提取元数据 + 文本摘要 + MD5
"""
import hashlib
from pathlib import Path

# 文本类文件（可提取内容摘要）
TEXT_EXTENSIONS = {'.txt', '.md', '.csv', '.json', '.py', '.js', '.html', '.css', '.java', '.c', '.cpp'}
# 二进制文档：需要对应的解析库才能取正文
DOC_EXTENSIONS = {'.pdf', '.docx', '.pptx', '.xlsx'}
IMAGE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.svg'}
ARCHIVE_EXTENSIONS = {'.zip', '.rar', '.7z', '.tar', '.gz'}
CODE_EXTENSIONS = {'.py', '.js', '.html', '.css', '.java', '.c', '.cpp', '.go', '.rs', '.ts'}

# 不超过该大小的文件总是算哈希（保证唯一文件也能被去重命中）
HASH_ALWAYS_MAX = 50 * 1024 * 1024


class ScanCancelled(Exception):
    """用户取消扫描"""
    pass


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


def _pdf_excerpt(path: str, max_chars: int):
    try:
        from pypdf import PdfReader
    except ImportError:
        try:
            from PyPDF2 import PdfReader
        except ImportError:
            return ""
    try:
        reader = PdfReader(path)
        text = ""
        for page in reader.pages[:3]:
            text += (page.extract_text() or "") + "\n"
            if len(text) >= max_chars:
                break
        return text[:max_chars]
    except Exception:
        return ""


def _docx_excerpt(path: str, max_chars: int):
    try:
        from docx import Document
    except ImportError:
        return ""
    try:
        doc = Document(path)
        text = "\n".join(p.text for p in doc.paragraphs if p.text.strip())
        return text[:max_chars]
    except Exception:
        return ""


def _zip_office_excerpt(path: str, max_chars: int):
    """pptx / xlsx 无专用库时的通用方案：直接从 zip 里抽 XML 文本"""
    import re
    import zipfile
    pattern = re.compile(r'<a:t>([^<]*)</a:t>|<t[^>]*>([^<]*)</t>')
    try:
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if n.endswith('.xml') and ('slide' in n or 'sharedStrings' in n)]
            parts = []
            for n in names[:5]:
                raw = z.read(n).decode('utf-8', errors='ignore')
                parts += [a or b for a, b in pattern.findall(raw)]
                if sum(len(p) for p in parts) >= max_chars:
                    break
            return " ".join(parts)[:max_chars]
    except Exception:
        return ""


def extract_excerpt(path: str, max_chars=500):
    """提取文本类文件前 N 字符作为内容摘要"""
    ext = Path(path).suffix.lower()
    if ext in DOC_EXTENSIONS:
        stem = Path(path).stem
        if ext == '.pdf':
            return _pdf_excerpt(path, max_chars) or f"[PDF文档] {stem}"
        if ext == '.docx':
            return _docx_excerpt(path, max_chars) or f"[Word文档] {stem}"
        return _zip_office_excerpt(path, max_chars) or f"[Office文档] {stem}"
    if ext not in TEXT_EXTENSIONS:
        return ""
    try:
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


def scan_directory(directory: str, progress_callback=None, should_cancel=None, known=None):
    """
    扫描目录，返回 (文件列表, 错误信息)
    progress_callback(current, total, current_path) 用于 UI 进度
    should_cancel() 返回 True 时抛出 ScanCancelled
    known: {path: (size, mtime)}，命中且未变化的文件标记 unchanged=True 并跳过哈希/摘要
    """
    files = []
    dir_path = Path(directory)
    known = known or {}

    if not dir_path.exists():
        return files, f"目录不存在: {directory}"
    if not dir_path.is_dir():
        return files, f"不是文件夹: {directory}"

    # 单遍遍历：同时收集路径和 stat，避免为统计总数再走一次目录树
    entries = []
    try:
        for item in dir_path.rglob('*'):
            if should_cancel and should_cancel():
                raise ScanCancelled()
            try:
                if item.is_file():
                    entries.append((item, item.stat()))
            except (PermissionError, OSError):
                continue
    except OSError as e:
        return files, f"目录读取失败: {str(e)[:100]}"

    total = len(entries)
    if total == 0:
        return files, "目录为空"

    # 大小预筛：大小唯一的文件不可能重复，无需计算哈希（大文件尤其省时间）
    size_count = {}
    for _, st in entries:
        size_count[st.st_size] = size_count.get(st.st_size, 0) + 1

    for scanned, (item, st) in enumerate(entries, start=1):
        if should_cancel and should_cancel():
            raise ScanCancelled()
        path = str(item)
        ext = item.suffix.lower()
        prev = known.get(path)
        if prev and prev[0] == st.st_size and abs(prev[1] - st.st_mtime) < 1:
            # 增量扫描：大小与修改时间都没变，跳过读文件
            files.append({
                'path': path,
                'name': item.name,
                'extension': ext,
                'size': st.st_size,
                'mtime': st.st_mtime,
                'excerpt': None,
                'hash': None,
                'fallback_category': None,
                'unchanged': True,
            })
        else:
            need_hash = size_count.get(st.st_size, 0) > 1 or st.st_size <= HASH_ALWAYS_MAX
            files.append({
                'path': path,
                'name': item.name,
                'extension': ext,
                'size': st.st_size,
                'mtime': st.st_mtime,
                'excerpt': extract_excerpt(path),
                'hash': get_file_hash(path) if need_hash else None,
                'fallback_category': get_file_type(ext),
                'unchanged': False,
            })
        if progress_callback:
            progress_callback(scanned, total, item.name)

    return files, None
