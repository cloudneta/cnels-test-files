"""Expose chat response codes from the lab Envoy proxy's JSON access log."""
import collections
import json
import ssl
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

account = Path("/var/run/secrets/kubernetes.io/serviceaccount")
ctx = ssl.create_default_context(cafile=str(account/"ca.crt"))
api = "https://kubernetes.default.svc/api/v1/namespaces/envoy-gateway-system/pods"
counts = collections.Counter()
lock = threading.Lock()
recent = collections.OrderedDict()
def fetch(url, timeout):
    req = urllib.request.Request(url,headers={"Authorization":"Bearer "+(account/"token").read_text()})
    return urllib.request.urlopen(req,context=ctx,timeout=timeout)
def read_logs():
    while True:
        try:
            selector=urllib.parse.urlencode({"labelSelector":"gateway.envoyproxy.io/owning-gateway-name=envoy-ai-gateway-basic"})
            with fetch(api+"?"+selector,10) as r:
                pods=json.load(r)["items"]
            pod=next(p for p in pods if p["status"]["phase"]=="Running" and not p["metadata"].get("deletionTimestamp"))
            with fetch(api+"/"+pod["metadata"]["name"]+"/log?container=envoy&follow=true&sinceSeconds=15",40) as stream:
                for raw in stream:
                    try: row=json.loads(raw)
                    except ValueError: continue
                    if row.get("x-envoy-origin-path","").split("?")[0]!="/v1/chat/completions": continue
                    key=(row.get("x-request-id"),row["start_time"])
                    if key in recent: continue
                    recent[key]=None
                    if len(recent)>50000: recent.popitem(last=False)
                    with lock: counts[str(row["response_code"])]+=1
        except Exception as exc:
            print(type(exc).__name__,str(exc)[:100],flush=True)
            time.sleep(1)
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        with lock:
            text="# TYPE cnels_gateway_chat_responses_total counter\n"+"".join(
                f'cnels_gateway_chat_responses_total{{code="{code}"}} {counts[code]}\n'
                for code in sorted(set(counts)|{"200","429"}))
        self.send_response(200)
        self.send_header("Content-Type","text/plain; version=0.0.4")
        self.end_headers()
        self.wfile.write(text.encode())
    def log_message(self,*args): pass
threading.Thread(target=read_logs,daemon=True).start()
HTTPServer(("",9101),Handler).serve_forever()
