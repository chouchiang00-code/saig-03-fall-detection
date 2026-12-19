"""姿态证据与组内时间状态。无文件名、标注或样本摘要入口。"""
from __future__ import annotations
from math import hypot, atan2, degrees, acos
from uuid import uuid4
from vision import iou, KP_MIN
from integrated import SUPPORT_MIN

MAX_GAP_S = 2.0
RULES_VERSION = "03.2.1"


def diff(a,b):
    return a[0]-b[0], a[1]-b[1]


def center(a,b):
    return (a[0]+b[0])/2, (a[1]+b[1])/2


def norm(a,b):
    return hypot(*diff(a,b))


def tilt(a,b):
    """相对竖直轴的锐角，无方向区分。"""
    x,y=diff(a,b)
    return degrees(atan2(abs(x),abs(y)))


def bend(a,b,c):
    x,y=diff(a,b)
    u,v=diff(c,b)
    return degrees(acos(max(-1,min(1, (x*u+y*v)/max(1, hypot(x,y)*hypot(u,v))))))


def classify(person):
    pts=person["points"]
    x1,y1,x2,y2=person["box"]
    width,height=x2-x1,y2-y1
    ratio=width/max(1,height)
    trusted=sum(p[2]>=KP_MIN for p in pts)
    metrics={"ratio":round(ratio,2),"visible":trusted}
    def result(kind,score,reason):
        return {"kind":kind,"score":score,"reason":reason,"metrics":metrics}

    def joint(i):
        values=[p for p in pts[i:i+2] if p[2]>=KP_MIN]
        if len(values)==2:
            return center(*values)
        return values[0][:2] if values else None

    shoulder,hip,knee,ankle=[joint(i) for i in (0,6,8,10)]
    if (None in (shoulder,hip,knee,ankle) or trusted<6 or max(width,height)<60
            or norm(shoulder,hip)<max(9,.11*max(width,height))):
        return result("uncertain",None,"肩、髋、膝、踝证据不足或人物过小，暂停计时")
    trunk=norm(shoulder,hip)
    trunk_a=tilt(shoulder,hip)
    body_a=tilt(shoulder,ankle)
    bend_hip=bend(shoulder,hip,knee)
    bend_knee=bend(hip,knee,ankle)
    span=norm(shoulder,ankle)/trunk
    thigh=norm(hip,knee)/trunk
    leg=norm(knee,ankle)/trunk
    metrics.update(trunk=round(trunk_a,1), body=round(body_a,1), hip=round(bend_hip,1),
                   knee=round(bend_knee,1), span=round(span,2))
    if max(thigh,leg)>2.0 or min(thigh,leg)<.12 or span>4.2:
        return result("uncertain",None,"肢段比例与可见关节不一致，等待清晰图片")
    # 侧卧时允许屈膝，但肩—踝轴仍需大致横向展开。
    lateral=(trunk_a>=54 and body_a>=50 and ratio>=1.05 and span>=1.30
             and (bend_hip>=98 or (body_a>=60 and ratio>=1.37)))
    oblique=(trunk_a>=38 and body_a>=33 and ratio>=.91 and bend_hip>=133
             and bend_knee>=102 and span>=1.85)
    # 透视缩短只有在大腿、小腿和躯干方向一致且双侧下肢向外展开时才补证。
    symmetric=all(pts[i][2]>=.4 for i in (0,1,6,7,8,9,10,11))
    perspective=False
    if symmetric:
        s,h,k,a=[norm(pts[i],pts[i+1])/trunk for i in (0,6,8,10)]
        metrics.update(shoulder_width=round(s,2),feet_width=round(a,2))
        perspective=(trunk_a<50 and .68<=s<=1.18 and h>=.47 and k>=.86 and a>=1.45
            and a>1.18*k and k>1.3*h and width/trunk>=2.65 and ratio>.59
            and bend_hip>145 and bend_knee>=151 and span>2.28)
    # 规则分为可解释证据的加权和，不是概率。三条几何通路还各有独立的必要条件。
    support=round(30*min(1,trunk_a/65) + 24*min(1,body_a/60) + 17*min(1,ratio/1.45)
                  + 14*min(1,bend_hip/145) + 15*min(1,span/2.15))
    if perspective:
        support=max(support,78)
    if lateral or oblique or perspective:
        if person["conf"]<.28 and person.get("fall_conf",0)<SUPPORT_MIN:
            return result("uncertain",None,"人体检测分数偏低，暂不确认卧姿")
        reason=("躯干和肩踝轴接近水平，人体横向展开" if lateral else
                "躯干斜向延伸，髋膝较直且下肢展开" if oblique else
                "肩髋投影缩短、双腿伸展，符合纵深卧姿候选，需排除大跨站姿")
        if person.get("fall_conf",0)>=SUPPORT_MIN:
            reason+="。专用模型与同一人体框重合"
        return result("down",support,reason)
    # 专用高分也可能来自坐地。肩髋线较直立且髋部明显屈曲时，不据此开始持续计时。
    # 蜷卧仅在两侧肩点和髋点均纵向叠放、双踝靠拢且专用框可靠时才补证。
    def side_pair(i):
        dx,dy=diff(pts[i],pts[i+1])
        return abs(dy)>max(abs(dx),.20*trunk)
    if (person.get("fall_conf",0)>=.85 and person.get("fall_iou",0)>=.55 and
            person["conf"]>=.55 and trusted>=8 and ratio>=.88 and span<=1.8 and
            bend_knee<82 and bend_hip<95 and
            all(pts[i][2]>=KP_MIN for i in (0,1,6,7,8,9,10,11)) and
            side_pair(0) and side_pair(6) and norm(pts[10],pts[11])<.50*trunk):
        return result("down",support,"专用模型高分，肩髋成对纵向叠放、双膝折叠且双踝靠近，符合蜷卧候选。需排除深蹲")
    if (person.get("fall_conf",0)>=SUPPORT_MIN and person["conf"]>=.40 and
            trusted>=8 and ratio>=.78 and span>=1.15 and
            ((body_a>=40 and trunk_a>=40 and bend_hip>=120)
             or (body_a>=55 and trunk_a>=51)
             or (body_a>=24 and trunk_a>=24 and bend_hip>=143 and bend_knee>=130))):
        return result("down",support,"专用模型检出倒地候选，人体框与肩髋、下肢姿态相互印证")
    if bend_hip<90 and trunk_a>=46:
        return result("clear",support,"髋部折叠，踝部位于躯干下方，符合弯腰或系鞋带姿态")
    if bend_knee<79 and body_a<40:
        return result("clear",support,"膝部明显屈曲，躯干仍有支撑，符合蹲姿")
    if bend_hip<128 and trunk_a<43:
        return result("clear",support,"躯干接近竖直，髋膝弯曲，符合坐姿或蹲姿")
    if trunk_a<31 and body_a<33 and ratio<.85:
        return result("clear",support,"肩髋与肩踝轴较直立，未见持续卧姿依据")
    return result("uncertain",support,"视角、关节或姿态方向不一致，无法可靠判断")


