#!/usr/bin/env python3
"""
generate_k8s_plots.py — Gera gráficos comparativos de HPA vs VPA no Kubernetes.

Lê os CSVs gerados por `k8s/scripts/run_k8s_experiments.sh`:
  - k6_summary_<app>_<policy>_*.csv
  - k8s_metrics_<app>_<policy>.csv

Gera, por aplicação (`cpu`, `memory`, `io`):
  1. latency_comparison.png        — Latência média e p95 por política
  2. rps_and_errors_comparison.png — Vazão (RPS) e taxa de erro (%) por política
  3. hpa_replicas_over_time.png    — Evolução de réplicas e uso de recursos (Baseline vs HPA)
  4. vpa_resources_over_time.png   — Requests/recomendações VPA e evicções ao longo do tempo
  5. hpa_vs_vpa_summary.png        — Painel comparativo 2×2 (HPA vs VPA)
E um arquivo consolidado `summary_table.csv` na pasta de saída.
"""

import argparse
import csv
import glob
import os
import re
from typing import Any, Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

POLICY_ORDER = [
    "baseline",
    "hpa-conservative",
    "hpa-aggressive",
    "vpa-conservative",
    "vpa-elastic",
]

POLICY_LABELS = {
    "baseline": "Baseline",
    "hpa-conservative": "HPA Conserv.",
    "hpa-aggressive": "HPA Agress.",
    "vpa-conservative": "VPA Conserv.",
    "vpa-elastic": "VPA Elástico",
}

POLICY_COLORS = {
    "baseline": "#64748b",
    "hpa-conservative": "#2563eb",
    "hpa-aggressive": "#0ea5e9",
    "vpa-conservative": "#d97706",
    "vpa-elastic": "#dc2626",
}


def float_or_none(val: Any) -> Optional[float]:
    if val is None:
        return None
    s = str(val).strip()
    if s in ("", "NA", "nan", "None"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def resolve_default_dirs() -> tuple[str, str]:
    candidates = sorted(
        glob.glob("data/k8s_autoscaling_*"),
        key=lambda p: int(re.search(r"(\d+)$", p).group(1)) if re.search(r"(\d+)$", p) else 0,
    )
    if candidates:
        latest = candidates[-1]
        idx = re.search(r"(\d+)$", latest).group(1)
        return latest, f"plots/k8s_autoscaling_{idx}"
    return "data/k8s_autoscaling_1", "plots/k8s_autoscaling_1"


def load_k6_summary(path: str) -> dict[str, str]:
    data: dict[str, str] = {}
    with open(path, "r", encoding="utf-8") as fp:
        reader = csv.reader(fp)
        next(reader, None)
        for row in reader:
            if len(row) >= 2:
                data[row[0].strip()] = row[1].strip()
    return data


def discover_runs(results_dir: str) -> dict[str, dict[str, dict[str, Any]]]:
    """Retorna estrutura runs[app][policy] = {'k6': dict, 'k8s': DataFrame}."""
    runs: dict[str, dict[str, dict[str, Any]]] = {}

    for k6_path in sorted(glob.glob(os.path.join(results_dir, "**", "k6_summary_*.csv"), recursive=True)):
        summary = load_k6_summary(k6_path)
        app = summary.get("app")
        policy = summary.get("policy")
        if not app or not policy:
            continue
        runs.setdefault(app, {}).setdefault(policy, {})["k6"] = summary

    for k8s_path in sorted(glob.glob(os.path.join(results_dir, "**", "k8s_metrics_*.csv"), recursive=True)):
        try:
            df = pd.read_csv(k8s_path)
        except Exception:
            continue
        if df.empty:
            continue
        app_raw = str(df["app"].iloc[0]) if "app" in df.columns else ""
        app = app_raw.replace("poi-", "").strip() or os.path.basename(os.path.dirname(os.path.dirname(k8s_path)))
        policy = str(df["policy"].iloc[0]) if "policy" in df.columns else os.path.basename(os.path.dirname(k8s_path))
        runs.setdefault(app, {}).setdefault(policy, {})["k8s"] = df

    return runs


def ordered_policies(policies: list[str]) -> list[str]:
    known = [p for p in POLICY_ORDER if p in policies]
    extra = sorted([p for p in policies if p not in POLICY_ORDER])
    return known + extra


def plot_latency_comparison(app: str, app_runs: dict[str, dict[str, Any]], out_dir: str) -> None:
    policies = [p for p in ordered_policies(list(app_runs.keys())) if "k6" in app_runs[p]]
    if not policies:
        return

    avgs = [float_or_none(app_runs[p]["k6"].get("http_req_duration_avg_ms")) or 0.0 for p in policies]
    p95s = [float_or_none(app_runs[p]["k6"].get("http_req_duration_p95_ms")) or 0.0 for p in policies]
    labels = [POLICY_LABELS.get(p, p) for p in policies]

    x = range(len(policies))
    width = 0.36
    fig, ax = plt.subplots(figsize=(9, 5))
    b1 = ax.bar([i - width / 2 for i in x], avgs, width=width, label="Latência Média (ms)", color="#2563eb")
    b2 = ax.bar([i + width / 2 for i in x], p95s, width=width, label="Latência p95 (ms)", color="#f59e0b")

    ax.bar_label(b1, fmt="%.0f", padding=3, fontsize=8)
    ax.bar_label(b2, fmt="%.0f", padding=3, fontsize=8)
    ax.set_xticks(list(x))
    ax.set_xticklabels(labels)
    ax.set_ylabel("Latência HTTP (ms)")
    ax.set_title(f"{app.upper()}-bound — Comparação de Latência (Baseline vs HPA vs VPA)")
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    ax.legend()
    fig.tight_layout()
    out = os.path.join(out_dir, "latency_comparison.png")
    fig.savefig(out, dpi=150)
    plt.close(fig)
    print(f"[plots] -> {out}")


def plot_rps_and_errors(app: str, app_runs: dict[str, dict[str, Any]], out_dir: str) -> None:
    policies = [p for p in ordered_policies(list(app_runs.keys())) if "k6" in app_runs[p]]
    if not policies:
        return

    rps = [float_or_none(app_runs[p]["k6"].get("http_reqs_per_second")) or 0.0 for p in policies]
    errs = [(float_or_none(app_runs[p]["k6"].get("http_req_failed_rate")) or 0.0) * 100.0 for p in policies]
    labels = [POLICY_LABELS.get(p, p) for p in policies]
    colors = [POLICY_COLORS.get(p, "#475569") for p in policies]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 4.8))
    b1 = ax1.bar(labels, rps, color=colors)
    ax1.bar_label(b1, fmt="%.1f", padding=3, fontsize=8)
    ax1.set_ylabel("Vazão (req/s)")
    ax1.set_title(f"{app.upper()}-bound — Vazão Média (RPS)")
    ax1.tick_params(axis="x", rotation=18)
    ax1.grid(axis="y", linestyle="--", alpha=0.4)

    b2 = ax2.bar(labels, errs, color=colors)
    ax2.bar_label(b2, fmt="%.2f%%", padding=3, fontsize=8)
    ax2.set_ylabel("Taxa de Falha (%)")
    ax2.set_title(f"{app.upper()}-bound — Taxa de Erros HTTP")
    ax2.tick_params(axis="x", rotation=18)
    ax2.grid(axis="y", linestyle="--", alpha=0.4)

    fig.tight_layout()
    out = os.path.join(out_dir, "rps_and_errors_comparison.png")
    fig.savefig(out, dpi=150)
    plt.close(fig)
    print(f"[plots] -> {out}")


