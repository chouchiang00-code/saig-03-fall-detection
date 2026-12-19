"""本机像素 → 人体检测 → 姿态估计。任何业务元数据均不传入模型。"""
from __future__ import annotations
import hashlib
import io
import math
import os
from pathlib import Path
from time import perf_counter

import numpy as np
import onnxruntime as ort
from PIL import Image, ImageOps, UnidentifiedImageError

ort.disable_telemetry_events()
ROOT = Path(__file__).resolve().parent
WEIGHTS = {
    "yolox_s.onnx": ("YOLOX-S · 0.1.1rc0", "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063"),
    "rtmpose-m.onnx": ("RTMPose-m · body7 e48f03d0", "5c0a4bf67953e6d2ac43ce15e77dc9d5d354ae18430a47d2c5963a7bc5683e3c")
}
DET_MIN = 0.16
KP_MIN = 0.32
IOU_MAX = 0.45
MAX_PEOPLE = 12
ORT_THREADS = max(1, min(6, int(os.environ.get("T03_THREADS","4"))))
MEAN = np.array([123.675, 116.28, 103.53], np.float32)
STD = np.array([58.395, 57.12, 57.375], np.float32)
SIZES = (640, 640), (192, 256)


class InputError(ValueError):
    """可直接向操作者展示的输入校验提示。"""


def decode(raw):
    try:
        with Image.open(io.BytesIO(raw)) as src:
            if src.format not in ("JPEG", "PNG", "WEBP", "BMP") or getattr(src, "n_frames", 1) != 1:
                raise InputError("仅接受单张静态 JPG、PNG、WEBP、BMP 图片。请移除动图或视频。")
            if src.width * src.height > 20000000 or max(src.size) > 10000:
                raise InputError("图片尺寸过大。请使用 2000 万像素以内、最长边不超过 1 万像素的图片。")
            im = ImageOps.exif_transpose(src).convert("RGB")
            im.info.clear()
            return im
    except (UnidentifiedImageError, IOError, SyntaxError, Image.DecompressionBombError) as e:
        raise InputError("图片损坏或格式无法识别，请换一张静态图片。") from e


def elapsed(start):
    return round((perf_counter() - start) * 1000, 2)


def iou(a, b):
    x1, y1, x2, y2 = a
    u1, v1, u2, v2 = b
    common = max(0, min(x2, u2)-max(x1, u1))*max(0, min(y2,v2)-max(y1,v1))
    area_sum = (x2-x1)*(y2-y1) + (u2-u1)*(v2-v1)
    return common / max(1.0, area_sum-common)


