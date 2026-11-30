#!/bin/bash
# EKS-BASTION · 관리형 GPU 한 대와 직통 vLLM 서비스에서 실행
set -euo pipefail
cd "$(dirname "$0")/../.."
mode=${1:?off or on}
case "$mode" in off|on);; *) exit 2;; esac
kubectl apply -f "manifests/model-ops/stable-$mode.yaml"
kubectl rollout status deployment/vllm --timeout=30m
kubectl get nodes -o json > "results/model-ops/nodes-$mode.json"
jq -e '[.items[]|select(.status.allocatable["nvidia.com/gpu"]=="1")]|length==1' "results/model-ops/nodes-$mode.json"
kubectl get pods -l app=vllm -o json > "results/model-ops/pods-$mode.json"
kubectl get events -o json > "results/model-ops/events-$mode.json"
kubectl logs deploy/vllm > "results/model-ops/vllm-$mode-start.log" 2>&1
# A Ready Pod can precede the headless Service DNS update.
for i in {1..30}; do
  if kubectl exec load-client -- python -c 'import urllib.request; urllib.request.urlopen("http://vllm.default.svc.cluster.local:8000/health",timeout=3).read()' >/dev/null 2>&1; then break; fi
  sleep 1
done
kubectl exec load-client -- python -c 'import urllib.request; print(urllib.request.urlopen("http://vllm.default.svc.cluster.local:8000/metrics").read().decode())' > "results/model-ops/metrics-$mode-before.txt"
kubectl exec -i load-client -- python - "$mode" < scripts/model-ops/prefix.py > "results/model-ops/prefix-$mode.jsonl"
kubectl logs deploy/vllm > "results/model-ops/vllm-$mode.log" 2>&1
kubectl exec load-client -- python -c 'import urllib.request; print(urllib.request.urlopen("http://vllm.default.svc.cluster.local:8000/metrics").read().decode())' > "results/model-ops/metrics-$mode-after.txt"
