# Demanda, Provisionamento e Desempenho

Atividade 2 — Grupo: Rafael Barreto da Silva (123110738) & Igor Rafael Menezes de Melo (123110549)

Três aplicações web (apenas backend, Python/FastAPI) com perfis computacionais distintos, usadas para estudar a relação entre **demanda, desempenho, utilização de recursos e provisionamento** (local e em VM VirtualBox).

| Pasta | Perfil | Endpoint de carga | Recurso crítico |
|---|---|---|---|
| [`src/cpu-bound`](src/cpu-bound/) | CPU-bound | `GET\|POST /process-image` | CPU |
| [`src/memory-bound`](src/memory-bound/) | Memory-bound | `GET\|POST /workload` | RAM (capacidade) |
| [`src/io-bound`](src/io-bound/) | IO-bound | `GET\|POST /process` | Disco |

## Estrutura

```
.
├── README.md
├── requirements-dev.txt                              # pytest/httpx (testes)
├── pytest.ini
├── tests/                                            # testes do join/validador
├── tools/
│   └── validate_results.py                           # valida run_id e join exp↔sys
├── docs/
│   ├── atividade.md                                   # enunciado da atividade
│   ├── virtualbox-tutorial.pdf                        # tutorial de uso da VM
│   ├── cloud/                                         # runbook OpenStack + nginx/systemd
│   └── kubernetes/                                    # runbook Kubernetes/Minikube (Atividade 5)
├── k8s/                                               # manifestos K8s, template nginx e scripts
└── src/
    ├── cpu-bound/      ┐
    ├── memory-bound/   ├ cada projeto tem: app/ k6/ metrics/collectors/ plots/
    └── io-bound/       ┘ docs/ (deploy_vm.sh, run_vm_experiments.sh) data/ tests/
```

Cada projeto tem seu próprio README com instruções detalhadas de execução local, geração de carga (k6), coleta de métricas e experimentos na VM.

## Execução local (resumo)

### No Linux / VM (Bash)
```bash
cd src/cpu-bound          # ou src/memory-bound / src/io-bound
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
./run_local_sweep.sh      # sobe o servidor, coleta métricas, executa carga e gera os gráficos
```

Por padrão a varredura usa `WORKERS=$(nproc)` (multi-worker, um processo por
núcleo) e `REQUEST_MIX=uniform`. Para comparar com a linha de base de processo
único ou variar o método HTTP:
```bash
WORKERS=1 ./run_local_sweep.sh
REQUEST_MIX=mixed ./run_local_sweep.sh
```
Cada nível recebe um `run_id` único gravado no CSV do experimento e no do
monitor, permitindo o join exato entre demanda e recursos.

### No Windows (Git Bash ou PowerShell)
1. **Criar e ativar o ambiente:**
   - No Git Bash:
     ```bash
     cd src/cpu-bound     # ou src/memory-bound / src/io-bound
     python -m venv .venv
     source .venv/Scripts/activate
     pip install -r requirements.txt
     ./run_local_sweep.sh
     ```
   - No PowerShell:
     ```powershell
     cd src\cpu-bound
     python -m venv .venv
     .\.venv\Scripts\Activate.ps1
     pip install -r requirements.txt
     uvicorn app.main:app --host 127.0.0.1 --port 8000
     ```

