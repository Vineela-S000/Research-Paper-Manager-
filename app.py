import os
import sqlite3
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify, send_file
from werkzeug.utils import secure_filename
import PyPDF2
import docx
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from sklearn.cluster import KMeans
import numpy as np
import re
import google.generativeai as genai
from gtts import gTTS
import pygame
from mutagen.mp3 import MP3
import json
from datetime import datetime
from googletrans import Translator, LANGUAGES
import requests
import io
try:
    from pdf2image import convert_from_path
    from PIL import Image
    import pytesseract
    PDF2IMAGE_AVAILABLE = True
except Exception:
    PDF2IMAGE_AVAILABLE = False

app = Flask(__name__)
app.secret_key = 'your_secret_key_here'
app.config['UPLOAD_FOLDER'] = 'uploads'
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16MB max file size

# Configure Gemini AI
genai.configure(api_key='AIzaSyArwzrwSUUFh70smyDOg4pNqsfwM4lwFew')
gemini_model = genai.GenerativeModel('gemini-2.5-flash')


# Initialize translator
translator = Translator()

# Supported languages for translation
SUPPORTED_LANGUAGES = {
    'en': 'English',
    'es': 'Spanish',
    'fr': 'French',
    'de': 'German',
    'it': 'Italian',
    'pt': 'Portuguese',
    'ru': 'Russian',
    'ja': 'Japanese',
    'ko': 'Korean',
    'zh-cn': 'Chinese (Simplified)',
    'zh-tw': 'Chinese (Traditional)',
    'ar': 'Arabic',
    'hi': 'Hindi',
    'bn': 'Bengali',
    'ta': 'Tamil',
    'te': 'Telugu',
    'mr': 'Marathi',
    'gu': 'Gujarati',
    'kn': 'Kannada',
    'ml': 'Malayalam'
}

# Custom template filter for JSON parsing
@app.template_filter('fromjson')
def fromjson_filter(value):
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        return []

# Allowed file extensions
ALLOWED_EXTENSIONS = {'pdf', 'doc', 'docx'}

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def extract_text_from_pdf(file_path):
    try:
        with open(file_path, 'rb') as file:
            reader = PyPDF2.PdfReader(file)
            text = ""
            for page in reader.pages:
                text += page.extract_text()
            return text
    except Exception as e:
        return f"Error extracting text from PDF: {str(e)}"


def extract_first_page_text(file_path):
    """Return the extracted text from the first page of a PDF, or empty string on failure."""
    try:
        with open(file_path, 'rb') as file:
            reader = PyPDF2.PdfReader(file)
            if len(reader.pages) > 0:
                first = reader.pages[0]
                text = first.extract_text() or ''
                # If text extraction failed and pdf2image + pytesseract are available, try OCR on first page
                if (not text or len(text.strip()) < 50) and PDF2IMAGE_AVAILABLE:
                    try:
                        images = convert_from_path(file_path, first_page=1, last_page=1)
                        if images:
                            img = images[0]
                            ocr_text = pytesseract.image_to_string(img)
                            if ocr_text and len(ocr_text.strip()) > len(text.strip()):
                                return ocr_text
                    except Exception as e:
                        print(f"OCR error: {e}")
                return text
            return ''
    except Exception as e:
        print(f"First page extract error: {e}")
        return ''


def parse_front_page_metadata(text):
    """Heuristically parse title/authors/year from front page text.

    Returns a dict with optional keys: title, authors, publication_date
    """
    if not text:
        return {}

    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if not lines:
        return {}

    # Candidate title: longest line among first 6 lines
    first_lines = lines[:12]
    # Filter out likely headers/footers (page numbers, URLs, copyright lines)
    def looks_like_header_footer(s):
        s_lower = s.lower()
        if re.match(r'^(page\s*\d+|\d+)$', s_lower):
            return True
        if re.search(r'https?://|www\.|@', s_lower):
            return True
        if re.search(r'copyright|all rights reserved|doi:', s_lower):
            return False  # DOI lines we want
        # lines with too few words (likely headings) or mostly numbers
        if len(s.split()) <= 2 and re.search(r'\d', s):
            return True
        # short uppercase acronyms (headers)
        if len(s) < 40 and s.isupper():
            return True
        return False

    cleaned_first_lines = [l for l in first_lines if not looks_like_header_footer(l)]
    if cleaned_first_lines:
        first_lines = cleaned_first_lines
    title_candidate = max(first_lines, key=lambda l: len(l.split())) if first_lines else ''

    # Candidate authors: look for line that contains commas or ' and ' and isn't too long
    author_candidate = ''
    for l in first_lines[1:8]:
        if re.search(r'\b(and|&)\b', l, flags=re.I) or (',' in l and len(l.split()) <= 12):
            author_candidate = l
            break

    # Year: search first 1200 chars
    year_match = re.search(r'(19|20)\d{2}', text[:1200])
    year = year_match.group(0) if year_match else None

    # Try to find DOI
    doi_match = re.search(r'10\.\d{4,9}/[-._;()/:A-Z0-9]+', text, flags=re.I)
    doi = doi_match.group(0) if doi_match else None

    # Try to find journal, volume, issue, pages (common patterns)
    journal = None
    volume = None
    issue = None
    pages = None

    # look for patterns like 'Journal Name, vol. 45, no. 3, pp. 210-225, 2023'
    vol_match = re.search(r'vol(?:ume)?\.?\s*(\d+)', text, flags=re.I)
    if vol_match:
        volume = vol_match.group(1)
    issue_match = re.search(r'no\.?\s*(\d+)', text, flags=re.I)
    if issue_match:
        issue = issue_match.group(1)
    pages_match = re.search(r'pp\.?\s*(\d+\s*(?:[-–]\s*\d+)?)', text, flags=re.I)
    if pages_match:
        pages = pages_match.group(1).replace(' ', '')

    # Heuristic for journal: look for lines that contain words like 'Transactions', 'Journal', 'Proceedings', 'IEEE', 'ACM'
    for l in first_lines:
        if re.search(r'\b(Journal|Transactions|Proceedings|IEEE|ACM|Nature|Science)\b', l, flags=re.I):
            journal = l
            break

    out = {}
    if title_candidate:
        out['title'] = title_candidate
    if author_candidate:
        out['authors'] = author_candidate
    if year:
        out['publication_date'] = year
    if doi:
        out['doi'] = doi
    if journal:
        out['journal'] = journal
    if volume:
        out['volume'] = volume
    if issue:
        out['issue'] = issue
    if pages:
        out['pages'] = pages
    return out


def ensure_paper_metadata(paper):
    """Ensure paper dict has title/authors/publication_date if possible by inspecting the first page of the file."""
    # paper may be sqlite Row or dict; convert
    try:
        p = dict(paper)
    except Exception:
        p = paper

    missing_title = not p.get('title') or p.get('title') in ('', 'Untitled')
    missing_authors = not p.get('authors')
    missing_pubdate = not p.get('publication_date')

    file_path = p.get('file_path') or p.get('filename')
    if file_path and (missing_title or missing_authors or missing_pubdate):
        # Only try PDFs for now
        if str(file_path).lower().endswith('.pdf') and os.path.exists(file_path):
            first_text = extract_first_page_text(file_path)
            parsed = parse_front_page_metadata(first_text)
            # apply parsed values back to p if missing
            if missing_title and parsed.get('title'):
                p['title'] = parsed['title']
            if missing_authors and parsed.get('authors'):
                p['authors'] = parsed['authors']
            if missing_pubdate and parsed.get('publication_date'):
                p['publication_date'] = parsed['publication_date']

            # apply additional parsed metadata
            for k in ('doi', 'journal', 'volume', 'issue', 'pages'):
                if parsed.get(k) and not p.get(k):
                    p[k] = parsed.get(k)

            # If we have a DOI or at least a title, try CrossRef to enrich metadata
            doi_candidate = p.get('doi')
            title_candidate = p.get('title')
            cross = None
            if doi_candidate:
                cross = fetch_metadata_from_crossref(doi_candidate)
            elif title_candidate:
                cross = fetch_metadata_from_crossref(title_candidate)

            if cross:
                # update fields from CrossRef if missing
                for k in ('title', 'authors', 'journal', 'volume', 'issue', 'pages', 'publication_date', 'doi'):
                    if cross.get(k) and not p.get(k):
                        p[k] = cross.get(k)

            # Persist enriched metadata back to DB so subsequent calls use richer data
            try:
                conn = get_db_connection()
                conn.execute('''UPDATE papers SET title = ?, authors = ?, publication_date = ?, journal = ?, volume = ?, issue = ?, pages = ?, doi = ? WHERE id = ?''',
                             (p.get('title'), p.get('authors'), p.get('publication_date'), p.get('journal'), p.get('volume'), p.get('issue'), p.get('pages'), p.get('doi'), p.get('id')))
                conn.commit()
                conn.close()
            except Exception as e:
                print(f"Could not persist metadata: {e}")

    return p


