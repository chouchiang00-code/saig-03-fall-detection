"""单题本地数据库。分析、参数、图像证据、事件、人工复核独立关联。"""
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4
from inputs import TZ
from vision import ROOT,InputError

VERDICTS=("需关注","误报","无法判断")
SCHEMA="""
CREATE TABLE IF NOT EXISTS sources (
    source TEXT PRIMARY KEY, created TEXT NOT NULL, title TEXT NOT NULL, total INTEGER NOT NULL,
    provenance TEXT NOT NULL, warnings TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS evidence (
    source TEXT NOT NULL REFERENCES sources(source) ON DELETE CASCADE,
    seq INTEGER NOT NULL, meta TEXT NOT NULL, scene_cut INTEGER NOT NULL,
    image BLOB NOT NULL, thumbnail BLOB NOT NULL, PRIMARY KEY(source,seq));
CREATE TABLE IF NOT EXISTS runs (
    run TEXT PRIMARY KEY, source TEXT NOT NULL REFERENCES sources(source) ON DELETE CASCADE,
    created TEXT NOT NULL, mode TEXT NOT NULL, parent TEXT, status TEXT NOT NULL,
    elapsed REAL DEFAULT 0, error TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS parameters (
    run TEXT PRIMARY KEY REFERENCES runs(run) ON DELETE CASCADE,
    threshold REAL NOT NULL, snapshot TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS frames (
    run TEXT NOT NULL REFERENCES runs(run) ON DELETE CASCADE, seq INTEGER NOT NULL,
    source TEXT NOT NULL, state TEXT NOT NULL, raw TEXT NOT NULL, decision TEXT NOT NULL,
    timing TEXT NOT NULL, PRIMARY KEY(run,seq),
    FOREIGN KEY(source,seq) REFERENCES evidence(source,seq) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY, run TEXT NOT NULL, seq INTEGER NOT NULL, track TEXT NOT NULL,
    start_at TEXT NOT NULL, trigger_at TEXT NOT NULL, site_id TEXT NOT NULL, site_name TEXT NOT NULL,
    duration REAL NOT NULL, threshold REAL NOT NULL, UNIQUE(run,seq,track),
    FOREIGN KEY(run,seq) REFERENCES frames(run,seq) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY, run TEXT NOT NULL, seq INTEGER NOT NULL,
    event_id TEXT REFERENCES events(event_id) ON DELETE CASCADE, created TEXT NOT NULL,
    verdict TEXT NOT NULL CHECK(verdict IN ('需关注','误报','无法判断')), note TEXT NOT NULL,
    FOREIGN KEY(run,seq) REFERENCES frames(run,seq) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS run_recent ON runs(created DESC);
CREATE INDEX IF NOT EXISTS event_run ON events(run,seq);
CREATE INDEX IF NOT EXISTS review_run ON reviews(run,seq,event_id,id DESC);
"""


def dump(v):
    return json.dumps(v,ensure_ascii=False,separators=(",",":"),allow_nan=False)


def stamp():
    return datetime.now(TZ).isoformat(timespec="milliseconds")


def need(row):
    if row is None:
        raise InputError("未找到记录，可能已被清理。请返回工作台重新导入。")
    return row


