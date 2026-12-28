from truenas_pymetrics.exporters.graphite import GRAPHITE, GraphiteConfig
from truenas_pymetrics.exporters.spec import INTERVALS, Exporter, ExporterConfig, ExporterSpec, Rows

__all__ = (
    "EXPORTERS",
    "INTERVALS",
    "Exporter",
    "ExporterConfig",
    "ExporterSpec",
    "GraphiteConfig",
    "Rows",
    "create_exporter",
)

EXPORTERS = (GRAPHITE,)


def create_exporter(config: ExporterConfig) -> Exporter:
    return next(spec for spec in EXPORTERS if spec.config is type(config)).create(config)
