"""Worker templates — one template per workforce role.

A template is generated from the role definition in
``workforce.roles`` (which copies the standing spec §2 table). A
template is a plain dict::

    {
      "template_id": "W-GW-HTTP/1.0",
      "template_version": "workforce-template/1.0",
      "role_id": "W-GW-HTTP",
      "name": ...,
      "role_class": "B",
      "lane": "gateway",
      "inputs": [...],
      "outputs": [...],
      "must_not_touch": [...],
      "capabilities": [{"capability": ..., "level": ...}, ...],
      "capabilities_source": "derived from role definition",
      "status_on_generation": "standby",
    }

Templates are data, not code: generating a worker instantiates a
template (see ``workforce.generator``); nothing here executes
anything, spawns a process, or touches the network. A worker
generated from a template starts in ``standby`` — registration alone
never makes a worker eligible for work; that takes an explicit
``activate`` (mirroring the assets registry rule that registration
alone never makes an asset eligible for best-fit).
"""

from . import roles

TEMPLATE_VERSION = "workforce-template/1.0"


def build_template(role_id):
    """Build the template for one role id.

    Raises ValueError for an unknown role id — a template is never
    invented for a role the spec does not define.
    """
    role = roles.get_role(role_id)
    if role is None:
        raise ValueError("unknown role %r (known roles: %s)"
                         % (role_id, ", ".join(roles.ROLE_IDS)))
    return {
        "template_id": "%s/%s" % (role_id, TEMPLATE_VERSION.split("/")[1]),
        "template_version": TEMPLATE_VERSION,
        "role_id": role["role_id"],
        "name": role["name"],
        "role_class": role["role_class"],
        "lane": role["lane"],
        "inputs": list(role["inputs"]),
        "outputs": list(role["outputs"]),
        "must_not_touch": list(role["must_not_touch"]),
        "capabilities": [dict(c) for c in role["capabilities"]],
        "capabilities_source": "derived from role definition",
        "status_on_generation": "standby",
    }


def get_template(role_id):
    """The template for one role id, or None when the role is unknown."""
    if roles.get_role(role_id) is None:
        return None
    return build_template(role_id)


def list_templates():
    """All 14 role templates, in spec order."""
    return [build_template(role_id) for role_id in roles.ROLE_IDS]
