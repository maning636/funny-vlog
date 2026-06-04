"""
ToolRegistryService - wraps OpenMontage engine tool registry.

v0.2.0-alpha: Since the engine is not yet integrated, this service
reads tool metadata from pipeline_defs/tool_registry.yaml and
combines it with tool_configs DB records to produce health/status views.

Production: Replace YAML fallback with actual engine ToolRegistry import.
"""

import yaml
from pathlib import Path
from typing import Dict, Any, List, Optional
from dataclasses import dataclass


@dataclass
class ToolInfo:
    name: str
    capability: str
    status: str  # healthy / degraded / unhealthy
    quality_score: float  # 0-100
    historical_success_rate: float  # 0.0-1.0
    latency_p50_seconds: float
    quota_remaining: Optional[int] = None
    is_active: bool = True


class ToolRegistryService:
    """Service for querying tool registry status and recommendations."""

    def __init__(self, project_root: Optional[Path] = None):
        self._cache: Dict[str, Any] = {}
        if project_root is None:
            # Resolve relative to studio-api parent
            api_dir = Path(__file__).resolve().parent.parent.parent
            project_root = api_dir.parent
        self.registry_file = project_root / "pipeline_defs" / "tool_registry.yaml"
        self._load_registry()

    def _load_registry(self) -> None:
        if self.registry_file.exists():
            with open(self.registry_file, "r", encoding="utf-8") as f:
                self._cache = yaml.safe_load(f) or {}
        else:
            self._cache = {"tools": []}

    def list_tools(self, capability: Optional[str] = None) -> List[ToolInfo]:
        """List all tools, optionally filtered by capability."""
        tools = self._cache.get("tools", [])
        result = []
        for t in tools:
            if capability and t.get("capability") != capability:
                continue
            result.append(
                ToolInfo(
                    name=t["name"],
                    capability=t.get("capability", "unknown"),
                    status=t.get("status", "healthy"),
                    quality_score=t.get("quality_score", 0.0),
                    historical_success_rate=t.get("historical_success_rate", 0.0),
                    latency_p50_seconds=t.get("latency_p50_seconds", 0.0),
                    quota_remaining=t.get("quota_remaining"),
                    is_active=t.get("is_active", True),
                )
            )
        return result

    def get_tool(self, name: str) -> Optional[ToolInfo]:
        """Get a single tool by name."""
        for t in self.list_tools():
            if t.name == name:
                return t
        return None

    def get_status_summary(self) -> Dict[str, Any]:
        """Return aggregate tool health status."""
        tools = self.list_tools()
        total = len(tools)
        healthy = sum(1 for t in tools if t.status == "healthy")
        degraded = sum(1 for t in tools if t.status == "degraded")
        unhealthy = sum(1 for t in tools if t.status == "unhealthy")
        inactive = sum(1 for t in tools if not t.is_active)
        return {
            "total": total,
            "healthy": healthy,
            "degraded": degraded,
            "unhealthy": unhealthy,
            "inactive": inactive,
        }

    def get_recommendations(self, capability: Optional[str] = None) -> List[Dict[str, Any]]:
        """Get tool recommendations sorted by quality_score descending."""
        tools = self.list_tools(capability=capability)
        tools.sort(key=lambda t: t.quality_score, reverse=True)
        return [
            {
                "tool_name": t.name,
                "capability": t.capability,
                "status": t.status,
                "quality_score": t.quality_score,
                "historical_success_rate": t.historical_success_rate,
                "latency_p50_seconds": t.latency_p50_seconds,
                "quota_remaining": t.quota_remaining,
                "is_active": t.is_active,
            }
            for t in tools
        ]

    def get_capabilities(self) -> List[str]:
        """List all unique capabilities."""
        tools = self.list_tools()
        caps = {t.capability for t in tools}
        return sorted(caps)
