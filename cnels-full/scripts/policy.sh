#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
ip=$(kubectl get pod -l app=guide -o jsonpath='{.items[0].status.podIP}')
test -n "$ip"
cat > results/rate-limit.yaml <<EOF
apiVersion: gateway.envoyproxy.io/v1alpha1
kind: BackendTrafficPolicy
metadata: {name: guide-only}
spec:
  targetRefs:
  - {group: gateway.networking.k8s.io, kind: Gateway, name: envoy-ai-gateway-basic}
  rateLimit:
    local:
      rules:
      - clientSelectors:
        - sourceCIDR: {type: Exact, value: "$ip/32"}
        limit: {requests: 1, unit: Second}
EOF
kubectl apply -f results/rate-limit.yaml
