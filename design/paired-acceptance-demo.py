import argparse, hashlib, importlib.util, json, os, subprocess, sys, tempfile
from pathlib import Path
from unittest.mock import patch
def module(path, name):
    spec=importlib.util.spec_from_file_location(name,path)
    instance=importlib.util.module_from_spec(spec);sys.modules[name]=instance
    spec.loader.exec_module(instance);return instance
parser = argparse.ArgumentParser(description="Run only a new disposable reading-list acceptance example.")
parser.add_argument("adc_checkout", type=Path)
args = parser.parse_args()
sk_root = Path(__file__).resolve().parents[1]
adcpath = args.adc_checkout.resolve() / "skills/anti-dark-code/scripts/adc.py"
adc=module(adcpath,"adc_fixture")
sk=module(sk_root / "skills/scaffold-kit/tests/test_kit_audit.py","skfixture")
repo=Path(tempfile.mkdtemp(prefix="reading-list-evidence-")).resolve(); print("Fixture:",repo)
def git(*args):
    return subprocess.check_output(["git","-C",str(repo),*args],text=True).strip()
git("init","-q")
def commit(title):
    git("add","--","docs","reading.py","check.py")
    git("-c","user.name=Fixture","-c","user.email=fixture@example.invalid","commit","-qm",title)
    return git("rev-parse","HEAD")
docs=sk.ready_docs()
docs["ENGINEERING.md"]=docs["ENGINEERING.md"].replace("Print the result | Result is visible", "Reject duplicate titles | Exactly one entry remains")
docs["SLICE-001-demo.md"]=docs["SLICE-001-demo.md"].replace("Given a valid input, the result is printed", "Adding the same title twice retains exactly one entry").replace("Run demo with example input","Run the reviewed reading-list check").replace("manual: record stdout in the slice evidence","gate: reading-list")
sk.write_docs(repo/"docs",**docs)
criterion=sk.kit_audit.table_cells(next(line for line in docs["SLICE-001-demo.md"].splitlines() if line.startswith("| S-001")) )
requirements=[sk.kit_audit.table_cells(next(line for line in docs["ENGINEERING.md"].splitlines() if line.startswith("| R-001")))]
digest=sk.kit_audit.json_fingerprint({"brief":"SLICE-001-demo.md","criterion":criterion,"requirements":requirements})
source=repo/"reading.py"
good='def add(items, title):\n    if title not in items:\n        items.append(title)\n'
source.write_text(good)
(repo/"check.py").write_text("from reading import add\nitems=[]\nadd(items,'Grove');add(items,'Grove')\nassert items == ['Grove'], items\nprint('ADC-ACCEPTANCE-PASS "+digest+" 1')\n")
rev=commit("criterion and behavior")
cal=repo/".agents/skills/anti-dark-code/calibration";cal.mkdir(parents=True)
assessment=adc.assess_repository_binding(repo,cal)
adc.write_repository_binding(cal,assessment,accepted_unbound=assessment["status"]=="unbound",rebound=False)
config={"schema_version":1,"execution_policy":{"owner_confirmed_safe_to_execute":True},"gates":[{"id":"reading-list","level":0,"argv":[sys.executable,"-B","check.py"],"enabled":True,"review_status":"approved","acceptance_evidence":True,"cwd":".","timeout_seconds":30,"include_globs":[],"exclude_globs":[]}]}
(cal/"gates.json").write_text(json.dumps(config))
# Freeze the intended launch environments from the reviewed gate and runtime,
# before any execution receipt exists. TZ is the sole A/B input difference.
runtime = dict(os.environ)
env_a = {**runtime, "TZ": "UTC"}
env_b = {**runtime, "TZ": "Asia/Tokyo"}
def expected_environment(env):
    with patch.dict(os.environ, env, clear=True):
        return adc.gate_environment(config["gates"][0])[1]["fingerprint"]

