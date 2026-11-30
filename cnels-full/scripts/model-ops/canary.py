"""EKS-BASTION. One continuous client while the operator changes the AI route."""
import collections
import datetime
import http.client
import json
import pathlib
import subprocess
import threading
import time
import urllib.request
import uuid

OUT=pathlib.Path('results/model-ops')
ROUTE='envoy-ai-gateway-basic'
MODEL='Qwen/Qwen3-4B'
BODY=json.dumps(dict(model=MODEL,messages=[dict(role='user',content='What is two plus two? Answer with the digit only.')],max_tokens=12,temperature=0,chat_template_kwargs=dict(enable_thinking=False))).encode()
RUN=uuid.uuid4().hex[:12]
stop=threading.Event()
lock=threading.Lock()
phase='stable'
counts=collections.Counter()

def utc():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()

def kubectl(*args):
    return subprocess.check_output(['kubectl',*args],text=True)

def save(file,value):
    (OUT/file).write_text(json.dumps(value,indent=2)+'\n')

def setphase(value):
    global phase
    with lock: phase=value

def client():
    conn=http.client.HTTPConnection('127.0.0.1',18082,timeout=20)
    seq=0
    with (OUT/'canary-client.jsonl').open('w',buffering=1) as log:
        while not stop.is_set():
            seq+=1
            with lock: current=phase
            tag=f'cnels03-{RUN}-{seq}'
            row=dict(seq=seq,phase=current,client=tag,start=utc())
            try:
                conn.request('POST','/v1/chat/completions',BODY,{'Content-Type':'application/json','User-Agent':tag})
                res=conn.getresponse()
                raw=res.read()
                row['status']=res.status
                data=json.loads(raw)
                row.update(id=data.get('id'),model=data.get('model'),content=(data.get('choices') or [{}])[0].get('message',{}).get('content'))
                if not row['content']: row['detail']=data
            except Exception as exc:
                row['error']=str(exc)
                conn.close()
            row['end']=utc()
            log.write(json.dumps(row)+'\n')
            with lock: counts[current]+=1
            stop.wait(.05)
    conn.close()

def wait_count(label,n):
    limit=time.monotonic()+240
    while time.monotonic()<limit:
        with lock:
            if counts[label]>=n: return
        time.sleep(.1)
    raise TimeoutError((label,dict(counts)))

def active_weights(doc, cluster):
    if isinstance(doc,list):
        for item in doc: yield from active_weights(item,cluster)
    elif isinstance(doc,dict):
        if doc.get('cluster_name')==cluster:
            yield {ep['endpoint']['address']['socket_address']['address']:locality['load_balancing_weight']
                   for locality in doc.get('endpoints',[]) for ep in locality.get('lb_endpoints',[])}
        for item in doc.values(): yield from active_weights(item,cluster)

def installed(label,expected):
    # Only the active Envoy routing cluster for the chat rule counts.
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        with urllib.request.urlopen('http://127.0.0.1:19000/clusters?format=json',timeout=4) as f:
            clusters=json.load(f).get('cluster_statuses',[])
        selected=[c for c in clusters if c['name']=='httproute/default/'+ROUTE+'/rule/0']
        observed={s['address']['socket_address']['address'] for c in selected for s in c.get('host_statuses',[])}
        save('dataplane-'+label+'.json',dict(checked=utc(),hosts=sorted(observed),clusters=selected,allClusterNames=[c['name'] for c in clusters]))
        if observed==expected:
            with urllib.request.urlopen('http://127.0.0.1:19000/config_dump?include_eds',timeout=4) as f:
                assignments=list(active_weights(json.load(f),selected[0]['name']))
            desired={addresses['vllm']:100} if label!='split' else {addresses['vllm']:90,addresses['vllm-canary']:10}
            if desired not in assignments:
                time.sleep(.3)
                continue
            save('active-weights-'+label+'.json',dict(checked=utc(),assignments=assignments))
            save('route-'+label+'.json',json.loads(kubectl('get','aigatewayroute',ROUTE,'-o','json')))
            return
        time.sleep(.3)
    raise TimeoutError((label,observed,expected))

def switch(label,refs,ips):
    setphase('transition-'+label)
    patch=[dict(op='replace',path='/spec/rules/0/backendRefs',value=[dict(name=name,weight=w) for name,w in refs])]
    kubectl('patch','aigatewayroute',ROUTE,'--type=json','-p',json.dumps(patch))
    installed(label,ips)
    setphase(label)

pods=json.loads(kubectl('get','pod','-l','app in (vllm,vllm-canary)','-o','json'))
save('pods-two.json',pods)
addresses={p['metadata']['labels']['app']:p['status']['podIP'] for p in pods['items']}
assert len(addresses)==2
save('canary-run.json',dict(run=RUN,url='http://127.0.0.1:18082/v1/chat/completions',request=json.loads(BODY),podIPs=addresses))
stable={addresses['vllm']}
installed('stable',stable)
thread=threading.Thread(target=client)
thread.start()
try:
    wait_count('stable',120)
    switch('split',[('vllm',90),('vllm-canary',10)],set(addresses.values()))
    wait_count('split',300)
    switch('rollback',[('vllm',100)],stable)
    wait_count('rollback',120)
finally:
    stop.set()
    thread.join()
