from . import api  # circular!
from ..utils.crypto import hash_it

def get_token():
    return hash_it("tok")

def refresh():
    return api.api_call("/refresh")

def _internal_helper():
    pass

def unused_public():
    return 42
