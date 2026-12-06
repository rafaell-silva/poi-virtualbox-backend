#!/usr/bin/env bash
set -euo pipefail

# run_k8s_experiments.sh — Orquestrador de experimentos HPA e VPA no Kubernetes.
#
# Executa, para cada aplicação (cpu, memory, io), a bateria comparativa:
#   1. baseline          (sem HPA, sem VPA — configuração estática da Parte 1)
#   2. hpa-conservative  (HPA Política 1)
#   3. hpa-aggressive    (HPA Política 2)
#   4. vpa-conservative  (VPA Política 1 — RequestsAndLimits)
#   5. vpa-elastic       (VPA Política 2 — RequestsOnly, faixa ampla)
#
# Boas práticas garantidas pelo script:
#   - Nunca executa HPA e VPA simultaneamente no mesmo workload.
#   - Restaura o manifesto base (Deployment/StatefulSet) antes de cada política.
#   - Grava cada bateria em diretório sequencial (data/k8s_autoscaling_N).
#
# Uso (executando do host externo via Load Balancer + SSH):
#   BASE_URL=http://<LB_VIP>:80 \
#   SSH_HOST=<LB_VIP> SSH_PORT=2257 SSH_USER=ubuntu SSH_KEY=~/.ssh/poi-key \
#   ./k8s/scripts/run_k8s_experiments.sh
#
# Uso (executando diretamente na VM do Minikube):
#   BASE_URL=http://127.0.0.1:80 ./k8s/scripts/run_k8s_experiments.sh
#
# Filtros opcionais:
#   APPS="cpu" POLICIES="baseline hpa-conservative vpa-conservative" STAGE_DURATION=60s ./k8s/scripts/run_k8s_experiments.sh

NAMESPACE="${NAMESPACE:-poi}"
BASE_URL="${BASE_URL:-http://127.0.0.1:80}"
APPS="${APPS:-cpu memory io}"
POLICIES="${POLICIES:-baseline hpa-conservative hpa-aggressive vpa-conservative vpa-elastic}"
STAGE_DURATION="${STAGE_DURATION:-60s}"
MONITOR_INTERVAL="${MONITOR_INTERVAL:-5}"
COOLDOWN_S="${COOLDOWN_S:-15}"

SSH_HOST="${SSH_HOST:-}"
SSH_PORT="${SSH_PORT:-22}"
SSH_USER="${SSH_USER:-ubuntu}"
SSH_KEY="${SSH_KEY:-}"
REMOTE_REPO_DIR="${REMOTE_REPO_DIR:-}"

# Detecta k6 no PATH ou no local padrão do Windows
if command -v k6 >/dev/null 2>&1; then
    K6_BIN="k6"
elif [ -f "/c/Program Files/k6/k6.exe" ]; then
    K6_BIN="/c/Program Files/k6/k6.exe"
elif [ -f "C:/Program Files/k6/k6.exe" ]; then
    K6_BIN="C:/Program Files/k6/k6.exe"
else
    echo "ERRO: k6 não encontrado no PATH nem em 'C:\\Program Files\\k6\\k6.exe'."
    exit 1
fi

# Detecta interpretador Python
if [ -f ".venv/Scripts/python.exe" ]; then
    PYTHON_BIN=".venv/Scripts/python.exe"
elif [ -f ".venv/bin/python" ]; then
    PYTHON_BIN=".venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="python3"
else
    PYTHON_BIN="python"
fi

# Monta prefixo SSH se SSH_HOST estiver definido
SSH_PREFIX=""
if [ -n "${SSH_HOST}" ]; then
    SSH_PREFIX="ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new -p ${SSH_PORT}"
    if [ -n "${SSH_KEY}" ]; then
        SSH_PREFIX="${SSH_PREFIX} -i ${SSH_KEY}"
    fi
    SSH_PREFIX="${SSH_PREFIX} ${SSH_USER}@${SSH_HOST}"
fi

run_kubectl() {
    if [ -n "${SSH_PREFIX}" ]; then
        # shellcheck disable=SC2086
        ${SSH_PREFIX} "kubectl $*"
    else
        # shellcheck disable=SC2086
        kubectl $*
    fi
}

apply_manifest_file() {
    local file_path="$1"
    if [ -n "${SSH_PREFIX}" ]; then
        # shellcheck disable=SC2086
        ${SSH_PREFIX} "kubectl apply -f -" < "${file_path}"
    else
        kubectl apply -f "${file_path}"
    fi
}

# Determina diretório sequencial para não sobrescrever rodadas anteriores
mkdir -p "data" "plots"
idx=1
while [ -d "data/k8s_autoscaling_${idx}" ] || [ -d "plots/k8s_autoscaling_${idx}" ]; do
    idx=$((idx + 1))
done
BASE_OUT_DIR="data/k8s_autoscaling_${idx}"
PLOTS_OUT_DIR="plots/k8s_autoscaling_${idx}"
mkdir -p "${BASE_OUT_DIR}" "${PLOTS_OUT_DIR}"

echo "============================================================"
echo " Experimentos Kubernetes HPA & VPA — Rodada #${idx}"
echo " Alvo HTTP: ${BASE_URL}"
echo " Apps:      ${APPS}"
echo " Políticas: ${POLICIES}"
echo " Estágio:   ${STAGE_DURATION} | Intervalo monitor: ${MONITOR_INTERVAL}s"
echo " Dados:     ${BASE_OUT_DIR}/"
echo " Gráficos:  ${PLOTS_OUT_DIR}/"
echo "============================================================"

echo "[1/3] Validando conectividade com ${BASE_URL}/health..."
if ! curl -sf --max-time 8 "${BASE_URL}/health" >/dev/null; then
    echo "ERRO: Endpoint ${BASE_URL}/health indisponível. Verifique LB/Nginx/Minikube."
    exit 1
