#!/bin/bash
# EKS-BASTION · 두 Pod의 준비와 Envoy 라우팅 반영을 별도로 확인
set -euo pipefail
cd "$(dirname "$0")/../.."
ns=envoy-gateway-system
selector=gateway.envoyproxy.io/owning-gateway-name=envoy-ai-gateway-basic
kubectl get nodes -o json > results/model-ops/nodes-two.json
jq -e '[.items[]|select(.status.allocatable["nvidia.com/gpu"]=="1")]|length==2' results/model-ops/nodes-two.json
kubectl get nodeclaims -o json > results/model-ops/claims-two.json
kubectl get events -o json > results/model-ops/events-two.json
kubectl logs deploy/vllm-canary > results/model-ops/vllm-canary-start.log 2>&1
proxy=$(kubectl -n "$ns" get pod -l "$selector" -o jsonpath='{.items[0].metadata.name}')
kubectl -n "$ns" port-forward "pod/$proxy" 19000:19000 > results/model-ops/forward-admin.log 2>&1 &
admin=$!
kubectl -n "$ns" port-forward svc/envoy-default-envoy-ai-gateway-basic-21a9f8f8 18082:80 > results/model-ops/forward-gw.log 2>&1 &
gw=$!
trap 'kill "$admin" "$gw" 2>/dev/null || true' EXIT
for i in {1..30}; do
 if curl -fsS http://127.0.0.1:19000/ready && curl -fsS http://127.0.0.1:18082/v1/models; then break; fi
 sleep 1
done
python3 scripts/model-ops/canary.py
# Envoy가 비동기로 접근 로그를 기록한다. 이번 실행의 고유 요청이 모두 도착할 때까지 조회한다.
run=$(jq -er .run results/model-ops/canary-run.json)
expected=$(wc -l < results/model-ops/canary-client.jsonl)
for attempt in {1..20}; do
  kubectl -n "$ns" logs "$proxy" -c envoy --tail=-1 > results/model-ops/envoy-access.jsonl
  found=$(jq -Rrc --arg prefix "cnels03-$run-" 'fromjson? | .["user-agent"] // "" | select(startswith($prefix))' results/model-ops/envoy-access.jsonl | sort -u | wc -l)
  if (( found == expected )); then exit 0; fi
  sleep 2
done
echo "Envoy access records: $found / $expected" >&2
exit 1
