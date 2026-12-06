# Relatório — Atividade 5 (Parte 2): Provisionamento Automático no Kubernetes (HPA e VPA)

**Grupo:** Rafael Barreto da Silva (123110738) & Igor Rafael Menezes de Melo (123110549)
**Ambiente:** Cluster Kubernetes (Minikube) na Nuvem OpenStack/LSD
**Branch:** `feat/k8s-autoscaling`
**Roteiro técnico:** [`docs/kubernetes/AUTOSCALING.md`](AUTOSCALING.md)

---

## 1. Objetivo

Avaliar experimentalmente o comportamento das três aplicações backend (`cpu-bound`, `memory-bound` e `io-bound`) implantadas no cluster Kubernetes sob diferentes níveis de demanda, comparando:
- **Baseline** (provisionamento estático da Parte 1);
- **Duas políticas de HPA** (*Horizontal Pod Autoscaler* — conservadora vs. agressiva);
- **Duas políticas de VPA** (*Vertical Pod Autoscaler* — conservadora `RequestsAndLimits` vs. elástica `RequestsOnly`).

---

## 2. Instalação e Configuração dos Serviços

### 2.1 Metrics Server
Descreva a habilitação do addon no Minikube (`minikube addons enable metrics-server`) e valide `kubectl top nodes` e `kubectl -n poi top pods`.

**Evidência:** `[PRINT 01 — Metrics Server rodando e kubectl top]`

### 2.2 Vertical Pod Autoscaler (VPA)
Descreva a instalação dos CRDs e dos componentes `vpa-recommender`, `vpa-updater` (com `--min-replicas=1`) e `vpa-admission-controller`.

**Evidência:** `[PRINT 02 — CRDs e pods VPA em kube-system]`

---

## 3. Políticas de Provisionamento Definidas

Resumo das 12 políticas criadas no repositório (`k8s/<app>/{hpa,vpa}-*.yaml`):

### 3.1 Políticas HPA
- **CPU-bound:** `hpa-conservative` (CPU 70%, 1–4 réplicas) vs. `hpa-aggressive` (CPU 40%, 1–6 réplicas).
- **Memory-bound:** `hpa-conservative` (RAM 70%, 1–4 réplicas) vs. `hpa-aggressive` (RAM 50% + CPU 60%, 1–5 réplicas).
- **IO-bound:** `hpa-conservative` (CPU 70%, 1–3 réplicas) vs. `hpa-aggressive` (CPU 40% + RAM 60%, 1–4 réplicas).

### 3.2 Políticas VPA
- **CPU-bound:** `vpa-conservative` (`RequestsAndLimits`, até `1000m/256Mi`) vs. `vpa-elastic` (`RequestsOnly`, até `2000m/512Mi`).
- **Memory-bound:** `vpa-conservative` (`RequestsAndLimits`, até `500m/768Mi`) vs. `vpa-elastic` (`RequestsOnly`, até `1000m/1536Mi`).
- **IO-bound:** `vpa-conservative` (`RequestsAndLimits`, até `500m/384Mi`) vs. `vpa-elastic` (`RequestsOnly`, até `1000m/768Mi`).

---

## 4. Metodologia Experimental

- **Geração de carga:** `k6` executando fora do cluster via Load Balancer (`k8s/k6/load_autoscaling_ramp.js`).
- **Perfil de demanda:** rampa contínua com estágios de `60s` (`1 -> 2 -> 8 -> 16 -> 32 -> 4 -> 0` VUs), permitindo observar *scale-up*, estabilização, evicção/recriação (VPA) e *scale-down*.
- **Coleta de métricas:** `k8s/metrics/k8s_monitor.py` amostrando a cada `5s` (`kubectl top pods`, réplicas, `requests`/`limits`, status HPA e recomendações VPA).
- **Isolamento:** HPA e VPA nunca são ativados ao mesmo tempo; o manifesto base é restaurado antes de cada política.

---

## 5. Resultados por Aplicação

### 5.1 CPU-bound (`poi-cpu`)

| Política | RPS | Latência Média (ms) | Latência p95 (ms) | Erros (%) | Máx. Réplicas | Evicções (VPA) | Pico CPU (m) | Pico RAM (MiB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Baseline | | | | | | | | |
| HPA Conservador | | | | | | | | |
| HPA Agressivo | | | | | | | | |
| VPA Conservador | | | | | | | | |
| VPA Elástico | | | | | | | | |

**Gráficos e Prints:** `latency_comparison.png`, `rps_and_errors_comparison.png`, `hpa_replicas_over_time.png`, `vpa_resources_over_time.png`.

### 5.2 Memory-bound (`poi-memory`)

| Política | RPS | Latência Média (ms) | Latência p95 (ms) | Erros (%) | Máx. Réplicas | Evicções (VPA) | Pico CPU (m) | Pico RAM (MiB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Baseline | | | | | | | | |
| HPA Conservador | | | | | | | | |
| HPA Agressivo | | | | | | | | |
| VPA Conservador | | | | | | | | |
| VPA Elástico | | | | | | | | |

**Gráficos e Prints:** `latency_comparison.png`, `rps_and_errors_comparison.png`, `hpa_replicas_over_time.png`, `vpa_resources_over_time.png`.

### 5.3 IO-bound (`poi-io`)

| Política | RPS | Latência Média (ms) | Latência p95 (ms) | Erros (%) | Máx. Réplicas | Evicções (VPA) | Pico CPU (m) | Pico RAM (MiB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Baseline | | | | | | | | |
| HPA Conservador | | | | | | | | |
| HPA Agressivo | | | | | | | | |
| VPA Conservador | | | | | | | | |
| VPA Elástico | | | | | | | | |

**Gráficos e Prints:** `latency_comparison.png`, `rps_and_errors_comparison.png`, `hpa_replicas_over_time.png`, `vpa_resources_over_time.png`.

---

## 6. Análise Comparativa: HPA vs. VPA

Discuta os resultados obtidos destacando:
1. **Tempo de reação e disponibilidade:** HPA adiciona réplicas sem derrubar pods existentes; VPA em modo `Auto` exige evicção e recriação do pod, podendo causar breves picos de erro ou latência.
2. **Aderência por perfil de carga:**
   - **CPU-bound:** HPA tende a responder muito bem distribuindo carga em vários pods (contornando o GIL de 1 worker por pod); VPA esbarra no limite de 1 worker por container se `WORKERS=1`.
   - **Memory-bound:** HPA baseado em memória reage bem ao crescimento de RSS, mas demora no scale-down devido à retenção de heap; VPA evita `OOMKilled` ajustando `requests`/`limits` para cima.
   - **IO-bound (`StatefulSet`):** HPA tem custo maior de provisionamento (PVC `1Gi` + `initContainer` por réplica) e métricas de CPU/RAM não capturam diretamente saturação de disco (*iowait*); VPA ajuda a dimensionar o pod único sem multiplicar volumes, mas também não elimina o gargalo físico do storage.
3. **Política Conservadora vs. Agressiva/Elástica:** trade-off entre responsividade sob pico de demanda, estabilidade (*thrashing* de réplicas ou evicções) e consumo de recursos do cluster.

---

## 7. Conclusões

Consolide as principais lições aprendidas sobre provisionamento automático horizontal e vertical em ambientes Kubernetes.
