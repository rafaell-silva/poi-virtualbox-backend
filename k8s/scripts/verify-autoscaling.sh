#!/usr/bin/env bash
set -euo pipefail

# Valida os serviços necessários para HPA (Metrics Server) e VPA
# (CRDs + recommender/updater/admission-controller) e lista as políticas ativas.
#
# Uso:
#   ./k8s/scripts/verify-autoscaling.sh

NAMESPACE="${NAMESPACE:-poi}"

echo "=== [1/4] Metrics Server ==="
kubectl get apiservice v1beta1.metrics.k8s.io
kubectl -n kube-system get pods -l k8s-app=metrics-server -o wide

echo ""
echo "=== [2/4] Métricas em tempo real (kubectl top) ==="
kubectl top nodes
echo ""
kubectl -n "${NAMESPACE}" top pods || echo "[aviso] Aguardando primeiras amostras de pods em '${NAMESPACE}'..."

echo ""
echo "=== [3/4] Vertical Pod Autoscaler (CRDs e Control Plane) ==="
kubectl get crd verticalpodautoscalers.autoscaling.k8s.io verticalpodautoscalercheckpoints.autoscaling.k8s.io
kubectl -n kube-system get pods -l 'app in (vpa-recommender,vpa-updater,vpa-admission-controller)' -o wide

echo ""
echo "=== [4/4] Políticas de HPA e VPA no namespace '${NAMESPACE}' ==="
kubectl -n "${NAMESPACE}" get hpa || true
echo ""
kubectl -n "${NAMESPACE}" get vpa || true

echo ""
echo "Verificação de autoscaling concluída."
