"""独立只读核对事件、截图、时间、点位和人工复核，无需启动模型。"""
import argparse
from contextlib import closing
from pathlib import Path
import os
import sqlite3
import json
import hashlib

ROOT=Path(__file__).resolve().parents[1]
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("event",nargs="?",help="完整事件编号。缺省核对最近一次提示。")
    args=parser.parse_args()
    path=Path(os.environ.get("T03_HOME") or ROOT/"local")/"fall03.sqlite3"
    if not path.is_file():
        raise SystemExit("未找到本机业务库，请先在工作台完成一次图组分析。")
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        row=db.execute("""
          SELECT e.*,r.status,r.mode,r.elapsed,f.timing,f.state,v.meta,v.image,p.snapshot
          FROM events e JOIN runs r ON r.run=e.run
          JOIN frames f ON f.run=e.run AND f.seq=e.seq
          JOIN evidence v ON v.source=f.source AND v.seq=f.seq
          JOIN parameters p ON p.run=e.run
          WHERE ? IS NULL OR e.event_id=? ORDER BY r.created DESC,e.seq DESC LIMIT 1
          """,(args.event,args.event)).fetchone()
        if not row:
            raise SystemExit("本机库中未找到该提示。请使用本机工作台新生成的完整编号。")
        rec=dict(row)
        evidence=rec.pop("image")
        meta=json.loads(rec.pop("meta"))
        params=json.loads(rec.pop("snapshot"))
        rec["timing"]=json.loads(rec["timing"])
        rec["image_bytes"]=len(evidence)
        rec["image_sha256"]=hashlib.sha256(evidence).hexdigest()
        rec["image_ref"]=meta["relative_path"]
        rec["frame_id"]=meta["frame_id"]
        rec["time_source"]=meta["time_source"]
        rec["model_mode"]=params["model_mode"]
        rec["reviews"]=[dict(k) for k in db.execute(
            "SELECT created,verdict,note FROM reviews WHERE event_id=? ORDER BY id",(rec["event_id"],))]
        rec["核对一致"]=bool(evidence.startswith(b"\x89PNG\r\n\x1a\n") and params["threshold"]==rec["threshold"]
          and rec["duration"]>rec["threshold"] and meta["captured_at"]==rec["trigger_at"]
          and all(rec[k]==meta[k] for k in ("site_id","site_name")))
        print(json.dumps(rec,ensure_ascii=False,indent=2))
        return 0 if rec["核对一致"] else 1

if __name__=="__main__":
    raise SystemExit(main())
