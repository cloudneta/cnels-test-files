#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
kubectl get nodeclaims -o name > results/pre-scale-claims.txt
test ! -s results/pre-scale-claims.txt
kubectl annotate pod -l app=vllm controller.kubernetes.io/pod-deletion-cost=100 --overwrite
kubectl apply -f manifests/nodepool.yaml
kubectl wait --for=condition=Ready ec2nodeclass/cnels-gpu nodepool/cnels-gpu --timeout=5m
date -u +%FT%TZ > results/scaler-enabled.txt
kubectl apply -f manifests/scaling.yaml
kubectl wait --for=condition=Ready scaledobject/vllm-requests --timeout=3m
date -u +%FT%TZ > results/scale-load-started.txt
python3 scripts/warm.py 1800 > results/scale-load.log 2>&1 &
load=$!
finish_load() { touch stop-load; wait "$load" || true; }
trap finish_load EXIT
for ((i=0;i<180;i++)); do
  date -u +%FT%TZ
  kubectl get hpa,nodeclaims
  kubectl get pods -l app=vllm -o wide
  if [ "$(kubectl get deploy vllm -o jsonpath='{.status.readyReplicas}')" = 2 ]; then break; fi
  kill -0 "$load" || exit 1
  sleep 9
done
test "$(kubectl get deploy vllm -o jsonpath='{.status.readyReplicas}')" = 2
kubectl get nodes -o json > results/nodes-two.json
kubectl get nodeclaims -o json > results/claims-two.json
kubectl get pods -l app=vllm -o json > results/pods-two.json
kubectl get hpa -o json > results/hpa-up.json
kubectl get events -o json > results/scale-up-events.json
ip=$(jq -r --slurpfile c results/claims-two.json '.items[]|select(.spec.nodeName==$c[0].items[0].status.nodeName)|.status.podIP' results/pods-two.json)
test -n "$ip"
for ((i=0;i<24;i++)); do
  kubectl -n envoy-gateway-system logs -l gateway.envoyproxy.io/owning-gateway-name=envoy-ai-gateway-basic -c envoy --since=3m --tail=-1 > results/cold-access.jsonl
  if jq -sc --arg upstream "$ip:8000" '[.[]|select(.upstream_host==$upstream and .response_code==200)]|length>0' results/cold-access.jsonl | grep -q true; then break; fi
  sleep 3
done
jq -s --arg upstream "$ip:8000" '[.[]|select(.upstream_host==$upstream and .response_code==200)]|sort_by(.start_time)|first' results/cold-access.jsonl > results/first-on-new-pod.json
jq -e 'type=="object"' results/first-on-new-pod.json
kubectl annotate scaledobject vllm-requests autoscaling.keda.sh/paused-replicas=2 --overwrite
finish_load
trap - EXIT
unlink stop-load
python3 scripts/warm.py 15
python3 scripts/measure.py gpu2 1 4 16
# Keep the scaler live as load ends, so HPA downscaling is observable.
python3 scripts/warm.py 50 > results/resume-load.log 2>&1 &
load=$!
kubectl annotate scaledobject vllm-requests autoscaling.keda.sh/paused-replicas-
wait "$load"
date -u +%FT%TZ > results/load-ended.txt
for ((i=0;i<120;i++)); do
  date -u +%FT%TZ
  kubectl get hpa,nodeclaims
  kubectl get pods -l app=vllm -o wide
  if [ "$(kubectl get deploy vllm -o jsonpath='{.status.readyReplicas}')" = 1 ] && [ -z "$(kubectl get nodeclaims -o name)" ]; then break; fi
  sleep 9
done
test -z "$(kubectl get nodeclaims -o name)"
test "$(kubectl get deploy vllm -o jsonpath='{.status.readyReplicas}')" = 1
kubectl get events -o json > results/scaling-events.json
kubectl get hpa -o json > results/hpa-down.json
date -u +%FT%TZ > results/claim-gone.txt
kubectl get nodes -o json > results/nodes-after-idle.json
