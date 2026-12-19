"""导入与验证。文件名仅用于按 CSV 找到对应图片，推理调用只拿已解码像素。"""
import csv
import hashlib
import io
import re
import datetime as dt
import numpy as np
from PIL import Image
from vision import decode, InputError
from rules import MAX_GAP_S

FIELDS=("sequence_id","frame_id","relative_path","captured_at","site_id","site_name","time_source")
MAX_FILES=160
MAX_BODY=170*1024*1024
MAX_FILE=18*1024*1024
MAX_PIXELS=120000000
TZ=dt.timezone(dt.timedelta(hours=8))
EPOCH=dt.datetime(1970,1,1,tzinfo=TZ)


def label(s, name, limit=72):
    if not isinstance(s,str) or not s.strip() or len(s.strip())>limit or re.search(r"[\x00-\x1f\x7f]",s):
        raise InputError(f"{name} 不能为空、过长或包含控制符。")
    return s.strip()


def pathref(path):
    path=label(path,"相对路径",256).replace("\\","/")
    if path.startswith("/") or ":" in path or any(x in {".","..",""} for x in path.split("/")):
        raise InputError("清单包含无效相对路径。请使用图组内的相对文件名。")
    return path


def as_us(text):
    try:
        if not re.fullmatch(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)",text):
            raise ValueError
        if not text.endswith("Z") and (int(text[-2:])>=60 or int(text[-5:-3])>14):
            raise ValueError
        date=dt.datetime.fromisoformat(text)
        if date.utcoffset() is None or abs(date.utcoffset())>dt.timedelta(hours=14):
            raise ValueError
        offset=date.astimezone(TZ)-EPOCH
        return (offset.days*86400 + offset.seconds)*1000000 + offset.microseconds
    except (ValueError,OverflowError) as ex:
        raise InputError("采集时间需带时区，如 2026-12-19T10:00:00+08:00。") from ex


def read_rows(manifest, filenames, site_id="LOCAL", site_name="本机换图"):
    if not filenames or len(filenames)>MAX_FILES:
        raise InputError(f"请一次导入 1 至 {MAX_FILES} 张静态图片。")
    keys=[pathref(p) for p in filenames]
    if len(set(p.casefold() for p in keys))!=len(keys):
        raise InputError("导入了重名图片。请使用目录导入并在 CSV 填写相对路径。")
    if not manifest:
        if len(keys)>1:
            raise InputError("多张图片须同时导入带时区的 CSV 清单。不会从文件名或修改时间推测顺序。")
        return [dict(sequence_id="单图",frame_id=1,relative_path=keys[0],captured_at=None,
                     site_id=label(site_id,"点位编号"),site_name=label(site_name,"点位名称"),
                     time_source="single",us=None,idx=0)], []
    if len(manifest)>262144:
        raise InputError("CSV 清单超过 256 KB。")
    try:
        reader=csv.DictReader(io.StringIO(manifest.decode("utf-8-sig")), strict=True)
        if sorted(reader.fieldnames or [])!=sorted(FIELDS):
            raise InputError("CSV 须严格使用模板的 7 列。请移除标签、真值及其他列。")
        rows=list(reader)
    except (UnicodeDecodeError,csv.Error) as ex:
        raise InputError("请使用 UTF-8 编码、逗号分隔的 CSV 文件。") from ex
    if not rows or len(rows)!=len(keys):
        raise InputError("清单行数与上传图片数不一致。请检查缺图或多余图片。")
    used=set()
    seen={}
    warnings=[]
    for ln,row in enumerate(rows,2):
        if None in row or any(x is None for x in row.values()):
            raise InputError(f"第 {ln} 行列数有误。")
        for field in FIELDS:
            row[field]=label(row[field],f"第 {ln} 行 {field}",256 if field=="relative_path" else 72)
        key=pathref(row["relative_path"])
        matches=[i for i,v in enumerate(keys) if v.casefold()==key.casefold()]
        if not matches:
            matches=[i for i,v in enumerate(keys) if v.casefold().endswith("/"+key.casefold())]
        if len(matches)!=1 or matches[0] in used:
            raise InputError(f"第 {ln} 行图片无法唯一对应，或已在其他行使用。")
        used.add(matches[0])
        row["idx"]=matches[0]
        row["relative_path"]=key
        txt=row["frame_id"]
        if not re.fullmatch(r"[0-9]{1,9}",txt):
            raise InputError(f"第 {ln} 行 frame_id 应为非负整数。")
        row["frame_id"]=int(txt)
        if row["time_source"] not in ("captured","simulated"):
            raise InputError("时间来源仅允许 captured（获准实拍）或 simulated（模拟）。")
        row["us"]=as_us(row["captured_at"])
        group=(row["sequence_id"],row["site_id"])
        prev=seen.get(group)
        if prev is not None:
            if row["us"]<=prev["us"] or row["frame_id"]<=prev["frame_id"]:
                raise InputError(f"第 {ln} 行时间或序号重复、倒序，已停止导入。")
            if row["us"]-prev["us"]>MAX_GAP_S*1e6 or row["frame_id"]!=prev["frame_id"]+1:
                warnings.append(f"第 {ln} 行观测缺口，按新片段计时")
        seen[group]=row
    return rows,warnings


def normalize(rows,read_image):
    total=0
    pixels=set()
    encoded=[]
    last=None
    for i,row in enumerate(rows):
        raw=read_image(row.pop("idx"))
        if len(raw)>MAX_FILE:
            raise InputError(f"第 {i+1} 张超过 18 MB。")
        image=decode(raw)
        total+=image.width*image.height
        if total>MAX_PIXELS:
            raise InputError("图组总像素数超过 1.2 亿，请分批导入。")
        digest=hashlib.sha256(str(image.size).encode()+image.tobytes()).digest()
        if digest in pixels:
            raise InputError(f"第 {i+1} 张与前图像素完全相同，无法作为独立观测。")
        pixels.add(digest)
        # 剥离 EXIF 等本任务不需要的隐私元数据。保留图上可见标识，PNG 逐像素无损。
        view=io.BytesIO()
        image.save(view,format="PNG",compress_level=2)
        thumb=io.BytesIO()
        image.thumbnail((240,160),Image.Resampling.LANCZOS)
        image.save(thumb,format="JPEG",quality=84)
        stamp=np.asarray(image.resize((16,12)),dtype=np.int16)
        cut=last is not None and np.abs(stamp-last).mean()>42
        last=stamp
        encoded.append((row,bool(cut),view.getvalue(),thumb.getvalue()))
    return encoded
