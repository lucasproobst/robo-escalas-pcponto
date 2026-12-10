"""Atualização automática: baixa a versão nova do código do robô direto do GitHub.

No repositório fica:
  versao.json          {"versao": "1.2.0", "notas": "...", "arquivos": {"app.py": "<sha256>", ...}}
  app/<arquivo>.py     os arquivos do programa
"""
from __future__ import annotations

import hashlib
import json
import shutil
import ssl
import time
import urllib.request
from pathlib import Path

REPO = "lucasproobst/robo-escalas-pcponto"
URL_BASE = f"https://raw.githubusercontent.com/{REPO}/main/"
PERMITIDOS = {"app.py", "model.py", "config.py", "driver.py", "runner.py", "updater.py", "icone.ico"}


def _v(txt: str) -> tuple:
    try:
        return tuple(int(x) for x in str(txt).strip().split("."))
    except ValueError:
        return (0,)


def _baixar(url: str, timeout=12) -> bytes:
    ctx = ssl.create_default_context()
    req = urllib.request.Request(f"{url}?t={int(time.time())}", headers={"User-Agent": "RoboEscalas"})
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
        return r.read()


def _base_atual() -> str:
    """Endereço fixo do último commit (não fica em cache velho como o 'main' do raw.githubusercontent)."""
    try:
        ctx = ssl.create_default_context()
        req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/commits/main",
                                     headers={"User-Agent": "RoboEscalas", "Accept": "application/vnd.github.sha"})
        with urllib.request.urlopen(req, timeout=8, context=ctx) as r:
            sha = r.read().decode().strip()
        if len(sha) == 40:
            return f"https://raw.githubusercontent.com/{REPO}/{sha}/"
    except Exception:
        pass
    return URL_BASE


def verificar(versao_atual: str) -> dict | None:
    """Retorna o manifesto se houver versão mais nova; None se não houver (ou se estiver offline)."""
    base = _base_atual()
    man = json.loads(_baixar(base + "versao.json", timeout=8).decode("utf-8"))
    man["_base"] = base
    if _v(man.get("versao", "0")) > _v(versao_atual):
        return man
    return None


def aplicar(man: dict, pasta_app: Path) -> list[str]:
    """Baixa tudo, confere o SHA-256 e só então troca os arquivos (guardando a versão anterior)."""
    novos: dict[str, bytes] = {}
    for nome, sha in man.get("arquivos", {}).items():
        if nome not in PERMITIDOS:
            continue
        dados = _baixar(man.get("_base", URL_BASE) + "app/" + nome)
        if hashlib.sha256(dados).hexdigest() != sha:
            raise RuntimeError(f"Arquivo {nome} chegou corrompido; atualização cancelada.")
        novos[nome] = dados
    if not novos:
        return []
    import os
    import random
    backup = pasta_app / "_anterior"
    backup.mkdir(exist_ok=True)
    marca = f"{os.getpid()}_{random.randint(1000, 9999)}"
    temporarios = {}
    try:   # 1º grava todos os arquivos novos ao lado; só depois troca (tudo ou nada)
        for nome, dados in novos.items():
            tmp = pasta_app / f"{nome}.{marca}.novo"
            tmp.write_bytes(dados)
            temporarios[nome] = tmp
        for nome, tmp in temporarios.items():
            alvo = pasta_app / nome
            if alvo.exists():
                try:
                    shutil.copy2(alvo, backup / nome)
                except OSError:
                    pass
            for tentativa in range(10):
                try:
                    os.replace(tmp, alvo)
                    break
                except PermissionError:
                    if tentativa == 9:
                        raise
                    time.sleep(0.5)
    finally:
        for tmp in temporarios.values():
            try:
                tmp.unlink()
            except OSError:
                pass
        for velho in pasta_app.glob("*.novo"):      # sobras de tentativas antigas
            try:
                velho.unlink()
            except OSError:
                pass
    return sorted(novos)
