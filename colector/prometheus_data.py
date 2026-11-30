"""Expansion del catalogo metrics.yaml por cluster y workload.

Procedencia inmediata: reutilizado sin cambios funcionales desde
p1-controller-hybrid/colector/prometheus_data.py. Ese fichero conserva seis funciones de
p0-controller-auto/prometheus_data.py (commit f82abb9). Se omitieron las funciones de consulta:
el colector realiza sus propias consultas en collect_xk.py.
"""

from typing import Any


def get_enabled_workloads(config: dict) -> dict:
    workloads = config.get("workloads", {})

    return {
        workload_id: workload_def
        for workload_id, workload_def in workloads.items()
        if workload_def.get("enabled", True)
    }


def get_enabled_clusters(config: dict) -> dict:
    clusters = config.get("clusters", {})

    return {
        cluster_id: cluster_def
        for cluster_id, cluster_def in clusters.items()
        if cluster_def.get("enabled", True)
    }


def get_cluster_regex(config: dict) -> str:
    enabled_clusters = get_enabled_clusters(config)
    labels = []

    for cluster_id, cluster_def in enabled_clusters.items():
        labels.append(str(cluster_def.get("prometheus_cluster_label", cluster_id)))

    if not labels:
        return ".*"

    return "|".join(labels)


def render_template(value: Any, context: dict) -> Any:
    """
    Render mínimo de templates para YAML.

    Soporta:
      {{ workload_id }}
      {{ workload.<field> }}
      {{ cluster_id }}
      {{ cluster.<field> }}
      {{ clusters.regex }}
      {{ observability.<field> }}

    No pretende ser Jinja completo; es deliberadamente simple y explícito.
    """

    if not isinstance(value, str):
        return value

    rendered = value

    scalar_values = {
        "workload_id": context.get("workload_id"),
        "cluster_id": context.get("cluster_id"),
        "clusters.regex": context.get("clusters_regex"),
    }

    for key, item_value in scalar_values.items():
        if item_value is not None:
            rendered = rendered.replace("{{ " + key + " }}", str(item_value))

    for object_name in ["workload", "cluster", "observability"]:
        object_value = context.get(object_name, {}) or {}
        for key, item_value in object_value.items():
            rendered = rendered.replace(
                "{{ " + object_name + "." + key + " }}",
                str(item_value),
            )

    return rendered


def render_metric_def(metric_def: dict, context: dict) -> dict:
    rendered = {}

    for key, value in metric_def.items():
        rendered[key] = render_template(value, context)

    return rendered


def expand_metrics_catalog(config: dict, metrics_catalog: dict) -> dict:
    """
    Expande metrics.yaml genérico.

    Soporta tres bloques:
      global_metrics:
        cloudprober_up: ...

      workload_metric_templates:
        success_rate: ...

      cluster_metric_templates:
        cpu_percent: ...

    Resultado:
      metrics:
        cloudprober_up
        client_success_rate
        target_success_rate
        edge_cpu_percent
        fog_cpu_percent
        cloud_cpu_percent

    También mantiene compatibilidad con el formato antiguo:
      metrics:
        client_success_rate: ...
    """

    if "metrics" in metrics_catalog:
        return metrics_catalog["metrics"]

    expanded_metrics = {}
    enabled_workloads = get_enabled_workloads(config)
    enabled_clusters = get_enabled_clusters(config)
    global_context = {
        "clusters_regex": get_cluster_regex(config),
        "observability": config.get("observability", {}),
    }

    for metric_name, metric_def in metrics_catalog.get("global_metrics", {}).items():
        expanded_metrics[metric_name] = render_metric_def(metric_def, global_context)

    cluster_templates = metrics_catalog.get("cluster_metric_templates", {})

    for cluster_id, cluster_def in enabled_clusters.items():
        context = {
            "cluster_id": cluster_id,
            "cluster": cluster_def,
            "clusters_regex": get_cluster_regex(config),
            "observability": config.get("observability", {}),
        }

        for template_name, template_def in cluster_templates.items():
            metric_name = f"{cluster_id}_{template_name}"
            expanded_metrics[metric_name] = render_metric_def(template_def, context)
            expanded_metrics[metric_name]["cluster_id"] = cluster_id
            expanded_metrics[metric_name]["template_name"] = template_name
            expanded_metrics[metric_name]["template_scope"] = "cluster"

    workload_templates = metrics_catalog.get("workload_metric_templates", {})

    for workload_id, workload_def in enabled_workloads.items():
        context = {
            "workload_id": workload_id,
            "workload": workload_def,
            "clusters_regex": get_cluster_regex(config),
            "observability": config.get("observability", {}),
        }

        for template_name, template_def in workload_templates.items():
            metric_name = f"{workload_id}_{template_name}"
            expanded_metrics[metric_name] = render_metric_def(template_def, context)
            expanded_metrics[metric_name]["workload_id"] = workload_id
            expanded_metrics[metric_name]["template_name"] = template_name
            expanded_metrics[metric_name]["template_scope"] = "workload"

    return expanded_metrics
