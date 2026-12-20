"""
FileSense · 本地智能管家
本地 HTTP 服务 + pywebview 壳 架构（避免 js_api 线程阻塞）
"""
import os
import sys
import json
import threading
import webbrowser
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path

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

from core import db, scanner, deepseek_client, archiver

# ─── 全局状态 ───────────────────────────────────────────
API_KEY = os.environ.get('DEEPSEEK_API_KEY', '')
SCAN_STATE = {'current': 0, 'total': 0, 'path': '', 'running': False}
CLASSIFY_STATE = {'current': 0, 'total': 0, 'running': False}

STATIC_DIR = resource_path('static')
PORT = 8734
WEBVIEW_WINDOW = None  # 保存窗口对象，用于弹系统对话框


# ─── 业务逻辑 ─────────────────────────────────────────────
def do_scan(directory):
    SCAN_STATE['running'] = True
    def run():
        try:
            scan_id = db.create_scan(directory)
            def cb(current, total, path):
                SCAN_STATE.update({'current': current, 'total': total, 'path': path, 'running': True})
            files, error = scanner.scan_directory(directory, cb)
            if error:
                SCAN_STATE['running'] = False
                return
            for f in files:
                db.upsert_file(
                    path=f['path'], name=f['name'], ext=f['extension'],
                    size=f['size'], mtime=f['mtime'],
                    excerpt=f['excerpt'], file_hash=f['hash'], scan_id=scan_id
                )
            dup = db.find_duplicates()
            db.finish_scan(scan_id, len(files), 0, len(dup))
            db.log_action(0, 'scan', directory, f'{len(files)}个文件', 'success')
            SCAN_STATE['running'] = False
            SCAN_STATE['done'] = {'files': len(files), 'duplicates': len(dup)}
        except Exception as e:
            SCAN_STATE['running'] = False
            SCAN_STATE['error'] = str(e)[:200]
    threading.Thread(target=run, daemon=True).start()


def do_classify():
    if not API_KEY:
        return {'success': False, 'error': '请先在设置中配置 DeepSeek API Key'}
    pending = db.get_pending_files(limit=50)
    if not pending:
        return {'success': True, 'total': 0, 'message': '没有待分类的文件'}
    total = len(pending)
    CLASSIFY_STATE.update({'total': total, 'current': 0, 'running': True})
    def run():
        for i, f in enumerate(pending):
            category, tags, sname, conf, status, err = deepseek_client.classify_file(API_KEY, f)
            db.save_classification(f['id'], category, tags, sname, conf, deepseek_client.MODEL, status, err)
            CLASSIFY_STATE['current'] = i + 1
        db.log_action(0, 'classify', f'分类{total}个文件', '', 'success')
        CLASSIFY_STATE['running'] = False
    threading.Thread(target=run, daemon=True).start()
    return {'success': True, 'total': total}


# ─── HTTP 请求处理 ──────────────────────────────────────
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _send_json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_body(self):
        length = int(self.headers.get('Content-Length', 0))
        if length == 0: return {}
        return json.loads(self.rfile.read(length).decode('utf-8'))

    def do_GET(self):
        path = self.path.split('?')[0]
        try:
            if path == '/api/stats':
                return self._send_json(db.get_stats())
            if path == '/api/files':
                return self._send_json({'files': db.get_all_files(200, 0)})
            if path == '/api/duplicates':
                return self._send_json({'groups': db.get_duplicate_groups()})
            if path == '/api/history':
                # 支持 ?type=scan/classify/delete/move 筛选
                qs = self.path.split('?')[1] if '?' in self.path else ''
                from urllib.parse import parse_qs
                params = parse_qs(qs)
                atype = params.get('type', [None])[0]
                return self._send_json({'actions': db.get_action_history(50, atype)})
            if path == '/api/scan_state':
                return self._send_json(SCAN_STATE)
            if path == '/api/classify_state':
                return self._send_json(CLASSIFY_STATE)
            if path == '/api/settings':
                return self._send_json({'api_key': API_KEY})
            # 静态文件
            return self._serve_static(path)
        except Exception as e:
            return self._send_json({'error': str(e)}, 500)

    def do_POST(self):
        body = self._read_body()
        try:
            p = self.path
            if p == '/api/scan':
                do_scan(body.get('dir', ''))
                return self._send_json({'success': True})
            if p == '/api/browse':
                return self._send_json(self._pick_folder())
            if p == '/api/cancel_scan':
                SCAN_STATE['running'] = False
                return self._send_json({'success': True})
            if p == '/api/classify':
                return self._send_json(do_classify())
            if p == '/api/search':
                kw = body.get('keyword', '').strip()
                return self._send_json({'files': db.search_files(kw), 'total': len(db.search_files(kw))})
            if p == '/api/open_file':
                fp = body.get('path', '')
                if not Path(fp).exists():
                    return self._send_json({'success': False, 'error': '文件不存在'})
                os.startfile(fp)
                return self._send_json({'success': True})
            if p == '/api/archive':
                base = body.get('base', '')
                files = db.get_all_files(500)
                moved, errors = 0, []
                for f in files:
                    if not f.get('category'): continue
                    folder = archiver.create_category_folder(base, f['category'])
                    ok, err, np = archiver.move_file(f['id'], f['path'], folder)
                    if ok: moved += 1; db.log_action(f['id'], 'move', f['path'], np, 'success')
                    else: errors.append({'file': f['name'], 'error': err})
                return self._send_json({'success': True, 'moved': moved, 'errors': errors})
            if p == '/api/clean_duplicates':
                groups = db.get_duplicate_groups()
                deleted, errors = 0, []
                for g in groups:
                    paths = g.get('paths', '').split('||')
                    # 保留第一个，删除其余
                    for fp in paths[1:]:
                        if not fp or not Path(fp).exists(): continue
                        ok, err = archiver.delete_file(0, fp)
                        if ok:
                            deleted += 1
                            db.log_action(0, 'delete', fp, '', 'success')
                        else: errors.append({'file': Path(fp).name, 'error': err})
                return self._send_json({'success': True, 'deleted': deleted, 'errors': errors})
            if p == '/api/settings':
                global API_KEY
                API_KEY = body.get('api_key', '').strip()
                return self._send_json({'success': True, 'message': '设置已保存'})
            return self._send_json({'error': 'unknown'}, 404)
        except Exception as e:
            return self._send_json({'error': str(e)}, 500)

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
            if folder:
                return {'path': folder}
            return {'path': ''}
        except Exception as e:
            return {'path': '', 'error': str(e)}

    def _serve_static(self, path):
        if path == '/' or path == '/index.html':
            fp = STATIC_DIR / 'index.html'
        else:
            fp = STATIC_DIR / path.lstrip('/')
        if not fp.exists():
            self.send_response(404); self.end_headers(); return
        ct = 'text/html; charset=utf-8' if fp.suffix == '.html' else \
             'image/jpeg' if fp.suffix in ('.jpg','.jpeg') else \
             'text/css' if fp.suffix == '.css' else 'application/javascript'
        data = fp.read_bytes()
        self.send_response(200)
        self.send_header('Content-Type', ct)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


# ─── 启动 ───────────────────────────────────────────────
def main():
    db.init_db()
    server = HTTPServer(('127.0.0.1', PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    import webview
    webview.create_window(
        'FileSense · 本地智能管家',
        f'http://127.0.0.1:{PORT}/',
        width=1280, height=820, min_size=(960, 640),
        background_color='#ffe8d6',
    )
    webview.start()


if __name__ == '__main__':
    main()
