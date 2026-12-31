"""Espelho local para conferência. Nenhuma transição comercial depende destas tabelas."""
from __future__ import annotations

import json
from collections import defaultdict

from . import banco, omie


def _indice(conn, conta):
    indice = defaultdict(list)
    for r in conn.execute("SELECT a.* FROM referencias_auvo a JOIN os USING(os) WHERE os.cliente=?",
                          (conta.cliente,)):
        if r["cliente_id"] not in conta.auvo:
            continue
        indice["os", r["os"]].append(r["os"])
        for numero in json.loads(r["soulmv"]):
            indice["soulmv", numero].append(r["os"])
    return indice


AUTOMATICO = "automático por OS exata"


def _registrar(conn, doc_id, os_num, estado, origem, evidencia, quem, anterior=None, revalidar=False):
    decisao = estado if origem == "manual" and estado in ("confirmado", "rejeitado") else ""
    if anterior and origem == "manual" and not decisao:
        decisao = anterior["decisao"]
    valores = estado, origem, evidencia, decisao
    if anterior and not revalidar and valores == tuple(anterior[k] for k in ("estado", "origem", "evidencia", "decisao")):
        return
    conn.execute(
        "INSERT INTO omie_vinculos(documento,os,estado,origem,evidencia,decisao,em) VALUES(?,?,?,?,?,?,?) "
        "ON CONFLICT(documento,os) DO UPDATE SET estado=excluded.estado, origem=excluded.origem,"
        "evidencia=excluded.evidencia,decisao=excluded.decisao,em=excluded.em,versao=versao+1",
        (doc_id, os_num, *valores, banco.agora()))
    doc = conn.execute("SELECT empresa,tipo,codigo,numero,leitura FROM omie_documentos WHERE id=?", (doc_id,)).fetchone()
    banco.evento(conn, os_num, "conferencia_omie", quem, de=anterior["estado"] if anterior else None,
                 para=estado, dados=dict(doc, origem=origem, evidencia=evidencia, decisao=decisao,
                                         versao=anterior["versao"] + 1 if anterior else 1))


def _associar(conn, doc_id, refs, indice, mudou):
    sugestoes = defaultdict(list)
    for categoria in ("os", "soulmv"):
        for numero in refs[categoria]:
            for os_num in indice[categoria, numero]:
                sugestoes[os_num].append(f"{categoria.upper()} {numero}")
    compra = refs.get("compra", {})
    exatas = set(compra.get("exatas", []))
    if (not all(indice["os", n] for n in exatas)
            or any(not exatas.intersection(indice["soulmv", n]) for n in refs["soulmv"])):
        exatas.clear()  # Um pedido misto exige conferência de todas as referências.
    antigos = {v["os"]: v for v in conn.execute("SELECT * FROM omie_vinculos WHERE documento=?", (doc_id,))}
    for numero in sorted(set(antigos) | set(sugestoes)):
        v = antigos.get(numero)
        if v and v["origem"] == "manual":
            if mudou or not indice["os", numero]:
                _registrar(conn, doc_id, numero, "desatualizado", "manual", v["evidencia"], "omie", v, revalidar=mudou)
            continue
        if numero in exatas:
            evidencia = f"cabecalho_consulta.{compra['campo']} · OS Auvo {numero} · contrato {compra['contrato']}"
            _registrar(conn, doc_id, numero, "confirmado", AUTOMATICO, evidencia, "omie", v, revalidar=mudou)
        elif numero in sugestoes:
            _registrar(conn, doc_id, numero, "pendente", "sugestão", " · ".join(sugestoes[numero]), "omie", v, revalidar=mudou)
        elif v:
            _registrar(conn, doc_id, numero, "desatualizado", v["origem"], v["evidencia"], "omie", v, revalidar=mudou)