expected_a = expected_environment(env_a)
expected_b = expected_environment(env_b)
assert expected_a != expected_b
def run(allow=True, *, env=env_a):
    result=subprocess.run([sys.executable,"-B",str(adcpath),"gates","--repo",str(repo),*(["--allow-exec"] if allow else [])],capture_output=True,text=True,env=env)
    print(result.stdout,result.stderr)
    return result.returncode
assert sk.kit_audit.audit(repo/"docs",ready=True)==[]
assert sk.kit_audit.verify_local_gate_refs(docs,config)==[]
assert sk.kit_audit.verify_local_gate_refs(docs,{**config,"gates":[]})
assert run(False)==0
assert not list(repo.glob(".anti-dark-code/runs/*/summary.json"))
assert run()==0
summaries=sorted(repo.glob(".anti-dark-code/runs/*/summary.json"))
first=json.loads(summaries[-1].read_text())
assert first["source_identity"]["git_commit"]==rev,first
def verify(path, commit, expected=expected_a):
    result=subprocess.run([sys.executable,"-B",str(sk_root / "skills/scaffold-kit/scripts/kit_audit.py"),
                           "--ready","--json","--docs",str(repo/"docs"),"--gate-record",str(cal/"gates.json"),
                           "--run-record",str(path),"--repo-binding",str(cal/"repo-binding.json"),
                           "--source-commit",commit,"--environment-fingerprint",expected],capture_output=True,text=True)
    assert result.stdout,result.stderr
    rows=json.loads(result.stdout)["evidence"]
    state=rows[0]["status"] if rows else "missing"
    print("Scaffold",result.returncode,state)
    assert result.returncode == (0 if state == "supported" else 1), result.stdout
    return state
assert verify(summaries[-1],rev)=="supported"
print("A/A supported",rev,first["run_id"])
assert run(env=env_b)==0
paths_b=sorted(repo.glob(".anti-dark-code/runs/*/summary.json"))
path_b,=set(paths_b)-set(summaries)
assert verify(path_b,rev,expected_b)=="supported"
assert verify(path_b,rev,expected_a)=="run environment not verified"
print("B/B supported; expected A / observed B rejected specifically for environment")
initial_hashes = {path: hashlib.sha256(path.read_bytes()).hexdigest()
                  for path in (summaries[-1], path_b)}
source.write_text('def add(items,title):\n    items.append(title)\n')
bad=commit("duplicate regression")
assert first["source_identity"]["git_commit"]!=bad
assert verify(summaries[-1],bad)=="source changed or is not attributable"
print("STALE",bad)
assert run()==1
assert verify(sorted(repo.glob(".anti-dark-code/runs/*/summary.json"))[-1],bad)=="gate did not pass"
source.write_text(good+"\n")
fixed=commit("repair duplicate handling")
assert run()==0
paths=sorted(repo.glob(".anti-dark-code/runs/*/summary.json"))
assert verify(paths[-1],fixed)=="supported"
runs=[json.loads(p.read_text()) for p in paths]
assert [r["outcomes"]["reading-list"] for r in runs]==["pass","pass","fail","pass"]
print("preserved",[(r["source_identity"]["git_commit"],r["run_id"],r["outcomes"]) for r in runs])

before = [hashlib.sha256(path.read_bytes()).hexdigest() for path in paths]
(paths[-1].parent / "acceptance-review.json").write_text(
    json.dumps({"review": "The failed criterion was repaired and retested."}), encoding="utf-8")
assert verify(paths[-1], fixed) == "supported"
assert before == [hashlib.sha256(path.read_bytes()).hexdigest() for path in paths]
assert not git("status", "--porcelain", "--untracked-files=all",
               "--", ".", ":(exclude).agents/**", ":(exclude).anti-dark-code/**")
assert all(hashlib.sha256(path.read_bytes()).hexdigest() == digest
           for path, digest in initial_hashes.items())
print("A/A, B/B, failure and recovery summaries remained unchanged after recording the review.")
