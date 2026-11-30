#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
source /etc/profile.d/cnels.sh
mkdir -p results
# 실제 배포의 인스턴스 프로파일과 서울 리전의 EKS NVIDIA AMI를 사용합니다.
gpu_ami=$(aws ssm get-parameter \
  --name /aws/service/eks/optimized-ami/1.37/amazon-linux-2023/x86_64/nvidia/recommended/image_id \
  --region "$AWS_DEFAULT_REGION" --query Parameter.Value --output text)
[[ "$gpu_ami" == ami-* && -n "$KARPENTER_INSTANCE_PROFILE" ]]
sed -e "s/INSTANCE_PROFILE/$KARPENTER_INSTANCE_PROFILE/" -e "s/GPU_AMI_ID/$gpu_ami/" \
  manifests/nodepool-template.yaml > manifests/nodepool.yaml
aws eks update-kubeconfig --name cnels-full --region ap-northeast-2
kubectl wait node -l eks.amazonaws.com/nodegroup=cnels-cpu --for=condition=Ready --timeout=5m
kubectl apply -f manifests/redis.yaml
kubectl -n redis-system rollout status deployment/redis --timeout=4m
kubectl apply -f manifests/clients.yaml
helm upgrade -i eg charts/gateway-helm-v1.10.0.tgz -n envoy-gateway-system --create-namespace -f manifests/eg-values.yaml -f manifests/redis-values.yaml --wait --timeout 8m
helm upgrade -i aieg-crd charts/ai-gateway-crds-helm-v1.3.0.tgz -n envoy-ai-gateway-system --create-namespace --wait
helm upgrade -i aieg charts/ai-gateway-helm-v1.3.0.tgz -n envoy-ai-gateway-system --wait
kubectl create configmap gateway-metrics-script --from-file=scripts/gateway_metrics.py --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f manifests/gateway-metrics.yaml
kubectl apply -f manifests/services.yaml -f manifests/gateway.yaml
helm upgrade -i keda charts/keda.tgz -n keda --create-namespace --wait
helm upgrade -i karpenter charts/karpenter-1.15.3.tgz -n kube-system --set replicas=1 --set settings.clusterName=cnels-full --set settings.featureGates.reservedCapacity=false --set serviceAccount.name=karpenter --set controller.resources.requests.cpu=100m --set controller.resources.requests.memory=256Mi --wait
helm upgrade -i nvdp charts/nvidia.tgz -n kube-system -f manifests/device-values.yaml --wait
helm upgrade -i dcgm-exporter charts/dcgm.tgz -f manifests/dcgm-values.yaml --wait
kubectl get secret grafana-login >/dev/null 2>&1 || openssl rand -hex 24 | tr -d "\n" | kubectl create secret generic grafana-login --from-file=password=/dev/stdin
kubectl apply -f manifests/grafana.yaml
kubectl rollout status deploy/guide --timeout=8m
kubectl rollout status deploy/open-webui --timeout=8m
kubectl rollout status deploy/grafana --timeout=5m
kubectl exec deploy/guide -- python -c 'from transformers import AutoTokenizer; AutoTokenizer.from_pretrained("Qwen/Qwen3-4B")'
kubectl get pods,svc -A -o wide
