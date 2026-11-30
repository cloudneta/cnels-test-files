import base64
import glob
import json
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path

folder=Path("results")
def prom(name):
    url="http://127.0.0.1:19090/api/v1/query?"+urllib.parse.urlencode({"query":name})
    with urllib.request.urlopen(url) as r: return json.load(r)["data"]["result"]
def choose(options):
    for metric,expr in options:
        if prom(metric): return expr
    raise RuntimeError("Missing DCGM series "+repr(options))
util=choose([("DCGM_FI_DEV_GPU_UTIL_RATIO","100 * DCGM_FI_DEV_GPU_UTIL_RATIO"),("DCGM_FI_DEV_GPU_UTIL","DCGM_FI_DEV_GPU_UTIL")])
mem=choose([("DCGM_FI_DEV_FB_USED_BYTES","DCGM_FI_DEV_FB_USED_BYTES / 1024^3"),("DCGM_FI_DEV_FB_USED","DCGM_FI_DEV_FB_USED / 1024")])
queries=[
    ("Gateway chat requests/s","sum(rate(cnels_gateway_chat_responses_total[20s]))","reqps"),
    ("Gateway chat responses/s by HTTP status","sum by(code) (rate(cnels_gateway_chat_responses_total[20s]))","reqps"),
    ("vLLM output tokens/s by replica","sum by(instance) (rate(vllm:generation_tokens_total[20s]))","short"),
    ("vLLM server TTFT p95","1000 * histogram_quantile(0.95, sum by(le) (rate(vllm:time_to_first_token_seconds_bucket[30s])))","ms"),
    ("vLLM waiting requests","sum(vllm:num_requests_waiting)","short"),
    ("GPU utilization by device",util,"percent"),
    ("GPU framebuffer used by device (GiB)",mem,"suffix: GiB")]
windows=[json.loads(Path(f).read_text()) for f in glob.glob("results/*/summary.json")]
last=max((w["end"] for w in windows),default=None)
first=min((w["start"] for w in windows),default=None)
import datetime
def stamp(t): return datetime.datetime.fromtimestamp(t,datetime.timezone.utc).isoformat()
dashboard={"uid":"cnels02","title":"CNELS FULL LAB 02 · Gateway and GPU","schemaVersion":39,"timezone":"browser",
           "time":{"from":stamp(first) if first else "now-15m","to":stamp(last) if last else "now"},"refresh":"5s","panels":[]}
for i,(title,expr,unit) in enumerate(queries):
    dashboard["panels"].append({"id":i+1,"title":title,"type":"timeseries","datasource":{"type":"prometheus","uid":"labprom"},
            "gridPos":{"x":12*(i%2),"y":8*(i//2),"w":12,"h":8},"targets":[{"refId":"A","expr":expr}],
            "fieldConfig":{"defaults":{"unit":unit}}})
password=base64.b64decode(subprocess.check_output(["kubectl","get","secret","grafana-login","-o","jsonpath={.data.password}"]))
auth="Basic "+base64.b64encode(b"admin:"+password).decode()
def grafana(path,data=None):
    req=urllib.request.Request("http://127.0.0.1:13000"+path, None if data is None else json.dumps(data).encode(),
                               {"Authorization":auth,"Content-Type":"application/json"})
    with urllib.request.urlopen(req) as r:return json.load(r)
grafana("/api/dashboards/db",{"dashboard":dashboard,"overwrite":True})
saved=grafana("/api/dashboards/uid/cnels02")
(folder/"dashboard.json").write_text(json.dumps(saved["dashboard"],indent=2))
for w in windows:
    path=folder/(w['phase']+'-'+str(w['streams']))/'grafana-series.json'
    if path.exists(): continue
    q=[{"refId":chr(65+i),"datasource":{"type":"prometheus","uid":"labprom"},"expr":expr,"intervalMs":2000,"maxDataPoints":90} for i,(_,expr,_) in enumerate(queries)]
    response=grafana("/api/ds/query",{"from":str(int(1000*w["start"])),"to":str(int(1000*w["end"])),"queries":q})
    for ref,series in response["results"].items():
        if series.get("error") or not series.get("frames"): raise ValueError((ref,series.get("error")))
    path.write_text(json.dumps(response))
print("Grafana dashboard cnels02:",len(queries),"panels,",len(windows),"measurement windows")
