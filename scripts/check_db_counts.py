import sqlite3
import sys
user_id = int(sys.argv[1]) if len(sys.argv) > 1 else 1
conn = sqlite3.connect('research_papers.db')
cur = conn.cursor()
citations = cur.execute('SELECT COUNT(*) FROM citations c JOIN papers p ON c.paper_id = p.id WHERE p.user_id = ?', (user_id,)).fetchone()[0]
analysis = cur.execute("SELECT COUNT(*) FROM papers WHERE user_id = ? AND summary IS NOT NULL AND TRIM(summary) != ''", (user_id,)).fetchone()[0]
print('DB counts -> user_id:', user_id, 'citations:', citations, 'analysis_completed:', analysis)
conn.close()
