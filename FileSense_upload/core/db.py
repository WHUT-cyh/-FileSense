"""
FileSense · SQLite 数据库层
5 张表：files / ai_classifications / duplicate_groups / archive_actions / scan_history
"""
import sqlite3
import json
from datetime import datetime
from pathlib import Path

DB_PATH = Path.home() / ".filesense" / "filesense.db"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)


def get_conn():
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    conn = get_conn()
    c = conn.cursor()

    c.executescript("""
    CREATE TABLE IF NOT EXISTS files (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        path TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        extension TEXT,
        size INTEGER,
        modified_at DATETIME,
        content_excerpt TEXT,
        hash TEXT,
        scan_id INTEGER,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS ai_classifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        file_id INTEGER NOT NULL,
        category TEXT,
        tags TEXT,
        suggested_name TEXT,
        confidence REAL,
        model_version TEXT,
        status TEXT DEFAULT 'pending',
        error_msg TEXT,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (file_id) REFERENCES files(id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS duplicate_groups (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        hash TEXT NOT NULL,
        similarity REAL DEFAULT 1.0,
        file_ids TEXT NOT NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS archive_actions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        file_id INTEGER NOT NULL,
        action_type TEXT NOT NULL,
        from_path TEXT,
        to_path TEXT,
        status TEXT DEFAULT 'success',
        error_msg TEXT,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (file_id) REFERENCES files(id)
    );

    CREATE TABLE IF NOT EXISTS scan_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        directory TEXT NOT NULL,
        files_scanned INTEGER DEFAULT 0,
        files_classified INTEGER DEFAULT 0,
        duplicates_found INTEGER DEFAULT 0,
        started_at DATETIME,
        finished_at DATETIME
    );

    CREATE INDEX IF NOT EXISTS idx_files_hash ON files(hash);
    CREATE INDEX IF NOT EXISTS idx_files_ext ON files(extension);
    CREATE INDEX IF NOT EXISTS idx_ai_status ON ai_classifications(status);
    CREATE INDEX IF NOT EXISTS idx_ai_category ON ai_classifications(category);
    """)

    conn.commit()
    conn.close()


# ─── 文件索引 ───────────────────────────────────────────

def upsert_file(path: str, name: str, ext: str, size: int, mtime: float, excerpt: str, file_hash: str, scan_id: int):
    conn = get_conn()
    conn.execute("""
        INSERT INTO files (path, name, extension, size, modified_at, content_excerpt, hash, scan_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(path) DO UPDATE SET
            name=excluded.name, size=excluded.size, modified_at=excluded.modified_at,
            content_excerpt=excluded.content_excerpt, hash=excluded.hash, scan_id=excluded.scan_id
    """, (path, name, ext, size, datetime.fromtimestamp(mtime).isoformat(), excerpt[:1000], file_hash, scan_id))
    conn.commit()
    row = conn.execute("SELECT id FROM files WHERE path=?", (path,)).fetchone()
    conn.close()
    return row["id"] if row else None


