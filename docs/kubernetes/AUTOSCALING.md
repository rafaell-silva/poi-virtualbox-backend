# Provisionamento Automático no Kubernetes (HPA e VPA) — Atividade 5 (Parte 2)

Este roteiro documenta a instalação, configuração e avaliação experimental dos mecanismos de provisionamento automático de recursos no cluster Kubernetes (Minikube) criado na [Parte 1](README.md):

- **HPA (Horizontal Pod Autoscaler):** ajusta automaticamente o **número de réplicas** (pods) de um Deployment ou StatefulSet com base em métricas de CPU e/ou memória.
- **VPA (Vertical Pod Autoscaler):** ajusta automaticamente os **`requests` e `limits`** de CPU e memória dos containers de acordo com o consumo observado, recriando os pods quando necessário.

---

## 1. Pré-requisitos

Antes de iniciar, confirme na VM do cluster que o Minikube e as três aplicações da Parte 1 estão operacionais:

```bash
minikube status
./k8s/scripts/verify-k8s.sh
```

---

## 2. Instalação dos Serviços de Autoscaling (Metrics Server e VPA)

### 2.1 Por que precisamos desses serviços?
1. **Metrics Server:** expõe a API `metrics.k8s.io` coletando métricas de CPU e memória diretamente do `kubelet`. Sem ele, o HPA exibe `<unknown>` e não consegue calcular a utilização.
2. **Vertical Pod Autoscaler (VPA):** não vem embutido no Kubernetes por padrão. É composto por:
   - `vpa-recommender`: monitora o consumo histórico e em tempo real e calcula recomendações (`lowerBound`, `target`, `upperBound`);
   - `vpa-updater`: verifica se os pods em execução estão fora da faixa recomendada e realiza a evicção para que sejam recriados com novos recursos;
   - `vpa-admission-controller`: webhook de admissão que injeta os novos `requests`/`limits` no momento em que o novo pod é criado.

### 2.2 Instalação automatizada

Dentro da VM do Minikube (na raiz do repositório):

```bash
chmod +x k8s/scripts/install-autoscaling.sh k8s/scripts/verify-autoscaling.sh k8s/scripts/run_k8s_experiments.sh
./k8s/scripts/install-autoscaling.sh
```

> **Nota técnica (`--min-replicas=1`):** por padrão, o `vpa-updater` só realiza evicção em workloads com pelo menos 2 réplicas para evitar indisponibilidade. O script ajusta `--min-replicas=1` para que o `StatefulSet/poi-io` (que parte de 1 réplica) também possa ser redimensionado verticalmente nos experimentos.

### 2.3 Validação (prints recomendados para o relatório)

```bash
./k8s/scripts/verify-autoscaling.sh
```

Confirme na saída:
- `v1beta1.metrics.k8s.io` com `AVAILABLE = True`;
- `kubectl top nodes` e `kubectl -n poi top pods` retornando CPU (`m`) e memória (`Mi`);
- Os 3 pods `vpa-recommender`, `vpa-updater` e `vpa-admission-controller` em `kube-system` com status `Running`.

---

## 3. Políticas de Provisionamento Configuradas

> **Regra crítica de isolamento:** HPA e VPA **não devem atuar simultaneamente** sobre CPU/memória na mesma aplicação, pois ambos competem sobre as mesmas métricas. Cada política deve ser avaliada isoladamente, restaurando o manifesto base entre rodadas.

### 3.1 Políticas de HPA (`autoscaling/v2`)

| Aplicação | Alvo | Política 1 (`hpa-conservative.yaml`) | Política 2 (`hpa-aggressive.yaml`) |
|---|---|---|---|
| **CPU-bound** | `Deployment/poi-cpu` | `min=1, max=4`, CPU `70%`, scaleUp `+1 pod / 30s`, scaleDown window `120s` | `min=1, max=6`, CPU `40%`, scaleUp `+2 pods / 15s` (`window=0s`), scaleDown window `60s` |
| **Memory-bound** | `Deployment/poi-memory` | `min=1, max=4`, Memória `70%`, scaleUp `+1 pod / 30s`, scaleDown window `120s` | `min=1, max=5`, Memória `50%` + CPU `60%`, scaleUp `+2 pods / 15s`, scaleDown window `60s` |
| **IO-bound** | `StatefulSet/poi-io` | `min=1, max=3`, CPU `70%`, scaleUp `+1 pod / 45s`, scaleDown window `180s` | `min=1, max=4`, CPU `40%` + Memória `60%`, scaleUp `+1 pod / 20s`, scaleDown window `90s` |

### 3.2 Políticas de VPA (`autoscaling.k8s.io/v1`)

| Aplicação | Alvo | Política 1 (`vpa-conservative.yaml`) | Política 2 (`vpa-elastic.yaml`) |
|---|---|---|---|
| **CPU-bound** | `Deployment/poi-cpu` | `Auto`, `RequestsAndLimits`, `100m–1000m` CPU, `64Mi–256Mi` RAM | `Auto`, `RequestsOnly`, `100m–2000m` CPU, `64Mi–512Mi` RAM |
| **Memory-bound** | `Deployment/poi-memory` | `Auto`, `RequestsAndLimits`, `100m–500m` CPU, `128Mi–768Mi` RAM | `Auto`, `RequestsOnly`, `100m–1000m` CPU, `128Mi–1536Mi` RAM |
| **IO-bound** | `StatefulSet/poi-io` | `Auto`, `RequestsAndLimits`, `100m–500m` CPU, `64Mi–384Mi` RAM (`initContainer` em `Off`) | `Auto`, `RequestsOnly`, `100m–1000m` CPU, `64Mi–768Mi` RAM (`initContainer` em `Off`) |