class Store:
    def __init__(self,directory=None):
        self.root=Path(directory or os.environ.get("T03_HOME") or (ROOT/"local"))
        self.root.mkdir(exist_ok=True,parents=True)
        self.path=self.root/"fall03.sqlite3"
        with self.db() as conn:
            conn.executescript(SCHEMA)
            conn.execute("UPDATE runs SET status='已中断', error='服务已重启，请重新推理' WHERE status='分析中'")
            # 清理上次退出时未开始分析的暂存图片，不影响任何已分析记录。
            conn.execute("DELETE FROM sources WHERE NOT EXISTS (SELECT 1 FROM runs WHERE runs.source=sources.source)")

    @contextmanager
    def db(self,write=False):
        conn=sqlite3.connect(str(self.path),timeout=8.0)
        conn.row_factory=sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA secure_delete=ON")
            if write:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def add_source(self,title,provenance,items,warnings):
        sid=uuid4().hex
        with self.db(True) as c:
            c.execute("INSERT INTO sources VALUES (?,?,?,?,?,?)",
                      (sid,stamp(),title,len(items),provenance,dump(warnings)))
            c.executemany("INSERT INTO evidence VALUES (?,?,?,?,?,?)",
                ((sid,i,dump(row),int(cut),payload,thumb) for i,(row,cut,payload,thumb) in enumerate(items)))
        return self.source(sid)

    def source(self,sid):
        with self.db() as c:
            src=dict(need(c.execute("SELECT * FROM sources WHERE source=?",(sid,)).fetchone()))
            src["warnings"]=json.loads(src["warnings"])
            src["items"]=[dict(seq=r["seq"],cut=bool(r["scene_cut"]),meta=json.loads(r["meta"]))
                         for r in c.execute("SELECT seq,meta,scene_cut FROM evidence WHERE source=? ORDER BY seq",(sid,))]
        return src

    def image(self,sid,seq,thumb=False):
        with self.db() as c:
            col="thumbnail" if thumb else "image"
            return need(c.execute(f"SELECT {col} FROM evidence WHERE source=? AND seq=?",(sid,seq)).fetchone())[0]

    def remove(self,sid,only_pending=False):
        with self.db(True) as c:
            if c.execute("SELECT 1 FROM runs WHERE source=? AND status='分析中'",(sid,)).fetchone():
                raise InputError("该组仍在分析，完成后方可清理。")
            if only_pending and c.execute("SELECT 1 FROM runs WHERE source=?",(sid,)).fetchone():
                return False
            return bool(c.execute("DELETE FROM sources WHERE source=?",(sid,)).rowcount)

    def open_run(self,sid,run,mode,parent,params):
        with self.db(True) as c:
            old=c.execute("SELECT r.source,r.mode,r.parent,r.status,p.threshold,p.snapshot FROM runs r JOIN parameters p USING(run) WHERE run=?",(run,)).fetchone()
            if old:
                if ((old["source"],old["mode"],old["parent"],old["threshold"])!=(sid,mode,parent,params["threshold"]) or
                    json.loads(old["snapshot"]).get("model_mode")!=params.get("model_mode")):
                    raise InputError("请求编号已绑定其他参数，请生成新请求。")
                return False
            c.execute("INSERT INTO runs(run,source,created,mode,parent,status) VALUES (?,?,?,?,?,?)",
                (run,sid,stamp(),mode,parent,"分析中"))
            c.execute("INSERT INTO parameters VALUES (?,?,?)",(run,params["threshold"],dump(params)))
            return True

    def add_frame(self,run,source,f):
        with self.db(True) as c:
            c.execute("INSERT INTO frames VALUES (?,?,?,?,?,?,?)",
                (run,f["seq"],source,f["decision"]["state"],dump(f["raw"]),dump(f["decision"]),dump(f["timing"])))
            for e in f["decision"]["events"]:
                c.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (e["event_id"],run,f["seq"],e["track"],e["start_at"],e["trigger_at"],
                    e["site_id"],e["site_name"],e["duration"],e["threshold"]))

    def close_run(self,run,status,ms,error=""):
        with self.db(True) as c:
            c.execute("UPDATE runs SET status=?,elapsed=?,error=? WHERE run=?",(status,ms,error,run))

    def result(self,run):
        with self.db() as c:
            data=dict(need(c.execute("SELECT r.*,p.snapshot FROM runs r JOIN parameters p USING(run) WHERE run=?",(run,)).fetchone()))
            data["params"]=json.loads(data.pop("snapshot"))
            data["frames"]=[dict(seq=r["seq"],raw=json.loads(r["raw"]),decision=json.loads(r["decision"]),
                            timing=json.loads(r["timing"])) for r in c.execute(
                                "SELECT seq,raw,decision,timing FROM frames WHERE run=? ORDER BY seq",(run,))]
            data["reviews"]=[dict(r) for r in c.execute("SELECT * FROM reviews WHERE run=? ORDER BY id",(run,))]
        data["input"]=self.source(data["source"])
        return data

    def review(self,run,seq,event,verdict,note):
        if verdict not in VERDICTS:
            raise InputError("请选择有效的人工复核意见。")
        note=note.strip()
        if len(note)>400:
            raise InputError("备注最多 400 字，请勿填写身份信息。")
        with self.db(True) as c:
            need(c.execute("SELECT 1 FROM frames WHERE run=? AND seq=?",(run,seq)).fetchone())
            if event:
                need(c.execute("SELECT 1 FROM events WHERE event_id=? AND run=? AND seq=?",(event,run,seq)).fetchone())
            old=c.execute("SELECT * FROM reviews WHERE run=? AND seq=? AND event_id IS ? ORDER BY id DESC LIMIT 1",
                          (run,seq,event)).fetchone()
            if old and (old["verdict"],old["note"])==(verdict,note):
                return dict(old)
            new=c.execute("INSERT INTO reviews(run,seq,event_id,created,verdict,note) VALUES (?,?,?,?,?,?)",
                          (run,seq,event,stamp(),verdict,note))
            return dict(c.execute("SELECT * FROM reviews WHERE id=?",(new.lastrowid,)).fetchone())

    def history(self,status="",query="",offset=0):
        """一个事件一行。无事件时按批次列出，避免长图组淹没待复核队列。"""
        if status and status not in (*VERDICTS,"待复核","无提示","全部提示"):
            raise InputError("不支持的复核筛选。")
        safeq=query[:90].strip().lower()
        clauses=[]
        args=[]
        if safeq:
            clauses.append("instr(lower(title||run||coalesce(event_id,'')||site_name||site_id||coalesce(note,'')),?)>0")
            args.append(safeq)
        if status=="全部提示":
            clauses.append("event_id IS NOT NULL")
        elif status:
            clauses.append("verdict=?")
            args.append(status)
        where=(" WHERE "+" AND ".join(clauses)) if clauses else ""
        sql="""
        WITH h AS (
          SELECT r.run,r.source,r.created,r.mode,r.status,r.elapsed,s.title,s.total,s.provenance,
            p.threshold,e.event_id,coalesce(e.seq,w.seq,0) AS seq,e.duration,e.trigger_at,
            coalesce(e.site_id,json_extract(d.meta,'$.site_id')) AS site_id,
            coalesce(e.site_name,json_extract(d.meta,'$.site_name')) AS site_name,
            coalesce(w.verdict,CASE WHEN e.event_id IS NULL THEN '无提示' ELSE '待复核' END) AS verdict,
            w.note
          FROM runs r JOIN sources s ON r.source=s.source
          JOIN parameters p ON p.run=r.run
          JOIN evidence d ON d.source=r.source AND d.seq=0
          LEFT JOIN events e ON e.run=r.run
          LEFT JOIN reviews w ON w.id=(SELECT max(v.id) FROM reviews v
              WHERE v.run=r.run AND v.event_id IS e.event_id)
        ) SELECT *,count(*) OVER() AS matches FROM h
        """
        with self.db() as c:
            results=[dict(r) for r in c.execute(sql+where+" ORDER BY created DESC,seq DESC LIMIT 30 OFFSET ?",(*args,max(0,offset)))]
            pending=c.execute("""SELECT count(*) FROM events e WHERE NOT EXISTS
                                 (SELECT 1 FROM reviews v WHERE v.event_id=e.event_id)""").fetchone()[0]
        return {"rows":results,"pending":pending,"total":results[0]["matches"] if results else 0}