def fetch_metadata_from_crossref(doi_or_title):
    """Use CrossRef API to fetch metadata by DOI (preferred) or title search.

    Returns a dict with keys like title, authors, journal, volume, issue, pages, year, doi
    """
    if not doi_or_title:
        return {}

    headers = {'User-Agent': 'ProjectSummaryApp/1.0 (mailto:you@example.com)'}
    out = {}
    try:
        if doi_or_title.lower().startswith('10.'):
            url = f'https://api.crossref.org/works/{doi_or_title}'
            resp = requests.get(url, headers=headers, timeout=10)
            if resp.status_code == 200:
                data = resp.json().get('message', {})
            else:
                return {}
        else:
            # title search
            params = {'query.title': doi_or_title, 'rows': 1}
            resp = requests.get('https://api.crossref.org/works', params=params, headers=headers, timeout=10)
            if resp.status_code == 200:
                items = resp.json().get('message', {}).get('items', [])
                data = items[0] if items else {}
            else:
                return {}

        if not data:
            return {}

        # parse common fields
        out['title'] = data.get('title', [None])[0] if data.get('title') else None
        authors_list = []
        for a in data.get('author', [])[:10]:
            given = a.get('given') or ''
            family = a.get('family') or ''
            authors_list.append(f"{given} {family}".strip())
        if authors_list:
            out['authors'] = '; '.join(authors_list)

        out['journal'] = data.get('container-title', [None])[0] if data.get('container-title') else None
        if data.get('volume'):
            out['volume'] = data.get('volume')
        if data.get('issue'):
            out['issue'] = data.get('issue')
        if data.get('page'):
            out['pages'] = data.get('page')
        if data.get('published-print') and data['published-print'].get('date-parts'):
            out['publication_date'] = str(data['published-print']['date-parts'][0][0])
        elif data.get('published-online') and data['published-online'].get('date-parts'):
            out['publication_date'] = str(data['published-online']['date-parts'][0][0])
        if data.get('DOI'):
            out['doi'] = data.get('DOI')

        return out
    except Exception as e:
        print(f"CrossRef lookup error: {e}")
        return {}


def fetch_metadata_from_arxiv(arxiv_id):
    """Fetch basic metadata from arXiv given an arXiv identifier.

    Returns dict with keys similar to CrossRef helper: title, authors, publication_date, journal, doi, arxiv_id
    """
    if not arxiv_id:
        return {}

    # Normalize arXiv id (strip leading 'arXiv:' if present)
    aid = arxiv_id.strip()
    if aid.lower().startswith('arxiv:'):
        aid = aid.split(':', 1)[1]

    # arXiv API: http://export.arxiv.org/api/query?id_list=ID
    url = 'http://export.arxiv.org/api/query'
    params = {'id_list': aid}
    try:
        resp = requests.get(url, params=params, timeout=10)
        if resp.status_code != 200:
            return {}
        # parse minimal Atom XML
        import xml.etree.ElementTree as ET
        root = ET.fromstring(resp.text)
        ns = {'atom': 'http://www.w3.org/2005/Atom'}
        entry = root.find('atom:entry', ns)
        if entry is None:
            return {}
        title = entry.find('atom:title', ns).text.strip() if entry.find('atom:title', ns) is not None else None
        summary = entry.find('atom:summary', ns).text.strip() if entry.find('atom:summary', ns) is not None else None
        published = entry.find('atom:published', ns).text.strip() if entry.find('atom:published', ns) is not None else None
        # authors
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
            # published is like 2020-01-01T00:00:00Z
            m = re.search(r'(\d{4})', published)
            if m:
                out['publication_date'] = m.group(1)
        # arXiv doesn't always have journal info in the feed; try to extract journal_ref if present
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
        print(f"arXiv lookup error: {e}")
        return {}

def extract_text_from_docx(file_path):
    try:
        doc = docx.Document(file_path)
        text = ""
        for paragraph in doc.paragraphs:
            text += paragraph.text + "\n"
        return text
    except Exception as e:
        return f"Error extracting text from DOCX: {str(e)}"


def extract_title_from_content(content, filename_title=None):
    """Heuristic extraction of title: prefer provided title if it's not a filename; otherwise use the largest early line."""
    if filename_title and filename_title.strip() and not re.search(r'\.(pdf|docx?|txt)$', filename_title, re.IGNORECASE):
        # if filename_title looks like a real title (has spaces and letters) use it
        if len(filename_title.split()) > 1:
            return filename_title.strip()

    # Try to find a strong title candidate among first lines
    lines = [l.strip() for l in content.splitlines() if l.strip()][:10]
    if not lines:
        return filename_title or 'Untitled'

    # Choose the line with maximum words among the first few lines as title candidate
    best_line = max(lines, key=lambda l: len(l.split()))
    # Cap length to reasonable size
    if len(best_line) > 200:
        best_line = best_line[:200]
    return best_line


def clean_title(title):
    """Remove filename extensions and common artifacts from extracted titles."""
    if not title:
        return title
    # Remove common file extensions at end
    title = re.sub(r'\.(pdf|docx?|txt)$', '', title, flags=re.I).strip()
    # Replace underscores or excessive punctuation
    title = title.replace('_', ' ')
    title = re.sub(r'\s+', ' ', title)
    return title.strip()


def clean_authors(authors):
    """Basic cleanup for author strings (remove stray .pdf and normalize spaces)."""
    if not authors:
        return authors
    authors = re.sub(r'\.pdf', '', authors, flags=re.I)
    authors = re.sub(r'\s+', ' ', authors).strip()
    return authors


def extract_abstract_from_content(content):
    """Heuristic extraction of abstract: look for the word 'abstract' and capture following text, else use first paragraph."""
    if not content:
        return ''

    # Try to find 'Abstract' heading
    match = re.search(r'(?is)abstract\s*[:\-\n\r]+(.+?)(?:\n\s*\n|\n\s*introduction|\n\s*1\.|\Z)', content)
    if match:
        abstract = match.group(1).strip()
        # truncate to reasonable length
        return abstract[:2000]

    # Fallback: first paragraph
    paragraphs = [p.strip() for p in content.split('\n\n') if p.strip()]
    if paragraphs:
        return paragraphs[0][:2000]

    # Fallback: first 400 characters
    return content[:400]


