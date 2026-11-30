"""Reconcile the per-window stream and the next access-log flush by request ID."""
import collections
import datetime
import gzip
import json
import subprocess
import sys
import time
from pathlib import Path

root=Path("results")
early=root/"early-access.jsonl.gz"
def read_gz(path):
    with gzip.open(path,"rt") as f:
        yield from f
def reconcile(folder):
    summary=folder/"summary.json"
    saved=folder/"gateway-count-audit.json"
    if saved.exists(): return
    r=json.loads(summary.read_text())
    if time.time()<r["end"]+15: return
    ip=json.loads((folder/"client-ips.json").read_text())
    recent=subprocess.check_output(["kubectl","logs","-n","envoy-gateway-system","-l",
            "gateway.envoyproxy.io/owning-gateway-name=envoy-ai-gateway-basic","-c","envoy",
            "--since=3m","--tail=-1"],text=True)
    ids=set()
    counts=collections.Counter()
    upstream=collections.Counter()
    additions=[]
    for source,lines in (("stream",read_gz(folder/"gateway.jsonl.gz")),
                         ("early",read_gz(early) if early.exists() else []),("flush",recent.splitlines())):
        for line in lines:
            if not line.startswith("{"): continue
            row=json.loads(line)
            if row.get("x-envoy-origin-path")!="/v1/chat/completions": continue
            t=datetime.datetime.fromisoformat(row["start_time"].replace("Z","+00:00")).timestamp()
            if not r["start"]<=t<r["end"]: continue
            key=(row["start_time"],row["x-request-id"])
            if key in ids: continue
            ids.add(key)
            if source!="stream": additions.append(row)
            peer=row["downstream_remote_address"].rsplit(":",1)[0]
            client="A" if peer==ip["A"] else "B" if peer==ip["B"] else "other"
            counts[client,row["response_code"]]+=1
            if client=="B" and row["response_code"]==200: upstream[row["upstream_host"]]+=1
    addfile=folder/"gateway-late.jsonl.gz"
    with gzip.open(addfile,"wt") as f:
        for row in additions: print(json.dumps(row),file=f)
    r.update(B_200=counts["B",200],B_429=counts["B",429],B_upstreams=dict(upstream),
             gateway_counts={f"{c}_{code}":n for (c,code),n in counts.items()})
    temp=folder/"summary.tmp"
    temp.write_text(json.dumps(r,indent=2))
    temp.replace(summary)
    saved.write_text(json.dumps({"extra":len(additions),"uniqueAccessLines":len(ids),
                                "codes":r["gateway_counts"],"capturedAt":time.time()},indent=2))
    print(folder,r["gateway_counts"],flush=True)
while True:
    for summary in sorted(root.glob("*/summary.json")): reconcile(summary.parent)
    if len(list(root.glob("*/gateway-count-audit.json")))>=12 or "--once" in sys.argv: break
    time.sleep(10)
