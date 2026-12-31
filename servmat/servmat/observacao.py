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


def _publicar(conn, conta, leitura, doc, indice):
    chave = (conta.empresa, doc["tipo"], doc["codigo"])
    anterior = conn.execute(
        "SELECT d.*,l.cliente,l.conta,l.contrato FROM omie_documentos d JOIN omie_leituras l ON l.id=d.leitura "
        "WHERE d.empresa=? AND d.tipo=? AND d.codigo=?", chave).fetchone()
    contexto = (conta.cliente, conta.codigo, conta.contrato)
    dados = (doc["numero"], doc["parceiro"], doc["integracao"], doc["pedido_pai"], json.dumps(doc["refs"]))
    if anterior:
        if tuple(anterior[k] for k in ("cliente", "conta", "contrato")) != contexto:
            raise omie.Falha("escopo_divergente")
        if tuple(anterior[k] for k in ("numero", "parceiro", "integracao", "pedido_pai", "refs")) != dados:
            conn.execute("UPDATE omie_vinculos SET estado='desatualizado',versao=versao+1 WHERE documento=?",
                         (anterior["id"],))
    doc_id = conn.execute(
        "INSERT INTO omie_documentos(empresa,tipo,codigo,numero,parceiro,integracao,pedido_pai,refs,leitura) "
        "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(empresa,tipo,codigo) DO UPDATE SET numero=excluded.numero,"
        "parceiro=excluded.parceiro,integracao=excluded.integracao,pedido_pai=excluded.pedido_pai,"
        "refs=excluded.refs,leitura=excluded.leitura RETURNING id", (*chave, *dados, leitura)).fetchone()[0]
    sugestoes = defaultdict(list)
    for categoria, valores in doc["refs"].items():
        for numero in valores:
            for os_num in indice[categoria, numero]:
                sugestoes[os_num].append(f"{categoria.upper()} {numero}")
    for r in conn.execute("SELECT * FROM omie_vinculos WHERE documento=?", (doc_id,)):
        if r["os"] not in sugestoes and r["estado"] != "desatualizado":
            conn.execute("UPDATE omie_vinculos SET estado='desatualizado', versao=versao+1 WHERE id=?", (r["id"],))
    for os_num, evidencias in sugestoes.items():
        conn.execute(
            "INSERT INTO omie_vinculos(documento,os,evidencia,estado) VALUES(?,?,?,'pendente') "
            "ON CONFLICT(documento,os) DO UPDATE SET evidencia=excluded.evidencia,estado='pendente',versao=versao+1 "
            "WHERE estado='desatualizado' OR evidencia<>excluded.evidencia",
            (doc_id, os_num, " · ".join(evidencias)))


def sincronizar(conn, conta, tipo, inicio, fim, transporte=None):
    if tipo not in omie.OPERACOES:
        raise omie.Falha("parametros")
    chave = (conta.empresa, conta.cliente, conta.codigo, conta.contrato, tipo)
    leitura = conn.execute(
        "INSERT INTO omie_leituras(empresa,cliente,conta,contrato,tipo,inicio,fim,em,estado) "
        "VALUES(?,?,?,?,?,?,?,?,'iniciada')", (*chave, inicio.isoformat(), fim.isoformat(), banco.agora())).lastrowid
    try:
        docs = omie.listar(conta, tipo, inicio, fim, transporte)
        with banco.Transacao(conn):
            if conn.execute("SELECT 1 FROM omie_leituras WHERE empresa=? AND tipo=? AND id>?",
                            (conta.empresa, tipo, leitura)).fetchone():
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


def buscar(conn, termo):
    termo = termo.strip()
    leituras = [dict(r) for r in conn.execute(ULTIMAS + """
        SELECT t.empresa,t.cliente,t.contrato,t.tipo,t.inicio,t.fim,t.estado,t.erro,t.quantidade,t.em,
               c.em ultimo_sucesso,c.inicio de,c.fim ate
        FROM ult JOIN omie_leituras t ON t.id=tentativa LEFT JOIN omie_leituras c ON c.id=completa
        ORDER BY t.empresa,t.cliente,t.tipo""")]
    resposta = dict(leituras=leituras, locais=[], documentos=[], truncado=False)
    if not termo:
        return resposta
    locais = conn.execute("""
        SELECT DISTINCT o.os,o.cliente,a.cliente_id,a.soulmv FROM os o LEFT JOIN referencias_auvo a USING(os)
        WHERE o.os=? OR a.externo=? OR EXISTS(SELECT 1 FROM json_each(a.soulmv) WHERE value=?)
        OR EXISTS(SELECT 1 FROM pedido_numeros p WHERE p.os=o.os AND p.numero=?) ORDER BY o.os LIMIT 101""",
        (termo,) * 4).fetchall()
    for r in locais[:100]:
        nums = [n[0] for n in conn.execute("SELECT numero FROM pedido_numeros WHERE os=?", (r["os"],))]
        resposta["locais"].append(dict(r, soulmv=json.loads(r["soulmv"] or "[]"), numeros=nums))
    docs = conn.execute(ULTIMAS + """
        SELECT d.id,d.tipo,d.empresa,d.codigo,d.numero,d.pedido_pai,d.parceiro,l.cliente,l.contrato,
               (tentativa=completa) atual
        FROM ult JOIN omie_documentos d ON d.leitura=completa JOIN omie_leituras l ON l.id=d.leitura
        WHERE ? IN (d.numero,d.codigo,d.integracao,d.pedido_pai)
        OR EXISTS(SELECT 1 FROM json_tree(d.refs) WHERE atom=?)
        OR EXISTS(SELECT 1 FROM omie_vinculos v WHERE v.documento=d.id AND v.os=? AND v.estado<>'desatualizado')
        ORDER BY d.tipo,d.codigo LIMIT 101""", (termo,)*3).fetchall()
    for d in docs[:100]:
        vinculos = [dict(v) for v in conn.execute(
            "SELECT id,os,estado,evidencia,versao FROM omie_vinculos WHERE documento=? ORDER BY os", (d["id"],))]
        resposta["documentos"].append(dict(d, vinculos=vinculos))
    resposta["truncado"] = max(len(locais), len(docs)) > 100
    return resposta


def revisar(conn, identificador, versao, decisao, quem):
    if decisao not in ("confirmado", "rejeitado"):
        return False
    with banco.Transacao(conn):
        r = conn.execute(ULTIMAS + """
            SELECT v.*,d.empresa,d.codigo,d.tipo,d.numero,d.leitura
            FROM ult JOIN omie_documentos d ON d.leitura=completa JOIN omie_vinculos v ON v.documento=d.id
            WHERE v.id=? AND v.versao=? AND v.estado='pendente' AND tentativa=completa""",
            (identificador, versao)).fetchone()
        if not r:
            return False
        conn.execute("UPDATE omie_vinculos SET estado=?,versao=versao+1 WHERE id=?", (decisao, identificador))
        banco.evento(conn, r["os"], "conferencia_omie", quem, dados=dict(r, decisao=decisao))
        return True
