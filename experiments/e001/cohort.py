#!/usr/bin/env python3
"""Deterministic E-001 cohort scheduler and evidence analyzer; never launches agents."""
from __future__ import annotations
import argparse, hashlib, json, math, random, sys
from collections import defaultdict
from typing import Any

ARMS={"dsl","structured_ir","go","rust"}
STATUSES={"accepted","rejected","timeout","infra_invalid"}
def require(ok: bool, message: str) -> None:
    if not ok: raise ValueError(message)

def validate_manifest(m: dict[str,Any]) -> None:
    require(m.get("schema_version")==1 and m.get("experiment")=="E-001","unsupported manifest")
    require(isinstance(m.get("seed"),int) and m["seed"]>=0,"seed must be non-negative integer")
    require(isinstance(m.get("repetitions"),int) and m["repetitions"]>=10,"repetitions must be at least 10")
    for f in ("tool_policy_sha256","corpus_sha256"):
        v=m.get(f); require(isinstance(v,str) and len(v)==64 and all(c in "0123456789abcdef" for c in v),f"{f} must be lowercase SHA-256")
    for f in ("runner_version","oracle_version","environment_image_digest","context_limit","attempt_budget"):
        require(m.get(f) not in (None,"",0),f"{f} must be pinned")
    arms=m.get("arms"); require(isinstance(arms,list) and [a.get("id") for a in arms if isinstance(a,dict)] and len(arms)==4 and {a.get("id") for a in arms}==ARMS,"four arms dsl, structured_ir, go, rust required")
    for field in ("models","tasks"):
        values=m.get(field); require(isinstance(values,list) and bool(values),f"{field} must be non-empty")
        ids=[]
        for item in values:
            require(isinstance(item,dict) and isinstance(item.get("id"),str) and item["id"],f"{field} entry needs id")
            require(item.get("revision") not in (None,""),f"{field} revision must be pinned")
            ids.append(item["id"])
        require(len(set(ids))==len(ids),f"{field} ids must be unique")
    require(m.get("human_intervention_policy")=="count_all_interventions","interventions must be counted")

def build_schedule(m: dict[str,Any]) -> dict[str,Any]:
    validate_manifest(m); rng=random.Random(m["seed"]); trials=[]
    for model in sorted(m["models"],key=lambda x:x["id"]):
      for task in sorted(m["tasks"],key=lambda x:x["id"]):
       for rep in range(1,m["repetitions"]+1):
        order=sorted(ARMS); rng.shuffle(order)
        for pos,arm in enumerate(order,1):
         trials.append({"trial_id":f'{model["id"]}:{task["id"]}:{rep:02d}:{arm}',"model_id":model["id"],"model_revision":model["revision"],"task_id":task["id"],"task_revision":task["revision"],"repetition":rep,"arm_id":arm,"order":pos})
    canon=lambda x:json.dumps(x,sort_keys=True,separators=(",",":")).encode()
    return {"schema_version":1,"experiment":"E-001","seed":m["seed"],"manifest_sha256":hashlib.sha256(canon(m)).hexdigest(),"schedule_sha256":hashlib.sha256(canon(trials)).hexdigest(),"expected_trials":len(trials),"trials":trials}

def wilson(successes:int,total:int,z:float=1.959963984540054):
    if not total:return None,None
    p=successes/total; d=1+z*z/total; c=(p+z*z/(2*total))/d; margin=z*math.sqrt(p*(1-p)/total+z*z/(4*total*total))/d
    return max(0,c-margin),min(1,c+margin)

def analyze(schedule:dict[str,Any],records:list[dict[str,Any]])->dict[str,Any]:
    expected={t["trial_id"]:t for t in schedule["trials"]}; seen=set(); grouped=defaultdict(list)
    for r in records:
        tid=r.get("trial_id"); require(tid in expected,f"unknown trial: {tid}"); require(tid not in seen,f"duplicate trial: {tid}"); seen.add(tid)
        t=expected[tid]
        for f in ("model_id","model_revision","task_id","task_revision","repetition","arm_id"): require(r.get(f)==t[f],f"{tid}: schedule mismatch for {f}")
        require(r.get("status") in STATUSES,f"{tid}: invalid status")
        for f in ("raw_trace_sha256","workspace_sha256"):
            v=r.get(f); require(isinstance(v,str) and len(v)==64 and all(c in "0123456789abcdef" for c in v),f"{tid}: {f} invalid")
        for f in ("input_tokens","output_tokens","tool_calls"):
            v=r.get(f); require(v is None or isinstance(v,int) and v>=0,f"{tid}: {f} invalid")
        v=r.get("wall_seconds"); require(v is None or isinstance(v,(int,float)) and math.isfinite(v) and v>=0,f"{tid}: wall_seconds invalid")
        grouped[r["arm_id"]].append(r)
    summaries={}
    for arm in sorted(ARMS):
        rs=grouped[arm]; eligible=[r for r in rs if r["status"]!="infra_invalid"]; ok=sum(r["status"]=="accepted" for r in eligible); lo,hi=wilson(ok,len(eligible))
        def total(field):
            vals=[r.get(field) for r in eligible]
            return sum(vals) if vals and all(v is not None for v in vals) else None
        scheduled=sum(t["arm_id"]==arm for t in schedule["trials"])
        summaries[arm]={"scheduled":scheduled,"observed":len(rs),"missing":scheduled-len(rs),"infrastructure_invalid":sum(r["status"]=="infra_invalid" for r in rs),"eligible":len(eligible),"accepted":ok,"acceptance_rate":ok/len(eligible) if eligible else None,"wilson_95_ci":[lo,hi],"input_tokens":total("input_tokens"),"output_tokens":total("output_tokens"),"tool_calls":total("tool_calls"),"wall_seconds":total("wall_seconds"),"provider_cost_usd":total("provider_cost_usd")}
    return {"schema_version":1,"experiment":"E-001","schedule_sha256":schedule["schedule_sha256"],"expected_trials":schedule["expected_trials"],"observed_trials":len(records),"complete":len(records)==schedule["expected_trials"],"arms":summaries,"limitations":["Descriptive cohort accounting only; no superiority claim.","Infrastructure-invalid trials remain visible and are excluded only from eligible acceptance denominators.","Missing telemetry is unknown, never zero.","Oracle custody and evaluator independence must be verified separately."]}

def main():
    p=argparse.ArgumentParser(description=__doc__); sub=p.add_subparsers(dest="cmd",required=True)
    s=sub.add_parser("schedule"); s.add_argument("manifest"); s.add_argument("--output",required=True)
    a=sub.add_parser("analyze"); a.add_argument("schedule"); a.add_argument("trials"); a.add_argument("--output",required=True)
    args=p.parse_args()
    try:
        load=lambda path:json.loads(open(path,encoding="utf-8").read())
        out=build_schedule(load(args.manifest)) if args.cmd=="schedule" else analyze(load(args.schedule),load(args.trials))
        with open(args.output,"x",encoding="utf-8") as f: json.dump(out,f,indent=2,sort_keys=True); f.write("\n")
    except (OSError,ValueError,TypeError,json.JSONDecodeError) as e:
        print(f"cohort error: {e}",file=sys.stderr); return 2
    return 0
if __name__=="__main__": raise SystemExit(main())