def _publicar(conn, conta, leitura, doc, indice):
    chave = (conta.empresa, doc["tipo"], doc["codigo"])
    anterior = conn.execute(
        "SELECT d.*,l.cliente,l.conta,l.contrato FROM omie_documentos d JOIN omie_leituras l ON l.id=d.leitura "
        "WHERE d.empresa=? AND d.tipo=? AND d.codigo=?", chave).fetchone()
    contexto = (conta.cliente, conta.codigo, conta.contrato)
    dados = (doc["numero"], doc["parceiro"], doc["integracao"], doc["pedido_pai"], json.dumps(doc["refs"]))
    mudou = False
    if anterior:
        if tuple(anterior[k] for k in ("cliente", "conta", "contrato")) != contexto:
            raise omie.Falha("escopo_divergente")
        mudou = tuple(anterior[k] for k in ("numero", "parceiro", "integracao", "pedido_pai", "refs")) != dados
    doc_id = conn.execute(
        "INSERT INTO omie_documentos(empresa,tipo,codigo,numero,parceiro,integracao,pedido_pai,refs,leitura) "
        "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(empresa,tipo,codigo) DO UPDATE SET numero=excluded.numero,"
        "parceiro=excluded.parceiro,integracao=excluded.integracao,pedido_pai=excluded.pedido_pai,"
        "refs=excluded.refs,leitura=excluded.leitura RETURNING id", (*chave, *dados, leitura)).fetchone()[0]
    _associar(conn, doc_id, doc["refs"], indice, mudou)


def sincronizar(conn, conta, tipo, inicio, fim, transporte=None):
    if tipo not in omie.OPERACOES:
        raise omie.Falha("parametros")
    chave = (conta.empresa, conta.cliente, conta.codigo, conta.contrato, tipo)
    leitura = conn.execute(
        "INSERT INTO omie_leituras(empresa,cliente,conta,contrato,tipo,inicio,fim,em,estado,auvo_ids) "
        "VALUES(?,?,?,?,?,?,?,?,'iniciada',?)",
        (*chave, inicio.isoformat(), fim.isoformat(), banco.agora(), json.dumps(sorted(conta.auvo)))).lastrowid
    try:
        docs = omie.listar(conta, tipo, inicio, fim, transporte)
        with banco.Transacao(conn):
            if conn.execute("SELECT 1 FROM omie_leituras WHERE empresa=? AND cliente=? AND conta=? "
                            "AND contrato=? AND tipo=? AND id>?", (*chave, leitura)).fetchone():
                raise omie.Falha("substituida")
            indice = _indice(conn, conta)
            for doc in docs:
                _publicar(conn, conta, leitura, doc, indice)
            estado = "sucesso" if docs else "vazio"
            conn.execute("UPDATE omie_leituras SET estado=?, quantidade=?, em=? WHERE id=?",
                         (estado, len(docs), banco.agora(), leitura))
        return dict(estado=estado, quantidade=len(docs))
    except Exception as exc:
        erro = str(exc) if isinstance(exc, omie.Falha) else "interno"
        conn.execute("UPDATE omie_leituras SET estado='falhou', erro=?, em=? WHERE id=?",
                     (erro, banco.agora(), leitura))
        return dict(estado="falhou", erro=erro)


# Cada consulta completa substitui a janela visível apenas no próprio escopo.
# Histórico preservado. Uma tentativa posterior sem sucesso congela decisões.
ULTIMAS = """
WITH ult AS (
 SELECT empresa, cliente, conta, contrato, tipo, max(id) tentativa,
        max(CASE WHEN estado IN ('sucesso','vazio') THEN id END) completa
 FROM omie_leituras GROUP BY empresa, cliente, conta, contrato, tipo
)
"""


