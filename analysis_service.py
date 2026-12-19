"""工作台服务。推理强制从本地无损原图重新计算，只有显式重算才读原始输出。"""
from __future__ import annotations
import csv, io, threading, time, sqlite3
from integrated import Integrated, FALL_MIN, MATCH_MIN, SUPPORT_MIN
from vision import  decode, elapsed, InputError, DET_MIN, IOU_MAX, KP_MIN, MAX_PEOPLE
from rules import Timeline, MAX_GAP_S, RULES_VERSION
from storage import Store, dump


class Workbench:
    def __init__(self, store=None, models=None):
        self.store=store or Store()
        self.models=models
        self.busy=threading.Lock()
        self.pipe=Integrated(models)

    def reload(self):
        if not self.busy.acquire(blocking=False):
            raise InputError("仍有一轮分析未完成，请稍后重载。")
        try:
            self.pipe=Integrated(self.models)
            return self.pipe.info
        finally:
            self.busy.release()

    def analyze(self,source,run,threshold,mode,parent=None,model_mode="auto"):
        if not self.busy.acquire(blocking=False):
            raise InputError("已有一轮分析在执行，请等待当前批次结束。")
        try:
            src=self.store.source(source)
            previous=None
            if mode=="recompute":
                if not parent:
                    raise InputError("请先运行一轮完整推理后再复算规则。")
                previous=self.store.result(parent)
                if previous["status"]!="完成" or previous["source"]!=source:
                    raise InputError("复算必须使用同组的完整模型输出。")
                model_mode=previous["params"].get("model_mode","pose")
                model=previous["params"]["model"]
            else:
                if parent:
                    raise InputError("新的模型推理不得指定旧结果。")
                model_mode,model=self.pipe.choose(model_mode)
            snapshot={"threshold":threshold,"model":model,"model_mode":model_mode,
                "fall_min":FALL_MIN,"fall_iou":MATCH_MIN,"fall_support":SUPPORT_MIN,
                "rules":RULES_VERSION,"max_gap":MAX_GAP_S,"min_detection":DET_MIN,"nms":IOU_MAX,
                "keypoint_floor":KP_MIN,"max_people":MAX_PEOPLE,"mode":mode,
                "source_code":"vision.py / Pipeline.analyze → detect → estimate"
                    +(" · integrated.py / observe → shared_yolo.py / SharedDetector.infer(label=fall)" if model_mode=="combined" else "")
                    +" · rules.py / classify → Timeline.advance"}
            created=self.store.open_run(source,run,mode,parent,snapshot)
            if not created:
                yield {"type":"previous","run":run}
                return
            start=time.perf_counter()
            status="已中断"
            message=""
            try:
                yield {"type":"start","run":run,"params":snapshot}
                state=Timeline(threshold)
                last=None
                first_us=None
                wall=None
                for idx,item in enumerate(src["items"]):
                    meta=item["meta"]
                    prior=src["items"][idx-1]["meta"] if idx else None
                    continuous=(prior is not None and not item["cut"]
                        and all(meta[k]==prior[k] for k in ("sequence_id","site_id","site_name","time_source"))
                        and meta["frame_id"]==prior["frame_id"]+1 and meta["us"] is not None
                        and prior["us"] is not None and 0<meta["us"]-prior["us"]<=MAX_GAP_S*1e6)
                    if mode=="realtime" and meta["us"] is not None:
                        if not continuous:
                            first_us,wall=meta["us"],time.perf_counter()
                        target=wall+(meta["us"]-first_us)/1_000_000
                        wait=target-time.perf_counter()
                        if wait>0:
                            time.sleep(wait)
                    t0=time.perf_counter()
                    if previous:
                        raw=previous["frames"][idx]["raw"]
                        timing={"decode_ms":0, "model_ms":0,"inference":False}
                    else:
                        im=decode(self.store.image(source,idx))
                        decode_ms=elapsed(t0)
                        if not continuous:
                            last=None
                        raw=self.pipe.observe(im,last,model_mode)
                        last=raw["people"]
                        timing={"decode_ms":decode_ms,"model_ms":raw["vision_ms"],"inference":True}
                    t1=time.perf_counter()
                    decision=state.advance(raw,meta,item["cut"])
                    timing.update(rule_ms=elapsed(t1),frame_ms=elapsed(t0),elapsed_ms=elapsed(start))
                    frame={"seq":idx,"raw":raw,"decision":decision,"timing":timing}
                    self.store.add_frame(run,source,frame)
                    yield {"type":"frame","frame":frame,"persisted_ms":elapsed(start)}
                status="完成"
            except (OSError,sqlite3.Error) as ex:
                message=f"本地证据未完整保存（{type(ex).__name__}），请检查磁盘空间及写入权限。"
                yield {"type":"error","error":message}
            except Exception as ex:
                message=f"推理中断（{type(ex).__name__}）。请核对模型与图片后重试。"
                yield {"type":"error","error":message}
            finally:
                batch_ms=elapsed(start)
                self.store.close_run(run,status,batch_ms,message)
            if status=="完成":
                yield {"type":"done","run":run,"elapsed":batch_ms}
        finally:
            self.busy.release()


def csv_export(result):
    text=io.StringIO(newline="")
    writer=csv.writer(text)
    writer.writerow(["请求编号","运行方式","图组","序号","文件引用","采集时间","时间来源","点位编号","点位",
        "本组临时目标","状态","观察秒","阈值秒","提示编号","模型组合","人体检测分","匹配fall分","匹配IoU","规则分","依据","新推理耗时ms","末次人工复核","备注"])
    def guard(x):
        if isinstance(x,str) and x.lstrip().startswith(("=","+","-","@","\t","\r")):
            return "'"+x
        return x
    for frame in result["frames"]:
        seq=frame["seq"]
        meta=result["input"]["items"][seq]["meta"]
        dec=frame["decision"]
        for p in dec["people"] or [{}]:
            event=p.get("event_id")
            rev=next((r for r in reversed(result["reviews"]) if (event and r["event_id"]==event)
                       or (not event and not r["event_id"] and r["seq"]==seq)),{})
            writer.writerow([guard(v) for v in [
                result["run"],result["mode"],meta["sequence_id"],meta["frame_id"],meta["relative_path"],
                meta["captured_at"],meta["time_source"],meta["site_id"],meta["site_name"],
                p.get("track"),p.get("state",dec["state"]),p.get("duration"),result["params"]["threshold"],event,
                result["params"].get("model_mode"),p.get("conf"),p.get("fall_conf"),p.get("fall_iou"),p.get("score"),p.get("reason",dec["reset"]),frame["timing"]["model_ms"],
                rev.get("verdict"),rev.get("note")]])
    return text.getvalue().encode("utf-8-sig")
