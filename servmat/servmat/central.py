"""
Cliente da central (só leitura), no mesmo molde do fechamento-os: a central repassa GET /api/auvo/* e guarda a chave
do Auvo. Só rotas da allowlist, só GET, token no cabeçalho e nunca em log ou exceção.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

ROTAS = ("/api/auvo/tasks/",)
HOSTS_HTTP = {"127.0.0.1", "localhost", "central", "central-gw", "central-otp-test-gateway-1"}


class _SemRedirecionar(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # O token da central não pode sair da origem configurada.
        return None

Transporte = Callable[[str, str, dict, bytes | None], tuple[int, bytes]]


class ErroCentral(Exception):
    pass


def redigir(texto: str) -> str:
    t = re.sub(r"(chave=)[^&\s\"']+", r"\1***", str(texto))
    t = re.sub(r"(?i)(authorization[\"'=:\s]+)(bearer\s+)?[^\s\"',&]+", r"\1***", t)
    t = re.sub(r"(?i)((?:token|apikey|api_key|password|senha)[\"'=:\s]+)[^\s\"',&]+", r"\1***", t)
    return t


def transporte_urllib(timeout: float = 90.0) -> Transporte:
    abrir = urllib.request.build_opener(_SemRedirecionar()).open

    def enviar(metodo, url, cabecalhos, corpo):
        req = urllib.request.Request(url, data=corpo, headers=cabecalhos, method=metodo)
        try:
            with abrir(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read() or b""
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ErroCentral(redigir(f"falha de rede: {e}")) from None
    return enviar


@dataclass
class Listagem:
    tarefas: list[dict]
    completa: bool
    erro: str | None = None


class Central:
    def __init__(self, base: str, token: str, transporte: Transporte | None = None, page_size: int = 100,
                 host: str | None = None):
        try:
            url = urllib.parse.urlsplit(base)
            _ = url.port
        except ValueError:
            raise ValueError("URL da central inválida") from None
        if (not url.hostname or url.username is not None or url.password is not None or url.query or url.fragment
                or (url.scheme != "https" and
                    (url.scheme != "http" or url.hostname not in HOSTS_HTTP))):
            raise ValueError("central só por https ou host interno autorizado")
        if not token:
            raise ValueError("SERVMAT_CENTRAL_TOKEN vazio")
        self.base = base.rstrip("/")
        self._auth = {"Authorization": f"Bearer {token}"}
        # Na rede interna da VPS02 o gateway da central escolhe o site pelo nome: SERVMAT_CENTRAL_HOST manda esse nome
        # (ex.: login.hyperthinking.digital) sem passar pelo Cloudflare, que recusa o urllib (erro 1010).
        host = os.environ.get("SERVMAT_CENTRAL_HOST", "") if host is None else host
        if host and not re.fullmatch(r"[A-Za-z0-9.-]+", host):
            raise ValueError("SERVMAT_CENTRAL_HOST inválido")
        self._host = {"Host": host} if host else {}
        self._enviar = transporte or transporte_urllib()
        self.page_size = page_size

    def get(self, rota: str, params: dict | None = None):
        if rota not in ROTAS:
            raise ValueError(f"rota fora da allowlist: {rota}")
        url = self.base + rota + ("?" + urllib.parse.urlencode(params) if params else "")
        status, corpo = self._enviar("GET", url, {"Accept": "application/json", **self._host, **self._auth}, None)
        if status == 404:
            return None
        if status != 200:
            raise ErroCentral(f"central respondeu {status} em {rota}")
        try:
            return json.loads(corpo)
        except ValueError:
            raise ErroCentral(f"resposta não é JSON em {rota}") from None

    @staticmethod
    def _entidades(resp) -> tuple[list[dict], int | None]:
        if resp is None:
            raise ErroCentral("A rota de tarefas respondeu 404.")
        if isinstance(resp, list):
            return resp, None
        r = resp.get("result", resp)
        if isinstance(r, list):
            return r, None
        lista = r.get("entityList", r.get("entities"))
        if not isinstance(lista, list):
            raise ErroCentral("Lista de tarefas ausente ou inválida.")
        total = (r.get("pagedSearchReturnData") or {}).get("totalItems")
        if total is not None and not re.fullmatch("[0-9]+", str(total)):
            raise ErroCentral("Total de tarefas inválido.")
        return lista, int(total) if total is not None else None

    def listar_tarefas(self, inicio: datetime, fim: datetime, campos: str, max_paginas: int = 100) -> Listagem:
        filtro = {"startDate": inicio.strftime("%Y-%m-%dT%H:%M:%S"), "endDate": fim.strftime("%Y-%m-%dT%H:%M:%S")}
        tarefas: list[dict] = []
        vistos = set()
        esperado = None
        for pagina in range(1, max_paginas + 1):
            try:
                resp = self.get("/api/auvo/tasks/", {"paramFilter": json.dumps(filtro), "page": pagina,
                                                     "pageSize": self.page_size, "order": "asc",
                                                     "selectfields": campos})
                lista, total = self._entidades(resp)
                if pagina == 1:
                    esperado = total
                if esperado != total:
                    raise ErroCentral("Total de tarefas mudou durante a consulta.")
                for tarefa in lista:
                    if not isinstance(tarefa, dict) or not tarefa.get("taskID"):
                        raise ErroCentral("Tarefa sem identificador.")
                    chave = str(tarefa["taskID"])
                    if chave in vistos:
                        raise ErroCentral("A central repetiu uma tarefa.")
                    vistos.add(chave)
                    tarefas.append(tarefa)
                if total is not None and len(tarefas) > total:
                    raise ErroCentral("A central enviou mais tarefas que o total.")
                if len(lista) < self.page_size or len(tarefas) == total:
                    if total is not None and len(tarefas) != total:
                        raise ErroCentral("Página de tarefas incompleta.")
                    return Listagem(tarefas, True)
            except ErroCentral as e:
                return Listagem(tarefas, False, redigir(str(e)))
            except (AttributeError, TypeError, ValueError):
                return Listagem(tarefas, False, "Formato de tarefas inválido.")
        return Listagem(tarefas, False, f"mais de {max_paginas} páginas")
