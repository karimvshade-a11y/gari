import hashlib

def hash_it(s):
    return hashlib.sha1(s.encode()).hexdigest()

def never_called():
    pass
