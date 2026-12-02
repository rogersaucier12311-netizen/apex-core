class AgiosError(Exception): pass
class ValidationError(AgiosError): pass
class ApprovalRequired(AgiosError): pass
class ConflictError(AgiosError): pass
