"""Mark existing virtual/imported papers as is_imported=1.

Usage:
    python scripts\mark_imported.py
"""
import os
import sqlite3

DB_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'research_papers.db'))

def main():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    # Mark papers where filename signals an arXiv import
    cur.execute("UPDATE papers SET is_imported = 1 WHERE filename LIKE 'via-arxiv-%' AND (is_imported IS NULL OR is_imported = 0)")
    # Also mark papers with empty file_path and a doi that looks like an arXiv id
    cur.execute("UPDATE papers SET is_imported = 1 WHERE (file_path IS NULL OR file_path = '') AND doi GLOB '*[0-9][0-9][0-9][0-9].*' AND (is_imported IS NULL OR is_imported = 0)")
    conn.commit()
    # Print counts
    total = cur.execute('SELECT COUNT(*) FROM papers').fetchone()[0]
    imported = cur.execute('SELECT COUNT(*) FROM papers WHERE is_imported = 1').fetchone()[0]
    visible = cur.execute('SELECT COUNT(*) FROM papers WHERE is_imported IS NULL OR is_imported = 0').fetchone()[0]
    print(f"Total papers: {total}\nImported flagged: {imported}\nVisible (user-uploaded): {visible}")
    conn.close()

if __name__ == '__main__':
    main()
