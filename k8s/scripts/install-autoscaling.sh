#!/usr/bin/env bash
set -euo pipefail

# Instala e configura os serviços necessários para HPA (Metrics Server) e
# VPA (Vertical Pod Autoscaler) no cluster Kubernetes (Minikube).
#
# Pré-requisitos:
#   - Minikube em execução (`minikube status`)
#   - kubectl configurado para o contexto do Minikube
#   - git e openssl disponíveis na VM (instalados automaticamente se ausentes)
#
# Uso:
#   ./k8s/scripts/install-autoscaling.sh
#   VPA_VERSION=vpa-release-1.2 VPA_MIN_REPLICAS=1 ./k8s/scripts/install-autoscaling.sh

VPA_VERSION="${VPA_VERSION:-vpa-release-1.2}"
VPA_MIN_REPLICAS="${VPA_MIN_REPLICAS:-1}"
VPA_REPO_DIR="${VPA_REPO_DIR:-/tmp/k8s-autoscaler}"

echo "=== [1/4] Verificando pré-requisitos ==="
for bin in kubectl minikube; do
    if ! command -v "$bin" >/dev/null 2>&1; then
        echo "ERRO: '$bin' não encontrado no PATH."
        exit 1
    fi
done

if ! command -v git >/dev/null 2>&1 || ! command -v openssl >/dev/null 2>&1; then
    echo "Instalando git e openssl..."
    sudo apt-get update -q
    sudo apt-get install -y -q git openssl
fi

echo "=== [2/4] Habilitando e aguardando Metrics Server (HPA) ==="
minikube addons enable metrics-server
kubectl -n kube-system rollout status deployment/metrics-server --timeout=180s

echo "Aguardando API metrics.k8s.io responder..."
for i in $(seq 1 24); do
    if kubectl top nodes >/dev/null 2>&1; then
        echo "OK: Metrics Server respondendo."
        break
    fi
    if [ "$i" -eq 24 ]; then
        echo "AVISO: 'kubectl top nodes' ainda não respondeu. Verifique 'kubectl -n kube-system logs -l k8s-app=metrics-server'."
    fi
    sleep 5
done

echo "=== [3/4] Instalando Vertical Pod Autoscaler (${VPA_VERSION}) ==="
if [ -d "${VPA_REPO_DIR}/.git" ]; then
    echo "Atualizando clone existente em ${VPA_REPO_DIR}..."
    git -C "${VPA_REPO_DIR}" fetch --depth 1 --tags origin "${VPA_VERSION}"
    git -C "${VPA_REPO_DIR}" checkout -f FETCH_HEAD
else
    rm -rf "${VPA_REPO_DIR}"
    git clone --depth 1 --branch "${VPA_VERSION}" \
        https://github.com/kubernetes/autoscaler.git "${VPA_REPO_DIR}"
    git -C "${VPA_REPO_DIR}" fetch --tags --depth 1 origin
fi

pushd "${VPA_REPO_DIR}/vertical-pod-autoscaler" >/dev/null
if kubectl get crd verticalpodautoscalers.autoscaling.k8s.io >/dev/null 2>&1; then
    echo "CRDs do VPA já existem; reaplicando componentes..."
    ./hack/vpa-down.sh || true
fi
./hack/vpa-up.sh
popd >/dev/null

echo "=== [4/4] Ajustando vpa-updater (--min-replicas=${VPA_MIN_REPLICAS}) e aguardando pods ==="
# Por padrão o vpa-updater exige >=2 réplicas para evictar pods. Ajustamos para
# permitir que workloads com 1 réplica (como StatefulSet poi-io) também sejam
# redimensionados durante os experimentos.
CURRENT_ARGS="$(kubectl -n kube-system get deployment vpa-updater -o jsonpath='{.spec.template.spec.containers[0].args}')"
if ! echo "${CURRENT_ARGS}" | grep -q -- "--min-replicas"; then
    if [ -z "${CURRENT_ARGS}" ]; then
        kubectl -n kube-system patch deployment vpa-updater --type='json' \
            -p="[{\"op\":\"add\",\"path\":\"/spec/template/spec/containers/0/args\",\"value\":[\"--min-replicas=${VPA_MIN_REPLICAS}\"]}]"
    else
        kubectl -n kube-system patch deployment vpa-updater --type='json' \
            -p="[{\"op\":\"add\",\"path\":\"/spec/template/spec/containers/0/args/-\",\"value\":\"--min-replicas=${VPA_MIN_REPLICAS}\"}]"
    fi
fi

for dep in vpa-recommender vpa-updater vpa-admission-controller; do
    kubectl -n kube-system rollout status "deployment/${dep}" --timeout=180s
done

echo ""
echo "Instalação de Metrics Server e VPA concluída com sucesso."
echo "Execute './k8s/scripts/verify-autoscaling.sh' para validar o ambiente."
