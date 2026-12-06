#!/usr/bin/env python3
"""
k8s_monitor.py — Coletor contínuo de métricas Kubernetes para experimentos HPA/VPA.

Coleta periodicamente via `kubectl`:
  - Uso real de CPU (millicores) e Memória (MiB) dos pods (`kubectl top pods`)
  - Contagem de pods totais/prontos, reinícios e trocas de UID (evicções do VPA)
  - Requests e limits atuais de CPU e Memória aplicados aos containers
  - Estado do HPA (`currentReplicas`, `desiredReplicas`, utilização de CPU/Memória)
  - Recomendações do VPA (`target`, `lowerBound`, `upperBound`)

Funciona localmente na VM do Minikube ou remotamente a partir do host usando
`--ssh-prefix "ssh -i ~/.ssh/chave -p 2222 ubuntu@<LB_VIP>"`.
"""

import argparse
import csv
import datetime
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from typing import Any, Optional

STOP_REQUESTED = False


def _handle_signal(signum, frame):
    global STOP_REQUESTED
    STOP_REQUESTED = True


def parse_cpu_to_millicores(val: Optional[str]) -> Optional[float]:
    """Converte quantidades Kubernetes de CPU (ex.: '250m', '1', '500000n') para millicores."""
    if not val:
        return None
    s = str(val).strip()
    if s.endswith("n"):
        return round(float(s[:-1]) / 1_000_000.0, 3)
    if s.endswith("u"):
        return round(float(s[:-1]) / 1_000.0, 3)
    if s.endswith("m"):
        return round(float(s[:-1]), 3)
    try:
        return round(float(s) * 1000.0, 3)
    except ValueError:
        return None


def parse_mem_to_mib(val: Optional[str]) -> Optional[float]:
    """Converte quantidades Kubernetes de memória (ex.: '256Mi', '1Gi', '512000Ki', '104857600') para MiB."""
    if not val:
        return None
    s = str(val).strip()
    m = re.match(r"^([0-9.]+)\s*([a-zA-Z]*)$", s)
    if not m:
        return None
    num = float(m.group(1))
    unit = m.group(2)
    factors = {
        "": 1.0 / (1024 ** 2),
        "Ki": 1.0 / 1024.0,
        "Mi": 1.0,
        "Gi": 1024.0,
        "Ti": 1024.0 ** 2,
        "k": 1000.0 / (1024 ** 2),
        "M": (1000.0 ** 2) / (1024 ** 2),
        "G": (1000.0 ** 3) / (1024 ** 2),
    }
    if unit not in factors:
        return None
    return round(num * factors[unit], 3)


def run_kubectl(args: list[str], ssh_prefix: Optional[str] = None, timeout: int = 15) -> tuple[int, str]:
    """Executa kubectl localmente ou via SSH."""
    if ssh_prefix:
        remote_cmd = "kubectl " + " ".join(shlex.quote(a) for a in args)
        cmd = shlex.split(ssh_prefix) + [remote_cmd]
    else:
        cmd = ["kubectl"] + args
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return res.returncode, res.stdout
    except Exception:
        return 1, ""


def collect_top_pods(namespace: str, app_label: str, ssh_prefix: Optional[str]) -> tuple[Optional[float], Optional[float]]:
    rc, out = run_kubectl(
        ["-n", namespace, "top", "pods", "-l", f"app={app_label}", "--no-headers"],
        ssh_prefix=ssh_prefix,
    )
    if rc != 0 or not out.strip():
        return None, None
    cpu_sum = 0.0
    mem_sum = 0.0
    count = 0
    for line in out.strip().splitlines():
        parts = line.split()
        if len(parts) >= 3:
            c = parse_cpu_to_millicores(parts[1])
            m = parse_mem_to_mib(parts[2])
            if c is not None:
                cpu_sum += c
            if m is not None:
                mem_sum += m
            count += 1
    if count == 0:
        return None, None
    return round(cpu_sum, 3), round(mem_sum, 3)


