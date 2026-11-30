import concurrent.futures
import sys
import time
from pathlib import Path
from chat import body,post
import json

def send(i):
    payload=dict(body,messages=[{"role":"user","content":f"Item {i}. Describe matrix multiplication in detail. /no_think"}],max_tokens=64)
    with post("http://127.0.0.1:18081/v1/chat/completions",payload) as r:
        return json.load(r)["usage"]["completion_tokens"]
if __name__=="__main__":
    duration=float(sys.argv[1])
    stop=time.monotonic()+duration
    def loop(i):
        n=0
        while time.monotonic()<stop and not Path("stop-load").exists():
            send(i+n*12)
            n+=1
        return n
    with concurrent.futures.ThreadPoolExecutor(12) as pool:
        print("successful gateway requests",sum(pool.map(loop,range(12))))
