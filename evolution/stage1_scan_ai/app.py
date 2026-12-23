"""
FileSense · 本地智能管家
本地 HTTP 服务 + pywebview 壳 架构（避免 js_api 线程阻塞）
"""
import os
import sys
import json
import time
import secrets
import threading
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs

# ─── 冻结感知路径解析 ──────────────────────────────────
def resource_path(relative):
    if getattr(sys, 'frozen', False):
        base = Path(sys._MEIPASS)
    else:
        base = Path(__file__).parent
    return base / relative

if getattr(sys, 'frozen', False):
    sys.path.insert(0, sys._MEIPASS)
else:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# ─── 功能演进示例配置（非历史版本）────────────────────
DEMO_STAGE = 1
DEMO_TITLE = '阶段 1：扫描索引与 AI 分类'
DEMO_HOME = Path.home() / '.filesense_evolution' / 'stage1'
os.environ['FILESENSE_HOME'] = str(DEMO_HOME)
STAGE_BLOCKED_GET = {'/api/duplicates', '/api/history', '/api/schedule'}
STAGE_BLOCKED_POST = {'/api/schedule', '/api/rename_file', '/api/undo_archive', '/api/apply_rename', '/api/cancel_scan', '/api/archive', '/api/clean_duplicates', '/api/search'}

from core import db, scanner, deepseek_client, archiver, query_parser

# ─── 配置持久化 ────────────────────────────────────────
CONFIG_PATH = Path(os.environ.get('FILESENSE_HOME', str(Path.home() / '.filesense'))) / 'config.json'


def load_config():
    try:
        return json.loads(CONFIG_PATH.read_text('utf-8'))
    except (OSError, ValueError):
        return {}


def save_config(cfg):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False), 'utf-8')


# ─── 定时扫描配置 ──────────────────────────────────────
DEFAULT_SCHEDULE = {'enabled': False, 'directory': '', 'interval_hours': 24, 'last_run': ''}


def get_schedule():
    sched = dict(DEFAULT_SCHEDULE)
    sched.update(load_config().get('schedule') or {})
    return sched


def schedule_info():
    sched = get_schedule()
    next_run = ''
    if sched['enabled'] and sched['last_run']:
        try:
            hours = max(1, int(sched['interval_hours']))
            next_run = (datetime.fromisoformat(sched['last_run']) + timedelta(hours=hours)).isoformat()
        except (TypeError, ValueError):
            next_run = ''
    return {**sched, 'next_run': next_run}


def scheduler_loop():
    """每 30 秒检查一次是否到点，到点则执行增量扫描"""
    while True:
        try:
            sched = get_schedule()
            if sched['enabled'] and sched['directory'] and not SCAN_STATE['running']:
                interval = max(1, int(sched.get('interval_hours') or 24))
                last_run = sched.get('last_run')
                due = True
                if last_run:
                    try:
                        due = datetime.now() - datetime.fromisoformat(last_run) >= timedelta(hours=interval)
                    except ValueError:
                        due = True
                if due:
                    cfg = load_config()
                    cfg['schedule'] = {**sched, 'last_run': datetime.now().isoformat()}
                    save_config(cfg)
                    do_scan(sched['directory'], incremental=True)
        except Exception:
            pass
        time.sleep(30)


# ─── 全局状态 ───────────────────────────────────────────
API_KEY = os.environ.get('DEEPSEEK_API_KEY') or load_config().get('api_key', '')
TOKEN = secrets.token_urlsafe(18)          # 本地接口鉴权令牌，防止任意网页调用
SCAN_STATE = {'current': 0, 'total': 0, 'path': '', 'running': False,
              'cancel': False, 'done': None, 'error': None, 'cancelled': False}
CLASSIFY_STATE = {'current': 0, 'total': 0, 'running': False}

STATIC_DIR = resource_path('static')
PORT = 8735

CONTENT_TYPES = {
    '.html': 'text/html; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.js': 'application/javascript; charset=utf-8',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.png': 'image/png',
    '.svg': 'image/svg+xml',
    '.ico': 'image/x-icon',
}


