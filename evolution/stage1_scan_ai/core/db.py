"""
FileSense · SQLite 数据库层
5 张表：files / ai_classifications / duplicate_groups / archive_actions / scan_history
"""
import sqlite3
import os
import json
from datetime import datetime
from pathlib import Path

DB_PATH = Path(os.environ.get('FILESENSE_HOME', str(Path.home() / '.filesense'))) / 'filesense.db'
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

SORT_FIELDS = {
    'modified': 'f.modified_at DESC',
    'name': 'f.name ASC',
    'size': 'f.size DESC',
}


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
        file_id INTEGER,
        action_type TEXT NOT NULL,
        from_path TEXT,
        to_path TEXT,
        status TEXT DEFAULT 'success',
        error_msg TEXT,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        undone INTEGER DEFAULT 0,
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

    _migrate(conn)
    conn.commit()
    conn.close()


def _migrate(conn):
    """旧库兼容：archive_actions.file_id 改为可空（系统级操作不再传 0）+ 补 undone 列"""
    cols = {r["name"]: r for r in conn.execute("PRAGMA table_info(archive_actions)")}
    if not cols:
        return
    has_undone = "undone" in cols
    if not cols["file_id"]["notnull"] and has_undone:
        return

    conn.execute("PRAGMA foreign_keys = OFF")
    conn.executescript("""
        DROP TABLE IF EXISTS archive_actions_new;
        CREATE TABLE archive_actions_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            file_id INTEGER,
            action_type TEXT NOT NULL,
            from_path TEXT,
            to_path TEXT,
            status TEXT DEFAULT 'success',
            error_msg TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            undone INTEGER DEFAULT 0,
            FOREIGN KEY (file_id) REFERENCES files(id)
        );
        INSERT INTO archive_actions_new (id, file_id, action_type, from_path, to_path, status, error_msg, created_at, undone)
            SELECT id, NULLIF(file_id, 0), action_type, from_path, to_path, status, error_msg, created_at,
                   {undone} FROM archive_actions;
        DROP TABLE archive_actions;
        ALTER TABLE archive_actions_new RENAME TO archive_actions;
    """.format(undone="COALESCE(undone, 0)" if has_undone else "0"))
    conn.execute("PRAGMA foreign_keys = ON")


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
    files, _ = get_files(limit, offset, category)
    return files


def get_files(limit=50, offset=0, category=None, sort='modified', keyword=None):
    """分页取文件，返回 (files, total)"""
    where, args = [], []
    if category:
        where.append("a.category = ?")
        args.append(category)
    if keyword:
        kw = f"%{keyword}%"
        where.append("(f.name LIKE ? OR f.content_excerpt LIKE ? OR a.tags LIKE ?)")
        args += [kw, kw, kw]
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    order = SORT_FIELDS.get(sort, SORT_FIELDS['modified'])

    conn = get_conn()
    total = conn.execute(f"""
        SELECT COUNT(*) AS c FROM files f
        LEFT JOIN ai_classifications a ON f.id = a.file_id {clause}
    """, args).fetchone()["c"]
    rows = conn.execute(f"""
        SELECT f.*, a.category, a.tags, a.suggested_name, a.confidence, a.status as ai_status
        FROM files f LEFT JOIN ai_classifications a ON f.id = a.file_id
        {clause} ORDER BY {order} LIMIT ? OFFSET ?
    """, args + [limit, offset]).fetchall()
    conn.close()
    return [dict(r) for r in rows], total


def update_file_path(file_id: int, new_path: str, new_name: str):
    conn = get_conn()
    conn.execute("UPDATE files SET path=?, name=? WHERE id=?", (new_path, new_name, file_id))
    conn.commit()
    conn.close()


