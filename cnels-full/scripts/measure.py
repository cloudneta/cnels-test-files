import collections
import contextlib
import datetime as dt
import gzip
import json
import math
import os
from pathlib import Path
import shlex
import statistics
import subprocess as sp
import sys
import threading
import time
import urllib.parse
import urllib.request
from chat import login, probe, model

gw = "http://envoy-default-envoy-ai-gateway-basic-21a9f8f8.envoy-gateway-system.svc.cluster.local"
def k(*args):
    return sp.check_output(["kubectl",*args],text=True)
def jsonfile(path,data):
    path.write_text(json.dumps(data,indent=2,ensure_ascii=False))
def pod_ip(app):
    return k("get","pod","-l","app="+app,"-o","jsonpath={.items[0].status.podIP}")
def prom(query,start,end):
    args=urllib.parse.urlencode(dict(query=query,start=start,end=end,step=2))
    with urllib.request.urlopen("http://127.0.0.1:19090/api/v1/query_range?"+args) as r:
        return json.load(r)["data"]["result"]
def percentile(items,n):
    return sorted(items)[math.ceil(len(items)*n)-1] if items else None
def run(phase,concurrency):
    folder=Path("results")/f"{phase}-{concurrency}"
    folder.mkdir(exist_ok=True)
    if (folder/"summary.json").exists():
        print("Already measured",folder,flush=True)
        return
    a,b=pod_ip("open-webui"),pod_ip("guide")
    jsonfile(folder/"client-ips.json",{"A":a,"B":b})
    probe_stop=threading.Event()
    def normal_user():
        token=login()
        with (folder/"webui.jsonl").open("w") as f:
            while not probe_stop.is_set():
                begin=time.monotonic()
                print(json.dumps(probe(token),ensure_ascii=False),file=f,flush=True)
                probe_stop.wait(max(.1,3-(time.monotonic()-begin)))
    # Capture continuously so container-log rotation cannot truncate a busy 429 interval.
    pod=k("get","pod","-n","envoy-gateway-system","-l","gateway.envoyproxy.io/owning-gateway-name=envoy-ai-gateway-basic","-o","jsonpath={.items[0].metadata.name}")
    capture=sp.Popen(["kubectl","logs","-f","-n","envoy-gateway-system",pod,"-c","envoy","--since=2s"],stdout=sp.PIPE)
    def record():
        with gzip.open(folder/"gateway.jsonl.gz","wb") as f:
            for line in capture.stdout: f.write(line)
    log_thread=threading.Thread(target=record)
    log_thread.start()
    worker=None
    if phase.startswith("policy"):
        worker=threading.Thread(target=normal_user)
        worker.start()
    remote=f"/tmp/{phase}-{concurrency}.json"
    args=["kubectl","exec","deploy/guide","--","guidellm","run","--backend",f"kind=openai_http,target={gw},model={model},validate_backend=false",
          "--data","kind=synthetic_text,prompt_tokens=128,output_tokens=64","--seed","kind=static,value=42",
          "--profile",f"kind=concurrent,streams={concurrency}","--constraint","kind=max_duration,seconds=90",
          "--metrics","kind=generative,sample_size=20","--output","kind=json,path="+remote,"--disable-console-interactive"]
    (folder/"command.txt").write_text(shlex.join(args)+"\n")
    print(dt.datetime.now().isoformat(),folder,flush=True)
    try:
        with (folder/"guidellm.log").open("w") as f:
            sp.run(args,stdout=f,stderr=sp.STDOUT,timeout=420,check=True)
        with (folder/"guide.json").open("wb") as f:
            sp.run(["kubectl","exec","deploy/guide","--","cat",remote],stdout=f,check=True)
        time.sleep(3)
    finally:
        probe_stop.set()
        if worker: worker.join()
        capture.terminate()
        capture.wait()
        log_thread.join()
    bench=json.loads((folder/"guide.json").read_text())["benchmarks"][0]
    m=bench["metrics"]
    start,end=bench["start_time"],bench["end_time"]
    if not 88<=end-start<=94: raise RuntimeError(f"Unexpected measurement duration {end-start}")
    counts=collections.Counter()
    upstream=collections.Counter()
    with gzip.open(folder/"gateway.jsonl.gz","rt") as f:
        for line in f:
            if not line.startswith("{"): continue
            row=json.loads(line)
            t=dt.datetime.fromisoformat(row["start_time"].replace("Z","+00:00")).timestamp()
            if start<=t<end and row.get("x-envoy-origin-path","").split("?")[0]=="/v1/chat/completions":
                peer=(row.get("downstream_remote_address") or "").rsplit(":",1)[0]
                client="A" if peer==a else "B" if peer==b else "other"
                counts[(client,row["response_code"])]+=1
                if client=="B" and row["response_code"]==200: upstream[row["upstream_host"]]+=1
    rows=[]
    if worker:
        rows=[json.loads(s) for s in (folder/"webui.jsonl").read_text().splitlines()]
        rows=[r for r in rows if start<=r["start"] and r["end"]<=end]
    latencies=[r["first_content_ms"] for r in rows if r["ok"]]
    wait=prom("sum(vllm:num_requests_waiting)",start,end)
    max_wait=max(float(v) for row in wait for _,v in row["values"])
    result={"phase":phase,"streams":concurrency,"start":start,"end":end,"A_attempts":len(rows),"A_success":len(latencies),
            "A_ttft_p50_ms":statistics.median(latencies) if latencies else None,"A_ttft_p95_ms":percentile(latencies,.95),
            "B_200":counts["B",200],"B_429":counts["B",429],"gateway_counts":{f"{c}_{code}":n for (c,code),n in counts.items()},
            "B_upstreams":dict(upstream),"B_ttft_p95_ms":m["time_to_first_token_ms"]["successful"]["percentiles"]["p95"],
            "B_out_tok_s":m["output_tokens_per_second"]["successful"]["mean"],"guide_totals":m["request_totals"],"max_wait":max_wait,
            "prompt_tokens_mean":m["prompt_token_count"]["successful"]["mean"],"output_tokens_mean":m["output_token_count"]["successful"]["mean"]}
    jsonfile(folder/"queue-samples.json",wait)
    jsonfile(folder/"summary.json",result)
    time.sleep(max(0, end + 16 - time.time()))
    sp.run([sys.executable, "scripts/complete-counts.py", "--once"], check=True)
    print((folder/"summary.json").read_text(), flush=True)
if __name__=="__main__":
    for level in sys.argv[2:]: run(sys.argv[1],int(level))