def grids():
    return np.array([(x, y, stride) for stride in (8,16,32)
                     for y in range(640//stride) for x in range(640//stride)], dtype=np.float32)


def invert(x, y, angle, w, h):
    if angle == 90:
        return w-y, x
    if angle == -90:
        return y, h-x
    if angle == 180:
        return w-x, h-y
    return x, y


def turn(img, a):
    return img if not a else img.transpose({90: Image.Transpose.ROTATE_90,
        -90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180}[a])


def unbox(box, angle, w, h):
    (x, y), (u, v) = (invert(*box[i:i+2],angle,w,h) for i in (0,2))
    return [round(float(f),1) for f in (min(x,u), min(y,v), max(x,u), max(y,v))]


class Pipeline:
    def __init__(self, directory=None):
        directory = directory or ROOT / "models"
        self.grid = grids()
        self.files = {}
        self.info = {"device":"CPUExecutionProvider", "threads":ORT_THREADS,
                     "onnxruntime":ort.__version__, "models":[], "ready":False}
        start = perf_counter()
        sessions = []
        try:
            for (name, (model, expected)), shape in zip(WEIGHTS.items(), SIZES):
                path = Path(directory)/name
                if not path.is_file():
                    raise RuntimeError(f"缺少 models/{name}，请按 README 准备权重并重载模型。")
                st = path.stat()
                self.files[path] = (st.st_size,st.st_mtime_ns,st.st_ino)
                with path.open("rb") as f:
                    digest = hashlib.file_digest(f, "sha256").hexdigest()
                if digest != expected:
                    raise RuntimeError(f"models/{name} 校验不一致，请按 README 准备权重并重载模型。")
                opt = ort.SessionOptions()
                opt.intra_op_num_threads = ORT_THREADS
                opt.inter_op_num_threads = 1
                opt.add_session_config_entry("session.intra_op.allow_spinning","0")
                sessions.append(ort.InferenceSession(str(path), opt, providers=["CPUExecutionProvider"]))
                self.info["models"].append({"name":model,"file":name,"sha256":digest,
                                             "size":"×".join(map(str,shape))})
            self.det, self.pose = sessions
            self.det_key = self.det.get_inputs()[0].name
            self.pose_key = self.pose.get_inputs()[0].name
            self.info["ready"] = True
        except RuntimeError as ex:
            self.info["error"] = str(ex)
        except Exception as ex:
            self.info["error"] = f"模型未加载（{type(ex).__name__}）。请检查模型和本机运行库。"
        self.info["load_ms"] = elapsed(start)

    def check(self):
        if self.info["ready"]:
            for path,stamp in self.files.items():
                try:
                    st=path.stat()
                    if stamp==(st.st_size,st.st_mtime_ns,st.st_ino):
                        continue
                    failure=f"models/{path.name} 已改变，请重载并校验权重。"
                except OSError:
                    failure=f"缺少 models/{path.name}，请按 README 准备权重并重载模型。"
                self.info["ready"]=False
                self.info["error"]=failure
                break
        return self.info

    def detect(self, img, angle, original_size):
        """YOLOX detect. 左上等比放置，输入 BGR 0..255，输出为未解码网格。"""
        t0 = perf_counter()
        r = 640 / max(img.size)
        dst = img.resize((max(1,int(img.width*r)), max(1,int(img.height*r))), Image.Resampling.BILINEAR)
        tensor = np.full((1,3,640,640), 114, np.float32)
        tensor[0,:,:dst.height,:dst.width] = np.asarray(dst).transpose(2,0,1)[::-1]
        pre_ms = elapsed(t0)
        t1 = perf_counter()
        raw = self.det.run(None, {self.det_key:tensor})[0][0]
        det_ms = elapsed(t1)
        conf = raw[:,4] * raw[:,5]
        kept = np.flatnonzero(conf >= DET_MIN)
        cand = []
        for idx in kept[np.argsort(-conf[kept])][:180]:
            cell = self.grid[idx]
            center = (raw[idx,:2] + cell[:2]) * (cell[2]/r)
            half = np.exp(raw[idx,2:4]) * (cell[2]/(2*r))
            box = np.concatenate([np.maximum(center-half,0), np.minimum(center+half,img.size)])
            if min(box[2:]-box[:2]) < 10:
                continue
            coords = unbox(box,angle,*original_size)
            if any(iou(coords,p["box"])>IOU_MAX for p in cand):
                continue
            cand.append({"box":coords,"conf":round(float(conf[idx]),4),"angle":angle})
            if len(cand) >= MAX_PEOPLE:
                break
        return cand, {"angle":angle,"above":len(kept), "peak":round(float(max(conf)),4),
            "kept":len(cand), "pre_ms":pre_ms, "det_ms":det_ms}

    def estimate(self, img, box, angle, original_size):
        """RTMPose SimCC 解码，转换回原始图片坐标。仅留肩、肘、腕、髋、膝、踝。"""
        w,h = original_size
        xa,ya,xb,yb = unbox(box,-angle if angle != 180 else 180,*img.size)
        cx,cy = .5*(xa+xb),.5*(ya+yb)
        s = 1.25*max((xb-xa)/192,(yb-ya)/256)
        ox,oy = cx-96*s,cy-128*s
        patch = img.transform((192,256), Image.Transform.AFFINE, (s,0,ox,0,s,oy),
                              resample=Image.Resampling.BILINEAR)
        tensor = ((np.asarray(patch,np.float32)-MEAN)/STD).transpose(2,0,1)[None]
        sx,sy = self.pose.run(None,{self.pose_key:np.ascontiguousarray(tensor)})
        points = []
        for px, py in zip(sx[0,5:17],sy[0,5:17]):
            x,y = invert(ox + int(px.argmax())*.5*s, oy + int(py.argmax())*.5*s, angle,w,h)
            confidence = min(float(px.max()), float(py.max()))
            if not (0<=x<=w and 0<=y<=h):
                confidence = 0.
            points.append([round(x,1),round(y,1),round(confidence,4)])
        return points


    def verify_tilt(self, img, p):
        """低分侧卧人体框，在肩髋主轴方向再次检测。反投影必须与同一人在原图位置一致。"""
        points = p["points"]
        if p["conf"]>=.43 or any(points[i][2]<.43 for i in (0,1,6,7,8,9)):
            return None
        if sum(v[2]>=.45 for v in points)<8:
            return None
        ax = (points[6][0]+points[7][0]-points[0][0]-points[1][0])*.5
        ay = (points[6][1]+points[7][1]-points[0][1]-points[1][1])*.5
        if math.hypot(ax,ay)<15 or abs(ax)<.65*abs(ay):
            return None
        angle = round(math.degrees(math.atan2(-ax,ay)),1)
        if min(abs(angle-a) for a in (0,-90,90)) < 10:
            return None
        tilted = img.rotate(angle,resample=Image.Resampling.BILINEAR,expand=True)
        found,spec = self.detect(tilted,0,tilted.size)
        spec.update(angle=angle,verification=True)
        c,s=math.cos(math.radians(angle)),math.sin(math.radians(angle))
        def xy(x,y):
            x-=tilted.width*.5
            y-=tilted.height*.5
            return (x*c-y*s+img.width*.5,x*s+y*c+img.height*.5)
        for box in found:
            if box["conf"]<.50:
                continue
            x,y,u,v=box["box"]
            xvals,yvals=zip(*(xy(a,b) for a in (x,u) for b in (y,v)))
            rect=[max(0,min(xvals)),max(0,min(yvals)),min(img.width,max(xvals)),min(img.height,max(yvals))]
            overlap=iou(rect,p["box"])
            if overlap>.39:
                p.update(initial_conf=p["conf"],conf=box["conf"],
                         verification={"angle":angle,"box":[round(v,1) for v in rect],"iou":round(overlap,4)})
                break
        return spec

    def analyze(self, img, previous=None):
        """每次都运行模型。可信连续姿态先测相邻图最有效方向，低置信时多向复查。"""
        if not self.info["ready"]:
            raise RuntimeError(self.info["error"])
        t0 = perf_counter()
        first = previous[0]["angle"] if previous and len(previous) == 1 else 0
        checks, views, pool = [], {}, []
        for angle in dict.fromkeys([first,0,-90,90]):
            views[angle] = turn(img,angle)
            persons, raw = self.detect(views[angle], angle, img.size)
            checks.append(raw)
            pool.extend(persons)
            if (len(persons)==1 and persons[0]["conf"] >= .55 and previous and len(previous)==1
                    and iou(persons[0]["box"], previous[0]["box"])>.65):
                break
        pool.sort(key=lambda p:-p["conf"])
        accepted = []
        begin_pose = perf_counter()
        for p in pool:
            if any(iou(p["box"],q["box"])>IOU_MAX for q in accepted):
                continue
            p["points"] = self.estimate(views[p["angle"]],p["box"],p["angle"],img.size)
            accepted.append(p)
            if len(accepted) == MAX_PEOPLE:
                break
        pose_ms = elapsed(begin_pose)
        for person in accepted[:4]:
            extra=self.verify_tilt(img,person)
            if extra:
                checks.append(extra)
        sample = np.asarray(img.resize((96,64)).convert("L"),dtype=np.float32)
        quality = ""
        if min(img.size)<72:
            quality = "图片尺寸不足，无法可靠分析"
        elif sample.std()<4 or np.abs(np.diff(sample,axis=0)).mean()<.65:
            quality = "画面对比度或细节不足，无法可靠分析"
        return {"people":[] if quality else accepted, "quality":quality,"views":checks, "pose_ms":pose_ms,
                "vision_ms":elapsed(t0), "width":img.width,"height":img.height}
