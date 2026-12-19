"""可选共用检测器。使用原图做独立 fall 检测，每帧按几何位置与姿态证据匹配。"""
from __future__ import annotations

from pathlib import Path
from time import perf_counter
from vision import Pipeline,ROOT,InputError,iou,elapsed,ORT_THREADS,MAX_PEOPLE

FALL_MIN=.30
MATCH_MIN=.35
SUPPORT_MIN=.72


class Integrated(Pipeline):
    def __init__(self,directory=None):
        start=perf_counter()
        super().__init__(directory)
        self.base=dict(self.info)
        self.optional=None
        self.path=Path(directory or ROOT/"models")/"falldown.onnx"
        self.info["optional_ready"]=False
        self.info["optional_error"]="未安装 models/falldown.onnx，仅可运行姿态分析。"
        if self.path.is_file():
            try:
                from shared_yolo import SharedDetector
                self.optional=SharedDetector(self.path,threads=ORT_THREADS)
                self.info.update(optional_ready=True,optional_error="",
                    models=[*self.base["models"], self.optional.info])
            except RuntimeError as e:
                self.info["optional_error"]=str(e)
            except Exception as e:
                self.info["optional_error"]=f"YOLO26m 加载失败（{type(e).__name__}），请恢复本机完整组件。"
        self.info["load_ms"]=elapsed(start)
        self.info["default_mode"]="combined" if self.info["optional_ready"] else "pose"

    def check(self):
        super().check()
        if self.info["optional_ready"]:
            try:
                if self.optional._stat()!=self.optional.stamp:
                    raise RuntimeError("falldown.onnx 已改变，请重载后重试。")
            except RuntimeError as e:
                self.info.update(optional_ready=False,optional_error=str(e),models=self.base["models"])
        return self.info

    def choose(self,mode):
        status=self.check()
        if not status["ready"]:
            raise InputError(status["error"])
        if mode=="auto":
            mode=status["default_mode"]
        if mode=="combined" and not status["optional_ready"]:
            raise InputError(status["optional_error"])
        if mode not in ("pose","combined"):
            raise InputError("请选择有效的本机模型组合。")
        return mode, self.base if mode=="pose" else self.info

    def observe(self,img,previous,mode):
        begin=perf_counter()
        raw=super().analyze(img,previous)
        if mode=="pose":
            return raw
        fall=self.optional.infer(img,label="fall",threshold=FALL_MIN)
        fall["hits"]=[dict(label=d["label"],conf=d["score"],box=d["box"]) for d in fall.pop("candidates")]
        raw["fall"]=fall
        people=raw["people"]
        matched=set()
        # 每个 fall 候选最多关联一个身体。两个身体几乎重合时，避免将提示分配给错误对象。
        for hit in fall["hits"]:
            ranked=sorted(((iou(hit["box"],p["box"]),k) for k,p in enumerate(people)),reverse=True)
            if not ranked:
                continue
            overlap,k=ranked[0]
            if (overlap<MATCH_MIN or k in matched or
                    (len(ranked)>1 and overlap-ranked[1][0]<.10)):
                continue
            p=people[k]
            p.update(fall_conf=round(hit["conf"],5),fall_iou=round(overlap,4))
            hit.update(matched_index=k)
            matched.add(k)
        # 禁止将单独的类名或一只无人体支撑的检测框直接升格为持续事件。
        raw["vision_ms"]=elapsed(begin)
        return raw