def plot_hpa_over_time(app: str, app_runs: dict[str, dict[str, Any]], out_dir: str) -> None:
    targets = [p for p in ["baseline", "hpa-conservative", "hpa-aggressive"] if p in app_runs and "k8s" in app_runs[p]]
    if not targets:
        return

    fig, (ax1, ax2, ax3) = plt.subplots(3, 1, figsize=(10, 9), sharex=True)
    for p in targets:
        df = app_runs[p]["k8s"]
        t = df["elapsed_s"]
        color = POLICY_COLORS.get(p, "#334155")
        label = POLICY_LABELS.get(p, p)
        ax1.step(t, df["pods_ready"], where="post", label=label, color=color, linewidth=2)
        if "cpu_usage_m" in df.columns:
            ax2.plot(t, df["cpu_usage_m"], label=label, color=color, linewidth=1.8)
        if "mem_usage_mib" in df.columns:
            ax3.plot(t, df["mem_usage_mib"], label=label, color=color, linewidth=1.8)

    ax1.set_ylabel("Réplicas Ready")
    ax1.set_title(f"{app.upper()}-bound — Escalonamento Horizontal (HPA) ao Longo do Tempo")
    ax1.grid(True, linestyle="--", alpha=0.4)
    ax1.legend()

    ax2.set_ylabel("CPU Agregada (m)")
    ax2.grid(True, linestyle="--", alpha=0.4)
    ax2.legend()

    ax3.set_ylabel("Memória Agregada (MiB)")
    ax3.set_xlabel("Tempo decorrido (s)")
    ax3.grid(True, linestyle="--", alpha=0.4)
    ax3.legend()

    fig.tight_layout()
    out = os.path.join(out_dir, "hpa_replicas_over_time.png")
    fig.savefig(out, dpi=150)
    plt.close(fig)
    print(f"[plots] -> {out}")


