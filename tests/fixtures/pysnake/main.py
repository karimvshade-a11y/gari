from app.services.api import api_call
from app.models.user import User

def run():
    u = User("k")
    api_call("/hello")