fi
echo "OK: Endpoint respondendo."

for app in ${APPS}; do
    case "${app}" in
        cpu)
            WORKLOAD_KIND="deployment"
            WORKLOAD_NAME="poi-cpu"
            BASE_MANIFEST="k8s/cpu-bound/deployment.yaml"
            APP_DIR="k8s/cpu-bound"
            ;;
        memory)
            WORKLOAD_KIND="deployment"
            WORKLOAD_NAME="poi-memory"
            BASE_MANIFEST="k8s/memory-bound/deployment.yaml"
            APP_DIR="k8s/memory-bound"
            ;;
        io)
            WORKLOAD_KIND="statefulset"
            WORKLOAD_NAME="poi-io"
            BASE_MANIFEST="k8s/io-bound/statefulset.yaml"
            APP_DIR="k8s/io-bound"
            ;;
        *)
            echo "ERRO: app desconhecido '${app}'. Use: cpu, memory ou io."
            exit 1
            ;;
    esac

    for policy in ${POLICIES}; do
        echo ""
        echo "------------------------------------------------------------"
        echo " Executando: app=${app}-bound | política=${policy}"
        echo "------------------------------------------------------------"

        RUN_DIR="${BASE_OUT_DIR}/${app}/${policy}"
        mkdir -p "${RUN_DIR}"

        # 1. Remove políticas anteriores de HPA e VPA (evita conflito entre controladores)
        echo "  [k8s] Limpando HPA/VPA antigos de ${WORKLOAD_NAME}..."
        run_kubectl "-n ${NAMESPACE} delete hpa ${WORKLOAD_NAME}-hpa --ignore-not-found" >/dev/null || true
        run_kubectl "-n ${NAMESPACE} delete vpa ${WORKLOAD_NAME}-vpa --ignore-not-found" >/dev/null || true

        # 2. Restaura manifesto base e aguarda pods saudáveis
        echo "  [k8s] Restaurando manifesto base (${BASE_MANIFEST})..."
        apply_manifest_file "${BASE_MANIFEST}" >/dev/null
        run_kubectl "-n ${NAMESPACE} rollout status ${WORKLOAD_KIND}/${WORKLOAD_NAME} --timeout=180s"

        # 3. Aplica a política selecionada (se não for baseline)
        if [ "${policy}" != "baseline" ]; then
            POLICY_FILE="${APP_DIR}/${policy}.yaml"
            if [ ! -f "${POLICY_FILE}" ]; then
                echo "ERRO: Manifesto '${POLICY_FILE}' não encontrado."
                exit 1
            fi
            echo "  [k8s] Aplicando política ${POLICY_FILE}..."
            apply_manifest_file "${POLICY_FILE}"
            sleep 5
        fi

        # 4. Inicia monitor de métricas Kubernetes em segundo plano
        METRICS_CSV="${RUN_DIR}/k8s_metrics_${app}_${policy}.csv"
        echo "  [monitor] Iniciando k8s_monitor.py -> ${METRICS_CSV}"
        if [ -n "${SSH_PREFIX}" ]; then
            "${PYTHON_BIN}" k8s/metrics/k8s_monitor.py \
                --namespace "${NAMESPACE}" \
                --app "${WORKLOAD_NAME}" \
                --policy "${policy}" \
                --interval "${MONITOR_INTERVAL}" \
                --out-file "${METRICS_CSV}" \
                --ssh-prefix "${SSH_PREFIX}" &
        else
            "${PYTHON_BIN}" k8s/metrics/k8s_monitor.py \
                --namespace "${NAMESPACE}" \
                --app "${WORKLOAD_NAME}" \
                --policy "${policy}" \
                --interval "${MONITOR_INTERVAL}" \
                --out-file "${METRICS_CSV}" &
        fi
        MONITOR_PID=$!
        sleep 3

        # 5. Executa rampa de carga k6
        echo "  [k6] Executando carga em rampa (stage=${STAGE_DURATION})..."
        "${K6_BIN}" run k8s/k6/load_autoscaling_ramp.js \
            -e "BASE_URL=${BASE_URL}" \
            -e "APP=${app}" \
            -e "POLICY=${policy}" \
            -e "STAGE_DURATION=${STAGE_DURATION}" \
            -e "OUT_DIR=${RUN_DIR}" || true

        # 6. Encerra monitor e aguarda cooldown
        echo "  [monitor] Encerrando coleta..."
        kill "${MONITOR_PID}" 2>/dev/null || true
        wait "${MONITOR_PID}" 2>/dev/null || true

        echo "  [cooldown] Aguardando ${COOLDOWN_S}s antes da próxima política..."
        sleep "${COOLDOWN_S}"
    done

    # Limpeza final da aplicação após concluir todas as políticas
    run_kubectl "-n ${NAMESPACE} delete hpa ${WORKLOAD_NAME}-hpa --ignore-not-found" >/dev/null || true
    run_kubectl "-n ${NAMESPACE} delete vpa ${WORKLOAD_NAME}-vpa --ignore-not-found" >/dev/null || true
    apply_manifest_file "${BASE_MANIFEST}" >/dev/null
done

echo ""
echo "============================================================"
echo " Experimentos concluídos! Gerando gráficos comparativos..."
echo "============================================================"
"${PYTHON_BIN}" k8s/plots/generate_k8s_plots.py \
    --results-dir "${BASE_OUT_DIR}" \
    --out-dir "${PLOTS_OUT_DIR}" || echo "[aviso] Falha ao gerar gráficos automaticamente; rode generate_k8s_plots.py manualmente."
