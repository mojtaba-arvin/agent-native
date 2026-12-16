import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cohort import analyze, build_schedule, validate_manifest, wilson

def manifest():
 return {"schema_version":1,"experiment":"E-001","seed":20261203,"repetitions":10,"runner_version":"runner@sha256:"+"a"*64,"oracle_version":"catalog-v1","environment_image_digest":"sha256:"+"b"*64,"context_limit":32768,"attempt_budget":3,"tool_policy_sha256":"c"*64,"corpus_sha256":"d"*64,"human_intervention_policy":"count_all_interventions","arms":[{"id":x} for x in ("dsl","structured_ir","go","rust")],"models":[{"id":"model-a","revision":"provider/model@rev1"}],"tasks":[{"id":"catalog-v1","revision":"task@sha256:"+"e"*64}]}

class CohortTests(unittest.TestCase):
 def test_seeded_balanced_schedule(self):
  a=build_schedule(manifest()); self.assertEqual(a,build_schedule(manifest())); self.assertEqual(a["expected_trials"],40)
  for rep in range(1,11):
   block=[t for t in a["trials"] if t["repetition"]==rep]; self.assertEqual({t["arm_id"] for t in block},{"dsl","structured_ir","go","rust"}); self.assertEqual({t["order"] for t in block},{1,2,3,4})
 def test_rejects_underpowered_manifest(self):
  m=manifest(); m["repetitions"]=9
  with self.assertRaisesRegex(ValueError,"at least 10"): validate_manifest(m)
 def test_unpinned_model_rejected(self):
  m=manifest(); m["models"][0]["revision"]=""
  with self.assertRaisesRegex(ValueError,"revision"): validate_manifest(m)
 def test_partial_and_unknown_telemetry(self):
  s=build_schedule(manifest()); t=s["trials"][0]; r={k:t[k] for k in ("trial_id","model_id","model_revision","task_id","task_revision","repetition","arm_id")}
  r.update(status="accepted",raw_trace_sha256="f"*64,workspace_sha256="0"*64,input_tokens=None,output_tokens=0,tool_calls=None,wall_seconds=None,provider_cost_usd=None)
  out=analyze(s,[r]); self.assertFalse(out["complete"]); self.assertIsNone(out["arms"][t["arm_id"]]["input_tokens"]); self.assertIsNone(out["arms"][t["arm_id"]]["provider_cost_usd"])
 def test_infrastructure_invalid_retained_not_in_denominator(self):
  s=build_schedule(manifest()); rs=[]
  for t in s["trials"]:
   r={k:t[k] for k in ("trial_id","model_id","model_revision","task_id","task_revision","repetition","arm_id")}
   r.update(status="infra_invalid" if t["arm_id"]=="dsl" else "rejected",raw_trace_sha256="a"*64,workspace_sha256="b"*64,input_tokens=0,output_tokens=0,tool_calls=0,wall_seconds=0.0,provider_cost_usd=None); rs.append(r)
  out=analyze(s,rs); self.assertTrue(out["complete"]); self.assertEqual(out["arms"]["dsl"]["infrastructure_invalid"],10); self.assertEqual(out["arms"]["dsl"]["eligible"],0); self.assertIsNone(out["arms"]["dsl"]["acceptance_rate"])
 def test_duplicate_trial_rejected(self):
  s=build_schedule(manifest()); t=s["trials"][0]; r={k:t[k] for k in ("trial_id","model_id","model_revision","task_id","task_revision","repetition","arm_id")}; r.update(status="timeout",raw_trace_sha256="a"*64,workspace_sha256="b"*64)
  with self.assertRaisesRegex(ValueError,"duplicate"): analyze(s,[r,copy.deepcopy(r)])
 def test_wilson_interval(self):
  lo,hi=wilson(8,10); self.assertLess(lo,.8); self.assertGreater(hi,.8); self.assertEqual(wilson(0,0),(None,None))
if __name__=="__main__": unittest.main()
