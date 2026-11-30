"""Run inside guide with a fresh TCP connection for every observation."""
import datetime
import http.client
import json
import socket
import sys
import time

stage, gateway = sys.argv[1:]
question = {"model":"Qwen/Qwen3-4B","messages":[{"role":"user","content":"What is the capital of South Korea? Answer with the city name."}],
            "temperature":0,"max_tokens":32,"chat_template_kwargs":{"enable_thinking":False}}
hosts = {"stable":"vllm.default.svc.cluster.local:8000", "gateway":gateway}
if stage != "early":
    hosts["canary"] = "vllm-canary.default.svc.cluster.local:8000"
for route,host in hosts.items():
    conn = http.client.HTTPConnection(host, timeout=4)
    row = {"route":route, "host":host, "question":question, "utc":datetime.datetime.now(datetime.timezone.utc).isoformat(),
           "client":socket.gethostname(), "http":None, "tcp":"unverified"}
    start = time.monotonic()
    try:
        row["resolved"] = socket.gethostbyname_ex(conn.host)[2]
        try:
            conn.connect()
        except socket.timeout:
            row["tcp"] = "connect_timeout"
        else:
            row["tcp"] = "connected"
            row["peer"] = conn.sock.getpeername()
            conn.sock.settimeout(30)
            conn.request("POST","/v1/chat/completions",json.dumps(question),{"Content-Type":"application/json","Connection":"close"})
            res = conn.getresponse()
            row["http"] = res.status
            row["body"] = json.loads(res.read())
    except Exception as error:
        row["error"] = repr(error)
    finally:
        conn.close()
    row["elapsed_ms"] = round(1000*(time.monotonic()-start),1)
    print(json.dumps(row,ensure_ascii=False),flush=True)
