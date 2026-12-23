"""
FileSense · 归档执行器
执行文件重命名、移动、删除重复文件、撤销归档
"""
import os
import shutil
from pathlib import Path


def rename_file(file_id: int, old_path: str, new_name: str):
    """
    重命名文件
    返回 (success, error_msg, new_path)
    """
    try:
        path = Path(old_path)
        new_path = path.parent / new_name
        # 确保新文件名带扩展名
        if not new_path.suffix:
            new_path = new_path.with_suffix(path.suffix)

        if new_path.exists():
            return False, f"目标文件已存在: {new_name}", None

        os.rename(old_path, str(new_path))
        return True, None, str(new_path)
    except PermissionError:
        return False, "文件被占用或权限不足，无法重命名", None
    except OSError as e:
        return False, f"重命名失败: {str(e)[:100]}", None


def move_file(file_id: int, old_path: str, target_dir: str):
    """
    移动文件到目标目录
    返回 (success, error_msg, new_path)
    """
    try:
        target = Path(target_dir)
        target.mkdir(parents=True, exist_ok=True)
        new_path = target / Path(old_path).name

        if new_path.exists():
            return False, f"目标位置已有同名文件: {new_path.name}", None

        shutil.move(old_path, str(new_path))
        return True, None, str(new_path)
    except PermissionError:
        return False, "文件被占用或权限不足，无法移动", None
    except OSError as e:
        return False, f"移动失败: {str(e)[:100]}", None


def restore_file(current_path: str, original_path: str):
    """
    撤销归档：把文件移回归档前的路径
    返回 (success, error_msg, new_path)
    """
    src, dst = Path(current_path), Path(original_path)
    if not src.exists():
        return False, "文件已不在归档位置", None
    if dst.exists():
        return False, "原位置已存在同名文件", None
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        return True, None, str(dst)
    except PermissionError:
        return False, "文件被占用或权限不足，无法还原", None
    except OSError as e:
        return False, f"还原失败: {str(e)[:100]}", None


def delete_file(file_id: int, path: str):
    """
    删除文件（用于清理重复文件），优先移入回收站
    返回 (success, error_msg)
    """
    try:
        try:
            from send2trash import send2trash
            send2trash(path)
        except ImportError:
            os.remove(path)
        return True, None
    except PermissionError:
        return False, "文件被占用，无法删除"
    except OSError as e:
        return False, f"删除失败: {str(e)[:100]}"


def create_category_folder(base_dir: str, category: str):
    """
    根据分类名创建归档文件夹
    返回文件夹路径
    """
    safe_name = category.replace('/', '_').replace('\\', '_')
    folder = Path(base_dir) / "FileSense归档" / safe_name
    folder.mkdir(parents=True, exist_ok=True)
    return str(folder)
