"""Leitor Omie. Operações fixas de consulta, sem redirecionamentos ou corpo em logs."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from http.client import HTTPException
import json
import re
import ssl
from urllib import error, request

OPERACOES = {
    "venda": ("produtos/pedido", "ListarPedidos", "pedido_venda_produto"),
    "compra": ("produtos/pedidocompra", "PesquisarPedCompra", "pedidos_pesquisa"),
    "os": ("servicos/os", "ListarOS", "osCadastro"),
    "nfe": ("produtos/nfconsultar", "ListarNF", "nfCadastro"),
}
CAMPOS_OS = ("cObs", "cObsInt", "cCodIntPed", "cNumPedido")
TAMANHO = 50
LIMITE = 100
MAX_BYTES = 12 * 1024 * 1024


class Falha(Exception):
    """Somente códigos locais. Nunca propagar o corpo da resposta."""


@dataclass(frozen=True)
class Conta:
    empresa: str
    chave: str = field(repr=False)
    segredo: str = field(repr=False)
    cliente: str
    codigo: str
    auvo: tuple[str, ...]
    contrato: str
    fornecedores: tuple[str, ...] = ()
    campo_os: str = ""
    contrato_compra: str = ""

    @classmethod
    def carregar(cls, env):
        if env.get("SERVMAT_OMIE_OBSERVAR") != "1":
            raise Falha("desligado")

        def valor(nome, padrao=None):
            v = env.get("SERVMAT_OMIE_" + nome, "").strip()
            if not v or (padrao and not re.fullmatch(padrao, v)):
                raise Falha("configuracao")
            return v

        def ids(nome):
            lista = tuple(x.strip() for x in env.get("SERVMAT_OMIE_" + nome, "").split(",") if x.strip())
            if not lista or not all(re.fullmatch("[1-9][0-9]{0,19}", i) for i in lista):
                raise Falha("configuracao")
            return lista
        contrato = env.get("SERVMAT_OMIE_CONTRATO", "").strip()
        campo = env.get("SERVMAT_OMIE_CAMPO_OS", "").strip()
        compra = env.get("SERVMAT_OMIE_CONTRATO_COMPRA", "").strip()
        if campo and (campo not in CAMPOS_OS or not compra or not contrato):
            raise Falha("configuracao")
        if len(contrato) > 80 or len(compra) > 20:
            raise Falha("configuracao")
        return cls(valor("EMPRESA", r"[\w.-]{1,48}"), valor("APP_KEY"), valor("APP_SECRET"),
                   valor("CLIENTE", r"[\w .-]{1,60}"), valor("COD_CLIENTE", "[1-9][0-9]{0,19}"),
                   ids("AUVO_CLIENTES"), contrato,
                   ids("FORNECEDORES") if env.get("SERVMAT_OMIE_FORNECEDORES") else (), campo, compra)


class _SemDesvio(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _enviar(url, dados):
    req = request.Request(url, data=json.dumps(dados).encode(), method="POST",
                          headers={"Content-Type": "application/json", "Accept": "application/json"})
    abrir = request.build_opener(request.ProxyHandler({}), _SemDesvio(),
                                 request.HTTPSHandler(context=ssl.create_default_context()))
    try:
        with abrir.open(req, timeout=25) as resp:
            return resp.status, resp.read(MAX_BYTES + 1)
    except error.HTTPError as exc:
        with exc:
            return exc.code, exc.read(MAX_BYTES + 1)


def _resposta(status, bruto):
    if status in (401, 403):
        raise Falha("autenticacao" if status == 401 else "permissao")
    if status == 429:
        raise Falha("limite")
    if len(bruto) > MAX_BYTES:
        raise Falha("resposta_grande")
    try:
        obj = json.loads(bruto)
        if not isinstance(obj, dict):
            raise ValueError
    except (ValueError, TypeError):
        raise Falha("http" if status != 200 else "formato") from None
    if "faultstring" in obj or "faultcode" in obj or "error" in obj:
        msg = str(obj.get("faultstring", "")).lower()
        if any(x in msg for x in ("app_key", "app_secret", "app key", "app secret", "autentica", "credential")):
            raise Falha("autenticacao")
        if any(x in msg for x in ("permiss", "acesso negado", "autoriz")):
            raise Falha("permissao")
        raise Falha("falha_erp")
    if status != 200:
        raise Falha("http")
    return obj


def _parametros(tipo, conta, inicio, fim, pagina):
    de, ate = (d.strftime("%d/%m/%Y") for d in (inicio, fim))
    if tipo == "compra":
        if not conta.fornecedores:
            raise Falha("fornecedores_nao_configurados")
        return {"nPagina": pagina, "nRegsPorPagina": TAMANHO, "dDataInicial": de, "dDataFinal": ate,
                "lApenasImportadoApi": "F", **{"lExibirPedidos" + k: "T" for k in (
                    "Pendentes", "Faturados", "Recebidos", "Cancelados", "Encerrados", "RecParciais", "FatParciais")}}
    return {**({"tpNF": "1"} if tipo == "nfe" else {}), "pagina": pagina, "registros_por_pagina": TAMANHO, "apenas_importado_api": "N",
            "filtrar_por_data_de": de, "filtrar_por_data_ate": ate,
            ("nIdCliente" if tipo == "nfe" else "filtrar_por_cliente"): int(conta.codigo)}


def _numero(v):
    if isinstance(v, bool) or not re.fullmatch(r"[0-9]{1,20}", str(v)):
        raise Falha("formato")
    return int(v)


def _id(v):
    if not _numero(v):
        raise Falha("formato")
    return str(v)


def referencias(textos):
    # Somente identificadores rotulados. Nunca guardar notas, relatos ou dados pessoais.
    refs = {"os": set(), "soulmv": set()}
    for texto in textos:
        for tag, numero in re.findall(
            r"(?i)(?<!\w)(SOUL[\s_-]*MV|AUVO|O\.?S\.?(?:\s+AUVO)?)\s*(?:N[º°o.]*)?[\s:#_-]*([0-9]{4,20})(?!\w)",
            str(texto or "")):
            refs["soulmv" if tag.upper().startswith("SOUL") else "os"].add(numero)
    return {k: sorted(v) for k, v in refs.items()}


# Apenas o campo homologado pode provar a OS. Cada fragmento inteiro tem rótulo próprio.
_ROTULO = re.compile(
    r"(?:O\.?S\.?(?:\s+AUVO)?|AUVO\s+O\.?S\.?)"
    r"(?:\s+N[º°o.]*)?(?:\s*[:#=-]\s*|\s+)([0-9]{4,20})", re.I)


def _compra(h, conta, refs):
    campo = conta.campo_os if conta else ""
    contrato = h.get("cContrato")
    if contrato is not None and not isinstance(contrato, str):
        raise Falha("formato")
    contrato = (contrato or "").strip()
    if conta and conta.contrato_compra and contrato and contrato != conta.contrato_compra:
        return None  # Outro contrato de compra, mesmo fornecedor.
    info = dict(campo=campo, contrato=contrato, exatas=[])
    valor = h.get(campo)
    if (campo not in CAMPOS_OS or not isinstance(valor, str) or not contrato or not conta.contrato
            or contrato != conta.contrato_compra):
        return info
    numeros = set()
    for parte in re.split(r"[;,\n]", valor.strip()):
        m = _ROTULO.fullmatch(parte.strip())
        if not m or not m[1].strip("0"):
            return info
        numeros.add(m[1])
    # Um segundo campo que cita outras OS deixa a interpretação para o administrador.
    if set(refs["os"]) <= numeros:
        info["exatas"] = sorted(numeros)
    return info


def documento(tipo, r, conta=None):
    if not isinstance(r, dict):
        raise Falha("formato")
    pai = ""
    if tipo == "venda":
        h = r["cabecalho"]
        chave, numero, cliente = h["codigo_pedido"], h["numero_pedido"], h["codigo_cliente"]
        cod = h.get("codigo_pedido_integracao")
        textos = [cod, (r.get("observacoes") or {}).get("obs_venda"),
                  (r.get("informacoes_adicionais") or {}).get("numero_pedido_cliente")]
    elif tipo == "compra":
        h = r["cabecalho_consulta"]
        chave, numero, cliente = h["nCodPed"], h["cNumero"], h["nCodFor"]
        cod = h.get("cCodIntPed")
        textos = [cod, h.get("cObs"), h.get("cObsInt"), h.get("cNumPedido")]
    elif tipo == "os":
        h = r["Cabecalho"]
        chave, numero, cliente = h["nCodOS"], h["cNumOS"], h["nCodCli"]
        cod = h.get("cCodIntOS")
        textos = [cod, (r.get("Observacoes") or {}).get("cObsOS"),
                  (r.get("InformacoesAdicionais") or {}).get("cNumPedido")]
    else:
        if str(r["ide"]["tpNF"]) != "1":
            raise Falha("tipo_nf_divergente")
        h = r["compl"]
        chave, numero, cliente = h["nIdNF"], r["ide"]["nNF"], r["nfDestInt"]["nCodCli"]
        if h.get("nIdPedido") not in (None, "", 0, "0"):
            pai = _id(h["nIdPedido"])
        cod, textos = "", []
    if type(numero) not in (str, int) or not str(numero).strip() or len(str(numero)) > 60:
        raise Falha("formato")
    refs = referencias(textos)
    if tipo == "compra":
        compra = _compra(h, conta, refs)
        if compra is None:
            return {"codigo": _id(chave), "fora": True}
        refs["os"] = sorted(set(refs["os"]) | set(compra["exatas"]))
        refs["compra"] = compra
    return dict(tipo=tipo, codigo=_id(chave), numero=str(numero).strip(), parceiro=_id(cliente),
                integracao=str(cod or "")[:80], pedido_pai=pai, refs=refs)


def listar(conta: Conta, tipo: str, inicio: date, fim: date, transporte=None):
    if tipo not in OPERACOES or not 0 <= (fim - inicio).days < 31:
        raise Falha("parametros")
    caminho, metodo, lista = OPERACOES[tipo]
    url = "https://app.omie.com.br/api/v1/" + caminho + "/"
    vistos = set()
    docs = []
    totais = None
    for pag in range(1, LIMITE + 1):
        parametros = _parametros(tipo, conta, inicio, fim, pag)
        corpo = dict(call=metodo, app_key=conta.chave, app_secret=conta.segredo, param=[parametros])
        try:
            resp = _resposta(*(transporte or _enviar)(url, corpo))
            campos = (("nPagina", "nTotalPaginas", "nTotalRegistros") if tipo == "compra" else
                      ("pagina", "total_de_paginas", "total_de_registros"))
            atual, paginas, total = (_numero(resp[k]) for k in campos)
            itens = resp.get(lista, [] if total == 0 else None)
            if (atual != pag or not isinstance(itens, list) or paginas > LIMITE or
                    (totais and totais != (paginas, total)) or len(itens) > TAMANHO or
                    (not total and paginas > 1) or (total and not paginas) or
                    (pag < paginas and not itens) or
                    (tipo != "compra" and _numero(resp["registros"]) != len(itens))):
                raise Falha("incompleto")
            totais = paginas, total
            for item in itens:
                doc = documento(tipo, item, conta)
                if doc["codigo"] in vistos:
                    raise Falha("duplicado")
                vistos.add(doc["codigo"])
                if tipo == "compra":
                    if doc.get("fora") or doc["parceiro"] not in conta.fornecedores:
                        continue
                elif doc["parceiro"] != conta.codigo:
                    raise Falha("cliente_divergente")
                docs.append(doc)
            if pag >= paginas:
                if len(vistos) != total:
                    raise Falha("incompleto")
                return docs
        except (KeyError, AttributeError, TypeError, ValueError):
            raise Falha("formato") from None
        except (OSError, HTTPException):
            raise Falha("rede") from None
    raise Falha("incompleto")