def extract_keywords_for_documents(texts, top_n=5):
    """Return list of top_n keyword lists for each document using TF-IDF."""
    if not texts:
        return []

    try:
        vec = TfidfVectorizer(max_features=1000, stop_words='english')
        tfidf = vec.fit_transform(texts)
        try:
            feature_names = vec.get_feature_names_out()
        except Exception:
            feature_names = vec.get_feature_names()

        keywords_per_doc = []
        for i in range(tfidf.shape[0]):
            row = tfidf.getrow(i).toarray().ravel()
            if np.count_nonzero(row) == 0:
                keywords_per_doc.append([])
                continue
            top_indices = np.argsort(row)[::-1][:top_n]
            kws = [feature_names[idx] for idx in top_indices if idx < len(feature_names)]
            keywords_per_doc.append(kws)
        return keywords_per_doc
    except Exception as e:
        print(f"Keyword extraction error: {e}")
        return [[] for _ in texts]


def _split_authors(raw):
    if not raw:
        return []
    # try semicolon first
    parts = [p.strip() for p in raw.split(';') if p.strip()]
    if len(parts) > 1:
        return parts
    # try ' and ' or '&'
    parts = [p.strip() for p in re.split(r'\band\b|&', raw, flags=re.I) if p.strip()]
    if len(parts) > 1:
        return parts
    # fallback: treat whole string as one author
    return [raw.strip()]


def _format_author_apa(name):
    # Return 'Last, F.' or 'Last, F. M.'
    if ',' in name:
        last, first = [p.strip() for p in name.split(',', 1)]
    else:
        parts = name.split()
        if len(parts) == 1:
            return name
        last = parts[-1]
        first = ' '.join(parts[:-1])
    initials = ' '.join([f"{p[0]}." for p in first.split() if p])
    return f"{last}, {initials}"


def _format_author_mla(name):
    # Return 'Last, First'
    if ',' in name:
        last, first = [p.strip() for p in name.split(',', 1)]
        return f"{last}, {first}"
    parts = name.split()
    if len(parts) == 1:
        return name
    last = parts[-1]
    first = ' '.join(parts[:-1])
    return f"{last}, {first}"


def _format_author_ieee(name):
    # Return 'F. Last' (initials first)
    if ',' in name:
        last, first = [p.strip() for p in name.split(',', 1)]
    else:
        parts = name.split()
        if len(parts) == 1:
            return name
        last = parts[-1]
        first = ' '.join(parts[:-1])
    initials = ' '.join([f"{p[0]}." for p in first.split() if p])
    return f"{initials} {last}"


def _extract_year(paper):
    # Prefer publication_date if contains a year, else created_at, else current year
    pub = paper.get('publication_date') if 'publication_date' in paper.keys() else None
    if pub:
        m = re.search(r'(\d{4})', str(pub))
        if m:
            return m.group(1)
    created = paper.get('created_at') if 'created_at' in paper.keys() else None
    if created:
        m = re.search(r'(\d{4})', str(created))
        if m:
            return m.group(1)
    return str(datetime.now().year)


def format_citation(paper, format_type):
    title = paper.get('title') or 'Untitled'
    authors_raw = paper.get('authors') or ''
    authors = _split_authors(authors_raw)
    year = _extract_year(paper)
    # Source: use filename if available
    source = paper.get('filename') or paper.get('file_path') or 'Unknown source'

    def get_arxiv_id_from_paper(p):
        # prefer explicit arxiv_id
        aid = p.get('arxiv_id') or p.get('doi') or p.get('publication_id')
        if not aid:
            return None
        aid = str(aid).strip()
        # Accept forms like 'arXiv:1706.03762' or '1706.03762' or 'arXiv:1706.03762v1'
        m = re.search(r'arxiv[:\s]*([0-9]{4}\.[0-9]{4,5}(v\d+)?)', aid, flags=re.I)
        if m:
            return m.group(1)
        # try bare numeric form
        m2 = re.search(r'([0-9]{4}\.[0-9]{4,5}(v\d+)?)', aid)
        if m2:
            return m2.group(1)
        return None

    arxiv_id = get_arxiv_id_from_paper(paper)
    arxiv_url = f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else None

    if format_type == 'APA':
        if authors:
            # APA: 'Last, F.' for first author; if multiple, join with ', ' and ampersand before last
            formatted = [ _format_author_apa(a) for a in authors ]
            if len(formatted) == 1:
                author_str = formatted[0]
            elif len(formatted) == 2:
                author_str = f"{formatted[0]} & {formatted[1]}"
            else:
                author_str = f"{formatted[0]} et al."
        else:
            author_str = ''
        # Special handling for arXiv preprints
        if arxiv_id:
            if author_str:
                return f"{author_str} ({year}). {title}. arXiv preprint arXiv:{arxiv_id}. {arxiv_url}"
            else:
                return f"{title} ({year}). arXiv preprint arXiv:{arxiv_id}. {arxiv_url}"
        if author_str:
            return f"{author_str} ({year}). {title}. {source}."
        else:
            return f"{title} ({year}). {source}."

    if format_type == 'MLA':
        # MLA: First author "Last, First," then 'et al.' for multiple authors
        if authors:
            first_author = _format_author_mla(authors[0])
            if len(authors) > 1:
                author_str = f"{first_author}, et al."
            else:
                author_str = first_author
        else:
            author_str = ''
        journal = paper.get('journal')
        volume = paper.get('volume')
        issue = paper.get('issue')
        pages = paper.get('pages')
        doi = paper.get('doi')
        source_parts = [p for p in [journal, f"vol. {volume}" if volume else None, f"no. {issue}" if issue else None, f"pp. {pages}" if pages else None] if p]
        source_str = ', '.join(source_parts) if source_parts else source
        # arXiv formatting
        if arxiv_id:
            if author_str:
                return f"{author_str} \"{title}\". arXiv preprint arXiv:{arxiv_id}, {year}, {arxiv_url}"
            else:
                return f"\"{title}\". arXiv preprint arXiv:{arxiv_id}, {year}, {arxiv_url}"
        if author_str:
            return f"{author_str}. \"{title}.\" {source_str}, {year}." if source_str else f"{author_str}. \"{title}.\" {source}, {year}."
        else:
            return f"\"{title}.\" {source_str}, {year}." if source_str else f"\"{title}.\" {source}, {year}."

    if format_type == 'Chicago':
        # Chicago Author-Date: list authors in full (Last, First) separated, with 'and' before last
        if authors:
            formatted_auths = []
            for a in authors:
                formatted_auths.append(_format_author_mla(a))
            if len(formatted_auths) == 1:
                author_str = formatted_auths[0]
            else:
                author_str = ', '.join(formatted_auths[:-1]) + ', and ' + formatted_auths[-1]
        else:
            author_str = ''
        journal = paper.get('journal')
        volume = paper.get('volume')
        issue = paper.get('issue')
        pages = paper.get('pages')
        doi = paper.get('doi')
        source_parts = [p for p in [journal, f"vol. {volume}" if volume else None, f"no. {issue}" if issue else None, f"pp. {pages}" if pages else None] if p]
        source_str = ', '.join(source_parts) if source_parts else source
        # arXiv formatting
        if arxiv_id:
            if author_str:
                return f"{author_str} {year}. \u201C{title}.\u201D arXiv preprint arXiv:{arxiv_id}. {arxiv_url}"
            else:
                return f"{title}. arXiv preprint arXiv:{arxiv_id}. {arxiv_url}"
        if author_str:
            return f"{author_str} {year}. \"{title}.\" {source_str}." if source_str else f"{author_str} {year}. \"{title}.\" {source}."
        else:
            return f"{title}. {source_str}, {year}." if source_str else f"{title}. {source}, {year}."

    if format_type == 'IEEE':
        # IEEE: initials then last name for authors, separated by commas, and 'and' before last
        if authors:
            formatted = [ _format_author_ieee(a) for a in authors ]
            if len(formatted) == 1:
                author_str = formatted[0]
            else:
                author_str = ', '.join(formatted[:-1]) + ', and ' + formatted[-1]
        else:
            author_str = ''
        journal = paper.get('journal')
        volume = paper.get('volume')
        issue = paper.get('issue')
        pages = paper.get('pages')
        doi = paper.get('doi')

        parts = []
        if journal:
            parts.append(journal)
        if volume:
            parts.append(f"vol. {volume}")
        if issue:
            parts.append(f"no. {issue}")
        if pages:
            parts.append(f"pp. {pages}")

        source_str = ', '.join(parts) if parts else source
        doi_str = ''
        if arxiv_id:
            doi_str = ''
            # arXiv IEEE example uses 'arXiv preprint arXiv:ID, YEAR. [Online]. Available: URL'
            if author_str:
                return f"{author_str}, \"{title},\" arXiv preprint arXiv:{arxiv_id}, {year}. [Online]. Available: {arxiv_url}"
            else:
                return f"\"{title},\" arXiv preprint arXiv:{arxiv_id}, {year}. [Online]. Available: {arxiv_url}"
        else:
            if author_str:
                return f"{author_str}, \"{title},\" {source_str}, {year}{doi_str}." if source_str else f"{author_str}, \"{title},\" {source}, {year}{doi_str}."
            else:
                return f"\"{title},\" {source_str}, {year}{doi_str}." if source_str else f"\"{title},\" {source}, {year}{doi_str}."

    # Default fallback
    return f"{title}. {source}. ({year})"