# ─── 业务逻辑 ─────────────────────────────────────────────
def do_scan(directory, incremental=False):
    if SCAN_STATE['running']:
        return {'success': False, 'error': '扫描正在进行中'}
    SCAN_STATE.update({'running': True, 'cancel': False, 'done': None,
                       'error': None, 'cancelled': False, 'current': 0, 'total': 0})

    def run():
        try:
            scan_id = db.create_scan(directory)

            def cb(current, total, path):
                SCAN_STATE.update({'current': current, 'total': total, 'path': path})

            known = db.get_index_map(directory) if incremental else None
            files, error = scanner.scan_directory(
                directory, cb, lambda: SCAN_STATE['cancel'], known)
            if error:
                SCAN_STATE.update({'running': False, 'error': error})
                return

            updated = skipped = 0
            for f in files:
                if f.get('unchanged'):
                    skipped += 1
                    continue
                db.upsert_file(
                    path=f['path'], name=f['name'], ext=f['extension'],
                    size=f['size'], mtime=f['mtime'],
                    excerpt=f['excerpt'], file_hash=f['hash'], scan_id=scan_id
                )
                updated += 1

            removed = 0
            if incremental:
                removed = db.delete_missing_files(directory, {f['path'] for f in files})

            dup = db.find_duplicates()
            db.finish_scan(scan_id, len(files), 0, len(dup))
            db.log_action(None, 'scan', directory,
                          f'{len(files)}个文件（更新{updated} 跳过{skipped}）')
            SCAN_STATE.update({'running': False, 'done': {
                'files': len(files), 'updated': updated, 'skipped': skipped,
                'removed': removed, 'duplicates': len(dup), 'incremental': incremental}})
        except scanner.ScanCancelled:
            SCAN_STATE.update({'running': False, 'cancelled': True})
        except Exception as e:
            SCAN_STATE.update({'running': False, 'error': str(e)[:200]})

    threading.Thread(target=run, daemon=True).start()
    return {'success': True}


def do_classify():
    if not API_KEY:
        return {'success': False, 'error': '请先在设置中配置 DeepSeek API Key'}
    if CLASSIFY_STATE['running']:
        return {'success': False, 'error': '分类任务正在进行中'}
    pending = db.get_pending_files(limit=50)
    if not pending:
        return {'success': True, 'total': 0}
    total = len(pending)
    CLASSIFY_STATE.update({'total': total, 'current': 0, 'running': True})

    def run():
        try:
            batch_size = deepseek_client.BATCH_SIZE
            for start in range(0, total, batch_size):
                batch = pending[start:start + batch_size]
                results = deepseek_client.classify_files(API_KEY, batch)
                for f, (cat, tags, sname, conf, status, err) in zip(batch, results):
                    db.save_classification(f['id'], cat, tags, sname, conf,
                                           deepseek_client.MODEL, status, err)
                CLASSIFY_STATE['current'] = min(start + batch_size, total)
            db.log_action(None, 'classify', f'分类 {total} 个文件', '')
        except Exception as e:
            db.log_action(None, 'classify', '分类失败', str(e)[:200], 'failed')
        finally:
            CLASSIFY_STATE['running'] = False

    threading.Thread(target=run, daemon=True).start()
    return {'success': True, 'total': total}


def do_archive(base):
    """把已分类文件批量归档，返回 (moved, errors)"""
    files = db.get_all_files(limit=1000000)
    moved, errors = 0, []
    for f in files:
        if not f.get('category') or not f.get('path'):
            continue
        if not Path(f['path']).exists():
            continue
        folder = archiver.create_category_folder(base, f['category'])
        ok, err, new_path = archiver.move_file(f['id'], f['path'], folder)
        if ok:
            moved += 1
            db.log_action(f['id'], 'move', f['path'], new_path)
            db.update_file_path(f['id'], new_path, Path(new_path).name)
        else:
            errors.append({'file': f['name'], 'error': err})
    return moved, errors


