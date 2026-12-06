/**
 * k6 — Teste de carga em rampa para avaliação de HPA e VPA no Kubernetes.
 *
 * Executa uma rampa contínua com degraus longos (padrão 60s por estágio)
 * suficiente para acionar Metrics Server (15s), HPA (reconciliação + scale-up/down)
 * e VPA (recomendação + evicção/recriação pelo vpa-updater).
 *
 * Parâmetros (via -e):
 *   BASE_URL        URL base do LB/Nginx (ex.: http://10.5.8.242:80)
 *   TARGET_URL      Sobrescreve a URL completa do endpoint (opcional)
 *   APP             cpu | memory | io (default: cpu)
 *   POLICY          Nome da política testada (baseline, hpa-conservative, ...)
 *   STAGE_DURATION  Duração de cada estágio da rampa (default: 60s)
 *   OUT_DIR         Diretório de saída do CSV de resumo (default: data/k8s_autoscaling)
 *
 * Parâmetros específicos por workload:
 *   CPU:    INTENSITY=1000 CHUNK_KIB=64
 *   MEMORY: SIZE_MIB=8 ITERATIONS=1 DWELL_MS=200
 *   IO:     SIZE_MB=8 ITERATIONS=1
 */

import http from 'k6/http';
import { check, sleep } from 'k6';

const BASE_URL = (__ENV.BASE_URL || 'http://127.0.0.1:80').replace(/\/+$/, '');
const APP = (__ENV.APP || 'cpu').toLowerCase();
const POLICY = __ENV.POLICY || 'baseline';
const STAGE_DURATION = __ENV.STAGE_DURATION || '60s';
const OUT_DIR = (__ENV.OUT_DIR || 'data/k8s_autoscaling').replace(/\/+$/, '');

const INTENSITY = parseInt(__ENV.INTENSITY || '1000', 10);
const CHUNK_KIB = parseInt(__ENV.CHUNK_KIB || '64', 10);
const SIZE_MIB = parseInt(__ENV.SIZE_MIB || '8', 10);
const SIZE_MB = parseInt(__ENV.SIZE_MB || '8', 10);
const ITERATIONS = parseInt(__ENV.ITERATIONS || '1', 10);
const DWELL_MS = parseInt(__ENV.DWELL_MS || '200', 10);

function buildWorkloadUrl() {
  if (__ENV.TARGET_URL) {
    return __ENV.TARGET_URL;
  }
  if (APP === 'cpu') {
    return `${BASE_URL}/cpu/process-image?intensity=${INTENSITY}&chunk_kib=${CHUNK_KIB}`;
  }
  if (APP === 'memory') {
    return `${BASE_URL}/memory/workload?size_mib=${SIZE_MIB}&iterations=${ITERATIONS}&dwell_ms=${DWELL_MS}`;
  }
  if (APP === 'io') {
    return `${BASE_URL}/io/process?size_mb=${SIZE_MB}&iterations=${ITERATIONS}`;
  }
  throw new Error(`APP inválido: '${APP}'. Use cpu, memory ou io.`);
}

const WORKLOAD_URL = buildWorkloadUrl();

export const options = {
  scenarios: {
    autoscaling_ramp: {
      executor: 'ramping-vus',
      startVUs: 1,
      stages: [
        { duration: STAGE_DURATION, target: 2 },   // Aquecimento / linha de base
        { duration: STAGE_DURATION, target: 8 },   // Demanda moderada (início de scale-up)
        { duration: STAGE_DURATION, target: 16 },  // Demanda alta (scale-up / recomendação VPA)
        { duration: STAGE_DURATION, target: 32 },  // Pico de saturação
        { duration: STAGE_DURATION, target: 4 },   // Desaceleração (avaliação de scale-down)
        { duration: '20s', target: 0 },            // Encerramento gracioso
      ],
      gracefulRampDown: '10s',
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.25'],
  },
};

export default function () {
  const res = http.get(WORKLOAD_URL, {
    timeout: '30s',
    headers: { Accept: 'application/json', 'Cache-Control': 'no-cache' },
  });

  check(res, {
    'status 200': (r) => r.status === 200,
    'json valid': (r) => {
      if (r.status !== 200) return false;
      try {
        const body = r.json();
        return body && (body.status === 'processed' || body.status === 'ok');
      } catch (_) {
        return false;
      }
    },
  });

  sleep(0.1);
}

export function handleSummary(data) {
  const ts = new Date().toISOString().replace(/[:.]/g, '-');
  const filename = `${OUT_DIR}/k6_summary_${APP}_${POLICY}_${ts}.csv`;
  const m = data.metrics || {};

  function getVal(metricName, key) {
    const obj = m[metricName];
    if (!obj || !obj.values || obj.values[key] === undefined) return 'NA';
    return String(obj.values[key]);
  }

  const rows = [
    ['metric', 'value'],
    ['timestamp_utc', new Date().toISOString()],
    ['app', APP],
    ['policy', POLICY],
    ['stage_duration', STAGE_DURATION],
    ['workload_url', WORKLOAD_URL],
    ['total_requests', getVal('http_reqs', 'count')],
    ['http_reqs_per_second', getVal('http_reqs', 'rate')],
    ['vus_max', getVal('vus_max', 'max')],
    ['http_req_duration_avg_ms', getVal('http_req_duration', 'avg')],
    ['http_req_duration_p50_ms', getVal('http_req_duration', 'med')],
    ['http_req_duration_p90_ms', getVal('http_req_duration', 'p(90)')],
    ['http_req_duration_p95_ms', getVal('http_req_duration', 'p(95)')],
    ['http_req_duration_max_ms', getVal('http_req_duration', 'max')],
    ['http_req_failed_rate', getVal('http_req_failed', 'rate')],
    ['checks_pass_rate', getVal('checks', 'rate')],
  ];

  const csvContent = rows.map((r) => `${r[0]},${r[1]}`).join('\n') + '\n';
  return {
    [filename]: csvContent,
    stdout:
      `\n=== Resumo k6 (${APP} | ${POLICY}) ===\n` +
      `  Requests: ${getVal('http_reqs', 'count')} | RPS: ${getVal('http_reqs', 'rate')}\n` +
      `  Latência avg/p95 (ms): ${getVal('http_req_duration', 'avg')} / ${getVal('http_req_duration', 'p(95)')}\n` +
      `  Falhas: ${getVal('http_req_failed', 'rate')} | CSV: ${filename}\n`,
  };
}