def links(old, new):
    """群体中只接受双向无歧义匹配。出现歧义时宁可中断一次观察。"""
    costs={}
    for i, prior in enumerate(old):
        x1,y1,x2,y2=prior["box"]
        for j, obj in enumerate(new):
            u1,v1,u2,v2=obj["box"]
            overlap=iou(prior["box"], obj["box"])
            size=max(x2-x1,y2-y1, u2-u1,v2-v1)
            d=hypot(x1+x2-u1-u2,y1+y2-v1-v2)/max(1,2*size)
            if overlap<.22 or d>.32:
                continue
            if prior["kind"]=="down" and obj["kind"]=="down":
                if overlap<.50 or d>.20:
                    continue
                # 肩部明显上移而脚部未同步上移时，可能正在起身，不沿用此前的计时。
                if all(min(prior["points"][k][2],obj["points"][k][2])>=KP_MIN for k in (0,1,10,11)):
                    rise=lambda k: (prior["points"][k][1]-obj["points"][k][1])/size
                    shoulders=.5*(rise(0)+rise(1))
                    ankles=.5*(rise(10)+rise(11))
                    if shoulders>.14 and shoulders-ankles>.13:
                        continue
                comparable=[norm(a,b)/size for a,b in zip(prior["points"],obj["points"])
                            if min(a[2],b[2])>=KP_MIN]
                if len(comparable)<4 or sum(comparable)/len(comparable)>.26:
                    continue
            costs[i,j]=overlap-.4*d
    chosen={}
    for (i,j),score in costs.items():
        rivals=[v for (a,b),v in costs.items() if (a==i or b==j) and (a,b)!=(i,j)]
        if not rivals or score-max(rivals)>.11:
            chosen[j]=old[i]
    return chosen