def collect_pods_info(
    namespace: str, app_label: str, ssh_prefix: Optional[str], seen_uids: set[str]
) -> dict[str, Any]:
    rc, out = run_kubectl(
        ["-n", namespace, "get", "pods", "-l", f"app={app_label}", "-o", "json"],
        ssh_prefix=ssh_prefix,
    )
    result: dict[str, Any] = {
        "pods_total": 0,
        "pods_ready": 0,
        "pod_restarts_total": 0,
        "pod_uid_changes": 0,
        "cpu_request_sum_m": None,
        "cpu_request_per_pod_m": None,
        "cpu_limit_per_pod_m": None,
        "mem_request_sum_mib": None,
        "mem_request_per_pod_mib": None,
        "mem_limit_per_pod_mib": None,
    }
    if rc != 0 or not out.strip():
        return result
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return result

    items = data.get("items", [])
    result["pods_total"] = len(items)

    ready_count = 0
    restarts = 0
    new_uids = 0
    cpu_reqs = []
    cpu_lims = []
    mem_reqs = []
    mem_lims = []

    for pod in items:
        uid = pod.get("metadata", {}).get("uid")
        if uid:
            if seen_uids and uid not in seen_uids:
                new_uids += 1
            seen_uids.add(uid)

        status = pod.get("status", {})
        for cond in status.get("conditions", []):
            if cond.get("type") == "Ready" and cond.get("status") == "True":
                ready_count += 1
                break
        for cs in status.get("containerStatuses", []):
            restarts += int(cs.get("restartCount", 0))

        for c in pod.get("spec", {}).get("containers", []):
            if c.get("name") == app_label or len(pod.get("spec", {}).get("containers", [])) == 1:
                res = c.get("resources", {})
                reqs = res.get("requests", {})
                lims = res.get("limits", {})
                cr = parse_cpu_to_millicores(reqs.get("cpu"))
                cl = parse_cpu_to_millicores(lims.get("cpu"))
                mr = parse_mem_to_mib(reqs.get("memory"))
                ml = parse_mem_to_mib(lims.get("memory"))
                if cr is not None:
                    cpu_reqs.append(cr)
                if cl is not None:
                    cpu_lims.append(cl)
                if mr is not None:
                    mem_reqs.append(mr)
                if ml is not None:
                    mem_lims.append(ml)

    result["pods_ready"] = ready_count
    result["pod_restarts_total"] = restarts
    result["pod_uid_changes"] = new_uids
    if cpu_reqs:
        result["cpu_request_sum_m"] = round(sum(cpu_reqs), 3)
        result["cpu_request_per_pod_m"] = round(sum(cpu_reqs) / len(cpu_reqs), 3)
    if cpu_lims:
        result["cpu_limit_per_pod_m"] = round(sum(cpu_lims) / len(cpu_lims), 3)
    if mem_reqs:
        result["mem_request_sum_mib"] = round(sum(mem_reqs), 3)
        result["mem_request_per_pod_mib"] = round(sum(mem_reqs) / len(mem_reqs), 3)
    if mem_lims:
        result["mem_limit_per_pod_mib"] = round(sum(mem_lims) / len(mem_lims), 3)
    return result


def collect_hpa_info(namespace: str, hpa_name: str, ssh_prefix: Optional[str]) -> dict[str, Any]:
    out_dict: dict[str, Any] = {
        "hpa_current_replicas": None,
        "hpa_desired_replicas": None,
        "hpa_cpu_util_pct": None,
        "hpa_mem_util_pct": None,
    }
    rc, out = run_kubectl(["-n", namespace, "get", "hpa", hpa_name, "-o", "json"], ssh_prefix=ssh_prefix)
    if rc != 0 or not out.strip():
        return out_dict
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return out_dict
    status = data.get("status", {})
    out_dict["hpa_current_replicas"] = status.get("currentReplicas")
    out_dict["hpa_desired_replicas"] = status.get("desiredReplicas")
    for metric in status.get("currentMetrics", []) or []:
        if metric.get("type") == "Resource":
            res = metric.get("resource", {})
            name = res.get("name")
            util = res.get("current", {}).get("averageUtilization")
            if name == "cpu":
                out_dict["hpa_cpu_util_pct"] = util
            elif name == "memory":
                out_dict["hpa_mem_util_pct"] = util
    return out_dict


def collect_vpa_info(namespace: str, vpa_name: str, container_name: str, ssh_prefix: Optional[str]) -> dict[str, Any]:
    out_dict: dict[str, Any] = {
        "vpa_target_cpu_m": None,
        "vpa_target_mem_mib": None,
        "vpa_lower_cpu_m": None,
        "vpa_upper_cpu_m": None,
        "vpa_lower_mem_mib": None,
        "vpa_upper_mem_mib": None,
    }
    rc, out = run_kubectl(["-n", namespace, "get", "vpa", vpa_name, "-o", "json"], ssh_prefix=ssh_prefix)
    if rc != 0 or not out.strip():
        return out_dict
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return out_dict
    recs = data.get("status", {}).get("recommendation", {}).get("containerRecommendations", []) or []
    for rec in recs:
        if rec.get("containerName") == container_name:
            target = rec.get("target", {})
            lower = rec.get("lowerBound", {})
            upper = rec.get("upperBound", {})
            out_dict["vpa_target_cpu_m"] = parse_cpu_to_millicores(target.get("cpu"))
            out_dict["vpa_target_mem_mib"] = parse_mem_to_mib(target.get("memory"))
            out_dict["vpa_lower_cpu_m"] = parse_cpu_to_millicores(lower.get("cpu"))
            out_dict["vpa_upper_cpu_m"] = parse_cpu_to_millicores(upper.get("cpu"))
            out_dict["vpa_lower_mem_mib"] = parse_mem_to_mib(lower.get("memory"))
            out_dict["vpa_upper_mem_mib"] = parse_mem_to_mib(upper.get("memory"))
            break
    return out_dict