Requisitos: Python 3.12, [k6](https://k6.io/) instalado no host.

### Testes automatizados

Com o `.venv` do projeto ativo (que já tem `fastapi`/`psutil`), instale as
dependências de teste e rode o pytest a partir da raiz do repositório:

```bash
pip install -r requirements-dev.txt
pytest -q
```

Os testes cobrem os três backends (fumaça da API) e o join/validação por
`run_id` nos CSVs.

## Experimentos na VM (VirtualBox)

O experimento segue a metodologia onde **a aplicação e o monitoramento de infraestrutura rodam na VM**, enquanto **a geração de carga (k6) ocorre externamente a partir da máquina física (host ou LCC)**.

### 1. Na Máquina Virtual (Deploy da Aplicação)
Acesse a VM (via terminal local ou SSH), navegue até a pasta do perfil que deseja testar e execute o script de deploy automatizado:

```bash
cd poi-virtualbox-backend/src/cpu-bound   # ou memory-bound / io-bound
bash docs/deploy_vm.sh
```
*O que o script faz:*
- Instala pacotes do sistema e cria o ambiente virtual Python (`.venv`).
- Configura e inicializa o serviço no `systemd` (`poi-cpu.service`, `poi-memory.service` ou `poi-io.service`) escutando na porta `8000`.

> **Atenção:** Se for alternar entre os projetos na mesma VM, pare o serviço anterior antes de subir o próximo (`sudo systemctl stop poi-cpu`, etc.), pois todos utilizam a porta `8000`.

---

### 2. Na Máquina Host / Externa (Geração de Carga e Coleta de Métricas)
No seu computador físico (fora da VM), certifique-se de que a VM está acessível pela rede e rode o executor de experimentos apontando para o IP configurado:

- **Rede em modo NAT com Port Forwarding (porta 8000 HTTP e 2222 SSH):**
  ```bash
  cd src/cpu-bound
  VM_IP=127.0.0.1 VM_PORT=2222 SCENARIO=C1_1vcpu_1gib ./docs/run_vm_experiments.sh
  ```

- **Rede em modo Placa em modo Bridge ou Host-Only (IP próprio na rede local):**
  ```bash
  cd src/cpu-bound
  VM_IP=192.168.56.10 VM_PORT=22 VM_USER=osboxes SCENARIO=C1_1vcpu_1gib ./docs/run_vm_experiments.sh
  ```

*O que esse script faz por fora:*
1. Testa a conectividade com o endpoint `/health` da VM.
2. Dispara a carga externa de requisições com o **k6** para cada nível de VU.
3. Conecta via SSH na VM em paralelo para capturar as métricas reais de CPU, memória e disco diretamente do guest (`system_monitor.py`).
4. Faz o download automático dos CSVs de métricas (`sys_vm_*.csv`) para a pasta `data/results/`.

O orquestrador deriva `VCPUS`/`RAM_GIB` do nome do cenário (ex.:
`C2_2vcpu_1gib`) e usa `WORKERS=VCPUS` por padrão — um worker uvicorn por vCPU.
Use `WORKERS=1` apenas para a linha de base explícita de processo único.

---

### 3. Variação dos Cenários de Provisionamento
Para atender ao requisito da atividade (avaliar a relação entre demanda e recursos):
1. Execute a bateria de testes para o cenário base (**C1: 1 vCPU / 1 GiB RAM**).
2. Desligue a VM (`sudo poweroff`).
3. No VirtualBox, altere os recursos em **Configurações → Sistema** (ex.: vCPUs para 2 ou 4, RAM para 2 GiB ou 4 GiB).
4. Ligue a VM e repita o teste com o respectivo rótulo de cenário (`SCENARIO=C2_2vcpu_1gib`, `SCENARIO=C3_2vcpu_2gib`, etc.).

---

### 4. Geração dos Gráficos Comparativos
Após executar os cenários, gere os gráficos consolidados (dentro do projeto):
```bash
python plots/generate_plots.py --results-dir data/results --out-dir plots/output
```
São geradas **duas figuras agrupadas**, com eixos fixos no máximo global de cada
métrica para permitir comparação entre níveis e execuções:
- `overview_demand.png`: demanda × latência, vazão, CPU, memória, I/O e eficiência.
- `overview_time.png`: CPU/memória do sistema e do processo ao longo do tempo.

### 5. Validação dos Resultados
```bash
python3 tools/validate_results.py src/*/data/results
```
O validador confere se cada experimento novo tem `run_id`, se ele é único e se
existe um `sys_*.csv` com o mesmo `run_id`. CSVs antigos sem `run_id` são
tratados como *legacy* e não quebram a validação.

## Metodologia dos Experimentos

As convenções para comparar **1 × N workers**, **uniform × mixed** e
**repetições** estão em [`docs/metodologia/README.md`](docs/metodologia/README.md).
A planilha de acompanhamento (ainda sem dados novos) está em
[`docs/metodologia/matriz.csv`](docs/metodologia/matriz.csv).

O gerador de gráficos aceita filtros por metadados:

```bash
# listar run_ids e configurações disponíveis
python plots/generate_plots.py --results-dir data/results --list-runs

# ignorar CSVs legacy e comparar uma configuração por diretório
python plots/generate_plots.py --exclude-legacy --workers 1 --out-dir plots/output/w1
python plots/generate_plots.py --exclude-legacy --workers 8 --out-dir plots/output/w8

# comparar GET puro com GET/POST
python plots/generate_plots.py --exclude-legacy --request-mix uniform --out-dir plots/output/uniform
python plots/generate_plots.py --exclude-legacy --request-mix mixed   --out-dir plots/output/mixed
```

Os PNGs versionados continuam sendo medições *legacy*; eles serão regenerados
quando houver execuções novas.

## Deploy em Nuvem (OpenStack/LSD)

O roteiro completo, com comandos manuais e prints para o relatório, está em
[`docs/cloud/README.md`](docs/cloud/README.md). A arquitetura recomendada usa
**uma VM por grupo**, as três aplicações simultâneas e nginx na frente:

```text
LB poi-atividades
  TCP 22  -> VM:22 (SSH)
  HTTP 80 -> VM:80 (nginx)
               /cpu/    -> 127.0.0.1:8000
               /memory/ -> 127.0.0.1:8001
               /io/     -> 127.0.0.1:8002
               /health  -> 200 OK

VM: volume OpenStack de 1 GB montado em /mnt/poi-data
    logs/, io/, results/
```

Arquivos de apoio:

- `docs/cloud/nginx-poi.conf` — reverse proxy por path;
- `docs/cloud/systemd/poi-cpu.service`, `poi-memory.service`, `poi-io.service`;
- `docs/cloud/logrotate-poi.conf` — rotação dos logs no volume.

As apps escutam apenas em `127.0.0.1`; o LB fala com o nginx na porta 80. O
`run_vm_experiments.sh` aceita `SSH_HOST`/`SSH_PORT`, `TARGET_URL`, `SERVICE`,
`REMOTE_APP_DIR` e `REMOTE_RESULTS_DIR` para operar atrás do LB.

## Conteinerização e Deploy com Docker Compose (Atividade 3)

As três aplicações possuem imagens Docker dedicadas publicadas no Docker Hub e orquestradas via [`docker-compose.yml`](docker-compose.yml) na raiz do repositório:

| Aplicação | Dockerfile | Imagem no Docker Hub | Porta na VM (loopback) |
|---|---|---|---|
| CPU-bound | [`src/cpu-bound/app/Dockerfile`](src/cpu-bound/app/Dockerfile) | `rafaellsb/poi-cpu-bound:latest` | `127.0.0.1:8000` |
| Memory-bound | [`src/memory-bound/app/Dockerfile`](src/memory-bound/app/Dockerfile) | `rafaellsb/poi-memory-bound:latest` | `127.0.0.1:8001` |
| IO-bound | [`src/io-bound/app/Dockerfile`](src/io-bound/app/Dockerfile) | `rafaellsb/poi-io-bound:latest` | `127.0.0.1:8002` |

### Build e Push para o Docker Hub
```bash
docker build -t rafaellsb/poi-cpu-bound:latest ./src/cpu-bound/app
docker build -t rafaellsb/poi-memory-bound:latest ./src/memory-bound/app
docker build -t rafaellsb/poi-io-bound:latest ./src/io-bound/app

docker push rafaellsb/poi-cpu-bound:latest
docker push rafaellsb/poi-memory-bound:latest
docker push rafaellsb/poi-io-bound:latest
```

### Execução na VM da Cloud do LSD com Docker Compose
```bash
docker compose -f /opt/poi-docker/docker-compose.yml up -d
docker compose -f /opt/poi-docker/docker-compose.yml ps
```

## Orquestração com Kubernetes e Minikube (Atividade 5)

O roteiro completo de provisionamento na nuvem OpenStack/LSD, instalação do Minikube, deploy das três aplicações e exposição via Load Balancer está em [`docs/kubernetes/README.md`](docs/kubernetes/README.md).

| Aplicação | Workload | Manifesto de configuração | Manifesto de exposição | NodePort | Imagem no Docker Hub |
|---|---|---|---|---|---|
| CPU-bound | `Deployment` (2 réplicas) | [`k8s/cpu-bound/deployment.yaml`](k8s/cpu-bound/deployment.yaml) | [`k8s/cpu-bound/service.yaml`](k8s/cpu-bound/service.yaml) | `30080` | `rafaellsb/poi-cpu-bound:latest` |
| Memory-bound | `Deployment` (2 réplicas) | [`k8s/memory-bound/deployment.yaml`](k8s/memory-bound/deployment.yaml) | [`k8s/memory-bound/service.yaml`](k8s/memory-bound/service.yaml) | `30081` | `rafaellsb/poi-memory-bound:latest` |
| IO-bound | `StatefulSet` (1 réplica + PVC 1Gi) | [`k8s/io-bound/statefulset.yaml`](k8s/io-bound/statefulset.yaml) | [`k8s/io-bound/service.yaml`](k8s/io-bound/service.yaml) | `30082` | `rafaellsb/poi-io-bound:latest` |

### Resumo dos scripts auxiliares em `k8s/`
- [`k8s/scripts/install-minikube.sh`](k8s/scripts/install-minikube.sh) — instala Docker, `kubectl` e Minikube na VM Ubuntu (22.04/24.04).
- [`k8s/scripts/configure-nginx-proxy.sh`](k8s/scripts/configure-nginx-proxy.sh) — configura o Nginx da VM apontando `/cpu/`, `/memory/` e `/io/` para os NodePorts do Minikube.
- [`k8s/scripts/verify-k8s.sh`](k8s/scripts/verify-k8s.sh) — valida pods/serviços no namespace `poi`, NodePorts, Nginx local e Load Balancer externo.

### Provisionamento Automático com HPA e VPA (Atividade 5 — Parte 2)
O roteiro completo de instalação do **Metrics Server** e do **Vertical Pod Autoscaler (VPA)**, definição das políticas e execução comparativa de experimentos está em [`docs/kubernetes/AUTOSCALING.md`](docs/kubernetes/AUTOSCALING.md) (template de relatório em [`docs/kubernetes/REPORT_AUTOSCALING.md`](docs/kubernetes/REPORT_AUTOSCALING.md)).

- **Políticas HPA (2 por aplicação):** `k8s/{cpu,memory,io}-bound/hpa-{conservative,aggressive}.yaml`
- **Políticas VPA (2 por aplicação):** `k8s/{cpu,memory,io}-bound/vpa-{conservative,elastic}.yaml`
- **Instalação e validação:** [`k8s/scripts/install-autoscaling.sh`](k8s/scripts/install-autoscaling.sh) e [`k8s/scripts/verify-autoscaling.sh`](k8s/scripts/verify-autoscaling.sh)
- **Execução, coleta e gráficos:** [`k8s/scripts/run_k8s_experiments.sh`](k8s/scripts/run_k8s_experiments.sh), [`k8s/metrics/k8s_monitor.py`](k8s/metrics/k8s_monitor.py), [`k8s/k6/load_autoscaling_ramp.js`](k8s/k6/load_autoscaling_ramp.js) e [`k8s/plots/generate_k8s_plots.py`](k8s/plots/generate_k8s_plots.py)

## Resultados

- Resultados brutos: `src/*/data/results/` (CSVs do k6 e `sys_vm_*` da VM).
- Gráficos comparativos: `src/*/plots/output/`.
- Relatório: [Relatório](docs/relatorio-link.txt) com base nos resultados obtidos.