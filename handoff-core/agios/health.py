from .db import connect
from .events import verify_event_chain
from .routing import routing_summary
def health_report(db_path):
    c=connect(db_path)
    try:
        counts={t:c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("events","sources","atoms","tasks","approvals","graph_nodes","graph_edges")}
        fk=c.execute("PRAGMA foreign_key_check").fetchall()
        v=c.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
    finally: c.close()
    chain=verify_event_chain(db_path)
    return {"status":"HEALTHY" if chain["valid"] and not fk else "DEGRADED","schema_version":v["value"] if v else None,"counts":counts,"foreign_key_violations":len(fk),"event_chain":chain,"routing":routing_summary(db_path)}