FIELDNAMES = [
    "timestamp_utc",
    "elapsed_s",
    "app",
    "policy",
    "pods_total",
    "pods_ready",
    "pod_restarts_total",
    "pod_uid_changes",
    "cpu_usage_m",
    "mem_usage_mib",
    "cpu_request_sum_m",
    "cpu_request_per_pod_m",
    "cpu_limit_per_pod_m",
    "mem_request_sum_mib",
    "mem_request_per_pod_mib",
    "mem_limit_per_pod_mib",
    "hpa_current_replicas",
    "hpa_desired_replicas",
    "hpa_cpu_util_pct",
    "hpa_mem_util_pct",
    "vpa_target_cpu_m",
    "vpa_target_mem_mib",
    "vpa_lower_cpu_m",
    "vpa_upper_cpu_m",
    "vpa_lower_mem_mib",
    "vpa_upper_mem_mib",
]


def parse_args():
    p = argparse.ArgumentParser(description="Coletor de métricas Kubernetes (pods, HPA, VPA).")
    p.add_argument("--namespace", default="poi", help="Namespace Kubernetes (default: poi).")
    p.add_argument("--app", required=True, help="Label/nome da aplicação (ex.: poi-cpu, poi-memory, poi-io).")
    p.add_argument("--policy", default="baseline", help="Nome da política sendo avaliada.")
    p.add_argument("--interval", type=float, default=5.0, help="Intervalo de amostragem em segundos (default: 5).")
    p.add_argument("--duration", type=float, default=0.0, help="Duração máxima em segundos (0 = até SIGINT/SIGTERM).")
    p.add_argument("--out-file", required=True, help="Caminho do arquivo CSV de saída.")
    p.add_argument(
        "--ssh-prefix",
        default=None,
        help="Prefixo SSH opcional para executar kubectl remotamente na VM (ex.: 'ssh -i ~/.ssh/key -p 2257 ubuntu@10.5.8.242').",
    )
    return p.parse_args()


def main():
    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)
    args = parse_args()

    out_dir = os.path.dirname(os.path.abspath(args.out_file))
    os.makedirs(out_dir, exist_ok=True)

    hpa_name = f"{args.app}-hpa"
    vpa_name = f"{args.app}-vpa"
    seen_uids: set[str] = set()

    t_start = time.monotonic()
    samples = 0

    with open(args.out_file, "w", newline="", encoding="utf-8") as fp:
        writer = csv.DictWriter(fp, fieldnames=FIELDNAMES)
        writer.writeheader()
        fp.flush()

        while not STOP_REQUESTED:
            loop_start = time.monotonic()
            elapsed = round(loop_start - t_start, 2)
            if args.duration > 0 and elapsed >= args.duration:
                break

            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
            cpu_m, mem_mib = collect_top_pods(args.namespace, args.app, args.ssh_prefix)
            pod_info = collect_pods_info(args.namespace, args.app, args.ssh_prefix, seen_uids)
            hpa_info = collect_hpa_info(args.namespace, hpa_name, args.ssh_prefix)
            vpa_info = collect_vpa_info(args.namespace, vpa_name, args.app, args.ssh_prefix)

            row = {
                "timestamp_utc": now_iso,
                "elapsed_s": elapsed,
                "app": args.app,
                "policy": args.policy,
                "cpu_usage_m": cpu_m,
                "mem_usage_mib": mem_mib,
                **pod_info,
                **hpa_info,
                **vpa_info,
            }
            writer.writerow(row)
            fp.flush()
            samples += 1

            sleep_for = args.interval - (time.monotonic() - loop_start)
            if sleep_for > 0:
                deadline = time.monotonic() + sleep_for
                while not STOP_REQUESTED and time.monotonic() < deadline:
                    time.sleep(min(0.25, deadline - time.monotonic()))

    print(f"[k8s_monitor] Coleta finalizada: {samples} amostras salvas em '{args.out_file}'.")


if __name__ == "__main__":
    main()