class Timeline:
    """仅保留上一张同组局部证据，禁止跨场景关联。时间以输入采集时刻微秒差为准。"""
    def __init__(self, threshold=10.0):
        self.threshold=float(threshold)
        self.limit_us=round(self.threshold*1_000_000)
        self.last=None
        self.n=0

    def advance(self, raw, meta, cut=False):
        last=self.last
        now=meta["us"]
        reset=""
        if last:
            prev=last["meta"]
            if (prev["sequence_id"],prev["site_id"],prev["site_name"]) != (
                    meta["sequence_id"],meta["site_id"],meta["site_name"]):
                reset="切换图组或点位，已重新计时"
            elif prev["time_source"]!=meta["time_source"]:
                reset="时间来源变化，已重新计时"
            elif cut:
                reset="背景或画幅明显变化，已重新计时"
            elif now is None or prev["us"] is None:
                reset="缺少采集时间，无法连续计时"
            elif now<=prev["us"]:
                reset="时间倒序或重复，已重新计时"
            elif now-prev["us"]>MAX_GAP_S*1e6:
                reset=f"观测间隔大于 {MAX_GAP_S:g} 秒，已重新计时"
            elif meta["frame_id"]!=prev["frame_id"]+1:
                reset="图片序号不连续，已重新计时"
        before=[] if reset or not last else last["people"]
        seen=[{**obj,**classify(obj)} for obj in raw["people"]]
        pairs=links(before,seen)
        events=[]
        for j, obj in enumerate(seen):
            prior=pairs.get(j)
            if prior:
                track=prior["track"]
            else:
                self.n+=1
                track=f"P{self.n:02d}"
            obj.update(track=track,duration=0.,start_us=None,start_at=None,event_id=None,
                       state="无法判断" if obj["kind"]=="uncertain" else "未见倒地")
            if obj["kind"]=="down":
                if now is None:
                    obj.update(state="疑似倒地",reason=obj["reason"]+"。单图不判持续时间")
                    continue
                continued=prior and prior["kind"]=="down" and prior["start_us"] is not None
                start=prior["start_us"] if continued else now
                at=prior["start_at"] if continued else meta["captured_at"]
                diff_us=now-start
                obj.update(duration=diff_us/1_000_000,start_us=start,start_at=at,
                    state="持续观察" if continued else "疑似倒地",
                    first_seen=prior["first_seen"] if continued else not bool(prior),
                    event_id=prior["event_id"] if continued else None)
                if diff_us>self.limit_us:
                    obj["state"]="已提示"
                    if not obj["event_id"]:
                        obj["event_id"]="E-"+uuid4().hex[:12].upper()
                        events.append({"event_id":obj["event_id"],"track":track,
                            "start_at":at,"duration":obj["duration"],"threshold":self.threshold,
                            "trigger_at":meta["captured_at"],"site_name":meta["site_name"],
                            "site_id":meta["site_id"],"frame_id":meta["frame_id"],
                            "sequence_id":meta["sequence_id"],"time_source":meta["time_source"],
                            "first_seen":obj["first_seen"]})
            elif prior and prior["kind"]=="down" and obj["kind"]=="clear":
                obj["state"]="已恢复"
                obj["reason"]+="。此前观察已清零"
        if not reset and any(p["kind"]=="down" and not any(p is v for v in pairs.values()) for p in before):
            reset="原目标离开或关联不足，其计时已停止"
        top=max(seen,key=lambda p:({"down":3,"clear":2,"uncertain":1}[p["kind"]],
             p["state"]=="已恢复",p["duration"],p["conf"]),default=None)
        state=top["state"] if top else ("低质量" if raw.get("quality") else "未见人体")
        if not top and raw.get("quality"):
            reset=raw["quality"]
        self.last={"people":seen,"meta":meta}
        return {"people":seen,"state":state,"reset":reset,"focus":top["track"] if top else None,
                "duration":top["duration"] if top else 0,"events":events}
