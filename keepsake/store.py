"""Everything the bot remembers, in one SQLite file."""
import json
import sqlite3
import time
from dataclasses import dataclass, field

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts(message_id INTEGER PRIMARY KEY, grp TEXT, posted INTEGER, tracked INTEGER, links TEXT,
    hours INTEGER, replaced_by INTEGER DEFAULT 0, retry_at INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS keeps(message_id INTEGER, user_id INTEGER, PRIMARY KEY(message_id, user_id));
CREATE TABLE IF NOT EXISTS events(at INTEGER, kind TEXT, detail TEXT, post INTEGER, other INTEGER);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


@dataclass
class Post:
    """A message, or a whole album, that carries at least one link."""
    grp: str
    posted: int
    hours: int
    ids: list = field(default_factory=list)
    links: set = field(default_factory=set)
    replaced_by: int = 0
    retry_at: int = 0
    tracked: bool = False
    kept_by: set = field(default_factory=set)

    @property
    def id(self):
        return self.ids[0]

    @property
    def link(self):
        return min(self.links, default="")

    @property
    def due_at(self):
        return max(0 if self.replaced_by else self.posted + self.hours * 3600, self.retry_at)


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        if not self.get("since"):
            self.set("since", int(time.time()))

    def get(self, key, default=None):
        row = self.db.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
        return row["v"] if row else default

    def set(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (key, str(value)))

    def note(self, kind, detail="", post=None, other=None):
        self.db.execute("INSERT INTO events VALUES(?,?,?,?,?)", (int(time.time()), kind, detail, post, other))

    def noted(self, kind, post):
        return bool(self.db.execute("SELECT 1 FROM events WHERE kind=? AND post=?", (kind, post)).fetchone())

    def events(self, since):
        return [tuple(r) for r in self.db.execute("SELECT * FROM events WHERE at>? ORDER BY at, rowid", (since,))]

    def save(self, message_id, grp, posted, links, hours):
        self.db.execute("""INSERT INTO posts(message_id, grp, posted, tracked, links, hours) VALUES(?,?,?,?,?,?)
            ON CONFLICT(message_id) DO UPDATE SET tracked=excluded.tracked, links=excluded.links""",
                        (message_id, grp, posted, bool(links), json.dumps(sorted(links)), hours))

    def is_tracked(self, grp):
        return bool(self.db.execute("SELECT 1 FROM posts WHERE tracked=1 AND grp=?", (grp,)).fetchone())

    def drop(self, message_id):
        self.db.execute("DELETE FROM posts WHERE message_id=?", (message_id,))
        self.db.execute("DELETE FROM keeps WHERE message_id=?", (message_id,))

    def replace(self, older, newer):
        self.db.execute("UPDATE posts SET replaced_by=? WHERE grp=?", (newer.id, older.grp))

    def retry_later(self, message_id, at):
        self.db.execute("UPDATE posts SET retry_at=? WHERE message_id=?", (at, message_id))

    def keep(self, message_id, user_id):
        return self.db.execute("INSERT OR IGNORE INTO keeps VALUES(?,?)", (message_id, user_id)).rowcount > 0

    def unkeep(self, message_id, user_id):
        self.db.execute("DELETE FROM keeps WHERE message_id=? AND user_id=?", (message_id, user_id))

    def tracked(self):
        """Tracked posts, oldest first."""
        kept, posts = {}, {}
        for r in self.db.execute("SELECT * FROM keeps"):
            kept.setdefault(r["message_id"], set()).add(r["user_id"])
        for r in self.db.execute("SELECT * FROM posts ORDER BY message_id"):
            p = posts.setdefault(r["grp"], Post(r["grp"], r["posted"], r["hours"]))
            p.ids.append(r["message_id"])
            p.links |= set(json.loads(r["links"]))
            p.tracked |= bool(r["tracked"])
            p.replaced_by = max(p.replaced_by, r["replaced_by"])
            p.retry_at = max(p.retry_at, r["retry_at"])
            p.kept_by |= kept.get(r["message_id"], set())
        return [p for p in posts.values() if p.tracked]

    def tidy(self, now):
        self.db.execute("DELETE FROM posts WHERE posted<? AND grp NOT IN (SELECT grp FROM posts WHERE tracked=1)",
                        (now - 2 * 86400,))     # albums without a link
        self.db.execute("DELETE FROM events WHERE at<?", (now - 30 * 86400,))

    def start_over(self):
        self.db.execute("DELETE FROM posts")
        self.db.execute("DELETE FROM keeps")