def buscar(conn, termo, pendentes=False):
    termo = termo.strip()
    leituras = [dict(r) for r in conn.execute(ULTIMAS + """
        SELECT t.empresa,t.cliente,t.contrato,t.tipo,t.inicio,t.fim,t.estado,t.erro,t.quantidade,t.em,
               c.em ultimo_sucesso,c.inicio de,c.fim ate
        FROM ult JOIN omie_leituras t ON t.id=tentativa LEFT JOIN omie_leituras c ON c.id=completa
        ORDER BY t.empresa,t.cliente,t.tipo""")]
    resposta = dict(leituras=leituras, locais=[], documentos=[], truncado=False)
    if not termo and not pendentes:
        return resposta
    locais = conn.execute("""
        SELECT DISTINCT o.os,o.cliente,a.cliente_id,a.soulmv FROM os o LEFT JOIN referencias_auvo a USING(os)
        WHERE o.os=? OR a.externo=? OR EXISTS(SELECT 1 FROM json_each(a.soulmv) WHERE value=?)
        OR EXISTS(SELECT 1 FROM pedido_numeros p WHERE p.os=o.os AND p.numero=?) ORDER BY o.os LIMIT 101""",
        (termo,) * 4).fetchall()
    if pendentes:
        locais = []
    for r in locais[:100]:
        nums = [n[0] for n in conn.execute("SELECT numero FROM pedido_numeros WHERE os=?", (r["os"],))]
        observados = [dict(x) for x in conn.execute(ULTIMAS + """
            SELECT d.numero,d.empresa,d.codigo,v.origem,v.em,(tentativa=completa) atual
            FROM ult JOIN omie_documentos d ON d.leitura=completa JOIN omie_vinculos v ON v.documento=d.id
            WHERE d.tipo='compra' AND v.os=? AND v.estado='confirmado' ORDER BY d.numero""", (r["os"],))]
        resposta["locais"].append(dict(r, observados=observados, soulmv=json.loads(r["soulmv"] or "[]"), numeros=nums))
    docs = conn.execute(ULTIMAS + """
        SELECT json_extract(d.refs,'$.compra.contrato') contrato_compra,
               d.id,d.leitura,d.tipo,d.empresa,d.codigo,d.numero,d.pedido_pai,d.parceiro,l.cliente,l.contrato,
               (tentativa=completa) atual
        FROM ult JOIN omie_documentos d ON d.leitura=completa JOIN omie_leituras l ON l.id=d.leitura
        WHERE (? AND d.tipo='compra' AND (
            NOT EXISTS (SELECT 1 FROM omie_vinculos v WHERE v.documento=d.id)
            OR EXISTS (SELECT 1 FROM omie_vinculos v WHERE v.documento=d.id AND v.estado IN ('pendente','desatualizado'))
        )) OR (NOT ? AND (? IN (d.numero,d.codigo,d.integracao,d.pedido_pai)
        OR EXISTS(SELECT 1 FROM json_each(d.refs,'$.os') WHERE value=?)
        OR EXISTS(SELECT 1 FROM json_each(d.refs,'$.soulmv') WHERE value=?)
        OR EXISTS(SELECT 1 FROM omie_vinculos v WHERE v.documento=d.id AND v.os=?)))
        ORDER BY d.tipo,d.codigo LIMIT 101""", (pendentes, pendentes, termo, termo, termo, termo)).fetchall()
    for d in docs[:100]:
        vinculos = [dict(v) for v in conn.execute(
            "SELECT id,os,estado,evidencia,versao,origem,decisao,em FROM omie_vinculos WHERE documento=? ORDER BY os", (d["id"],))]
        resposta["documentos"].append(dict(d, vinculos=vinculos))
    resposta["truncado"] = max(len(locais), len(docs)) > 100
    return resposta


def _permitido(conn, leitura, os_num):
    r = conn.execute("SELECT o.cliente,a.cliente_id FROM os o JOIN referencias_auvo a USING(os) WHERE o.os=?",
                     (os_num,)).fetchone()
    return bool(r and r["cliente"] == leitura["cliente"] and r["cliente_id"] in json.loads(leitura["auvo_ids"]))


def incluir_manual(conn, documento, leitura, os_num, quem):
    with banco.Transacao(conn):
        r = conn.execute(ULTIMAS + """
            SELECT l.* FROM ult JOIN omie_documentos d ON d.leitura=completa JOIN omie_leituras l ON l.id=d.leitura
            WHERE d.id=? AND d.leitura=? AND d.tipo='compra' AND tentativa=completa""",
            (documento, leitura)).fetchone()
        if not r or not _permitido(conn, r, os_num):
            return False
        if conn.execute("SELECT 1 FROM omie_vinculos WHERE documento=? AND os=?", (documento, os_num)).fetchone():
            return False
        _registrar(conn, documento, os_num, "confirmado", "manual", f"OS Auvo {os_num} informada pelo administrador", quem)
        return True


def revisar(conn, identificador, versao, decisao, quem):
    if decisao not in ("confirmado", "rejeitado"):
        return False
    with banco.Transacao(conn):
        r = conn.execute(ULTIMAS + """
            SELECT v.*,l.cliente,l.auvo_ids,d.tipo FROM ult JOIN omie_documentos d ON d.leitura=completa
            JOIN omie_leituras l ON l.id=d.leitura JOIN omie_vinculos v ON v.documento=d.id
            WHERE v.id=? AND v.versao=? AND tentativa=completa""", (identificador, versao)).fetchone()
        if not r or not _permitido(conn, r, r["os"]):
            return False
        if r["estado"] != "pendente" and (r["tipo"] != "compra" or (
                r["origem"] == "manual" and r["estado"] == decisao)):
            return False
        evidencia = r["evidencia"] if r["estado"] != "desatualizado" else f"OS Auvo {r['os']} reconferida pelo administrador"
        _registrar(conn, r["documento"], r["os"], decisao, "manual", evidencia, quem, r)
        return True
