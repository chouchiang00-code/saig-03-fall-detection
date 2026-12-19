"""03/04 CPU inference from the verified two-class YOLO26m ONNX export.
The model is AGPL-3.0; original weights from newtv-ai/falldown-cascade.
No pickle loaders, network operations, image paths, or truth data in this adapter.
"""
from __future__ import annotations
from pathlib import Path
from time import perf_counter as timer
import ast,hashlib,math,threading
import numpy as np
import cv2
import onnxruntime as ort
from PIL import Image
ort.disable_telemetry_events()
cv2.ocl.setUseOpenCL(False)
cv2.setNumThreads(1)
WEIGHT_SHA256="44a9b7a479266fc7f5f2a8e1614509f396b9ed0ebf523303d9293751d4b1670c"
SOURCE_SHA256="02eae3b9354877729cd758473c14ddc99f98c18f6da099dbb229d08159ad1cc9"
REVISION="7d99b142ab29b32cf3ab5cdc0b681671ace5680f"
class SharedDetector:
    """One reusable ONNX session. Class identity comes from exported metadata."""
    def __init__(self,model_path,threads=4):
        start=timer()
        self.path=Path(model_path)
        self.lock=threading.Lock()
        self.stamp=self._stat()
        with self.path.open("rb") as f:
            digest=hashlib.file_digest(f,"sha256").hexdigest()
        if digest!=WEIGHT_SHA256: raise RuntimeError("falldown.onnx 校验失败，请核对模型版本与摘要。")
        opt=ort.SessionOptions(); opt.intra_op_num_threads=min(8,max(1,int(threads)));opt.inter_op_num_threads=1
        opt.add_session_config_entry("session.intra_op.allow_spinning","0")
        opt.add_session_config_entry("session.inter_op.allow_spinning","0")
        self.session=ort.InferenceSession(str(self.path),opt,providers=["CPUExecutionProvider"])
        meta=self.session.get_modelmeta().custom_metadata_map
        names=ast.literal_eval(meta.get("names","{}"))
        inp=self.session.get_inputs()[0]
        if (meta.get("task")!="detect" or meta.get("end2end")!="True" or sorted(names.values())!=["fall","fight"]
          or set(names)!={0,1} or inp.shape!=[1,3,640,640] or self.session.get_outputs()[0].shape!=[1,300,6]):
            raise RuntimeError("模型结构或类别映射不匹配，未启用本次推理。")
        self.key=inp.name
        self.names=names
        self.info=dict(name="YOLO26m · fall / fight",file=self.path.name,device="CPUExecutionProvider",ready=True,
            sha256=digest,source_sha256=SOURCE_SHA256,revision=REVISION,license="AGPL-3.0",version=meta["version"],
            ort=ort.__version__,task="detect",names={str(k):v for k,v in names.items()},size="640×640 RGB",
            threads=opt.intra_op_num_threads,load_ms=round((timer()-start)*1000,2))
    def _stat(self):
        try:s=self.path.stat()
        except OSError as e:raise RuntimeError("缺少 falldown.onnx，请按照 README 准备模型文件。") from e
        return s.st_size,s.st_mtime_ns
    def infer(self,im:Image.Image,label="fall",threshold=.30):
        if label not in self.names.values() or not math.isfinite(threshold) or not 0<threshold<1:
            raise ValueError("类别或置信度阈值无效。")
        if not isinstance(im,Image.Image):raise TypeError("请传入已解码的静态图片。")
        with self.lock:
            t=timer()
            if self._stat()!=self.stamp: raise RuntimeError("falldown.onnx 文件发生变化，请重新载入校验。")
            w,h=im.size
            gain=640/max(h,w);nw,nh=max(1,round(w*gain)),max(1,round(h*gain))
            x0=round((640-nw)/2-.1);y0=round((640-nh)/2-.1)
            rgb=np.asarray(im if im.mode=="RGB" else im.convert("RGB"),dtype=np.uint8)
            scaled=cv2.resize(rgb,(nw,nh),interpolation=cv2.INTER_LINEAR)
            a=np.full((640,640,3),114,np.uint8)
            a[y0:y0+nh,x0:x0+nw]=scaled
            x=np.ascontiguousarray(a.transpose(2,0,1)[None],dtype=np.float32)
            x/=np.float32(255)
            t1=timer()
            pred=self.session.run(None,{self.key:x})[0][0]
            t2=timer()
            if pred.shape!=(300,6) or not np.isfinite(pred).all(): raise RuntimeError("YOLO26m 输出异常。")
            ids=pred[:,5].astype(np.int64)
            if np.any((ids<0)|(ids>1)|(ids!=pred[:,5])):raise RuntimeError("检测到了未定义的模型类别。")
            target=next(c for c,n in self.names.items() if n==label)
            selected=ids==target
            conf=pred[:,4]
            peak=float(conf[selected].max(initial=0.))
            other=float(conf[~selected].max(initial=0.))
            hits=pred[selected & (conf>float(threshold))]
            # The end-to-end head has already selected boxes. Do not reapply an unrelated NMS.
            # Match Ultralytics scale_boxes() for a square input (rect=False).
            px=round((640-w*gain)/2-.1); py=round((640-h*gain)/2-.1)
            boxes=np.clip((hits[:,:4]-np.array([px,py,px,py],np.float32))/gain,0.,np.array([w,h,w,h],np.float32))
            candidates=[dict(label=label,score=float(row[4]),box=[float(v) for v in b])
                        for row,b in zip(hits,boxes) if b[2]>b[0] and b[3]>b[1]]
            end=timer()
            return dict(label=label,threshold=float(threshold),candidates=candidates,peak=peak,other_peak=other,
                count_returned=int(len(pred)),count_target=int(selected.sum()),
                ms=round(1000*(end-t),3),pre_ms=round(1000*(t1-t),3),model_ms=round(1000*(t2-t1),3),post_ms=round(1000*(end-t2),3))

