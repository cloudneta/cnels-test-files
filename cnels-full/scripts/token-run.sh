#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
phase=${1:?off or on}
case $phase in
  off) kubectl delete backendtrafficpolicy guide-only student-tokens --ignore-not-found ;;
  on) kubectl apply -f manifests/token-policy.yaml
      kubectl wait backendtrafficpolicy/student-tokens --for=jsonpath='{.status.ancestors[0].conditions[?(@.type=="Accepted")].status}'=True --timeout=2m
      kubectl get backendtrafficpolicy student-tokens -o yaml > results/token-policy-live.yaml
      kubectl -n envoy-gateway-system rollout status deploy/envoy-ratelimit --timeout=4m ;;
  *) exit 2 ;;
esac
ns=envoy-gateway-system
svc=$(kubectl -n "$ns" get svc -l gateway.envoyproxy.io/owning-gateway-name=envoy-ai-gateway-basic -o json | jq -er '[.items[]|select(.spec.ports|any(.port==80))]|select(length==1)|.[0].metadata.name')
since=$(date -u '+%FT%TZ')
kubectl exec -i deploy/guide -- python - "$phase" "http://$svc.$ns/v1/chat/completions" < scripts/token-client.py | tee "results/token-$phase.jsonl"
kubectl -n "$ns" logs -l gateway.envoyproxy.io/owning-gateway-name=envoy-ai-gateway-basic -c envoy --since-time="$since" --tail=-1 > "results/token-envoy-$phase.jsonl"
