#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
for item in open-webui:18080:8080 prometheus:19090:9090 grafana:13000:3000 vllm:18000:8000; do
  IFS=: read -r svc port dest <<< "$item"
  if ! curl -s --max-time 2 "http://127.0.0.1:$port/" -o /dev/null; then
    nohup kubectl port-forward --address 127.0.0.1 "svc/$svc" "$port:$dest" > "results/forward-$svc.log" 2>&1 </dev/null &
  fi
done
if ! curl -s --max-time 2 http://127.0.0.1:18081/v1/models -o /dev/null; then
  nohup kubectl -n envoy-gateway-system port-forward svc/envoy-default-envoy-ai-gateway-basic-21a9f8f8 18081:80 > results/forward-gateway.log 2>&1 </dev/null &
fi
sleep 2
