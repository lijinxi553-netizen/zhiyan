"""One-time private data bootstrap for the independently hosted web edition."""
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from .config import DATA_DIR, PROJECT_DIR


def restore():
    source = PROJECT_DIR / 'cloud-seed'
    marker = DATA_DIR / '.cloud-seed-complete'
    if os.environ.get('ZHIYAN_WEB_ONLY') != '1' or marker.exists() or not source.is_dir():
        return
    database = DATA_DIR / 'zhiyan.db'
    empty = not database.exists()
    if not empty:
        with closing(sqlite3.connect(database)) as db:
            tables = {row[0] for row in db.execute("select name from sqlite_master where type='table'")}
            empty = 'groups' not in tables or db.execute('select count(*) from groups').fetchone()[0] == 0
    # Never replace data the cloud user has already imported or edited.
    if empty and (source / 'zhiyan.db').is_file():
        shutil.copy2(source / 'zhiyan.db', database)
    for folder in ('fans', 'greetings'):
        base = source / folder
        if not base.is_dir(): continue
        for item in base.rglob('*'):
            if item.is_file():
                target = DATA_DIR / folder / item.relative_to(base)
                target.parent.mkdir(parents=True, exist_ok=True)
                if not target.exists(): shutil.copy2(item, target)
    marker.write_text('Private web snapshot initialized; later redeploys preserve cloud data.', encoding='utf-8')
