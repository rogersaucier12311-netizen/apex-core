"""Research-plan generation for RRE v2.0.

A plan is a structured statement of intent: topic, scope, the 8 phases
in order, the vector and file coverage for the run, the source classes
to consult, and the output files the run will produce. A plan on its
own proves nothing — it is the checklist (checklist.py) that records
what actually happened.

Decisions made here (the corpus does not specify them — see README.md):

* Scope is free text recorded verbatim, plus explicit --vectors /
  --files narrowing. Default coverage is FULL: all 45 vectors and all
  46 files, because RRE is an exhaustive methodology by definition;
  narrowing is an explicit, recorded user choice, never a default.
* The corpus assigns no vectors/files to specific phases, so the plan
  carries ONE coverage set for the whole run instead of inventing a
  per-phase mapping.
* RRE version recorded on the plan is "2.0" (the version of the 8-phase
  structure). The corpus also attests RRE v2.7.0 as the active
  extraction-prompt version in Aug 2026 (Copilot export) — that is a
  different artefact (the prompt), not this phase structure, and it is
  flagged in the README rather than silently merged.
"""

import json
import re
from datetime import date

from rre.external import parse_external_spec
from rre.phases import (
    FILES_46,
    PHASES,
    SOURCE_CLASSES,
    VECTORS,
    parse_file_spec,
    parse_vector_spec,
)

RRE_VERSION = "2.0"


def slugify(topic):
    """Lowercase slug for default output filenames."""
    slug = re.sub(r"[^a-z0-9]+", "-", topic.strip().lower()).strip("-")
    return slug or "rre-run"


class Plan(object):
    """A research plan. JSON-serialisable; see to_dict / from_dict."""

    def __init__(self, topic, scope, vectors=None, files=None, sources=None,
                 external=None, outputs=None, created=None, rre_version=RRE_VERSION):
        if not topic or not str(topic).strip():
            raise ValueError("topic must be a non-empty string")
        if scope is None:
            scope = "full"
        if not str(scope).strip():
            raise ValueError("scope must be a non-empty string")
        self.topic = str(topic).strip()
        self.scope = str(scope).strip()
        self.rre_version = rre_version
        self.vectors = parse_vector_spec(vectors) if isinstance(vectors, str) else (
            list(vectors) if vectors is not None else list(VECTORS)
        )
        for v in self.vectors:
            if v not in VECTORS and v not in _named_families():
                raise ValueError("Unknown vector in plan: %r" % v)
        self.files = parse_file_spec(files) if isinstance(files, str) else (
            list(files) if files is not None else [f["id"] for f in FILES_46]
        )
        for f in self.files:
            if f not in [x["id"] for x in FILES_46]:
                raise ValueError("Unknown file in plan: %r" % f)
        if sources is None:
            sources = [s["id"] for s in SOURCE_CLASSES]
        self.sources = list(sources)
        # External prior art consulted by this run (default: all entries).
        # "none" is an explicit, recorded choice — a plan with no external
        # grounding says so in its JSON and its report.
        self.external = parse_external_spec(external)
        slug = slugify(self.topic)
        if outputs is None:
            outputs = {
                "plan": "rre-plan-%s.json" % slug,
                "state": "rre-state-%s.json" % slug,
                "report": "rre-report-%s.md" % slug,
            }
        self.outputs = dict(outputs)
        self.created = created or date.today().isoformat()

    def phase_plan(self):
        """The 8 phases, in order, as the plan's working structure."""
        return [
            {
                "id": p["id"],
                "name": p["name"],
                "purpose": p["purpose"],
                "vectors": list(self.vectors),
                "files": list(self.files),
            }
            for p in PHASES
        ]

    def to_dict(self):
        return {
            "rre_version": self.rre_version,
            "topic": self.topic,
            "scope": self.scope,
            "created": self.created,
            "phases": self.phase_plan(),
            "vectors": list(self.vectors),
            "files": list(self.files),
            "sources": list(self.sources),
            "external_prior_art": list(self.external),
            "outputs": dict(self.outputs),
        }

    @classmethod
    def from_dict(cls, data):
        plan = cls(
            topic=data["topic"],
            scope=data.get("scope", "full"),
            vectors=data.get("vectors"),
            files=data.get("files"),
            sources=data.get("sources"),
            external=data.get("external_prior_art"),
            outputs=data.get("outputs"),
            created=data.get("created"),
            rre_version=data.get("rre_version", RRE_VERSION),
        )
        return plan

    def save(self, path):
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, indent=2, ensure_ascii=False)
            fh.write("\n")

    @classmethod
    def load(cls, path):
        with open(path, encoding="utf-8") as fh:
            return cls.from_dict(json.load(fh))


def _named_families():
    from rre.phases import NAMED_VECTOR_FAMILIES

    return NAMED_VECTOR_FAMILIES


def generate_plan(topic, scope="full", vectors=None, files=None, sources=None,
                  external=None):
    """Build a Plan for a topic + scope.

    ``vectors`` / ``files`` accept the same selection strings as
    phases.parse_vector_spec / parse_file_spec (e.g. "V1-V5,Bayesian"
    or "core,29-38"), or already-parsed lists. None means full coverage.
    ``external`` accepts "all" (default), "none", or a comma-separated
    list of external prior-art ids (see rre.external.EXTERNAL_IDS).
    """
    return Plan(topic=topic, scope=scope, vectors=vectors, files=files,
                sources=sources, external=external)
