import os
import sqlite3

DB_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'research_papers.db'))
conn = sqlite3.connect(DB_PATH)
conn.row_factory = sqlite3.Row
cur = conn.cursor()
cur.execute("SELECT id, title, filename, doi, is_imported FROM papers WHERE is_imported IS NULL OR is_imported = 0 ORDER BY created_at DESC")
rows = cur.fetchall()
print(f"Visible (user-uploaded) papers: {len(rows)}\n")
for r in rows:
    print(f"id={r['id']} title={r['title']!r} filename={r['filename']!r} doi={r['doi']!r} is_imported={r['is_imported']}")
conn.close()