def _to_bibtex(paper):
    key = re.sub(r'[^A-Za-z0-9]', '', (paper.get('authors') or 'Author').split()[0]) + paper.get('publication_date', '')
    bib = f"@article{{{key},\n"
    if paper.get('authors'):
        bib += f"  author = {{{paper.get('authors')}}},\n"
    bib += f"  title = {{{paper.get('title')}}},\n"
    if paper.get('journal'):
        bib += f"  journal = {{{paper.get('journal')}}},\n"
    if paper.get('volume'):
        bib += f"  volume = {{{paper.get('volume')}}},\n"
    if paper.get('issue'):
        bib += f"  number = {{{paper.get('issue')}}},\n"
    if paper.get('pages'):
        bib += f"  pages = {{{paper.get('pages')}}},\n"
    if paper.get('publication_date'):
        bib += f"  year = {{{paper.get('publication_date')}}},\n"
    if paper.get('doi'):
        bib += f"  doi = {{{paper.get('doi')}}},\n"
    bib += "}"
    return bib


def _to_ris(paper):
    lines = []
    lines.append('TY  - JOUR')
    if paper.get('authors'):
        for a in _split_authors(paper.get('authors')):
            lines.append(f"AU  - {a}")
    if paper.get('title'):
        lines.append(f"TI  - {paper.get('title')}")
    if paper.get('journal'):
        lines.append(f"JO  - {paper.get('journal')}")
    if paper.get('year') or paper.get('publication_date'):
        lines.append(f"PY  - {paper.get('publication_date') or paper.get('year')}")
    if paper.get('volume'):
        lines.append(f"VL  - {paper.get('volume')}")
    if paper.get('issue'):
        lines.append(f"IS  - {paper.get('issue')}")
    if paper.get('pages'):
        lines.append(f"SP  - {paper.get('pages')}")
    if paper.get('doi'):
        lines.append(f"DO  - {paper.get('doi')}")
    lines.append('ER  -')
    return '\n'.join(lines)


def _to_endnote(paper):
    # Very basic EndNote tagged export (ENW)
    lines = []
    lines.append('%0 Journal Article')
    if paper.get('authors'):
        for a in _split_authors(paper.get('authors')):
            lines.append(f'%A {a}')
    if paper.get('title'):
        # Use double quotes for the f-string to allow single quotes inside
        lines.append(f"%T {paper.get('title')}")
    if paper.get('journal'):
        lines.append(f"%J {paper.get('journal')}")
    if paper.get('year'):
        lines.append(f"%D {paper.get('publication_date') or paper.get('year')}")
    if paper.get('volume'):
        lines.append(f"%V {paper.get('volume')}")
    if paper.get('issue'):
        lines.append(f"%N {paper.get('issue')}")
    if paper.get('pages'):
        lines.append(f"%P {paper.get('pages')}")
    if paper.get('doi'):
        lines.append(f"%R {paper.get('doi')}")
    return '\n'.join(lines)


@app.route('/export/<int:paper_id>/<format>')
def export_citation(paper_id, format):
    if 'user_id' not in session:
        return redirect(url_for('login'))
    conn = get_db_connection()
    paper = conn.execute('SELECT * FROM papers WHERE id = ? AND user_id = ?', (paper_id, session['user_id'])).fetchone()
    conn.close()
    if not paper:
        flash('Paper not found or access denied', 'error')
        return redirect(url_for('citations'))

    paper_dict = dict(paper)
    ensure_paper_metadata(paper_dict)
    if format == 'bibtex':
        content = _to_bibtex(paper_dict)
        mime = 'application/x-bibtex'
        ext = 'bib'
    elif format == 'ris':
        content = _to_ris(paper_dict)
        mime = 'application/x-research-info-systems'
        ext = 'ris'
    elif format == 'endnote':
        content = _to_endnote(paper_dict)
        mime = 'application/x-endnote-refer'
        ext = 'enw'
    else:
        flash('Unknown export format', 'error')
        return redirect(url_for('citations'))

    return (content, 200, {
        'Content-Type': mime,
        'Content-Disposition': f'attachment; filename="citation_{paper_id}.{ext}"'
    })

def translate_text(text, target_lang='en'):
    """Translate text to target language"""
    try:
        if target_lang == 'en':
            return text  # No translation needed for English
        
        translation = translator.translate(text, dest=target_lang)
        return translation.text
    except Exception as e:
        print(f"Translation error: {e}")
        return f"Translation failed: {str(e)}"

def get_db_connection():
    conn = sqlite3.connect('research_papers.db')
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db_connection()
    conn.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS papers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            filename TEXT NOT NULL,
            file_path TEXT NOT NULL,
            content TEXT,
            summary TEXT,
            authors TEXT,
            publication_date TEXT,
            journal TEXT,
            volume TEXT,
            issue TEXT,
            pages TEXT,
            doi TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS citations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paper_id INTEGER NOT NULL,
            citation_text TEXT NOT NULL,
            format_type TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (paper_id) REFERENCES papers (id)
        )
    ''')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS clusters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            cluster_name TEXT NOT NULL,
            paper_ids TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    ''')
    conn.commit()
    conn.close()


def _ensure_papers_table_columns():
    """Add missing metadata columns to `papers` table if not present."""
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("PRAGMA table_info(papers)")
    cols = [row[1] for row in cur.fetchall()]
    needed = {
        'journal': 'ALTER TABLE papers ADD COLUMN journal TEXT',
        'volume': 'ALTER TABLE papers ADD COLUMN volume TEXT',
        'issue': 'ALTER TABLE papers ADD COLUMN issue TEXT',
        'pages': 'ALTER TABLE papers ADD COLUMN pages TEXT',
        'doi': 'ALTER TABLE papers ADD COLUMN doi TEXT',
        # is_imported: flag set for papers created programmatically (e.g. via arXiv id)
        'is_imported': "ALTER TABLE papers ADD COLUMN is_imported INTEGER DEFAULT 0"
    }
    for col, stmt in needed.items():
        if col not in cols:
            try:
                cur.execute(stmt)
            except Exception as e:
                print(f"Could not add column {col}: {e}")
    conn.commit()
    conn.close()

def play_audio(filename):
    try:
        pygame.mixer.init()
        pygame.mixer.music.load(filename)
        pygame.mixer.music.play()
        while pygame.mixer.music.get_busy():
            pygame.time.Clock().tick(10)
    except Exception as e:
        print(f"Error playing audio: {e}")


