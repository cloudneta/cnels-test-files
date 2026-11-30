#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p results
kubectl get nodes -o wide > results/final-nodes.txt
kubectl get pods,svc -A -o wide > results/final-pods.txt
kubectl get events -A --sort-by=.metadata.creationTimestamp > results/final-events.txt
kubectl -n kube-system logs deploy/karpenter --tail=-1 > results/karpenter.log 2>&1 || true
kubectl -n keda logs deploy/keda-operator --tail=1500 > results/keda.log 2>&1 || true
kubectl -n envoy-gateway-system logs -l gateway.envoyproxy.io/owning-gateway-name=envoy-ai-gateway-basic -c envoy --tail=150 > results/final-envoy.jsonl 2>&1 || true
if kubectl get crd scaledobjects.keda.sh >/dev/null 2>&1; then kubectl delete scaledobject vllm-requests --ignore-not-found; fi
kubectl delete deploy vllm vllm-canary --ignore-not-found --timeout=3m
if kubectl get crd nodepools.karpenter.sh >/dev/null 2>&1; then
 kubectl delete nodepool cnels-gpu --ignore-not-found --timeout=15m
 for claim in $(kubectl get nodeclaims -l karpenter.sh/nodepool=cnels-gpu -o name); do
   kubectl wait --for=delete "$claim" --timeout=15m
 done
 test -z "$(kubectl get nodeclaims -o name)"
 kubectl delete ec2nodeclass cnels-gpu --ignore-not-found --timeout=6m
 kubectl -n kube-system logs deploy/karpenter --tail=-1 > results/karpenter-after-nodeclass.log
 kubectl get nodepool,ec2nodeclass,nodeclaim -o json > results/karpenter-resources-after-cleanup.json
fi
if kubectl get crd gateways.gateway.networking.k8s.io >/dev/null 2>&1; then
 kubectl delete gateway envoy-ai-gateway-basic --ignore-not-found --timeout=4m
fi
