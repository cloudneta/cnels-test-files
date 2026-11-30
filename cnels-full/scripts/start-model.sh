#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
for ((i=0;i<60;i++)); do
  if kubectl get nodes -l eks.amazonaws.com/nodegroup=cnels-gpu -o json | jq -e '[.items[].status.allocatable["nvidia.com/gpu"]]==["1"]' >/dev/null; then break; fi
  sleep 5
done
kubectl get nodes -o json > results/nodes-one.json
jq -e '[.items[]|select(.status.allocatable["nvidia.com/gpu"]=="1")]|length==1' results/nodes-one.json
kubectl apply -f manifests/model.yaml
kubectl rollout status deployment/vllm --timeout=25m
kubectl rollout status daemonset/dcgm-exporter --timeout=4m
bash scripts/ports.sh
sleep 5
for attempt in {1..24}; do
  if python3 scripts/dashboard.py; then exit 0; fi
  sleep 5
done
exit 1
