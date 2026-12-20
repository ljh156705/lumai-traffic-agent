"""Local user-scoped Windows DPAPI for configuration secrets."""
import base64
import copy
import ctypes as ct
import json
import os
from pathlib import Path
import tempfile

FIELDS=(("llm","api_key"),("embedding","api_key"),("amap","key"),("amap","sig_private_key"),("anysearch","api_key"))
AMAP_SLOTS = tuple((f"key_{i}",f"sig_private_key_{i}") for i in range(2,11))
FIELDS += tuple(("amap",name) for pair in AMAP_SLOTS for name in pair)
PREFIX="dpapi:v1:"

class Blob(ct.Structure):
    _fields_=[("length",ct.c_uint32),("data",ct.c_void_p)]

def transform(data:bytes, decrypt=False):
    if os.name!="nt":
        raise RuntimeError("本版的密钥存储需要 Windows 当前用户环境")
    buf=ct.create_string_buffer(data)
    src=Blob(len(data),ct.addressof(buf))
    out=Blob()
    lib=ct.WinDLL("crypt32",use_last_error=True)
    fn=lib.CryptUnprotectData if decrypt else lib.CryptProtectData
    fn.argtypes=[ct.POINTER(Blob),ct.c_void_p,ct.c_void_p,ct.c_void_p,ct.c_void_p,ct.c_uint32,ct.POINTER(Blob)]
    fn.restype=ct.c_int
    if not fn(ct.byref(src),None,None,None,None,1,ct.byref(out)):
        raise RuntimeError("无法处理密钥，请使用保存密钥的 Windows 账户")
    try:
        return ct.string_at(out.data,out.length)
    finally:
        ct.memset(out.data,0,out.length)
        free=ct.windll.kernel32.LocalFree
        free.argtypes=[ct.c_void_p]
        free.restype=ct.c_void_p
        free(out.data)

def unlock(cfg):
    result=copy.deepcopy(cfg)
    legacy=False
    for section,key in FIELDS:
        v=cfg.get(section,{}).get(key)
        if not v:continue
        if v.startswith(PREFIX):
            result[section][key]=transform(base64.b64decode(v[len(PREFIX):],validate=True),True).decode()
        else:
            legacy=True
    return result,legacy

def store(path:Path,cfg):
    encrypted=copy.deepcopy(cfg)
    for section,key in FIELDS:
        v=cfg.get(section,{}).get(key)
        if v:
            encrypted[section][key]=PREFIX+base64.b64encode(transform(v.encode())).decode()
    if unlock(encrypted)[0]!=cfg:raise RuntimeError("密钥保存校验失败")
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False,mode="w",encoding="utf8") as tmp:
        json.dump(encrypted,tmp,ensure_ascii=False,indent=2)
        tmp.flush()
        os.fsync(tmp.fileno())
    try:
        os.replace(tmp.name,path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)