def get_all_files(limit=200, offset=0, category=None):
    conn = get_conn()
    if category:
        rows = conn.execute("""
            SELECT f.*, a.category, a.tags, a.suggested_name, a.confidence, a.status as ai_status
            FROM files f LEFT JOIN ai_classifications a ON f.id = a.file_id
            WHERE a.category = ?
            ORDER BY f.modified_at DESC LIMIT ? OFFSET ?
        """, (category, limit, offset)).fetchall()
    else:
        rows = conn.execute("""
            SELECT f.*, a.category, a.tags, a.suggested_name, a.confidence, a.status as ai_status
            FROM files f LEFT JOIN ai_classifications a ON f.id = a.file_id
            ORDER BY f.modified_at DESC LIMIT ? OFFSET ?
        """, (limit, offset)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def search_files(keyword: str):
    conn = get_conn()
    kw = f"%{keyword}%"
    rows = conn.execute("""
        SELECT f.*, a.category, a.tags, a.suggested_name, a.confidence
        FROM files f LEFT JOIN ai_classifications a ON f.id = a.file_id
        WHERE f.name LIKE ? OR f.content_excerpt LIKE ? OR a.category LIKE ? OR a.tags LIKE ?
        ORDER BY f.modified_at DESC LIMIT 100
    """, (kw, kw, kw, kw)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ─── AI 分类 ───────────────────────────────────────────

def save_classification(file_id: int, category: str, tags: list, suggested_name: str, confidence: float, model: str, status: str = "success", error: str = None):
    conn = get_conn()
    # 先删掉旧记录
    conn.execute("DELETE FROM ai_classifications WHERE file_id=?", (file_id,))
    conn.execute("""
        INSERT INTO ai_classifications (file_id, category, tags, suggested_name, confidence, model_version, status, error_msg)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (file_id, category, json.dumps(tags, ensure_ascii=False), suggested_name, confidence, model, status, error))
    conn.commit()
    conn.close()


def get_pending_files(limit=50):
    conn = get_conn()
    rows = conn.execute("""
        SELECT f.* FROM files f
        LEFT JOIN ai_classifications a ON f.id = a.file_id
        WHERE a.id IS NULL OR a.status = 'failed'
        ORDER BY f.modified_at DESC LIMIT ?
    """, (limit,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ─── 重复检测 ───────────────────────────────────────────

def find_duplicates():
    conn = get_conn()
    conn.execute("DELETE FROM duplicate_groups")
    rows = conn.execute("""
        SELECT hash, GROUP_CONCAT(id) as file_ids, COUNT(*) as cnt
        FROM files WHERE hash IS NOT NULL AND hash != ''
        GROUP BY hash HAVING cnt > 1
    """).fetchall()
    for r in rows:
        conn.execute("INSERT INTO duplicate_groups (hash, similarity, file_ids) VALUES (?, 1.0, ?)",
                     (r["hash"], r["file_ids"]))
    conn.commit()
    groups = conn.execute("SELECT * FROM duplicate_groups ORDER BY created_at DESC").fetchall()
    conn.close()
    return [dict(g) for g in groups]


def get_duplicate_groups():
    conn = get_conn()
    rows = conn.execute("""
        SELECT g.*, GROUP_CONCAT(f.name, '||') as names, GROUP_CONCAT(f.path, '||') as paths
        FROM duplicate_groups g
        JOIN files f ON ',' || g.file_ids || ',' LIKE '%,' || f.id || ',%'
        GROUP BY g.id ORDER BY g.created_at DESC
    """).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ─── 归档操作 ───────────────────────────────────────────

def log_action(file_id: int, action_type: str, from_path: str, to_path: str, status: str = "success", error: str = None):
    conn = get_conn()
    conn.execute("""
        INSERT INTO archive_actions (file_id, action_type, from_path, to_path, status, error_msg)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (file_id, action_type, from_path, to_path, status, error))
    conn.commit()
    conn.close()


def get_action_history(limit=50, action_type=None):
    conn = get_conn()
    if action_type:
        rows = conn.execute("""
            SELECT a.*, f.name FROM archive_actions a
            LEFT JOIN files f ON a.file_id = f.id
            WHERE a.action_type = ?
            ORDER BY a.created_at DESC LIMIT ?
        """, (action_type, limit)).fetchall()
    else:
        rows = conn.execute("""
            SELECT a.*, f.name FROM archive_actions a
            LEFT JOIN files f ON a.file_id = f.id
            ORDER BY a.created_at DESC LIMIT ?
        """, (limit,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ─── 扫描历史 ───────────────────────────────────────────

def create_scan(directory: str):
    conn = get_conn()
    cur = conn.execute("INSERT INTO scan_history (directory, started_at) VALUES (?, ?)",
                       (directory, datetime.now().isoformat()))
    conn.commit()
    sid = cur.lastrowid
    conn.close()
    return sid


def finish_scan(scan_id: int, scanned: int, classified: int, duplicates: int):
    conn = get_conn()
    conn.execute("""
        UPDATE scan_history SET files_scanned=?, files_classified=?, duplicates_found=?, finished_at=?
        WHERE id=?
    """, (scanned, classified, duplicates, datetime.now().isoformat(), scan_id))
    conn.commit()
    conn.close()


def get_scan_history(limit=10):
    conn = get_conn()
    rows = conn.execute("SELECT * FROM scan_history ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ─── 仪表盘统计 ───────────────────────────────────────────

def get_stats():
    conn = get_conn()
    stats = {}
    stats["total_files"] = conn.execute("SELECT COUNT(*) as c FROM files").fetchone()["c"]
    stats["classified"] = conn.execute("SELECT COUNT(*) as c FROM ai_classifications WHERE status='success'").fetchone()["c"]
    stats["duplicates"] = conn.execute("SELECT COUNT(*) as c FROM duplicate_groups").fetchone()["c"]
    stats["categories"] = [dict(r) for r in conn.execute(
        "SELECT category, COUNT(*) as cnt FROM ai_classifications WHERE status='success' GROUP BY category ORDER BY cnt DESC"
    ).fetchall()]
    conn.close()
    return stats