---

## 4. Aplicação Manual de Políticas (para prints e inspeção)

Exemplo aplicando e inspecionando o HPA conservador no `cpu-bound`:

```bash
kubectl apply -f k8s/cpu-bound/hpa-conservative.yaml
kubectl -n poi get hpa -w
kubectl -n poi describe hpa poi-cpu-hpa
```

Exemplo trocando para o VPA elástico (removendo o HPA antes):

```bash
kubectl -n poi delete hpa poi-cpu-hpa --ignore-not-found
kubectl apply -f k8s/cpu-bound/deployment.yaml
kubectl apply -f k8s/cpu-bound/vpa-elastic.yaml
kubectl -n poi describe vpa poi-cpu-vpa
kubectl -n poi get events --sort-by='.lastTimestamp' | tail -n 20
```

---

## 5. Execução Automatizada dos Experimentos

O orquestrador [`k8s/scripts/run_k8s_experiments.sh`](../../k8s/scripts/run_k8s_experiments.sh) executa a sequência completa (**Baseline → HPA Conservador → HPA Agressivo → VPA Conservador → VPA Elástico**) para cada aplicação, resetando o estado do cluster entre políticas, coletando métricas Kubernetes com [`k8s/metrics/k8s_monitor.py`](../../k8s/metrics/k8s_monitor.py) e gerando carga em rampa com [`k8s/k6/load_autoscaling_ramp.js`](../../k8s/k6/load_autoscaling_ramp.js).

### 5.1 Executando externamente (Host -> Load Balancer + SSH)

```bash
BASE_URL="http://<LB_VIP>:<LB_HTTP_PORT>" \
SSH_HOST="<LB_VIP>" \
SSH_PORT="<LB_SSH_PORT>" \
SSH_USER="ubuntu" \
SSH_KEY="$HOME/.ssh/<SUA_CHAVE>" \
STAGE_DURATION="60s" \
./k8s/scripts/run_k8s_experiments.sh
```

### 5.2 Executando apenas uma aplicação ou subconjunto de políticas

```bash
APPS="cpu" POLICIES="baseline hpa-conservative hpa-aggressive" STAGE_DURATION="60s" \
BASE_URL="http://<LB_VIP>:<LB_HTTP_PORT>" \
SSH_HOST="<LB_VIP>" SSH_PORT="<LB_SSH_PORT>" SSH_KEY="$HOME/.ssh/<SUA_CHAVE>" \
./k8s/scripts/run_k8s_experiments.sh
```

Os dados são gravados em `data/k8s_autoscaling_N/<app>/<policy>/` e os gráficos em `plots/k8s_autoscaling_N/<app>/` (junto com a tabela consolidada `summary_table.csv`).

---

## 6. Geração Manual dos Gráficos

Caso queira regerar os gráficos a partir de uma pasta de resultados existente:

```bash
python3 k8s/plots/generate_k8s_plots.py \
  --results-dir data/k8s_autoscaling_1 \
  --out-dir plots/k8s_autoscaling_1
```

Gráficos produzidos por aplicação:
- `latency_comparison.png`: latência média e p95 por política;
- `rps_and_errors_comparison.png`: vazão (RPS) e taxa de falhas HTTP (evidenciando eventual impacto de evicção no VPA);
- `hpa_replicas_over_time.png`: evolução do número de réplicas e uso agregado de CPU/memória;
- `vpa_resources_over_time.png`: evolução dos `requests` aplicados, recomendações `target` do VPA e marcadores de evicção de pods.

---

## 7. Troubleshooting

| Sintoma | Causa provável / Solução |
|---|---|
| `TARGETS: <unknown>/70%` no `kubectl get hpa` | Metrics Server ainda inicializando (aguarde ~60s) ou sem `resources.requests` definidos no pod. Verifique `kubectl -n kube-system logs -l k8s-app=metrics-server`. |
| VPA gera recomendação mas não recria o pod | Verifique se `updateMode: Auto` está ativo, se o pod está fora da faixa `lowerBound`/`upperBound` e se `vpa-updater` possui `--min-replicas=1` (para workloads de 1 réplica). |
| Erros HTTP transitórios durante teste de VPA | Comportamento esperado em workloads de 1 réplica (`poi-io`) ou durante evicção simultânea: o VPA encerra o pod antigo para recriá-lo com novos `requests`/`limits`. Registre isso na análise comparativa! |
| HPA no `io-bound` demora a escalar ou não escala | `StatefulSet` cria pods sequencialmente com PVC `1Gi` e `initContainer`; além disso, workloads IO-bound gastam tempo em *iowait*, mantendo CPU baixa. |
| HPA no `memory-bound` demora a reduzir réplicas | Comportamento do alocador `glibc`/CPython que retém memória no heap + `stabilizationWindowSeconds` do scaleDown. |
