from .errors import ValidationError
KNOWN={(3,"TRIAD"):2,(6,"HEXAGON"):4,(6,"HEXAGRAM"):4}
def validate_shape(level,shape,terminal_endpoints):
    key=(level,shape.upper())
    if key not in KNOWN: raise ValidationError("Shape not in reconciled known register")
    if KNOWN[key]!=terminal_endpoints: raise ValidationError("Terminal endpoint count conflict")
    return {"valid_against_known_register":True,"status":"CONTRACT_ONLY_NOT_MATH_VALIDATED"}
def acronym_pairing(items):
    if len(items)!=4: raise ValidationError("Requires exactly four units")
    return {"pairs":[items[:2],items[2:]],"semantic_equivalence":False,"status":"STRUCTURAL_PAIRING_ONLY"}
