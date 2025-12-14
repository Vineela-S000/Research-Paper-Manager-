import os
import re
import sqlite3

DB_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'research_papers.db'))
ARXIV_ID_RE = re.compile(r'([0-9]{4}\.[0-9]{4,5}(v\d+)?)')

conn = sqlite3.connect(DB_PATH)
conn.row_factory = sqlite3.Row
cur = conn.cursor()
cur.execute('SELECT id, doi, title, authors, publication_date FROM papers')
rows = cur.fetchall()

candidates = []
for r in rows:
    doi = r['doi'] or ''
    if ARXIV_ID_RE.search(doi):
        candidates.append(r)

print(f"Found {len(candidates)} papers with arXiv-like doi values:\n")
for r in candidates:
    print(f"id={r['id']}\n doi={r['doi']}\n title={r['title']}\n authors={r['authors']}\n publication_date={r['publication_date']}\n---")

conn.close()
