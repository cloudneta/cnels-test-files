#!/usr/bin/env bash
# EKS-BASTION · 기존 Service와 CNI 상태, 새 TCP 연결을 한 묶음으로 기록
set -euo pipefail
cd "$(dirname "$0")/.."
stage=${1:?early, before or after}
case $stage in early|before|after) ;; *) exit 2 ;; esac
out=results/network
mkdir -p "$out"
exec > >(tee "$out/$stage-commands.log") 2>&1
set -x
ns=envoy-gateway-system
proxy='gateway.envoyproxy.io/owning-gateway-name=envoy-ai-gateway-basic,gateway.envoyproxy.io/owning-gateway-namespace=default'
kubectl -n "$ns" get pods -l "$proxy" -o json > "$out/$stage-proxy.json"
jq -e '[.items[]|select(any(.spec.containers[];.name=="envoy"))]|length==1' "$out/$stage-proxy.json"
svc=$(kubectl -n "$ns" get svc -l "$proxy" -o json | jq -er '[.items[]|select(.spec.ports|any(.port==80))]|select(length==1)|.[0].metadata.name')
pod=$(kubectl get pods -l app=guide -o json | jq -er '[.items[]|select(.status.phase=="Running" and .metadata.deletionTimestamp==null)]|select(length==1)|.[0].metadata.name')
kubectl get pod "$pod" -o jsonpath='{.metadata.uid}' > "$out/$stage-client-uid.txt"
if [[ $stage != early ]]; then cmp "$out/early-client-uid.txt" "$out/$stage-client-uid.txt"; fi
kubectl -n kube-system rollout status ds/aws-node --timeout=3m
kubectl -n kube-system get ds aws-node -o json > "$out/$stage-aws-node.json"
jq -e '(.status.numberReady==.status.desiredNumberScheduled) and any(.spec.template.spec.containers[]; any(.args[]?; .=="--enable-network-policy=true"))' "$out/$stage-aws-node.json"
kubectl -n kube-system get configmap amazon-vpc-cni -o yaml > "$out/$stage-cni-config.yaml"
kubectl get pods -l 'app in (vllm,vllm-canary,prometheus)' -o wide > "$out/$stage-pods.txt"
kubectl get endpointslices -l kubernetes.io/service-name=vllm -o json > "$out/$stage-stable-slices.json"
if [[ $stage != early ]]; then
  kubectl get endpointslices -l kubernetes.io/service-name=vllm-canary -o json > "$out/$stage-canary-slices.json"
  jq -e 'any(.items[].endpoints[]; .conditions.ready==true)' "$out/$stage-canary-slices.json"
fi
targets() {
  curl -fsS http://127.0.0.1:19090/api/v1/targets |
    jq '[.data.activeTargets[]|select(.labels.job=="vllm")|{instance:.labels.instance,health,lastScrape,lastError}]' > "$out/$stage-targets.json"
  jq -e --slurpfile slices "$out/$stage-stable-slices.json" '
    ([.[].instance]|sort) == ([$slices[0].items[].endpoints[]|select(.conditions.ready==true)|.addresses[]|.+":8000"]|unique|sort)
    and length>0 and all(.[]; .health=="up" and .lastError=="")' "$out/$stage-targets.json"
}
if [[ $stage == after ]]; then
  cp manifests/model-ingress.yaml "$out/applied-policy.yaml"
  kubectl apply -f manifests/model-ingress.yaml
  kubectl get networkpolicy inference-ingress -o yaml > "$out/live-policy.yaml"
fi
for attempt in {1..6}; do
  rows="$out/$stage-$attempt.jsonl"
  kubectl exec -i "$pod" -- python - "$stage" "$svc.$ns" < scripts/net-client.py | tee "$rows"
  if jq -se --arg stage "$stage" '
    length==(if $stage=="early" then 2 else 3 end) and all(.[];
      if ($stage=="after" and .route!="gateway") then .tcp=="connect_timeout" and .http==null
      else .tcp=="connected" and .http==200 and ((.body.choices[0].message.content // "")|ascii_downcase|contains("seoul")) end)' "$rows"; then break; fi
  [[ $attempt != 6 ]] || exit 1
  sleep 3
done
targets
if [[ $stage == after ]]; then
  kubectl get policyendpoints.networking.k8s.aws -o yaml > "$out/policyendpoints.yaml"
  for app in vllm vllm-canary; do
    node=$(kubectl get pod -l "app=$app" -o jsonpath='{.items[0].spec.nodeName}')
    agent=$(kubectl -n kube-system get pod -l k8s-app=aws-node --field-selector "spec.nodeName=$node" -o name)
    kubectl -n kube-system exec "$agent" -c aws-eks-nodeagent -- /host/opt/cni/bin/aws-eks-na-cli ebpf loaded-ebpfdata > "$out/$app-ebpf.txt"
  done
  sleep 5
  targets
  jq -e --slurpfile old "$out/before-targets.json" '
    ([.[].instance]|sort)==([$old[0][].instance]|sort) and all(.[]; . as $r |
    any($old[0][]; .instance==$r.instance and .lastScrape<$r.lastScrape))' "$out/after-targets.json"
fi
