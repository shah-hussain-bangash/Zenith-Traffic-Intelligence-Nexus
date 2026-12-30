"""Close test SQLite connections after commit or rollback, including on Windows."""
from contextlib import contextmanager
import sqlite3

@contextmanager
def fixture_connection(*args, **kwargs):
    conn = sqlite3.connect(*args, **kwargs)
    try:
        with conn:
            yield conn
    finally:
        conn.close()
