"""Reconcile requests with downstream access records and compute measured TTFT distributions."""
from pathlib import Path
from statistics import median
from math import ceil
from collections import defaultdict, Counter
import json

data = Path(__file__).resolve().parents[2] / 'results' / 'model-ops'
def rows(name):
    return [json.loads(line) for line in (data/name).read_text().splitlines() if line.startswith('{')]
def write(name,obj):
    (data/name).write_text(json.dumps(obj,indent=2,ensure_ascii=False)+'\n')

def prefix():
    output=[]
    for mode in ('off','on'):
        observations=[r for r in rows(f'prefix-{mode}.jsonl') if 'ttft_ms' in r]
        assert len(observations)==72
        bins=defaultdict(list)
        for r in observations:
            assert r['usage']['prompt_tokens']==2048 and r['usage']['completion_tokens']==16
            bins[r['group'],'first' if r['request']==1 else 'later'].append(r)
        for (group,pos),items in bins.items():
            values=sorted(i['ttft_ms'] for i in items)
            totals={}
            for counter in ('hits','queries'):
                key=f'vllm:prefix_cache_{counter}_total'
                def get(sample): return sum(v for k,v in sample.items() if k.startswith(key))
                exists=all(any(k.startswith(key) for k in item['before']) and any(k.startswith(key) for k in item['after']) for item in items)
                totals[counter]=sum(get(i['after'])-get(i['before']) for i in items) if exists else None
            output.append(dict(mode=mode,group=group,position=pos,count=len(items),ttft_p50_ms=median(values),
                               ttft_p95_ms=values[ceil(len(values)*.95)-1],**totals))
    write('prefix-summary.json',output)

def canary():
    config=json.loads((data/'canary-run.json').read_text())
    roles={v+':8000':('stable' if k=='vllm' else 'canary') for k,v in config['podIPs'].items()}
    clients=rows('canary-client.jsonl')
    logs=defaultdict(list)
    for e in rows('envoy-access.jsonl'):
        if str(e.get('user-agent','')).startswith('cnels03-'+config['run']+'-'):
            logs[e['user-agent']].append(e)
    assert len(clients)==len(logs),(len(clients),len(logs))
    phases=defaultdict(Counter)
    for c in clients:
        records=logs[c['client']]
        assert len(records)==1,(c,records)
        e=records[0]
        counts=phases[c['phase']]
        counts['requests']+=1
        selected=roles.get(e.get('upstream_host'),'unknown')
        counts['selected_'+selected]+=1
        ok=(e['response_code']==c.get('status')==200 and c.get('content') and c.get('model')=='Qwen/Qwen3-4B')
        counts['ok' if ok else 'errors']+=1
        if ok:
            assert selected!='unknown' and e['upstream_local_address'] and e['response_code_details']=='via_upstream',e
            counts[selected]+=1
            assert c['id']=='chatcmpl-'+e['x-request-id'],(c,e)
    assert all(phases[s]['canary']==0 and phases[s]['stable']==phases[s]['requests'] and phases[s]['errors']==0 for s in ('stable','rollback'))
    assert phases['split']['stable'] and phases['split']['canary']
    write('canary-summary.json',phases)

if __name__=='__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('experiment', choices=['prefix', 'canary'])
    experiment = parser.parse_args().experiment
    if experiment == 'prefix':
        prefix()
    else:
        canary()