def plot_vpa_over_time(app: str, app_runs: dict[str, dict[str, Any]], out_dir: str) -> None:
    targets = [p for p in ["baseline", "vpa-conservative", "vpa-elastic"] if p in app_runs and "k8s" in app_runs[p]]
    if not targets:
        return

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 7.5), sharex=True)
    for p in targets:
        df = app_runs[p]["k8s"]
        t = df["elapsed_s"]
        color = POLICY_COLORS.get(p, "#334155")
        label = POLICY_LABELS.get(p, p)

        if "cpu_request_per_pod_m" in df.columns:
            ax1.step(t, df["cpu_request_per_pod_m"], where="post", label=f"{label} (req)", color=color, linewidth=2)
        if "vpa_target_cpu_m" in df.columns and df["vpa_target_cpu_m"].notna().any():
            ax1.plot(t, df["vpa_target_cpu_m"], linestyle="--", alpha=0.75, label=f"{label} (target)", color=color)

        if "mem_request_per_pod_mib" in df.columns:
            ax2.step(t, df["mem_request_per_pod_mib"], where="post", label=f"{label} (req)", color=color, linewidth=2)
        if "vpa_target_mem_mib" in df.columns and df["vpa_target_mem_mib"].notna().any():
            ax2.plot(t, df["vpa_target_mem_mib"], linestyle="--", alpha=0.75, label=f"{label} (target)", color=color)

        if "pod_uid_changes" in df.columns:
            evictions = df[df["pod_uid_changes"] > 0]
            for ev_t in evictions["elapsed_s"]:
                ax1.axvline(ev_t, color=color, linestyle=":", alpha=0.55)
                ax2.axvline(ev_t, color=color, linestyle=":", alpha=0.55)

    ax1.set_ylabel("CPU por Pod (m)")
    ax1.set_title(f"{app.upper()}-bound — Escalonamento Vertical (VPA): Requests, Targets e Evicções (linhas pontilhadas)")
    ax1.grid(True, linestyle="--", alpha=0.4)
    ax1.legend(ncol=2, fontsize=8)

    ax2.set_ylabel("Memória por Pod (MiB)")
    ax2.set_xlabel("Tempo decorrido (s)")
    ax2.grid(True, linestyle="--", alpha=0.4)
    ax2.legend(ncol=2, fontsize=8)

    fig.tight_layout()
    out = os.path.join(out_dir, "vpa_resources_over_time.png")
    fig.savefig(out, dpi=150)
    plt.close(fig)
    print(f"[plots] -> {out}")


def build_summary_rows(runs: dict[str, dict[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    rows = []
    for app, app_runs in sorted(runs.items()):
        for policy in ordered_policies(list(app_runs.keys())):
            entry = app_runs[policy]
            k6 = entry.get("k6", {})
            df = entry.get("k8s")
            row = {
                "app": app,
                "policy": policy,
                "total_requests": float_or_none(k6.get("total_requests")),
                "rps": float_or_none(k6.get("http_reqs_per_second")),
                "latency_avg_ms": float_or_none(k6.get("http_req_duration_avg_ms")),
                "latency_p95_ms": float_or_none(k6.get("http_req_duration_p95_ms")),
                "error_rate_pct": (float_or_none(k6.get("http_req_failed_rate")) or 0.0) * 100.0 if k6 else None,
                "max_replicas": int(df["pods_ready"].max()) if df is not None and "pods_ready" in df else None,
                "evictions": int(df["pod_uid_changes"].sum()) if df is not None and "pod_uid_changes" in df else None,
                "peak_cpu_m": round(float(df["cpu_usage_m"].max()), 1) if df is not None and df["cpu_usage_m"].notna().any() else None,
                "peak_mem_mib": round(float(df["mem_usage_mib"].max()), 1) if df is not None and df["mem_usage_mib"].notna().any() else None,
            }
            rows.append(row)
    return rows


def main():
    default_res, default_out = resolve_default_dirs()
    p = argparse.ArgumentParser(description="Gera gráficos comparativos dos experimentos HPA e VPA.")
    p.add_argument("--results-dir", default=default_res, help=f"Diretório com CSVs (default: {default_res}).")
    p.add_argument("--out-dir", default=default_out, help=f"Diretório de saída dos gráficos (default: {default_out}).")
    args = p.parse_args()

    runs = discover_runs(args.results_dir)
    if not runs:
        print(f"[plots] Nenhum resultado encontrado em '{args.results_dir}'.")
        return

    os.makedirs(args.out_dir, exist_ok=True)
    for app, app_runs in sorted(runs.items()):
        app_out = os.path.join(args.out_dir, app)
        os.makedirs(app_out, exist_ok=True)
        plot_latency_comparison(app, app_runs, app_out)
        plot_rps_and_errors(app, app_runs, app_out)
        plot_hpa_over_time(app, app_runs, app_out)
        plot_vpa_over_time(app, app_runs, app_out)

    summary_rows = build_summary_rows(runs)
    if summary_rows:
        summary_csv = os.path.join(args.out_dir, "summary_table.csv")
        pd.DataFrame(summary_rows).to_csv(summary_csv, index=False)
        print(f"[plots] Tabela consolidada salva em -> {summary_csv}")


if __name__ == "__main__":
    main()
