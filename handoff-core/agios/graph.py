import json
from .db import connect
def rebuild_graph_projection(db_path):
    c=connect(db_path)
    try:
        c.execute("BEGIN IMMEDIATE"); c.execute("DELETE FROM graph_edges"); c.execute("DELETE FROM graph_nodes")
        seq=c.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]
        for r in c.execute("SELECT source_id,sha256 FROM sources").fetchall(): c.execute("INSERT INTO graph_nodes VALUES(?,?,?,?)",(r["source_id"],"SOURCE",json.dumps({"sha256":r["sha256"]}),seq))
        for r in c.execute("SELECT atom_id,atom_type,source_id FROM atoms").fetchall():
            c.execute("INSERT INTO graph_nodes VALUES(?,?,?,?)",(r["atom_id"],"ATOM",json.dumps({"atom_type":r["atom_type"]}),seq))
            if r["source_id"]: c.execute("INSERT INTO graph_edges VALUES(?,?,?,?,?,?)",(f"edge:{r['atom_id']}:{r['source_id']}",r["atom_id"],r["source_id"],"DERIVED_FROM","{}",seq))
        c.commit()
        return {"nodes":c.execute("SELECT COUNT(*) FROM graph_nodes").fetchone()[0],"edges":c.execute("SELECT COUNT(*) FROM graph_edges").fetchone()[0],"projection_seq":seq}
    except: c.rollback(); raise
    finally: c.close()
