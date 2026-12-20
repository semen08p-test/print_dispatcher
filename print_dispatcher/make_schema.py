import db, service
from pathlib import Path
db.DB_PATH = Path('schema_tmp.db')
if db.DB_PATH.exists():
    db.DB_PATH.unlink()
service.init()
conn = db.connect()
rows = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND sql IS NOT NULL ORDER BY name").fetchall()
sql = "\n\n".join(r["sql"] + ";" for r in rows)
Path("schema.sql").write_text(sql, encoding="utf-8")
conn.close()
try:
    db.DB_PATH.unlink()
except Exception:
    pass
print("ok")
