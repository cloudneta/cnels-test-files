import json
import os
import secrets
import time
import urllib.error
import urllib.request
from pathlib import Path

model = "Qwen/Qwen3-4B"
body = {"model":model,"messages":[{"role":"user","content":"서울은 어느 나라의 수도인가요? 한 문장으로 답해 주세요. /no_think"}],
        "temperature":0,"max_tokens":96,"chat_template_kwargs":{"enable_thinking":False}}
def post(url, payload, token=None):
    headers={"Content-Type":"application/json"}
    if token:
        headers["Authorization"]="Bearer "+token
    return urllib.request.urlopen(urllib.request.Request(url,json.dumps(payload).encode(),headers),timeout=60)
def login():
    tokenfile=Path.home()/".cnels02-webui-token"
    if not tokenfile.exists():
        password_file = Path.home() / ".cnels-full-webui-password"
        if not password_file.exists():
            with open(password_file, "x", opener=lambda path, flags: os.open(path, flags, 0o600)) as f:
                f.write(secrets.token_urlsafe(28))
        credentials = {"email": "student-a@example.org", "password": password_file.read_text()}
        try:
            response = post("http://127.0.0.1:18080/api/v1/auths/signup",
                            dict(credentials, name="Student A"))
        except urllib.error.HTTPError as error:
            if error.code not in (400, 403, 409):
                raise
            response = post("http://127.0.0.1:18080/api/v1/auths/signin", credentials)
        with response:
            tokenfile.touch(mode=0o600)
            tokenfile.write_text(json.load(response)["token"])
    return tokenfile.read_text()
def probe(token):
    started=time.time()
    clock=time.monotonic()
    row={"start":started,"status":0,"first_content_ms":None,"ok":False}
    try:
        with post("http://127.0.0.1:18080/api/chat/completions",dict(body,stream=True),token) as r:
            row["status"]=r.status
            content=[]
            for raw in r:
                if not raw.startswith(b'data:'): continue
                payload=raw[5:].strip()
                if payload==b'[DONE]': break
                obj=json.loads(payload)
                if "error" in obj: raise ValueError(str(obj["error"])[:250])
                choices=obj.get("choices") or [{}]
                word=choices[0].get("delta",{}).get("content")
                if word:
                    if row["first_content_ms"] is None: row["first_content_ms"]=1000*(time.monotonic()-clock)
                    content.append(word)
            row.update(ok=bool(content),text="".join(content)[:180])
    except urllib.error.HTTPError as ex:
        row.update(status=ex.code,error=ex.read(350).decode(errors="replace"))
    except Exception as ex:
        row["error"]=str(ex)[:350]
    row["end"]=time.time()
    return row
if __name__=="__main__":
    out=Path("results")
    import subprocess
    client = """import json,sys,urllib.request
payload=json.load(sys.stdin)
req=urllib.request.Request(sys.argv[1],json.dumps(payload).encode(),{"Content-Type":"application/json"})
with urllib.request.urlopen(req,timeout=60) as r:
    print(json.dumps({"url":req.full_url,"status":r.status,"request":payload,"response":json.load(r)},ensure_ascii=False))
"""
    services={"direct":"vllm.default.svc.cluster.local:8000",
              "gateway":"envoy-default-envoy-ai-gateway-basic-21a9f8f8.envoy-gateway-system.svc.cluster.local"}
    for label,host in services.items():
        url="http://"+host+"/v1/chat/completions"
        reply=subprocess.check_output(["kubectl","exec","-i","deploy/guide","--","python","-c",client,url],
                                      input=json.dumps(body),text=True)
        result=json.loads(reply)
        assert result["status"]==200 and result["response"]["model"]==model and result["response"]["choices"][0]["message"]["content"]
        (out/(label+".json")).write_text(json.dumps(result,ensure_ascii=False,indent=2))
    token=login()
    req=urllib.request.Request("http://127.0.0.1:18080/api/models",headers={"Authorization":"Bearer "+token})
    with urllib.request.urlopen(req) as r: models=json.load(r)
    assert any(x.get('id')==model for x in models['data']),models
    sample=probe(token)
    (out/"webui-smoke.json").write_text(json.dumps(sample,ensure_ascii=False,indent=2))
    print(sample)
    assert sample["ok"]
