"""Randomized repeated-trial aggregation with uncertainty intervals."""
from __future__ import annotations
import argparse, json, math, random, statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

class TrialError(ValueError): pass

def _wilson(successes: int, total: int, z: float = 1.959963984540054):
    if total == 0: return None
    p=successes/total; denom=1+z*z/total
    center=(p+z*z/(2*total))/denom
    margin=z*math.sqrt(p*(1-p)/total+z*z/(4*total*total))/denom
    return {"lower":max(0.0,center-margin),"upper":min(1.0,center+margin)}

def _bootstrap(values: list[float], seed: int, samples: int):
    if not values: return None
    if len(values)==1: return {"mean":values[0],"ci95_lower":values[0],"ci95_upper":values[0]}
    rng=random.Random(seed)
    means=sorted(statistics.fmean(rng.choices(values,k=len(values))) for _ in range(samples))
    return {"mean":statistics.fmean(values),"ci95_lower":means[int(.025*(samples-1))],"ci95_upper":means[int(.975*(samples-1))]}

def aggregate_trials(rows: list[dict[str,Any]], *, seed: int=0, bootstrap_samples: int=10000):
    if not isinstance(rows,list) or not rows: raise TrialError("trials_must_be_nonempty")
    seen=set(); groups=defaultdict(list)
    for row in rows:
        if not isinstance(row,dict): raise TrialError("trial_must_be_object")
        if not {"trial_id","task_id","candidate_id","randomized_order","accepted"}.issubset(row): raise TrialError("trial_missing_required_fields")
        tid=row["trial_id"]
        if not isinstance(tid,str) or not tid or tid in seen: raise TrialError("invalid_or_duplicate_trial_id")
        seen.add(tid)
        if any(not isinstance(row[k],str) or not row[k] for k in ("task_id","candidate_id")): raise TrialError("invalid_trial_identity")
        if type(row["randomized_order"]) is not int or row["randomized_order"]<0: raise TrialError("invalid_randomized_order")
        if type(row["accepted"]) is not bool: raise TrialError("invalid_accepted")
        for metric in ("input_tokens","output_tokens","tool_calls","retries","interventions","wall_seconds","cost_usd"):
            value=row.get(metric)
            if value is not None and (isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<0): raise TrialError(f"invalid_{metric}")
        groups[(row["candidate_id"],row["task_id"])].append(row)
    result=[]
    for (candidate,task),group in sorted(groups.items()):
        orders=[row["randomized_order"] for row in group]
        if len(set(orders)) != len(orders):
            raise TrialError("duplicate_randomized_order_within_group")
        group.sort(key=lambda r:r["randomized_order"])
        accepted=sum(r["accepted"] for r in group); metrics={}
        for metric in ("input_tokens","output_tokens","tool_calls","retries","interventions","wall_seconds","cost_usd"):
            values=[float(r[metric]) for r in group if r.get(metric) is not None]
            metrics[metric]={"observed":len(values),"expected":len(group),"complete":len(values)==len(group),"summary":_bootstrap(values,seed+len(result)*101+len(metric),bootstrap_samples)}
        result.append({"candidate_id":candidate,"task_id":task,"trials":len(group),"accepted":accepted,"acceptance_rate":accepted/len(group),"acceptance_wilson_95":_wilson(accepted,len(group)),"metrics":metrics,"randomized_order":[r["randomized_order"] for r in group]})
    return {"schema_version":1,"aggregation":"per-task candidate; percentile bootstrap mean intervals; Wilson acceptance interval","seed":seed,"bootstrap_samples":bootstrap_samples,"groups":result,"claims_boundary":"Intervals describe only supplied repeated trials; they do not establish general benchmark superiority."}

def main():
    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument("--input",type=Path,required=True); parser.add_argument("--output",type=Path); parser.add_argument("--seed",type=int,default=0); parser.add_argument("--bootstrap-samples",type=int,default=10000); args=parser.parse_args()
    if args.bootstrap_samples<1000: parser.error("bootstrap-samples must be >= 1000")
    result=aggregate_trials(json.loads(args.input.read_text(encoding="utf-8")),seed=args.seed,bootstrap_samples=args.bootstrap_samples)
    encoded=json.dumps(result,indent=2,sort_keys=True,allow_nan=False)+"\n"
    if args.output: args.output.write_text(encoded,encoding="utf-8")
    else: print(encoded,end="")
if __name__=="__main__": main()
