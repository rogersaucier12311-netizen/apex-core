import hashlib, json, time, uuid
def now_ms(): return int(time.time()*1000)
def new_id(prefix): return prefix + "_" + uuid.uuid4().hex
def canonical_json(value): return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False)
def sha256_bytes(data): return hashlib.sha256(data).hexdigest()
def sha256_file(path):
    h=hashlib.sha256()
    with open(path,"rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""): h.update(chunk)
    return h.hexdigest()
