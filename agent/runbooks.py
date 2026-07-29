"""Runbook allowlist: load it, expose it to the LLM, and resolve a chosen id.

The catalog is the agent's entire action space. Selection is by id only.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

import yaml

_DEFAULT_PATH = os.getenv(
    "AEGIS_RUNBOOKS",
    os.path.join(os.path.dirname(__file__), "..", "runbooks", "allowlist.yaml"),
)


@dataclass
class Runbook:
    id: str
    summary: str
    action: str
    risk: str
    reversible: bool
    params: dict
    applies_when: str = ""

    @property
    def requires_approval(self) -> bool:
        return self.risk == "high"


class RunbookCatalog:
    def __init__(self, runbooks: list[Runbook], defaults: dict):
        self._by_id = {r.id: r for r in runbooks}
        self.defaults = defaults

    @classmethod
    def load(cls, path: str = _DEFAULT_PATH) -> "RunbookCatalog":
        with open(path) as f:
            doc = yaml.safe_load(f)
        rbs = [
            Runbook(
                id=r["id"], summary=r["summary"], action=r["action"],
                risk=r.get("risk", "medium"), reversible=r.get("reversible", True),
                params=r.get("params", {}), applies_when=r.get("applies_when", ""),
            )
            for r in doc["runbooks"]
        ]
        return cls(rbs, doc.get("defaults", {}))

    def get(self, runbook_id: str) -> Optional[Runbook]:
        return self._by_id.get(runbook_id)

    def ids(self) -> list[str]:
        return list(self._by_id)

    def to_prompt(self) -> str:
        """Render the catalog for the LLM. Only ids listed here are selectable."""
        lines = []
        for r in self._by_id.values():
            lines.append(
                f"- id: {r.id}\n"
                f"  action: {r.action}  (risk: {r.risk}, reversible: {r.reversible})\n"
                f"  summary: {r.summary}\n"
                f"  use_when: {r.applies_when.strip()}"
            )
        return "\n".join(lines)
