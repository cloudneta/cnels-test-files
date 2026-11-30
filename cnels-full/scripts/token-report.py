"""Save Grafana panels and actual query frames. Check counters at the end of each run."""
import base64
import collections
import datetime
import json
import math
import subprocess
import urllib.request
from pathlib import Path

out = Path("results")
def load(phase):
    return [json.loads(s) for s in (out/f"token-{phase}.jsonl").read_text().splitlines()]
rows = load("off") + load("on")
def utc(sec):
    return datetime.datetime.fromtimestamp(sec, datetime.timezone.utc).isoformat()
start = min(r["start"] for r in rows)-6
end = max(r["end"] for r in rows)+6
queries = [
    ("A/B 실제 토큰 누계 · 입력과 출력", "cnels_token_usage_total", "{{phase}} {{user}} {{kind}}", "short"),
    ("A/B HTTP 응답 누계", "cnels_token_responses_total", "{{phase}} {{user}} {{code}}", "short"),
    ("A 첫 본문 토큰 지연 · 최근 성공 요청", 'cnels_token_first_content_ms{user="A"}', "{{phase}} A", "ms"),
]
ds = {"type":"prometheus", "uid":"labprom"}
dashboard = {"uid":"cnels04-tokens","title":"CNELS · 사용자별 토큰 한도","schemaVersion":39,
             "time":{"from":utc(start),"to":utc(end)}, "panels":[]}
password = base64.b64decode(subprocess.check_output(["kubectl","get","secret","grafana-login","-o","jsonpath={.data.password}"]))
def grafana(path, body=None):
    req = urllib.request.Request("http://127.0.0.1:13000"+path,
        json.dumps(body).encode() if body else None,
        {"Authorization":"Basic "+base64.b64encode(b"admin:"+password).decode(),"Content-Type":"application/json"})
    with urllib.request.urlopen(req,timeout=30) as response:
        return json.load(response)
for i,(title,expr,legend,unit) in enumerate(queries):
    dashboard["panels"].append({"id":i+1,"type":"timeseries","title":title,"datasource":ds,
        "gridPos":{"x":0 if i!=1 else 12,"y":0 if i<2 else 8,"w":12 if i<2 else 24,"h":8},
        "interval":"2s","maxDataPoints":1000,
        "targets":[{"refId":"A","expr":expr,"interval":"2s","legendFormat":legend}],
        "fieldConfig":{"defaults":{"unit":unit,"custom":{"lineInterpolation":"stepAfter"}}}})
grafana("/api/dashboards/db", {"dashboard":dashboard,"overwrite":True})
(out/"token-dashboard.json").write_text(json.dumps(grafana("/api/dashboards/uid/cnels04-tokens")["dashboard"],indent=2))
results = grafana("/api/ds/query", {"from":str(int(start*1000)),"to":str(int(end*1000)),
    "queries":[{"refId":str(i),"expr":q[1],"datasource":ds,"intervalMs":2000,"maxDataPoints":1000}
               for i,q in enumerate(queries)]})["results"]
(out/"token-grafana-series.json").write_text(json.dumps(results))
last = {}
ttft_series = {}
for ref,series in results.items():
    for frame in series["frames"]:
        for field,values in zip(frame["schema"]["fields"],frame["data"]["values"]):
            labels = field.get("labels",{})
            if "user" in labels:
                numbers = [v for v in values if v is not None]
                if numbers:
                    last[ref,labels["phase"],labels["user"],labels.get("kind",labels.get("code",""))] = numbers[-1]
                    if ref=="2":
                        ttft_series[labels["phase"]] = numbers
checks, summary = {}, []
for phase in ("off","on"):
    logs = [json.loads(s) for s in (out/f"token-envoy-{phase}.jsonl").read_text().splitlines() if s.startswith("{")]
    phase_rows = [r for r in rows if r["phase"]==phase]
    expected = collections.Counter(("cnels04-token-"+r["request_id"], r["status"]) for r in phase_rows)
    tags = {tag for tag,code in expected}
    observed = collections.Counter((r.get("user-agent"), r["response_code"]) for r in logs
        if r.get("user-agent") in tags and r.get("x-envoy-origin-path","").split("?")[0]=="/v1/chat/completions")
    checks[f"{phase}-envoy"] = observed == expected
    for user in ("A","B"):
        sample = sorted([r for r in phase_rows if r["user"]==user], key=lambda r:r["pair"])
        counts = collections.Counter(r["status"] for r in sample)
        totals = {k:sum((r["usage"] or {}).get(k,0) for r in sample) for k in ("prompt_tokens","completion_tokens")}
        checks[f"{phase}-{user}-cadence"] = ([r["pair"] for r in sample]==list(range(13))
            and all(abs(r["start"]-r["scheduled"])<1 for r in sample))
        checks[f"{phase}-{user}-usage"] = all(r["status"] in (200,429) and
            (r["status"]==429 or (r["text"] and r["usage"] and r["usage"]["completion_tokens"]==16)) for r in sample)
        checks[f"{phase}-{user}-grafana"] = (all(last.get(("0",phase,user,k))==v for k,v in totals.items())
            and all(last.get(("1",phase,user,str(code)))==counts[code] for code in (200,429)))
        if user=="A":
            ttfts = [r["ttft_ms"] for r in sample if r["ttft_ms"] is not None]
            checks[phase+"-ttft"] = bool(ttfts) and all(any(math.isclose(v,t,abs_tol=.01) for v in ttft_series.get(phase,[])) for t in ttfts)
        summary.append(dict(phase=phase,user=user,http=dict(counts),**totals))
by = {(r["phase"],r["user"],r["pair"]):r for r in rows}
checks["same-inputs"] = all(by["on",u,i]["body_sha256"]==by["off",u,i]["body_sha256"] for u in ("A","B") for i in range(13))
checks["off-all-200"] = all(r["status"]==200 for r in load("off"))
checks["on-A-all-200"] = all(by["on","A",i]["status"]==200 for i in range(13))
b = [by["on","B",i] for i in range(13)]
checks["on-B-exhaustion"] = (b[0]["status"]==200 and any(r["status"]==429 and
    sum((prior["usage"] or {}).get("total_tokens",0) for prior in b[:i])>=1200 for i,r in enumerate(b[:12])))
checks["on-B-next-minute"] = b[12]["status"]==200 and int(b[12]["start"]//60)==int(b[0]["start"]//60)+1
report = dict(budget=1200,window_seconds=60,summary=summary,checks=checks)
(out/"token-summary.json").write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
if not all(checks.values()):
    raise SystemExit("Inspect failed comparisons in results/token-summary.json")
