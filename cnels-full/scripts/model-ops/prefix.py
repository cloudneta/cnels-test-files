"""Run inside the CPU load-client Pod. Emit a durable JSON line for each observation."""
import json
import random
import sys
import time
import urllib.request
from datetime import datetime, timezone

BASE = 'http://vllm.default.svc.cluster.local:8000'
MODEL = 'Qwen/Qwen3-4B'
MODE = sys.argv[1]
VOCAB = 'amber ash birch blue bronze coral cream dark dawn dusk ebony fern gold gray green hazel ivory jade lake lime mint navy oak olive peach pearl pine plum red rose sage sand silk snow teal violet white wine yellow zinc'.split()
N = 12

def post(path, body):
    req = urllib.request.Request(BASE+path, json.dumps(body).encode(), {'Content-Type':'application/json'})
    return urllib.request.urlopen(req, timeout=90)

def metrics():
    with urllib.request.urlopen(BASE+'/metrics', timeout=10) as response:
        lines = response.read().decode().splitlines()
    return {s.split()[0]:float(s.split()[1]) for s in lines if s.startswith(('vllm:prefix_cache_hits_total','vllm:prefix_cache_queries_total'))}

def messages(system, question):
    return [{'role':'system','content':system}, {'role':'user','content':question}]

def tokens(system, question):
    with post('/tokenize',dict(model=MODEL,messages=messages(system, question),chat_template_kwargs={'enable_thinking':False},add_generation_prompt=True)) as response:
        return json.load(response)['tokens']

def stream(system, question):
    body=dict(model=MODEL,messages=messages(system,question),temperature=0,max_tokens=16,min_tokens=16,ignore_eos=True,stream=True,stream_options={'include_usage':True},chat_template_kwargs={'enable_thinking':False})
    start=time.perf_counter_ns()
    ttft=None
    usage=None
    done=False
    with post('/v1/chat/completions',body) as response:
        for line in response:
            if not line.startswith(b'data:'): continue
            raw=line[5:].strip()
            if raw==b'[DONE]':
                done=True
                break
            row=json.loads(raw)
            if row.get('usage'): usage=row['usage']
            if ttft is None and any(c['delta'].get('content') for c in row.get('choices',[])):
                ttft=(time.perf_counter_ns()-start)/1e6
    assert done and ttft is not None and usage and usage['completion_tokens']==16,(done,ttft,usage)
    return ttft,usage

def prefix_length(a,b):
    for i,(x,y) in enumerate(zip(a,b)):
        if x!=y: return i
    return min(len(a),len(b))

def observation(row):
    print(json.dumps(row,ensure_ascii=False),flush=True)

def make_reference(key):
    rng=random.Random(key)
    # Place a distinct identifier immediately after the system role marker.
    head=f'{key:04d} field guide. Use the reference entries below to answer the question.\n'
    lines=[]
    for index in range(240):
        words=rng.choices(VOCAB,k=4)
        lines.append(f"Entry {index:02d}: "+' '.join(words)+'.')
    return head,lines

# Construct token-identical-length inputs against the exact running tokenizer.
# All groups use 2048 prompt tokens. Padding goes after the reference document.
for attempt in range(15):
    start=datetime.now(timezone.utc).isoformat()
    try:
        latency,usage=stream('Answer briefly.','Name one city.')
    except OSError as exc:
        observation(dict(warmup=True,mode=MODE,start=start,error=str(exc)))
        if attempt==14: raise
        time.sleep(1)
    else:
        observation(dict(warmup=True,mode=MODE,start=start,end=datetime.now(timezone.utc).isoformat(),
                         first_content_ms=latency,usage=usage))
        break
target=2048
seen=[]
plans=[]
for rep in range(3):
    for group in (['shared','control'] if rep%2==0 else ['control','shared']):
        common=None
        for j in range(N):
            # All unique control keys differ before the first full KV block, including across repeats.
            index=rep*N+j
            key=([9111,8222,7333][rep] if group=='shared' else 1000+index*137)
            question=f'Which words appear in entry {j+20:02d}?'
            if group=='shared' and common is not None:
                sysmsg=common
            else:
                head,lines=make_reference(key)
                lo,hi=0,len(lines)
                while lo<hi:
                    mid=(lo+hi+1)//2
                    candidate=head+'\n'.join(lines[:mid])+'\nEnd of reference.'
                    if len(tokens(candidate,question))<=target: lo=mid
                    else: hi=mid-1
                sysmsg=head+'\n'.join(lines[:lo])+'\nEnd of reference.'
                pad=target-len(tokens(sysmsg,question))
                assert 0<=pad<18,pad
                sysmsg+=' x'*pad
            ids=tokens(sysmsg,question)
            assert len(ids)==target,len(ids)
            if group=='shared':
                if j==0: common=sysmsg
                assert common==sysmsg
            lcp=max((prefix_length(ids,other) for other in seen),default=0)
            if group=='control' or j==0: assert lcp<16,(group,rep,j,lcp)
            else: assert lcp>1900,lcp
            seen.append(ids)
            plans.append((rep,group,j,sysmsg,question,lcp))

for rep,group,j,sysmsg,question,lcp in plans:
    before=metrics()
    at=datetime.now(timezone.utc).isoformat()
    ttft,usage=stream(sysmsg,question)
    after=metrics()
    if MODE=='on':
        queries=lambda data: sum(v for k,v in data.items() if k.startswith('vllm:prefix_cache_queries_total'))
        deadline=time.monotonic()+12
        while queries(after)==queries(before) and time.monotonic()<deadline:
            time.sleep(.1)
            after=metrics()
        assert queries(after)>queries(before),(before,after)
    assert usage['prompt_tokens']==target,usage
    observation(dict(mode=MODE,repeat=rep+1,group=group,request=j+1,utc=at,ttft_ms=ttft,usage=usage,
                     longest_previous_prefix_tokens=lcp,before=before,after=after))
time.sleep(3)
observation(dict(mode=MODE,final_counters=metrics()))