def get_file(file_id: int):
    conn = get_conn()
    row = conn.execute("""
        SELECT f.*, a.category, a.tags, a.suggested_name, a.confidence
        FROM files f LEFT JOIN ai_classifications a ON f.id = a.file_id
        WHERE f.id = ?
    """, (file_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def delete_file_record(path: str):
    conn = get_conn()
    row = conn.execute("SELECT id FROM files WHERE path=?", (path,)).fetchone()
    if row:
        # 历史记录保留，但解除对被删文件的引用（外键约束）
        conn.execute("UPDATE archive_actions SET file_id=NULL WHERE file_id=?", (row["id"],))
        conn.execute("DELETE FROM files WHERE id=?", (row["id"],))
    conn.commit()
    conn.close()


def get_categories():
    conn = get_conn()
    rows = conn.execute("""
        SELECT category, COUNT(*) as cnt FROM ai_classifications
        WHERE status='success' GROUP BY category ORDER BY cnt DESC
    """).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def search_files(keyword: str, parsed: dict = None):
    """结构化搜索：关键词 + 扩展名 + 时间范围 + 仅重复文件"""
    parsed = parsed or {}
    tokens = parsed.get('tokens') or ([keyword] if keyword else [])
    exts = parsed.get('exts') or []
    duplicates_only = parsed.get('duplicates_only')

    where, args = [], []
    for t in tokens:
        where.append("(f.name LIKE ? OR f.content_excerpt LIKE ? OR a.tags LIKE ? OR a.category LIKE ?)")
        kw = f"%{t}%"
        args += [kw, kw, kw, kw]
    if exts:
        where.append("f.extension IN ({})".format(",".join("?" * len(exts))))
        args += exts
    if parsed.get('since'):
        where.append("f.modified_at >= ?")
        args.append(parsed['since'])
    if parsed.get('until'):
        where.append("f.modified_at <= ?")
        args.append(parsed['until'])
    if duplicates_only:
        where.append("f.hash IN (SELECT hash FROM duplicate_groups)")

    clause = ("WHERE " + " AND ".join(where)) if where else ""
    conn = get_conn()
    rows = conn.execute(f"""
        SELECT f.*, a.category, a.tags, a.suggested_name, a.confidence
        FROM files f LEFT JOIN ai_classifications a ON f.id = a.file_id
        {clause} ORDER BY f.modified_at DESC LIMIT 200
    """, args).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_index_map(directory: str):
    """返回 {path: (size, mtime_ts)}，用于增量扫描时判断文件是否变化"""
    prefix = str(Path(directory)) + os.sep
    conn = get_conn()
    rows = conn.execute("SELECT path, size, modified_at FROM files WHERE path LIKE ?",
                        (prefix + '%',)).fetchall()
    conn.close()
    result = {}
    for r in rows:
        try:
            ts = datetime.fromisoformat(r["modified_at"]).timestamp()
        except (TypeError, ValueError):
            continue
        result[r["path"]] = (r["size"], ts)
    return result


def delete_missing_files(directory: str, existing_paths: set):
    """增量扫描后清理已不存在的文件记录，返回删除数量"""
    prefix = str(Path(directory)) + os.sep
    conn = get_conn()
    rows = conn.execute("SELECT id, path FROM files WHERE path LIKE ?", (prefix + '%',)).fetchall()
    removed = 0
    for r in rows:
        if r["path"] in existing_paths:
            continue
        conn.execute("UPDATE archive_actions SET file_id=NULL WHERE file_id=?", (r["id"],))
        conn.execute("DELETE FROM files WHERE id=?", (r["id"],))
        removed += 1
    conn.commit()
    conn.close()
    return removed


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
        SELECT g.*, GROUP_CONCAT(f.name, '||') as names, GROUP_CONCAT(f.path, '||') as paths,
               GROUP_CONCAT(f.size, '||') as sizes
        FROM duplicate_groups g
        JOIN files f ON ',' || g.file_ids || ',' LIKE '%,' || f.id || ',%'
        GROUP BY g.id ORDER BY g.created_at DESC
    """).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_duplicate_wasted():
    """重复文件多占用的字节数（每组保留一份）"""
    conn = get_conn()
    total = conn.execute("""
        SELECT COALESCE(SUM(f.size), 0) AS s FROM files f
        WHERE f.hash IN (SELECT hash FROM duplicate_groups)
    """).fetchone()["s"]
    keep = conn.execute("""
        SELECT COALESCE(SUM(s), 0) AS s FROM (
            SELECT MAX(f.size) AS s FROM files f
            WHERE f.hash IN (SELECT hash FROM duplicate_groups)
            GROUP BY f.hash
        )
    """).fetchone()["s"]
    conn.close()
    return max(total - keep, 0)


# ─── 归档操作 ───────────────────────────────────────────

def log_action(file_id, action_type: str, from_path: str, to_path: str, status: str = "success", error: str = None):
    """file_id 允许传 None —— 系统级操作（扫描 / 分类 / 清理）不对应单个文件"""
    conn = get_conn()
    conn.execute("""
        INSERT INTO archive_actions (file_id, action_type, from_path, to_path, status, error_msg)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (file_id or None, action_type, from_path, to_path, status, error))
    conn.commit()
    conn.close()


def get_action_history(limit=50, action_type=None):
    conn = get_conn()
    if action_type:
        rows = conn.execute("""
            SELECT a.*, f.name FROM archive_actions a
            LEFT JOIN files f ON a.file_id = f.id
            WHERE a.action_type = ?
            ORDER BY a.created_at DESC, a.id DESC LIMIT ?
        """, (action_type, limit)).fetchall()
    else:
        rows = conn.execute("""
            SELECT a.*, f.name FROM archive_actions a
            LEFT JOIN files f ON a.file_id = f.id
            ORDER BY a.created_at DESC, a.id DESC LIMIT ?
        """, (limit,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_action(action_id: int):
    conn = get_conn()
    row = conn.execute("SELECT * FROM archive_actions WHERE id=?", (action_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def mark_action_undone(action_id: int):
    conn = get_conn()
    conn.execute("UPDATE archive_actions SET undone=1 WHERE id=?", (action_id,))
    conn.commit()
    conn.close()


def get_last_move_paths():
    """最近一次归档操作涉及的原始路径，用于“全量归档”时跳过已归档文件"""
    conn = get_conn()
    rows = conn.execute("""
        SELECT from_path FROM archive_actions
        WHERE action_type='move' AND undone=0 AND status='success'
    """).fetchall()
    conn.close()
    return {r["from_path"] for r in rows}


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
    stats["total_size"] = conn.execute("SELECT COALESCE(SUM(size), 0) as s FROM files").fetchone()["s"]
    stats["classified"] = conn.execute("SELECT COUNT(*) as c FROM ai_classifications WHERE status='success'").fetchone()["c"]
    stats["duplicates"] = conn.execute("SELECT COUNT(*) as c FROM duplicate_groups").fetchone()["c"]
    stats["duplicate_wasted"] = get_duplicate_wasted()
    stats["categories"] = [dict(r) for r in conn.execute("""
        SELECT a.category AS category, COUNT(*) AS cnt, COALESCE(SUM(f.size), 0) AS size
        FROM ai_classifications a JOIN files f ON f.id = a.file_id
        WHERE a.status='success' GROUP BY a.category ORDER BY cnt DESC
    """).fetchall()]
    conn.close()
    return stats
