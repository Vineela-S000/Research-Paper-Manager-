"""Test helper: simulate generating a citation by providing an arXiv id for a given user_id.

Usage:
    python scripts\test_generate_citation_arxiv.py 1 1706.03762 APA
"""
import sys
import os
import sqlite3
import requests
import xml.etree.ElementTree as ET
import re

DB_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'research_papers.db'))

USER_ID = int(sys.argv[1]) if len(sys.argv) > 1 else 1
ARXIV_ID = sys.argv[2] if len(sys.argv) > 2 else '1706.03762'
FORMAT = sys.argv[3] if len(sys.argv) > 3 else 'APA'


def fetch_metadata_from_arxiv(arxiv_id):
    aid = arxiv_id.strip()
    if aid.lower().startswith('arxiv:'):
        aid = aid.split(':', 1)[1]
    url = 'http://export.arxiv.org/api/query'
    params = {'id_list': aid}
    resp = requests.get(url, params=params, timeout=10)
    resp.raise_for_status()
    root = ET.fromstring(resp.text)
    ns = {'atom': 'http://www.w3.org/2005/Atom'}
    entry = root.find('atom:entry', ns)
    if entry is None:
        return {}
    title = entry.find('atom:title', ns).text.strip() if entry.find('atom:title', ns) is not None else None
    published = entry.find('atom:published', ns).text.strip() if entry.find('atom:published', ns) is not None else None
    authors_list = []
    for a in entry.findall('atom:author', ns):
        name_el = a.find('atom:name', ns)
        if name_el is not None and name_el.text:
            authors_list.append(name_el.text.strip())
    out = {}
    if title:
        out['title'] = title
    if authors_list:
        out['authors'] = '; '.join(authors_list)
    if published:
        m = re.search(r'(\d{4})', published)
        if m:
            out['publication_date'] = m.group(1)
    out['arxiv_id'] = aid
    return out


def format_citation_minimal(paper, fmt):
    # Very small formatter for test: returns authors + title + arXiv id + year
    authors = paper.get('authors') or ''
    title = paper.get('title') or ''
    year = paper.get('publication_date') or ''
    arxiv_id = paper.get('doi') or paper.get('arxiv_id') or ''
    return f"{authors} ({year}). {title}. arXiv:{arxiv_id}"


conn = sqlite3.connect(DB_PATH)
conn.row_factory = sqlite3.Row
cur = conn.cursor()
# Fetch metadata
meta = fetch_metadata_from_arxiv(ARXIV_ID)
if not meta:
    print('No metadata from arXiv')
    sys.exit(1)
# Insert minimal paper
cur.execute('''INSERT INTO papers (user_id, title, filename, file_path, content, authors, publication_date, journal, volume, issue, pages, doi, is_imported)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
''', (USER_ID, meta.get('title'), f'via-arxiv-{ARXIV_ID}', '', '', meta.get('authors'), meta.get('publication_date'), None, None, None, None, ARXIV_ID))
conn.commit()
pid = cur.lastrowid
# Generate citation text
paper_row = dict(cur.execute('SELECT * FROM papers WHERE id = ?', (pid,)).fetchone())
citation = format_citation_minimal(paper_row, FORMAT)
cur.execute('INSERT INTO citations (paper_id, citation_text, format_type) VALUES (?, ?, ?)', (pid, citation, FORMAT))
conn.commit()
print('Inserted citation:')
print(citation)
# Show recent citations for user
rows = cur.execute('SELECT c.id, c.citation_text, c.format_type, c.created_at, p.id as paper_id, p.title FROM citations c JOIN papers p ON c.paper_id = p.id WHERE p.user_id = ? ORDER BY c.created_at DESC LIMIT 5', (USER_ID,)).fetchall()
print('\nRecent citations for user:')
for r in rows:
    print(r)
conn.close()
