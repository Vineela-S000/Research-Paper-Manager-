"""Script to re-fetch arXiv metadata for papers whose `doi` field contains an arXiv id.

Creates a timestamped backup of the database before making changes.

Usage (PowerShell):
    python scripts\fix_arxiv_metadata.py

This script is standalone and does not import the Flask app to avoid side-effects.
"""
import os
import re
import sqlite3
import shutil
import requests
import xml.etree.ElementTree as ET
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(__file__), '..', 'research_papers.db')
DB_PATH = os.path.abspath(DB_PATH)

ARXIV_ID_RE = re.compile(r'(arxiv[:\s]*)?([0-9]{4}\.[0-9]{4,5}(v\d+)?)', flags=re.I)


def fetch_metadata_from_arxiv(arxiv_id):
    if not arxiv_id:
        return {}
    aid = arxiv_id.strip()
    if aid.lower().startswith('arxiv:'):
        aid = aid.split(':', 1)[1]
    url = 'http://export.arxiv.org/api/query'
    params = {'id_list': aid}
    try:
        resp = requests.get(url, params=params, timeout=10)
        if resp.status_code != 200:
            print(f"arXiv API returned status {resp.status_code} for {aid}")
            return {}
        root = ET.fromstring(resp.text)
        ns = {'atom': 'http://www.w3.org/2005/Atom'}
        entry = root.find('atom:entry', ns)
        if entry is None:
            print(f"No entry found in arXiv feed for {aid}")
            return {}
        title = entry.find('atom:title', ns).text.strip() if entry.find('atom:title', ns) is not None else None
        summary = entry.find('atom:summary', ns).text.strip() if entry.find('atom:summary', ns) is not None else None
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
        journal_ref = None
        for el in entry.findall('{http://arxiv.org/schemas/atom}journal_ref'):
            if el is not None and el.text:
                journal_ref = el.text.strip()
                break
        if journal_ref:
            out['journal'] = journal_ref
        out['arxiv_id'] = aid
        return out
    except Exception as e:
        print(f"arXiv lookup error for {arxiv_id}: {e}")
        return {}


def normalize_arxiv_id(raw):
    if not raw:
        return None
    m = ARXIV_ID_RE.search(str(raw))
    if not m:
        return None
    return m.group(2)


def backup_db(db_path):
    if not os.path.exists(db_path):
        raise FileNotFoundError(f"DB file not found: {db_path}")
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    backup_path = f"{db_path}.bak.{ts}"
    shutil.copy2(db_path, backup_path)
    return backup_path


def main():
    print(f"Database path: {DB_PATH}")
    if not os.path.exists(DB_PATH):
        print("Database file does not exist. Aborting.")
        return

    print("Creating DB backup...")
    bak = backup_db(DB_PATH)
    print(f"Backup created at: {bak}")

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    # Find candidate papers where doi contains 'arxiv' or matches the numeric arXiv pattern
    cur.execute("SELECT id, doi, title, authors, publication_date FROM papers")
    rows = cur.fetchall()

    candidates = []
    for r in rows:
        doi = r['doi'] or ''
        norm = normalize_arxiv_id(doi)
        if norm:
            candidates.append((r['id'], doi, norm, r['title'], r['authors'], r['publication_date']))

    print(f"Found {len(candidates)} candidate papers with arXiv-like doi values.")

    updated = 0
    failed = []
    for pid, raw_doi, norm_id, old_title, old_authors, old_pub in candidates:
        print(f"Processing paper id={pid}, raw doi='{raw_doi}', normalized='{norm_id}'")
        meta = fetch_metadata_from_arxiv(norm_id)
        if not meta:
            print(f"  No metadata returned for {norm_id}; skipping.")
            failed.append((pid, norm_id, 'no_metadata'))
            continue
        # Prepare update values: title, authors, publication_date, journal, doi -> normalized arXiv id
        new_title = meta.get('title') or old_title
        new_authors = meta.get('authors') or old_authors
        new_pub = meta.get('publication_date') or old_pub
        new_journal = meta.get('journal')
        try:
            cur.execute("UPDATE papers SET title = ?, authors = ?, publication_date = ?, journal = ?, doi = ? WHERE id = ?",
                        (new_title, new_authors, new_pub, new_journal, norm_id, pid))
            conn.commit()
            updated += 1
            print(f"  Updated paper {pid}: title set to '{new_title[:60]}', authors='{(new_authors or '')[:60]}', year={new_pub}")
        except Exception as e:
            print(f"  Failed to update paper {pid}: {e}")
            failed.append((pid, norm_id, str(e)))

    conn.close()
    print("--- Summary ---")
    print(f"Candidates processed: {len(candidates)}")
    print(f"Updated: {updated}")
    print(f"Failed: {len(failed)}")
    if failed:
        print("Failures:")
        for f in failed:
            print(f)
    print(f"If anything looks wrong, you can restore the backup: copy '{bak}' over '{DB_PATH}'")

if __name__ == '__main__':
    main()
