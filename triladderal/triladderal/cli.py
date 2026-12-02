"""CLI for the Tri-Ladderal binding.

Usage (from the triladderal/ directory)::

    python3 -m triladderal.cli levels
    python3 -m triladderal.cli validate assignments.json
    python3 -m triladderal.cli validate assignments.json --definition F-3 ...

``assignments.json`` is a JSON list of records::

    [{"atom_id": "atom_...", "level": 3, "shape": "TRIAD",
      "terminal_endpoints": 2, "source": "notebook A31"}]

``level`` may be an int or a string ("T1", "DNA"). ``validate``
prints a JSON validation summary and exits 0 when valid, 1 when any
error-severity violation exists. ``--definition`` names a definition
family to validate against; only "oct15-rulings" is specified in
this module — any F-family name exits 2 with an explanation (a
definition for that family must be supplied in code first; see
``definitions.custom_definition``).
"""

from __future__ import annotations

import argparse
import json
import sys

from .assignment import AssignmentSet
from .definitions import DEFAULT_DEFINITION, FAMILY_CATALOG
from .registry import LadderRegistry
from .validator import validate


def _registry_for(family_id):
    if family_id in (None, DEFAULT_DEFINITION.family_id):
        return LadderRegistry(DEFAULT_DEFINITION)
    if family_id in FAMILY_CATALOG:
        print(
            "definition family %r is known by name only (%s); no level "
            "data exists for it in this module, so nothing can be "
            "validated against it yet. Supply a LadderDefinition via "
            "definitions.custom_definition() first."
            % (family_id, FAMILY_CATALOG[family_id]), file=sys.stderr)
        raise SystemExit(2)
    print("unknown definition family %r (known: %s, %s)"
          % (family_id, DEFAULT_DEFINITION.family_id,
             ", ".join(sorted(FAMILY_CATALOG))), file=sys.stderr)
    raise SystemExit(2)


def cmd_levels(args):
    registry = _registry_for(args.definition)
    out = []
    for spec in registry.definition.levels:
        out.append({"level": spec.key, "name": spec.name,
                    "shapes": list(spec.shapes),
                    "attestation": spec.attestation,
                    "line": spec.line, "required": spec.required,
                    "aliases": list(spec.aliases)})
    print(json.dumps({"definition_family": registry.definition.family_id,
                      "levels": out}, indent=2))
    return 0


def cmd_validate(args):
    registry = _registry_for(args.definition)
    with open(args.assignments, "r", encoding="utf-8") as handle:
        records = json.load(handle)
    if not isinstance(records, list):
        raise SystemExit("assignments file must hold a JSON list of records")
    # Lenient load: the validator, not the loader, reports bad levels.
    assignments = AssignmentSet.from_records(records, registry=registry)
    report = validate(assignments, registry=registry)
    print(json.dumps(report.summary(), indent=2))
    return 0 if report.is_valid else 1


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="triladderal",
        description="Tri-Ladderal binding: validate atom-to-level "
                    "assignments against a ladder definition.")
    parser.add_argument("--definition", default=None,
                        help="definition family to validate against "
                             "(default: oct15-rulings)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("levels", help="print the definition's level list")
    p_validate = sub.add_parser("validate",
                                help="validate an assignments JSON file")
    p_validate.add_argument("assignments",
                            help="JSON list of assignment records")
    args = parser.parse_args(argv)
    if args.command == "levels":
        return cmd_levels(args)
    return cmd_validate(args)


if __name__ == "__main__":
    sys.exit(main())