def _mark_existing_virtual_papers():
    """Mark previously-created virtual/imported papers (e.g. filename like 'via-arxiv-...') as is_imported=1.

    This helps retroactively hide those entries from uploaded-paper lists and dashboard counts.
    """
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        # Mark papers where filename signals an arXiv import
        cur.execute("UPDATE papers SET is_imported = 1 WHERE filename LIKE 'via-arxiv-%' AND (is_imported IS NULL OR is_imported = 0)")
        # Also mark papers with empty file_path and a doi that looks like an arXiv id
        cur.execute("UPDATE papers SET is_imported = 1 WHERE (file_path IS NULL OR file_path = '') AND doi GLOB '*[0-9][0-9][0-9][0-9].*' AND (is_imported IS NULL OR is_imported = 0)")
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"Could not mark existing virtual papers: {e}")

@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        
        # Check for admin login
        if username == "admin" and password == "admin123":
            session['is_admin'] = True
            session['username'] = 'admin'
            flash('Admin login successful!', 'success')
            return redirect(url_for('admin_dashboard'))
        
        # Regular user login
        conn = get_db_connection()
        user = conn.execute('SELECT * FROM users WHERE username = ? AND password = ?', 
                           (username, password)).fetchone()
        conn.close()
        
        if user:
            session['user_id'] = user['id']
            session['username'] = user['username']
            session['is_admin'] = False
            flash('Login successful!', 'success')
            return redirect(url_for('dashboard'))
        else:
            flash('Invalid username or password', 'error')
    
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        email = request.form['email']
        
        conn = get_db_connection()
        try:
            conn.execute('INSERT INTO users (username, password, email) VALUES (?, ?, ?)',
                        (username, password, email))
            conn.commit()
            flash('Registration successful! Please login.', 'success')
            return redirect(url_for('login'))
        except sqlite3.IntegrityError:
            flash('Username or email already exists', 'error')
        finally:
            conn.close()
    
    return render_template('register.html')

@app.route('/dashboard')
def dashboard():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    conn = get_db_connection()
    # Only count user-uploaded papers (exclude imported/arXiv-created records)
    paper_count = conn.execute('SELECT COUNT(*) FROM papers WHERE user_id = ? AND (is_imported IS NULL OR is_imported = 0)', 
                              (session['user_id'],)).fetchone()[0]
    cluster_count = conn.execute('SELECT COUNT(*) FROM clusters WHERE user_id = ?', 
                                (session['user_id'],)).fetchone()[0]
    recent_papers = conn.execute('SELECT * FROM papers WHERE user_id = ? AND (is_imported IS NULL OR is_imported = 0) ORDER BY created_at DESC LIMIT 5', 
                                (session['user_id'],)).fetchall()
    # Compute live metrics so dashboard reflects current DB state
    # Total citations across all papers belonging to the user
    total_citations = conn.execute('''
        SELECT COUNT(*) FROM citations c
        JOIN papers p ON c.paper_id = p.id
        WHERE p.user_id = ?
    ''', (session['user_id'],)).fetchone()[0]
    # Analysis completed: count papers where a summary (analysis result) exists
    analysis_completed = conn.execute('''
        SELECT COUNT(*) FROM papers
        WHERE user_id = ? AND summary IS NOT NULL AND TRIM(summary) != ''
    ''', (session['user_id'],)).fetchone()[0]
    conn.close()
    
    return render_template('dashboard.html', 
                          paper_count=paper_count, 
                          cluster_count=cluster_count,
                          recent_papers=recent_papers,
                          total_citations=total_citations,
                          analysis_completed=analysis_completed)


@app.route('/api/search_paper')
def api_search_paper():
    """Return a small list of matching papers (id and title) for the logged-in user.

    Query parameter: q (partial or full title)
    """
    if 'user_id' not in session:
        return jsonify({'success': False, 'message': 'Not logged in'}), 401

    q = request.args.get('q', '').strip()
    if not q:
        return jsonify({'success': True, 'results': []})

    conn = get_db_connection()
    # Use simple LIKE matching, case-insensitive
    pattern = f"%{q}%"
    rows = conn.execute('SELECT id, title FROM papers WHERE user_id = ? AND title LIKE ? ORDER BY created_at DESC LIMIT 8',
                        (session['user_id'], pattern)).fetchall()
    conn.close()

    results = [{'id': r['id'], 'title': r['title']} for r in rows]
    return jsonify({'success': True, 'results': results})