def do_rename(ids=None):
    """把 AI 建议的文件名批量应用到真实文件"""
    files = db.get_all_files(limit=1000000)
    if ids:
        wanted = set(int(i) for i in ids)
        files = [f for f in files if f['id'] in wanted]
    renamed, errors = 0, []
    for f in files:
        suggested = (f.get('suggested_name') or '').strip()
        if not suggested or not Path(f['path']).exists():
            continue
        ok, err, new_path = archiver.rename_file(f['id'], f['path'], suggested)
        if ok:
            renamed += 1
            db.log_action(f['id'], 'rename', f['path'], new_path)
            db.update_file_path(f['id'], new_path, Path(new_path).name)
        else:
            errors.append({'file': f['name'], 'error': err})
    return renamed, errors


# ─── HTTP 请求处理 ──────────────────────────────────────
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send_json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_body(self):
        length = int(self.headers.get('Content-Length', 0))
        if length == 0:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode('utf-8'))
        except ValueError:
            return {}

    def _authorized(self):
        # 自定义头会触发浏览器的 CORS 预检，外部网页无法伪造 -> 防 CSRF
        return self.headers.get('X-FS-Token') == TOKEN

    def do_GET(self):
        path, _, qs = self.path.partition('?')
        if path in STAGE_BLOCKED_GET:
            return self._send_json({'error': '该功能属于后续演进阶段', 'stage': DEMO_STAGE}, 403)
        try:
            if path == '/api/stats':
                return self._send_json(db.get_stats())
            if path == '/api/files':
                p = parse_qs(qs)
                sort = p.get('sort', ['modified'])[0]
                category = p.get('category', [None])[0] or None
                keyword = p.get('keyword', [None])[0] or None
                limit = max(1, min(int(p.get('limit', ['30'])[0]), 500))
                offset = max(0, int(p.get('offset', ['0'])[0]))
                files, total = db.get_files(limit, offset, category, sort, keyword)
                return self._send_json({'files': files, 'total': total,
                                        'limit': limit, 'offset': offset})
            if path == '/api/categories':
                return self._send_json({'categories': db.get_categories()})
            if path == '/api/duplicates':
                return self._send_json({'groups': db.get_duplicate_groups()})
            if path == '/api/history':
                p = parse_qs(qs)
                atype = p.get('type', [None])[0] or None
                return self._send_json({'actions': db.get_action_history(80, atype)})
            if path == '/api/scan_state':
                return self._send_json(SCAN_STATE)
            if path == '/api/classify_state':
                return self._send_json(CLASSIFY_STATE)
            if path == '/api/settings':
                return self._send_json({'api_key': API_KEY})
            if path == '/api/schedule':
                return self._send_json(schedule_info())
            return self._serve_static(path)
        except Exception as e:
            return self._send_json({'error': str(e)}, 500)

    def do_POST(self):
        if not self._authorized():
            return self._send_json({'success': False, 'error': '未授权请求'}, 403)
        body = self._read_body()
        p = self.path.partition('?')[0]
        if p in STAGE_BLOCKED_POST:
            return self._send_json({'success': False, 'error': '该功能属于后续演进阶段', 'stage': DEMO_STAGE}, 403)
        try:
            if p == '/api/scan':
                return self._send_json(do_scan(body.get('dir', ''), bool(body.get('incremental')) and DEMO_STAGE >= 3))
            if p == '/api/browse':
                return self._send_json(self._pick_folder())
            if p == '/api/cancel_scan':
                SCAN_STATE['cancel'] = True
                return self._send_json({'success': True})
            if p == '/api/classify':
                return self._send_json(do_classify())
            if p == '/api/search':
                kw = body.get('keyword', '').strip()
                parsed = query_parser.parse(kw)
                files = db.search_files(kw, parsed)
                return self._send_json({'files': files, 'total': len(files), 'parsed': parsed})
            if p == '/api/open_file':
                fp = body.get('path', '')
                if not Path(fp).exists():
                    return self._send_json({'success': False, 'error': '文件不存在'})
                os.startfile(fp)
                return self._send_json({'success': True})
            if p == '/api/archive':
                moved, errors = do_archive(body.get('base', ''))
                return self._send_json({'success': True, 'moved': moved, 'errors': errors})
            if p == '/api/undo_archive':
                return self._send_json(self._undo(int(body.get('id', 0))))
            if p == '/api/apply_rename':
                ids = body.get('ids') if not body.get('all') else None
                renamed, errors = do_rename(ids)
                return self._send_json({'success': True, 'renamed': renamed, 'errors': errors})
            if p == '/api/rename_file':
                return self._send_json(self._rename_one(body.get('id'), body.get('name', '')))
            if p == '/api/clean_duplicates':
                return self._send_json(self._clean_duplicates())
            if p == '/api/settings':
                global API_KEY
                API_KEY = body.get('api_key', '').strip()
                cfg = load_config()
                cfg['api_key'] = API_KEY
                save_config(cfg)
                return self._send_json({'success': True, 'message': '设置已保存'})
            if p == '/api/schedule':
                cfg = load_config()
                cfg['schedule'] = {
                    'enabled': bool(body.get('enabled')),
                    'directory': (body.get('directory') or '').strip(),
                    'interval_hours': max(1, min(int(body.get('interval_hours') or 24), 168)),
                    'last_run': (cfg.get('schedule') or {}).get('last_run', ''),
                }
                save_config(cfg)
                return self._send_json({'success': True, 'message': '定时扫描设置已保存',
                                        'schedule': schedule_info()})
            return self._send_json({'error': 'unknown'}, 404)
        except Exception as e:
            return self._send_json({'success': False, 'error': str(e)}, 500)

    def _undo(self, action_id):
        action = db.get_action(action_id)
        if not action:
            return {'success': False, 'error': '记录不存在'}
        if action['action_type'] != 'move':
            return {'success': False, 'error': '只有归档操作可以撤销'}
        if action['undone']:
            return {'success': False, 'error': '该操作已撤销过'}
        ok, err, new_path = archiver.restore_file(action['to_path'], action['from_path'])
        if not ok:
            return {'success': False, 'error': err}
        db.mark_action_undone(action_id)
        if action['file_id']:
            db.update_file_path(action['file_id'], new_path, Path(new_path).name)
        return {'success': True, 'path': new_path}

    def _rename_one(self, file_id, name):
        if not file_id or not name.strip():
            return {'success': False, 'error': '参数不完整'}
        f = db.get_file(int(file_id))
        if not f:
            return {'success': False, 'error': '文件记录不存在'}
        if not Path(f['path']).exists():
            return {'success': False, 'error': '文件已不在原位置'}
        ok, err, new_path = archiver.rename_file(f['id'], f['path'], name.strip())
        if not ok:
            return {'success': False, 'error': err}
        db.log_action(f['id'], 'rename', f['path'], new_path)
        new_name = Path(new_path).name
        db.update_file_path(f['id'], new_path, new_name)
        return {'success': True, 'name': new_name}

    def _clean_duplicates(self):
        groups = db.get_duplicate_groups()
        deleted, errors = 0, []
        for g in groups:
            paths = [p for p in (g.get('paths') or '').split('||') if p]
            for fp in paths[1:]:          # 每组保留第一份
                if not Path(fp).exists():
                    continue
                ok, err = archiver.delete_file(None, fp)
                if ok:
                    deleted += 1
                    db.delete_file_record(fp)
                    db.log_action(None, 'delete', fp, '')
                else:
                    errors.append({'file': Path(fp).name, 'error': err})
        db.find_duplicates()
        return {'success': True, 'deleted': deleted, 'errors': errors}

    def _pick_folder(self):
        """用 tkinter 弹系统文件夹选择框"""
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            root.attributes('-topmost', True)
            folder = filedialog.askdirectory(title='选择要扫描的文件夹')
            root.destroy()
            return {'path': folder or ''}
        except Exception as e:
            return {'path': '', 'error': str(e)}

    def _serve_static(self, path):
        if path in ('/', '/index.html'):
            fp = STATIC_DIR / 'index.html'
        else:
            fp = (STATIC_DIR / path.lstrip('/')).resolve()
            if STATIC_DIR.resolve() not in fp.parents:
                self.send_response(404)
                self.end_headers()
                return
        if not fp.exists() or not fp.is_file():
            self.send_response(404)
            self.end_headers()
            return
        data = fp.read_bytes()
        if fp.name == 'index.html':
            data = data.replace(b'__FS_TOKEN_VALUE__', TOKEN.encode())
        self.send_response(200)
        self.send_header('Content-Type', CONTENT_TYPES.get(fp.suffix.lower(), 'application/octet-stream'))
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


