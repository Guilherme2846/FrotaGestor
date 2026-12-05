"""Proteção de segredos no perfil Windows atual (DPAPI)."""
import base64
import ctypes
from ctypes import wintypes


class Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]


def transformar(data, proteger):
    raw = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    origem = Blob(len(data), raw)
    destino = Blob()
    api = ctypes.windll.crypt32
    chamada = api.CryptProtectData if proteger else api.CryptUnprotectData
    if not chamada(ctypes.byref(origem), None, None, None, None, 1, ctypes.byref(destino)):
        raise OSError('O perfil Windows não conseguiu acessar a configuração de backup.')
    try:
        return ctypes.string_at(destino.data, destino.size)
    finally:
        ctypes.windll.kernel32.LocalFree(destino.data)


def selar(texto):
    return base64.b64encode(transformar(texto.encode(), True)).decode('ascii')


def abrir(texto):
    return transformar(base64.b64decode(texto,validate=True), False).decode()