@app.route('/upload', methods=['GET', 'POST'])
def upload():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    if request.method == 'POST':
        if 'file' not in request.files:
            flash('No file selected', 'error')
            return redirect(request.url)
        
        file = request.files['file']
        if file.filename == '':
            flash('No file selected', 'error')
            return redirect(request.url)
        
        if file and allowed_file(file.filename):
            filename = secure_filename(file.filename)
            file_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
            file.save(file_path)
            
            # Extract text based on file type
            if filename.lower().endswith('.pdf'):
                content = extract_text_from_pdf(file_path)
            elif filename.lower().endswith(('.doc', '.docx')):
                content = extract_text_from_docx(file_path)
            else:
                content = "Unsupported file format"
            # Derive a sensible title from content (fall back to filename without extension)
            derived_title = extract_title_from_content(content, filename)
            derived_title = clean_title(derived_title) if derived_title else clean_title(os.path.splitext(filename)[0])
            # Attempt to extract authors from first page heuristics
            parsed_front = parse_front_page_metadata(extract_first_page_text(file_path)) if filename.lower().endswith('.pdf') else {}
            parsed_authors = clean_authors(parsed_front.get('authors')) if parsed_front.get('authors') else None

            # Store in database
            conn = get_db_connection()
            conn.execute('''
                INSERT INTO papers (user_id, title, filename, file_path, content, authors)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (session['user_id'], derived_title, filename, file_path, content, parsed_authors))
            conn.commit()
            conn.close()
            
            flash('File uploaded successfully!', 'success')
            return redirect(url_for('dashboard'))
        else:
            flash('Invalid file type. Please upload PDF or DOC/DOCX files.', 'error')
    
    return render_template('upload.html')

@app.route('/summary', methods=['GET', 'POST'])
def summary():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    conn = get_db_connection()
    # Only show user-uploaded papers for summarization (exclude imported records)
    papers = conn.execute('SELECT * FROM papers WHERE user_id = ? AND (is_imported IS NULL OR is_imported = 0)', 
                         (session['user_id'],)).fetchall()
    conn.close()
    
    summary_result = None
    audio_file = None
    selected_language = 'en'
    original_summary = None
    
    if request.method == 'POST':
        paper_id = request.form['paper_id']
        query = request.form['query']
        selected_language = request.form.get('language', 'en')
        
        conn = get_db_connection()
        paper = conn.execute('SELECT * FROM papers WHERE id = ? AND user_id = ?', 
                            (paper_id, session['user_id'])).fetchone()
        conn.close()
        
        if paper:
            # Generate summary using Gemini AI
            prompt = f"Based on the following research paper content, {query}:\n\n{paper['content'][:4000]}"
            try:
                response = gemini_model.generate_content(prompt)
                original_summary = response.text
                summary_result = original_summary
                
                # Translate summary if language is not English
                if selected_language != 'en':
                    summary_result = translate_text(original_summary, selected_language)
                
                # Update summary in database (store original English version)
                conn = get_db_connection()
                conn.execute('UPDATE papers SET summary = ? WHERE id = ?', 
                            (original_summary, paper_id))
                conn.commit()
                conn.close()
                
                # Generate audio summary in the selected language
                try:
                    tts = gTTS(text=summary_result[:500], lang=selected_language)
                    audio_filename = f"summary_{paper_id}_{selected_language}.mp3"
                    audio_path = os.path.join('static', audio_filename)
                    tts.save(audio_path)
                    audio_file = audio_filename
                except Exception as e:
                    print(f"Audio generation error: {e}")
                    # Fallback to English audio
                    try:
                        tts = gTTS(text=original_summary[:500], lang='en')
                        audio_filename = f"summary_{paper_id}_en.mp3"
                        audio_path = os.path.join('static', audio_filename)
                        tts.save(audio_path)
                        audio_file = audio_filename
                    except Exception as e2:
                        print(f"Fallback audio generation error: {e2}")
                
            except Exception as e:
                summary_result = f"Error generating summary: {str(e)}"
    
    return render_template('summary.html', 
                         papers=papers, 
                         summary=summary_result, 
                         audio_file=audio_file,
                         languages=SUPPORTED_LANGUAGES,
                         selected_language=selected_language,
                         original_summary=original_summary)

@app.route('/translate_summary', methods=['POST'])
def translate_summary():
    """API endpoint to translate existing summary"""
    if 'user_id' not in session:
        return jsonify({'success': False, 'message': 'Not logged in'})
    
    data = request.get_json()
    summary_text = data.get('summary_text')
    target_language = data.get('target_language', 'en')
    
    if not summary_text:
        return jsonify({'success': False, 'message': 'No summary text provided'})
    
    try:
        translated_summary = translate_text(summary_text, target_language)
        return jsonify({
            'success': True, 
            'translated_summary': translated_summary,
            'target_language': SUPPORTED_LANGUAGES.get(target_language, 'Unknown')
        })
    except Exception as e:
        return jsonify({'success': False, 'message': f'Translation failed: {str(e)}'})

@app.route('/clustering')
def clustering():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    conn = get_db_connection()
    # Only show user-uploaded papers in the citations UI list
    papers = conn.execute('SELECT * FROM papers WHERE user_id = ? AND (is_imported IS NULL OR is_imported = 0)', 
                         (session['user_id'],)).fetchall()
    clusters = conn.execute('SELECT * FROM clusters WHERE user_id = ?', 
                           (session['user_id'],)).fetchall()
    conn.close()
    
    # Perform clustering if we have papers
    clustered_papers = {}
    if papers:
        # Build metadata (title + abstract + keywords) for each paper
        metadata_texts = []
        valid_paper_indices = []

        for i, paper in enumerate(papers):
            content = paper['content'] or ''
            if not content or len(content) < 50:
                # Skip extremely short contents
                continue

            title = paper['title'] if paper['title'] else extract_title_from_content(content, paper['filename'])
            abstract = extract_abstract_from_content(content)
            # We'll extract keywords from the content later in batch
            metadata_texts.append({'title': title, 'abstract': abstract, 'content': content, 'paper_idx': i})
            valid_paper_indices.append(i)

        if len(metadata_texts) > 1:
            # Prepare texts for keyword extraction and vectorization
            combined_for_kws = [m['title'] + ' ' + m['abstract'] + ' ' + m['content'][:2000] for m in metadata_texts]
            keywords_list = extract_keywords_for_documents(combined_for_kws, top_n=6)

            # Build final text for vectorization using title + abstract + keywords
            final_texts = []
            for idx, m in enumerate(metadata_texts):
                kws = ' '.join(keywords_list[idx]) if idx < len(keywords_list) else ''
                final = f"{m['title']} {m['abstract']} {kws}"
                final_texts.append(final)

            try:
                vectorizer = TfidfVectorizer(max_features=1000, stop_words='english')
                tfidf_matrix = vectorizer.fit_transform(final_texts)

                # Choose number of clusters (simple heuristic: min(5, sqrt(N)))
                n_clusters = min(5, max(2, int(np.sqrt(len(final_texts)))))
                kmeans = KMeans(n_clusters=n_clusters, random_state=42)
                clusters_result = kmeans.fit_predict(tfidf_matrix)

                # get feature names for labels
                try:
                    feature_names = vectorizer.get_feature_names_out()
                except Exception:
                    feature_names = vectorizer.get_feature_names()

                centroids = kmeans.cluster_centers_
                top_n = 4
                top_terms_per_cluster = []
                for c in centroids:
                    top_indices = np.argsort(c)[::-1][:top_n]
                    top_terms = [feature_names[i] for i in top_indices if i < len(feature_names)]
                    top_terms_per_cluster.append(top_terms)

                # Group papers by cluster and attach labels
                for idx, cluster_id in enumerate(clusters_result):
                    paper_index = metadata_texts[idx]['paper_idx']
                    if cluster_id not in clustered_papers:
                        label = ', '.join(top_terms_per_cluster[cluster_id]) if cluster_id < len(top_terms_per_cluster) else f'Cluster {cluster_id + 1}'
                        clustered_papers[cluster_id] = {'label': label, 'papers': []}
                    clustered_papers[cluster_id]['papers'].append(papers[paper_index])
            except Exception as e:
                print(f"Clustering error: {e}")
                if final_texts:
                    clustered_papers[0] = {'label': 'All papers', 'papers': [papers[m['paper_idx']] for m in metadata_texts]}
        elif len(metadata_texts) == 1:
            clustered_papers[0] = {'label': 'Single paper', 'papers': [papers[metadata_texts[0]['paper_idx']]]}
    
    return render_template('clustering.html', clusters=clustered_papers, db_clusters=clusters)

@app.route('/save_cluster', methods=['POST'])
def save_cluster():
    if 'user_id' not in session:
        return jsonify({'success': False, 'message': 'Not logged in'})
    
    cluster_name = request.json.get('cluster_name')
    paper_ids = request.json.get('paper_ids', [])
    
    conn = get_db_connection()
    conn.execute('INSERT INTO clusters (user_id, cluster_name, paper_ids) VALUES (?, ?, ?)',
                (session['user_id'], cluster_name, json.dumps(paper_ids)))
    conn.commit()
    conn.close()
    
    return jsonify({'success': True, 'message': 'Cluster saved successfully'})


@app.route('/delete_cluster/<int:cluster_id>', methods=['POST'])
def delete_cluster(cluster_id):
    if 'user_id' not in session:
        return jsonify({'success': False, 'message': 'Not logged in'})

    conn = get_db_connection()
    cluster = conn.execute('SELECT * FROM clusters WHERE id = ? AND user_id = ?', (cluster_id, session['user_id'])).fetchone()
    if not cluster:
        conn.close()
        return jsonify({'success': False, 'message': 'Cluster not found or access denied'})

    conn.execute('DELETE FROM clusters WHERE id = ?', (cluster_id,))
    conn.commit()
    conn.close()

    return jsonify({'success': True, 'message': 'Cluster deleted'})

@app.route('/citations', methods=['GET', 'POST'])
def citations():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    conn = get_db_connection()
    # Only show user-uploaded papers in the citations UI list
    papers = conn.execute('SELECT * FROM papers WHERE user_id = ? AND (is_imported IS NULL OR is_imported = 0)', 
                         (session['user_id'],)).fetchall()
    
    # Fetch all citations for this user's papers (including imported/arXiv-created papers)
    citations_list = conn.execute('''
        SELECT c.* FROM citations c
        JOIN papers p ON c.paper_id = p.id
        WHERE p.user_id = ?
        ORDER BY c.created_at DESC
    ''', (session['user_id'],)).fetchall()
    
    conn.close()
    
    if request.method == 'POST':
        # Support either selecting an existing paper or providing an arXiv ID to generate a citation
        paper_id = request.form.get('paper_id')
        arxiv_input = request.form.get('arxiv_id', '').strip()
        format_type = request.form['format_type']

        conn = get_db_connection()
        paper = None

        # If arXiv ID was provided, try to find an existing paper by arXiv ID first
        if arxiv_input:
            # We reuse the doi column to store arXiv id for compatibility
            paper = conn.execute('SELECT * FROM papers WHERE doi = ? AND user_id = ?', (arxiv_input, session['user_id'])).fetchone()
            if not paper:
                # Try arXiv API to fetch metadata and create a minimal paper record for this user
                cross = fetch_metadata_from_arxiv(arxiv_input)
                title = cross.get('title') if cross.get('title') else arxiv_input
                authors = cross.get('authors') if cross.get('authors') else ''
                pub_date = cross.get('publication_date') if cross.get('publication_date') else None
                journal = cross.get('journal') if cross.get('journal') else None
                volume = None
                issue = None
                pages = None

                # Insert a minimal paper record and use it for citation generation
                cur = conn.cursor()
                cur.execute('''INSERT INTO papers (user_id, title, filename, file_path, content, authors, publication_date, journal, volume, issue, pages, doi, is_imported)
                               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)''',
                            (session['user_id'], title, f'via-arxiv-{arxiv_input}', '', '', authors, pub_date, journal, volume, issue, pages, arxiv_input))
                conn.commit()
                new_id = cur.lastrowid
                paper = conn.execute('SELECT * FROM papers WHERE id = ? AND user_id = ?', (new_id, session['user_id'])).fetchone()

        # If no DOI-based paper, but a paper_id was selected, use that
        if not paper and paper_id:
            try:
                pid = int(paper_id)
            except Exception:
                pid = None
            if pid:
                paper = conn.execute('SELECT * FROM papers WHERE id = ? AND user_id = ?', (pid, session['user_id'])).fetchone()

        if paper:
            # Try to augment/ensure metadata
            paper_dict = ensure_paper_metadata(dict(paper))
            citation = format_citation(paper_dict, format_type)
            # Save citation to database
            conn.execute('INSERT INTO citations (paper_id, citation_text, format_type) VALUES (?, ?, ?)',
                        (paper_dict.get('id'), citation, format_type))
            conn.commit()

        conn.close()
        flash('Citation generated successfully!', 'success')
        return redirect(url_for('citations'))
    
    return render_template('citations.html', papers=papers, citations=citations_list)


@app.route('/citation/<int:citation_id>/delete', methods=['POST'])
def delete_citation(citation_id):
    if 'user_id' not in session:
        return jsonify({'success': False, 'message': 'Not logged in'})

    conn = get_db_connection()
    # Verify the citation exists and belongs to one of the user's papers
    citation = conn.execute('SELECT * FROM citations WHERE id = ?', (citation_id,)).fetchone()
    if not citation:
        conn.close()
        return jsonify({'success': False, 'message': 'Citation not found'})

    paper = conn.execute('SELECT * FROM papers WHERE id = ? AND user_id = ?', (citation['paper_id'], session['user_id'])).fetchone()
    if not paper:
        conn.close()
        return jsonify({'success': False, 'message': 'Permission denied'})

    conn.execute('DELETE FROM citations WHERE id = ?', (citation_id,))
    conn.commit()
    conn.close()

    # If the request is AJAX/JSON, return JSON; otherwise redirect back
    if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify({'success': True, 'message': 'Citation deleted'})
    flash('Citation deleted', 'success')
    return redirect(url_for('citations'))


@app.route('/paper/<int:paper_id>')
def view_paper(paper_id):
    """View a paper's metadata and content"""
    if 'user_id' not in session:
        return redirect(url_for('login'))

    conn = get_db_connection()
    paper = conn.execute('SELECT * FROM papers WHERE id = ? AND user_id = ?', (paper_id, session['user_id'])).fetchone()
    conn.close()

    if not paper:
        flash('Paper not found or access denied', 'error')
        return redirect(url_for('clustering'))

    return render_template('view_paper.html', paper=paper)


@app.route('/paper/<int:paper_id>/edit', methods=['GET', 'POST'])
def edit_paper(paper_id):
    if 'user_id' not in session:
        return redirect(url_for('login'))

    conn = get_db_connection()
    paper = conn.execute('SELECT * FROM papers WHERE id = ? AND user_id = ?', (paper_id, session['user_id'])).fetchone()
    if not paper:
        conn.close()
        flash('Paper not found or access denied', 'error')
        return redirect(url_for('clustering'))

    if request.method == 'POST':
        title = request.form.get('title', paper['title'])
        authors = request.form.get('authors', paper['authors'])
        publication_date = request.form.get('publication_date', paper['publication_date'])
        content = request.form.get('content', paper['content'])

        conn.execute('UPDATE papers SET title = ?, authors = ?, publication_date = ?, content = ? WHERE id = ?',
                     (title, authors, publication_date, content, paper_id))
        conn.commit()
        conn.close()
        flash('Paper updated successfully', 'success')
        return redirect(url_for('view_paper', paper_id=paper_id))

    conn.close()
    return render_template('edit_paper.html', paper=paper)


@app.route('/paper/<int:paper_id>/delete', methods=['POST'])
def delete_paper(paper_id):
    if 'user_id' not in session:
        return jsonify({'success': False, 'message': 'Not logged in'})

    conn = get_db_connection()
    paper = conn.execute('SELECT * FROM papers WHERE id = ? AND user_id = ?', (paper_id, session['user_id'])).fetchone()
    if not paper:
        conn.close()
        return jsonify({'success': False, 'message': 'Paper not found or access denied'})

    # Delete file from disk if exists
    file_path = paper['file_path']
    try:
        if file_path and os.path.exists(file_path):
            os.remove(file_path)
    except Exception as e:
        # Log but continue
        print(f"Error deleting file {file_path}: {e}")

    # Remove from DB
    conn.execute('DELETE FROM papers WHERE id = ?', (paper_id,))
    conn.commit()
    conn.close()

    return jsonify({'success': True, 'message': 'Paper deleted'})


@app.route('/download/<int:paper_id>')
def download_paper(paper_id):
    """Download the original uploaded file for a paper"""
    if 'user_id' not in session:
        return redirect(url_for('login'))

    conn = get_db_connection()
    paper = conn.execute('SELECT * FROM papers WHERE id = ? AND user_id = ?', (paper_id, session['user_id'])).fetchone()
    conn.close()

    if not paper:
        flash('Paper not found or access denied', 'error')
        return redirect(url_for('clustering'))

    file_path = paper['file_path']
    if not file_path or not os.path.exists(file_path):
        flash('File not available for download', 'error')
        return redirect(url_for('view_paper', paper_id=paper_id))

    # Use send_file to return the uploaded file
    try:
        return send_file(file_path, as_attachment=True)
    except Exception as e:
        flash('Error sending file: ' + str(e), 'error')
        return redirect(url_for('view_paper', paper_id=paper_id))

@app.route('/plagiarism')
def plagiarism():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    conn = get_db_connection()
    # Only consider user-uploaded papers for plagiarism checks
    papers = conn.execute('SELECT * FROM papers WHERE user_id = ? AND (is_imported IS NULL OR is_imported = 0)', 
                         (session['user_id'],)).fetchall()
    conn.close()
    
    # Get selected paper ID from query params
    selected_paper_id = None
    similarity_results = []
    try:
        paper_id = request.args.get('paper_id')
        if paper_id:
            selected_paper_id = int(paper_id)
    except (TypeError, ValueError):
        pass

    if selected_paper_id and len(papers) > 1:
        # Find the selected paper
        selected_paper = next((p for p in papers if p['id'] == selected_paper_id), None)
        if selected_paper and selected_paper['content'] and len(selected_paper['content']) >= 100:
            # Compare with all other papers
            for paper in papers:
                if paper['id'] != selected_paper_id and paper['content'] and len(paper['content']) >= 100:
                    try:
                        # Create TF-IDF vectors for just these two papers
                        vectorizer = TfidfVectorizer(max_features=1000, stop_words='english')
                        tfidf_matrix = vectorizer.fit_transform([selected_paper['content'], paper['content']])
                        
                        # Calculate similarity
                        similarity = cosine_similarity(tfidf_matrix[0:1], tfidf_matrix[1:2])[0][0]
                        
                        # Add to results if there's any meaningful similarity
                        similarity_results.append({
                            'paper_id': paper['id'],
                            'paper_title': paper['title'],
                            'similarity': similarity
                        })
                    except Exception as e:
                        print(f"Similarity calculation error for papers {selected_paper_id} vs {paper['id']}: {e}")

            # Sort results by similarity (highest first)
            similarity_results.sort(key=lambda x: x['similarity'], reverse=True)
    
    return render_template('plagiarism.html', 
                          papers=papers,
                          selected_paper_id=selected_paper_id,
                          similarity_results=similarity_results)

@app.route('/metrics')
def metrics():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    conn = get_db_connection()
    try:
        # Get user-uploaded papers for metrics calculations
        papers = conn.execute('SELECT * FROM papers WHERE user_id = ? AND (is_imported IS NULL OR is_imported = 0)', 
                            (session['user_id'],)).fetchall()
        
        # Calculate basic metrics
        total_papers = len(papers)
        
        # Get citations
        citations = conn.execute('SELECT * FROM citations WHERE user_id = ?', 
                               (session['user_id'],)).fetchall()
        total_citations = len(citations)
        
        # Calculate average citations per paper
        avg_citations = round(total_citations / total_papers if total_papers > 0 else 0, 2)
        
        # Get paper topics/categories
        topics = conn.execute('''
            SELECT DISTINCT category 
            FROM papers 
            WHERE user_id = ? AND category IS NOT NULL
        ''', (session['user_id'],)).fetchall()
        total_topics = len(topics)
        
        metrics = {
            'total_papers': total_papers,
            'total_citations': total_citations,
            'avg_citations': avg_citations,
            'total_topics': total_topics
        }
        
        return render_template('metrics.html', metrics=metrics)
    finally:
        conn.close()

@app.route('/author_metrics')
def author_metrics():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    return render_template('author_metrics.html')
    
    conn = get_db_connection()
    # Only use user-uploaded papers for metrics calculations
    papers = conn.execute('SELECT * FROM papers WHERE user_id = ? AND (is_imported IS NULL OR is_imported = 0)', 
                         (session['user_id'],)).fetchall()
    
    # Calculate basic metrics
    total_papers = len(papers)
    
    # Calculate average paper length
    total_length = 0
    for paper in papers:
        if paper['content']:
            total_length += len(paper['content'])
    avg_length = total_length / total_papers if total_papers > 0 else 0
    
    # Get citation count
    citation_count = conn.execute('SELECT COUNT(*) FROM citations c JOIN papers p ON c.paper_id = p.id WHERE p.user_id = ?', 
                                (session['user_id'],)).fetchone()[0]
    
    # Calculate h-index (simplified)
    citations_per_paper = []
    for paper in papers:
        paper_citations = conn.execute('SELECT COUNT(*) FROM citations WHERE paper_id = ?', 
                                      (paper['id'],)).fetchone()[0]
        citations_per_paper.append(paper_citations)
    
    citations_per_paper.sort(reverse=True)
    h_index = 0
    for i, count in enumerate(citations_per_paper):
        if count >= i + 1:
            h_index = i + 1
        else:
            break
    
    conn.close()
    
    metrics_data = {
        'total_papers': total_papers,
        'avg_paper_length': round(avg_length),
        'total_citations': citation_count,
        'h_index': h_index,
        'papers_with_citations': sum(1 for count in citations_per_paper if count > 0)
    }
    
    return render_template('metrics.html', metrics=metrics_data)

@app.route('/logout')
def logout():
    session.clear()
    flash('You have been logged out', 'info')
    return redirect(url_for('login'))

# Admin route decorator
def admin_required(f):
    from functools import wraps
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('is_admin', False):
            flash('Access denied. Admin privileges required.', 'error')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

@app.route('/admin/dashboard')
@admin_required
def admin_dashboard():
    conn = get_db_connection()
    
    # Get statistics
    total_users = conn.execute('SELECT COUNT(*) as count FROM users').fetchone()['count']
    total_papers = conn.execute('SELECT COUNT(*) as count FROM papers').fetchone()['count']
    
    # Get recent users with their paper counts
    recent_users = conn.execute('''
        SELECT u.*, COUNT(p.id) as paper_count 
        FROM users u 
        LEFT JOIN papers p ON u.id = p.user_id 
        GROUP BY u.id 
        ORDER BY u.created_at DESC LIMIT 5
    ''').fetchall()
    
    # Get recent papers with usernames
    recent_papers = conn.execute('''
        SELECT p.*, u.username 
        FROM papers p 
        JOIN users u ON p.user_id = u.id 
        ORDER BY p.created_at DESC LIMIT 5
    ''').fetchall()
    
    # Get number of active users today
    today = datetime.now().strftime('%Y-%m-%d')
    active_today = conn.execute('''
        SELECT COUNT(DISTINCT user_id) as count 
        FROM papers 
        WHERE created_at LIKE ?
    ''', (f'{today}%',)).fetchone()['count']
    
    conn.close()
    
    return render_template('admin_dashboard.html',
                         total_users=total_users,
                         total_papers=total_papers,
                         active_today=active_today,
                         recent_users=recent_users,
                         recent_papers=recent_papers)

@app.route('/admin/users')
@admin_required
def admin_users():
    conn = get_db_connection()
    users = conn.execute('''
        SELECT u.*, COUNT(p.id) as paper_count 
        FROM users u 
        LEFT JOIN papers p ON u.id = p.user_id 
        GROUP BY u.id 
        ORDER BY u.created_at DESC
    ''').fetchall()
    conn.close()
    
    return render_template('admin_users.html', users=users)

@app.route('/admin/papers')
@admin_required
def admin_papers():
    conn = get_db_connection()
    papers = conn.execute('''
        SELECT p.*, u.username 
        FROM papers p 
        JOIN users u ON p.user_id = u.id 
        ORDER BY p.created_at DESC
    ''').fetchall()
    conn.close()
    
    return render_template('admin_papers.html', papers=papers)

@app.route('/admin/users/<int:user_id>/papers')
@admin_required
def admin_user_papers(user_id):
    conn = get_db_connection()
    papers = conn.execute('''
        SELECT p.*, u.username 
        FROM papers p 
        JOIN users u ON p.user_id = u.id 
        WHERE p.user_id = ? 
        ORDER BY p.created_at DESC
    ''', (user_id,)).fetchall()
    conn.close()
    
    return render_template('admin_papers.html', papers=papers)

@app.route('/admin/users/<int:user_id>/deactivate', methods=['POST'])
@admin_required
def admin_deactivate_user(user_id):
    conn = get_db_connection()
    conn.execute('UPDATE users SET is_active = 0 WHERE id = ?', (user_id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/admin/users/<int:user_id>/activate', methods=['POST'])
@admin_required
def admin_activate_user(user_id):
    conn = get_db_connection()
    conn.execute('UPDATE users SET is_active = 1 WHERE id = ?', (user_id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/admin/papers/<int:paper_id>/delete', methods=['POST'])
@admin_required
def admin_delete_paper(paper_id):
    conn = get_db_connection()
    # Get paper info first
    paper = conn.execute('SELECT file_path FROM papers WHERE id = ?', (paper_id,)).fetchone()
    
    if paper and paper['file_path']:
        # Delete the actual file
        try:
            if os.path.exists(paper['file_path']):
                os.remove(paper['file_path'])
        except Exception as e:
            print(f"Error deleting file: {e}")
    
    # Delete from database
    conn.execute('DELETE FROM papers WHERE id = ?', (paper_id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

if __name__ == '__main__':
    if not os.path.exists(app.config['UPLOAD_FOLDER']):
        os.makedirs(app.config['UPLOAD_FOLDER'])
    init_db()
    # ensure optional metadata columns exist
    try:
        _ensure_papers_table_columns()
    except Exception as e:
        print(f"Schema migration issue: {e}")
    app.run(debug=True)