# ─── 系统托盘 ───────────────────────────────────────────
def start_tray(window):
    """托盘常驻：关闭窗口时收进托盘；缺少 pystray/Pillow 时静默跳过"""
    try:
        import pystray
        from PIL import Image
    except ImportError:
        return False
    try:
        image = Image.open(str(resource_path('static/brand-icon-warm.jpg')))
    except Exception:
        return False

    def show_window(icon=None, item=None):
        try:
            window.show()
            window.restore()
        except Exception:
            pass

    def quit_app(icon, item):
        try:
            icon.stop()
            window.destroy()
        except Exception:
            pass

    menu = pystray.Menu(
        pystray.MenuItem('显示主窗口', show_window, default=True),
        pystray.MenuItem('退出 FileSense', quit_app),
    )
    icon = pystray.Icon('FileSense', image, 'FileSense · 本地智能管家', menu)
    threading.Thread(target=icon.run, daemon=True).start()

    def on_closing():
        window.hide()
        return False        # 阻止退出，收进托盘

    window.events.closing += on_closing
    return True


# ─── 运行环境自检 ───────────────────────────────────────
WEBVIEW2_GUID = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'


def webview2_available():
    """检查 Edge WebView2 运行时是否已安装（pywebview 6 必需）"""
    import winreg
    locations = [
        (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\\' + WEBVIEW2_GUID),
        (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\EdgeUpdate\Clients\\' + WEBVIEW2_GUID),
        (winreg.HKEY_CURRENT_USER, r'SOFTWARE\Microsoft\EdgeUpdate\Clients\\' + WEBVIEW2_GUID),
    ]
    for root, path in locations:
        try:
            with winreg.OpenKey(root, path) as key:
                version, _ = winreg.QueryValueEx(key, 'pv')
                if version and version != '0.0.0.0':
                    return True
        except OSError:
            continue
    return False


def show_runtime_help():
    """缺少 WebView2 时给出可操作的提示，并尝试拉起安装程序"""
    base = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).parent
    setup = base / 'MicrosoftEdgeWebview2Setup.exe'
    msg = ('缺少 Microsoft Edge WebView2 运行时，界面无法启动。\n\n'
           '请先安装同目录下的 MicrosoftEdgeWebview2Setup.exe，再重新打开 FileSense。')
    if setup.exists():
        try:
            os.startfile(str(setup))
            msg += '\n\n已自动为你启动安装程序。'
        except OSError:
            pass
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        root.attributes('-topmost', True)
        messagebox.showinfo('FileSense · 运行环境检查', msg)
        root.destroy()
    except Exception:
        print(msg)


# ─── 启动 ───────────────────────────────────────────────
def main():
    db.init_db()
    if not webview2_available():
        show_runtime_help()
        return
    server = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=scheduler_loop, daemon=True).start()

    import webview
    window = webview.create_window(
        f'FileSense · {DEMO_TITLE}',
        f'http://127.0.0.1:{PORT}/',
        width=1280, height=820, min_size=(960, 640),
        background_color='#ffe8d6',
    )
    try:
        start_tray(window)
    except Exception:
        pass
    webview.start()


if __name__ == '__main__':
    main()
