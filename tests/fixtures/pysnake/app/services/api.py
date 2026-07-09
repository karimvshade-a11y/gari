import os
import requests
from app.services.auth import get_token

def api_call(url):
    return requests.get(url, headers={"auth": get_token()})
