"""Run inside the guide Pod. Emit one JSON record per request and expose live scrape samples."""
import collections
import concurrent.futures
import hashlib
import json
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

phase, gateway = sys.argv[1:]
assert phase in ("off", "on")
users = ("A", "B")
prompts = {
    "A": "Name the capital of Korea.",
    "B": ("The geography class visited Seoul, the capital of South Korea, during its field study. " * 48)
         + "Name the capital mentioned in this document.",
}
lock = threading.Lock()
counts = collections.Counter()
tokens = collections.Counter()
last_ttft = {}


class Metrics(BaseHTTPRequestHandler):
    def do_GET(self):
        lines = []
        with lock:
            for user in users:
                labels = f'phase="{phase}",user="{user}"'
                for code in (200, 429):
                    lines.append(f'cnels_token_responses_total{{{labels},code="{code}"}} {counts[user,code]}')
                for kind in ("prompt_tokens", "completion_tokens"):
                    lines.append(f'cnels_token_usage_total{{{labels},kind="{kind}"}} {tokens[user,kind]}')
                if user == "A" and user in last_ttft:
                    lines.append(f'cnels_token_first_content_ms{{{labels}}} {last_ttft[user]}')
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.end_headers()
        self.wfile.write(("\n".join(lines)+"\n").encode())

    def log_message(self, *args):
        pass


def request(user, pair, scheduled):
    payload = {"model": "Qwen/Qwen3-4B", "temperature": 0, "max_tokens": 16,
               "min_tokens": 16, "stream": True, "stream_options": {"include_usage": True},
               "chat_template_kwargs": {"enable_thinking": False},
               "messages": [{"role": "user", "content": prompts[user]}]}
    data = json.dumps(payload).encode()
    rid = str(uuid.uuid4())
    req = urllib.request.Request(gateway, data, {"Content-Type": "application/json",
                                                "x-lab-user": user, "x-request-id": rid,
                                                "User-Agent": "cnels04-token-"+rid})
    row = dict(phase=phase, user=user, pair=pair, scheduled=scheduled, start=time.time(),
               request_id=rid, body_sha256=hashlib.sha256(data).hexdigest(), status=None,
               usage=None, ttft_ms=None, text="")
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            row["status"] = response.status
            done = False
            for line in response:
                if not line.startswith(b"data:"):
                    continue
                chunk = line[5:].strip()
                if chunk == b"[DONE]":
                    done = True
                    break
                event = json.loads(chunk)
                if event.get("usage"):
                    row["usage"] = event["usage"]
                for choice in event.get("choices", []):
                    word = choice["delta"].get("content")
                    if word:
                        if row["ttft_ms"] is None:
                            row["ttft_ms"] = (time.monotonic()-started)*1000
                        row["text"] += word
            if not (done and row["text"] and row["usage"]):
                raise ValueError("incomplete SSE stream or usage")
    except urllib.error.HTTPError as err:
        row.update(status=err.code, error=err.read(1000).decode(errors="replace"))
    except Exception as err:
        row["error"] = repr(err)
    row["end"] = time.time()
    with lock:
        counts[user, row["status"]] += 1
        if row["usage"]:
            for kind in ("prompt_tokens", "completion_tokens"):
                tokens[user,kind] += row["usage"][kind]
        if row["ttft_ms"] is not None:
            last_ttft[user] = row["ttft_ms"]
        print(json.dumps(row, ensure_ascii=False), flush=True)


server = ThreadingHTTPServer(("", 9104), Metrics)
threading.Thread(target=server.serve_forever, daemon=True).start()
first = (int(time.time())//60+1)*60+3
with concurrent.futures.ThreadPoolExecutor(2) as pool:
    futures = []
    for pair in range(13):
        scheduled = first + pair*5
        time.sleep(max(0, scheduled-time.time()))
        futures.extend(pool.submit(request, user, pair, scheduled) for user in users)
    for future in futures:
        future.result()
time.sleep(9)  # retain final counters across several 2-second scrapes
server.shutdown()
