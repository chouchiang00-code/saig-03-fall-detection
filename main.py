"""单机图片工作台 • 仅绑定本机回环地址。"""
from __future__ import annotations
import argparse
import json
import os
import socket
import sqlite3
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Literal
from fastapi import FastAPI, File, UploadFile, Form, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse, Response
from pydantic import BaseModel, ConfigDict, Field
import uvicorn
from analysis_service import Workbench, csv_export
from inputs import FIELDS, InputError, read_rows, normalize, MAX_BODY, MAX_FILE, MAX_FILES
from storage import dump
from vision import ROOT


class Payload(BaseModel):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=True)


class Run(Payload):
    source:str=Field(pattern=r"^[a-f0-9]{32}$")
    run:str=Field(pattern=r"^[a-f0-9]{32}$")
    threshold:float=Field(ge=1,le=120,allow_inf_nan=False)
    mode:Literal["fresh","realtime","recompute"]="fresh"
    model_mode:Literal["auto","pose","combined"]="auto"
    parent:str|None=Field(default=None,pattern=r"^[a-f0-9]{32}$")


class Review(Payload):
    run:str=Field(pattern=r"^[a-f0-9]{32}$")
    seq:int=Field(ge=0,lt=MAX_FILES)
    event:str|None=Field(default=None,pattern=r"^E-[A-F0-9]{12}$")
    verdict:Literal["需关注","误报","无法判断"]
    note:str=Field(default="",max_length=400)


