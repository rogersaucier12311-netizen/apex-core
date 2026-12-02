from dataclasses import dataclass
from .errors import ValidationError
@dataclass(frozen=True)
class Capability:
    capability_id:str
    version:str
    permission_scopes:tuple
    risk_class:str
    requires_approval:bool=True
    network_access:bool=False
def validate_invocation(contract,requested_scope,input_object):
    if not set(requested_scope).issubset(set(contract.permission_scopes)): raise ValidationError("Scope exceeds contract")
    if not isinstance(input_object,dict): raise ValidationError("Input must be object")
    return {"valid":True,"capability_id":contract.capability_id,"approval_required":contract.requires_approval,"network_access":contract.network_access,"execution":"NOT_PERFORMED"}
