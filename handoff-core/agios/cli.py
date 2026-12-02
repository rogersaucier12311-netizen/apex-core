import argparse,json
from .db import initialize,connect
from .health import health_report
from .intake import register_source
def main():
    p=argparse.ArgumentParser(prog="agios"); p.add_argument("--db",default="./state/continuity.db")
    s=p.add_subparsers(dest="cmd",required=True); s.add_parser("init"); s.add_parser("health"); s.add_parser("list-sources")
    a=s.add_parser("add-source"); a.add_argument("path"); x=p.parse_args()
    if x.cmd=="init": initialize(x.db); out={"initialized":True,"db":x.db}
    elif x.cmd=="health": out=health_report(x.db)
    elif x.cmd=="add-source": out=register_source(x.db,x.path)
    else:
        c=connect(x.db)
        try: out=[dict(r) for r in c.execute("SELECT * FROM sources ORDER BY created_at_ms")]
        finally: c.close()
    print(json.dumps(out,indent=2))
if __name__=="__main__": main()