def build(work=None):
    app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
    work=work or Workbench()
    db=work.store

    @app.middleware("http")
    async def local_only(request:Request,call_next):
        host=request.headers.get("host","")
        origin=request.headers.get("origin")
        if host.split(":")[0].lower() not in {"127.0.0.1","localhost"}:
            return JSONResponse({"error":"仅允许本机访问。"},403)
        if origin and origin!="http://"+host:
            return JSONResponse({"error":"仅允许本机同源访问。"},403)
        if request.headers.get("sec-fetch-site")=="cross-site":
            return JSONResponse({"error":"不接受跨站请求。"},403)
        if request.method=="POST":
            size=request.headers.get("content-length","")
            if not size.isdigit() or int(size)>MAX_BODY:
                return JSONResponse({"error":"单批文件总量应在 170 MB 以内。"},413)
            if request.headers.get("x-workbench")!="03":
                return JSONResponse({"error":"请在本机工作台操作。"},403)
        response=await call_next(request)
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["Referrer-Policy"]="no-referrer"
        response.headers["Cache-Control"]="no-store"
        response.headers["Content-Security-Policy"]=(
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "connect-src 'self'; img-src 'self' data: blob:; object-src 'none'; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'self'")
        response.headers["Permissions-Policy"]="camera=(), microphone=(), geolocation=()"
        return response

    @app.exception_handler(InputError)
    async def invalid(request,exc):
        return JSONResponse({"error":str(exc)},400)

    @app.exception_handler(RequestValidationError)
    async def invalid_payload(request,exc):
        return JSONResponse({"error":"参数或文件无效。请使用完整图组、1 至 120 秒阈值，勿传入真值字段。"},422)

    @app.exception_handler(sqlite3.Error)
    @app.exception_handler(OSError)
    async def storage_failure(request,exc):
        return JSONResponse({"error":"本地读写失败，当前更改未保存。请检查文件、磁盘空间与写入权限。"},503)

    @app.get("/")
    def home():
        return FileResponse(ROOT/"assets/index.html")

    @app.get("/assets/{name}")
    def asset(name:str):
        if name not in {"app.js","styles.css","mark.svg","icons.svg"}:
            return Response(status_code=404)
        return FileResponse(ROOT/"assets"/name)

    @app.get("/api/status")
    def status():
        return {"info":work.pipe.check(),"busy":work.busy.locked()}

    @app.post("/api/reload")
    def reload():
        return work.reload()

    @app.get("/api/template")
    def template():
        header=",".join(FIELDS)+"\r\n"
        return Response(header.encode("utf-8-sig"),media_type="text/csv",
                        headers={"Content-Disposition":"attachment; filename=sequence.csv"})

    @app.post("/api/import")
    def ingest(images:list[UploadFile]=File(...),manifest:UploadFile|None=File(None),
               paths:str=Form(""),origin:str=Form(...),
               site_id:str=Form("LOCAL"),site_name:str=Form("本机换图")):
        provenance={"generated":"标识合成图","public":"获准公开非监控图片","consented":"本人同意的自摄图片"}
        if origin not in provenance:
            raise InputError("请先确认图片为合规非监控素材。")
        if any(f.size and f.size>MAX_FILE for f in images):
            raise InputError("单张图片不得超过 18 MB。")
        try:
            names=json.loads(paths) if paths else [p.filename for p in images]
            if not isinstance(names,list) or len(names)!=len(images) or not all(isinstance(k,str) for k in names):
                raise InputError("上传文件与相对路径未能逐一对应。")
        except json.JSONDecodeError as e:
            raise InputError("相对路径列表格式不正确。") from e
        if manifest and not (manifest.filename or "").lower().endswith(".csv"):
            raise InputError("时间清单须为 CSV 文件。")
        if any(Path(n).suffix.lower() not in {".png",".jpg",".jpeg",".webp",".bmp"} for n in names):
            raise InputError("只处理 JPG、PNG、BMP、WEBP 静态图片。")
        rows,warnings=read_rows(manifest.file.read(262145) if manifest else b"",names,site_id,site_name)
        if origin=="generated" and any(r["time_source"]=="captured" for r in rows):
            raise InputError("合成图组须使用模拟时间来源 simulated。")
        records=normalize(rows,lambda i: images[i].file.read(MAX_FILE+1))
        title=rows[0]["relative_path"].split("/")[-1] if len(rows)==1 else rows[0]["sequence_id"]
        if len({r["sequence_id"] for r in rows})>1:
            title+=" 等多组"
        return db.add_source(title,provenance[origin],records,warnings)

    @app.get("/api/image/{source}/{seq}")
    def image(source:str,seq:int,thumb:bool=False):
        return Response(db.image(source,seq,thumb),media_type="image/jpeg" if thumb else "image/png")

    @app.post("/api/run")
    def execute(payload:Run):
        def stream():
            try:
                for entry in work.analyze(**payload.model_dump()):
                    yield dump(entry)+"\n"
            except InputError as e:
                yield dump({"type":"error","error":str(e)})+"\n"
            except (sqlite3.Error,OSError):
                yield dump({"type":"error","error":"本轮数据未完整保存，请检查文件或磁盘空间。"})+"\n"
        return StreamingResponse(stream(),media_type="application/x-ndjson")

    @app.get("/api/run/{run}")
    def replay(run:str):
        return db.result(run)

    @app.get("/api/history")
    def history(status:str="",q:str="",offset:int=0):
        return db.history(status,q,offset)

    @app.post("/api/review")
    def review(payload:Review):
        return db.review(**payload.model_dump())

    @app.post("/api/clear/{source}")
    def remove(source:str,pending:bool=True):
        return {"removed":db.remove(source,pending)}

    @app.get("/api/export/{run}/{kind}")
    def export(run:str,kind:Literal["csv","json"]):
        result=db.result(run)
        data=csv_export(result) if kind=="csv" else json.dumps(result,ensure_ascii=False,indent=2).encode()
        return Response(data,media_type="text/csv" if kind=="csv" else "application/json",
                        headers={"Content-Disposition":f'attachment; filename="Fall03-{result["run"][:12]}.{kind}"'})
    return app


def main():
    parser=argparse.ArgumentParser(description="03 倒地识别 · 本机工作台")
    parser.add_argument("--port",type=int,default=8003)
    parser.add_argument("--no-browser",action="store_true")
    args=parser.parse_args()
    if not 0<=args.port<=65535:
        parser.error("端口范围为 0 至 65535。")
    base=Path(os.environ.get("T03_HOME") or (ROOT/"local"))
    base.mkdir(exist_ok=True,parents=True)
    # 工作目录独占，避免第二个进程误改正在运行的批次。
    lock=(base/"instance.lock").open("a+b")
    if os.name=="nt":
        import msvcrt
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            print("该目录已有工作台运行。请使用已打开的页面或结束原进程。")
            return
    os.environ["TEMP"]=str(base)
    os.environ["TMP"]=str(base)
    import tempfile
    tempfile.tempdir=str(base)
    app=build()
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1",args.port))
        except OSError:
            sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
        url=f"http://127.0.0.1:{port}"
        print(f"03 倒地识别  |  {url}  |  Ctrl+C 结束",flush=True)
        if not args.no_browser:
            threading.Timer(1.0,webbrowser.open,args=(url,)).start()
        config=uvicorn.Config(app,host="127.0.0.1",port=port,access_log=False,log_level="warning",ws="none")
        uvicorn.Server(config).run(sockets=[sock])
    lock.close()


if __name__=="__main__":
    main()
