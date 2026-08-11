#!/usr/bin/env python3

import sqlite3
import hashlib
import json
from pathlib import Path
from typing import List, Optional, Dict, Callable
from datetime import datetime

_log: Callable[[str], None] = print


def set_logger(log_fn: Callable[[str], None]) -> None:
    global _log
    _log = log_fn


class LinkageCache:
    def __init__(self, db_path: str = "linkage_cache.db"):
        self.db_path = Path(db_path)
        self.conn = None
        self._init_database()

    def _init_database(self):
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        cursor = self.conn.cursor()
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS linkage_cache (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_path TEXT NOT NULL,
                file_hash TEXT NOT NULL,
                linkages TEXT NOT NULL,
                created_at TEXT NOT NULL,
                accessed_at TEXT NOT NULL,
                access_count INTEGER DEFAULT 1,
                UNIQUE(file_hash)
            )
        ''')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_file_path ON linkage_cache(file_path)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_file_hash ON linkage_cache(file_hash)')
        self.conn.commit()
        self._migrate_schema()

    def _migrate_schema(self):
        try:
            cursor = self.conn.cursor()
            cursor.execute("PRAGMA index_list(linkage_cache)")
            indexes = {row['name'] for row in cursor.fetchall()}
            has_hash_unique = False
            for idx_name in indexes:
                cursor.execute(f"PRAGMA index_info({idx_name})")
                cols = [row['name'] for row in cursor.fetchall()]
                if cols == ['file_hash']:
                    cursor.execute("PRAGMA index_list(linkage_cache)")
                    for row in cursor.fetchall():
                        if row['name'] == idx_name and row['unique']:
                            has_hash_unique = True
            if not has_hash_unique:
                _log("[LinkageCache] Migrating schema to hash-unique index...")
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS linkage_cache_new (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        file_path TEXT NOT NULL,
                        file_hash TEXT NOT NULL,
                        linkages TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        accessed_at TEXT NOT NULL,
                        access_count INTEGER DEFAULT 1,
                        UNIQUE(file_hash)
                    )
                ''')
                cursor.execute('''
                    INSERT OR IGNORE INTO linkage_cache_new
                        (file_path, file_hash, linkages, created_at, accessed_at, access_count)
                    SELECT file_path, file_hash, linkages, created_at, accessed_at, access_count
                    FROM linkage_cache ORDER BY access_count DESC
                ''')
                cursor.execute('DROP TABLE linkage_cache')
                cursor.execute('ALTER TABLE linkage_cache_new RENAME TO linkage_cache')
                cursor.execute('CREATE INDEX IF NOT EXISTS idx_file_path ON linkage_cache(file_path)')
                cursor.execute('CREATE INDEX IF NOT EXISTS idx_file_hash ON linkage_cache(file_hash)')
                self.conn.commit()
                _log("[LinkageCache] Migration complete.")
        except Exception as e:
            _log(f"! WARNING [LinkageCache] Migration check failed (non-fatal): {e}")

    def _compute_file_hash(self, file_path: str) -> str:
        sha256_hash = hashlib.sha256()
        with open(file_path, "rb") as f:
            for byte_block in iter(lambda: f.read(65536), b""):
                sha256_hash.update(byte_block)
        return sha256_hash.hexdigest()

    def get_linkages(self, file_path: str) -> Optional[List[str]]:
        try:
            current_hash = self._compute_file_hash(file_path)
            cursor = self.conn.cursor()
            now = datetime.now().isoformat()

            cursor.execute('''
                SELECT id, file_hash, linkages FROM linkage_cache
                WHERE file_path = ? LIMIT 1
            ''', (file_path,))
            row = cursor.fetchone()

            if row is not None:
                if row['file_hash'] == current_hash:
                    cursor.execute('''
                        UPDATE linkage_cache
                        SET accessed_at = ?, access_count = access_count + 1
                        WHERE id = ?
                    ''', (now, row['id']))
                    self.conn.commit()
                    _log(f"  Cache HIT: {Path(file_path).name}")
                    return json.loads(row['linkages'])
                else:
                    _log(f"  Cache STALE (hash mismatch): {Path(file_path).name}")

            cursor.execute('''
                SELECT id, file_path, linkages FROM linkage_cache
                WHERE file_hash = ? LIMIT 1
            ''', (current_hash,))
            hash_row = cursor.fetchone()

            if hash_row is not None:
                old_path = hash_row['file_path']
                _log(f"  Cache HIT (moved from {Path(old_path).name}): {Path(file_path).name}")
                cursor.execute('''
                    UPDATE linkage_cache
                    SET file_path = ?, accessed_at = ?, access_count = access_count + 1
                    WHERE id = ?
                ''', (file_path, now, hash_row['id']))
                if row is not None and row['id'] != hash_row['id']:
                    cursor.execute('DELETE FROM linkage_cache WHERE id = ?', (row['id'],))
                self.conn.commit()
                return json.loads(hash_row['linkages'])

            if row is not None:
                cursor.execute('DELETE FROM linkage_cache WHERE id = ?', (row['id'],))
                self.conn.commit()

            _log(f"  Cache MISS: {Path(file_path).name}")
            return None

        except Exception as e:
            _log(f"ERROR [LinkageCache] retrieving cache: {e}")
            return None

    def store_linkages(self, file_path: str, linkages: List[str]) -> bool:
        try:
            file_hash = self._compute_file_hash(file_path)
            linkages_json = json.dumps(linkages)
            now = datetime.now().isoformat()
            cursor = self.conn.cursor()
            cursor.execute('''
                INSERT INTO linkage_cache
                    (file_path, file_hash, linkages, created_at, accessed_at, access_count)
                VALUES (?, ?, ?, ?, ?, 1)
                ON CONFLICT(file_hash) DO UPDATE SET
                    file_path    = excluded.file_path,
                    linkages     = excluded.linkages,
                    accessed_at  = excluded.accessed_at,
                    access_count = access_count + 1
            ''', (file_path, file_hash, linkages_json, now, now))
            self.conn.commit()
            return True
        except Exception as e:
            _log(f"ERROR [LinkageCache] storing cache: {e}")
            return False

    def get_stats(self) -> Dict:
        try:
            cursor = self.conn.cursor()
            cursor.execute('SELECT COUNT(*) as count FROM linkage_cache')
            total_entries = cursor.fetchone()['count']
            cursor.execute('''
                SELECT file_path, access_count FROM linkage_cache
                ORDER BY access_count DESC LIMIT 5
            ''')
            most_accessed = [{'path': r['file_path'], 'count': r['access_count']} for r in cursor.fetchall()]
            cursor.execute('''
                SELECT file_path, created_at FROM linkage_cache
                ORDER BY created_at DESC LIMIT 5
            ''')
            recently_added = [{'path': r['file_path'], 'created_at': r['created_at']} for r in cursor.fetchall()]
            return {'total_entries': total_entries, 'most_accessed': most_accessed, 'recently_added': recently_added}
        except Exception as e:
            _log(f"ERROR [LinkageCache] getting stats: {e}")
            return {}

    def clear_cache(self) -> bool:
        try:
            self.conn.cursor().execute('DELETE FROM linkage_cache')
            self.conn.commit()
            return True
        except Exception as e:
            _log(f"ERROR [LinkageCache] clearing cache: {e}")
            return False

    def remove_entry(self, file_path: str) -> bool:
        try:
            self.conn.cursor().execute('DELETE FROM linkage_cache WHERE file_path = ?', (file_path,))
            self.conn.commit()
            return True
        except Exception as e:
            _log(f"ERROR [LinkageCache] removing entry: {e}")
            return False

    def close(self):
        if self.conn:
            self.conn.close()

    def __enter__(self): return self
    def __exit__(self, *_): self.close()