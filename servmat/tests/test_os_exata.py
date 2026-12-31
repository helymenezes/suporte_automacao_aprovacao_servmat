"""Correspondência de compra com dados sintéticos e transporte em memória."""
from dataclasses import replace
from datetime import date
import json
from pathlib import Path
import runpy

import pytest

from conftest import entrar
from servmat import banco, coleta, observacao, omie, rotina_omie

CONTA = omie.Conta("exemplo", "simulada", "simulado", "DEMO", "11", ("22",), "CT-01",
                   ("33",), "cObs", "CP-1")
DIA = date(2026, 1, 7)


def compra(codigo=1, texto="O.S. Auvo: 001234", **campos):
    h = dict(nCodPed=codigo, cNumero=f"00{codigo}", cObs=texto, cContrato="CP-1", nCodFor=33)
    return {"cabecalho_consulta": {**h, **campos}}


def resposta(*docs, pagina=1, paginas=1, total=None):
    return 200, json.dumps(dict(nPagina=pagina, nTotalPaginas=paginas,
                                nTotalRegistros=len(docs) if total is None else total,
                                pedidos_pesquisa=docs)).encode()


def inserir(conn, numero, cli=22):
    linha = coleta.mapear(dict(taskID=numero, customerId=cli, customerDescription="DEMO", taskStatus=5,
                              report="SOULMV 555555"), {"clientes": {"DEMO": ["DEMO"]}})
    coleta.gravar(conn, linha, coleta.Relatorio())


def ciclo(conn, *docs, conta=CONTA):
    def transporte(url, corpo):
        assert url == "https://app.omie.com.br/api/v1/produtos/pedidocompra/"
        assert corpo["call"] == "PesquisarPedCompra"
        assert corpo["param"][0]["dDataInicial"] == "01/01/2026"
        return resposta(*docs)
    return rotina_omie.ciclo(conn, conta, 7, DIA, transporte)


@pytest.mark.parametrize("texto", [
    "001234", "Pedido 001234", "NF-e 001234", "SOULMV 001234", "OS Omie 001234", "AUVO 001234",
    "OS 001234-8", "OS 001234/01", "OS 001234A", "cancelar OS 001234", "OS 001234 ou 001235",
    "OS 0000", "OS: 123", "OS 001234; 001235", "os 001234.5", None, 1234,
])
def test_nao_e_os_exata(texto):
    assert not omie.documento("compra", compra(texto=texto), CONTA)["refs"]["compra"]["exatas"]


def test_nm_e_idempotencia(conn):
    for n in ["1234", "001234", "0012345", "001235"]:
        inserir(conn, n)
    docs = [compra(), compra(2, "OS 001234; OS Auvo Nº 001235"), compra(3, "SOULMV 555555"), compra(4, "")]
    for _ in range(2):
        r = ciclo(conn, *docs)
        assert r["automaticos"] == 3 and r["pendencias"] == 2 and r["manuais"] == 0
    assert conn.execute("SELECT count(*) FROM eventos WHERE tipo='conferencia_omie'").fetchone()[0] == 7
    assert len(observacao.buscar(conn, "", True)["documentos"]) == 2
    for n, esperados in [("1234", []), ("001234", ["001", "002"]), ("0012345", []), ("001235", ["002"])]:
        local, = observacao.buscar(conn, n)["locais"]
        assert [p["numero"] for p in local["observados"]] == esperados
        assert not local["numeros"]
    v, = observacao.buscar(conn, "001")["documentos"][0]["vinculos"]
    assert v["estado"] == "confirmado" and v["origem"] == observacao.AUTOMATICO and v["em"]
    assert "cObs" in v["evidencia"] and v["versao"] == 1
    assert conn.execute("SELECT count(*) FROM pedidos").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM envios").fetchone()[0] == 0
    assert conn.execute("SELECT identificacao FROM os WHERE os='001234'").fetchone()[0] == "pendente"


def test_escopo_e_ambiguidades(conn):
    inserir(conn, "001234")
    inserir(conn, "001235", 99)
    docs = [compra(1, cContrato=""), compra(2, cContrato="OUTRO"), compra(3, nCodFor=99),
            compra(4, "OS 001235"), compra(5, "OS 001234, OS 001235"), compra(6, cObsInt="OS 001235")]
    r = ciclo(conn, *docs)
    assert r["automaticos"] == 0 and r["quantidade"] == 4
    assert ciclo(conn, compra(), conta=replace(CONTA, campo_os=""))["automaticos"] == 0
    assert ciclo(conn, compra(), conta=replace(CONTA, empresa="outra"))["automaticos"] == 1
    assert ciclo(conn, compra(), conta=replace(CONTA, cliente="OUTRO"))["erro"] == "escopo_divergente"


def test_mudanca_rejeicao_e_revisao(conn):
    inserir(conn, "001234")
    inserir(conn, "001235")
    ciclo(conn, compra())
    v, = observacao.buscar(conn, "001")["documentos"][0]["vinculos"]
    assert observacao.revisar(conn, v["id"], v["versao"], "rejeitado", "teste")
    assert not observacao.revisar(conn, v["id"], v["versao"], "confirmado", "teste")
    assert ciclo(conn, compra())["automaticos"] == 0
    ciclo(conn, compra(texto="OS 001235"))
    antigo, novo = observacao.buscar(conn, "001")["documentos"][0]["vinculos"]
    assert antigo["decisao"] == "rejeitado" and antigo["estado"] == "desatualizado"
    assert novo["estado"] == "confirmado"
    ciclo(conn, compra())
    antigo, novo = observacao.buscar(conn, "001")["documentos"][0]["vinculos"]
    assert antigo["origem"] == "manual" and antigo["decisao"] == "rejeitado"
    assert novo["estado"] == "desatualizado"
    assert not observacao.buscar(conn, "001234")["locais"][0]["observados"]


def test_manual_ausente_perfis_e_paginas(cliente, conn):
    inserir(conn, "001234")
    inserir(conn, "001235", 99)
    ciclo(conn, compra(texto=""))
    doc, = observacao.buscar(conn, "", True)["documentos"]
    url = f"/api/omie/documentos/{doc['id']}/vinculos"
    dados = {"leitura": doc["leitura"], "os": "001234"}
    assert cliente.post(url, json=dados).status_code == 401
    assert cliente.post(url, json=dados, headers=entrar(cliente, "renato")).status_code == 403
    h = entrar(cliente, "hely")
    assert cliente.post(url, json=dados).status_code == 403
    assert cliente.post(url, json=dict(dados, os="001235"), headers=h).status_code == 409
    assert cliente.post(url, json=dados, headers=h).status_code == 200
    assert cliente.post(url, json=dados, headers=h).status_code == 409
    assert ciclo(conn, compra(texto=""))["manuais"] == 1
    paginas = iter([resposta(compra(2), paginas=2, total=2), resposta(pagina=2, paginas=2, total=2)])
    r = rotina_omie.ciclo(conn, CONTA, 7, DIA, lambda *_: next(paginas))
    assert r["erro"] == "incompleto" and r["ultimo_sucesso"]
    assert not observacao.buscar(conn, "002")["documentos"]
    d, = observacao.buscar(conn, "001")["documentos"]
    assert not d["atual"] and not observacao.revisar(conn, d["vinculos"][0]["id"], 1, "rejeitado", "teste")
    assert ciclo(conn, compra())["automaticos"] == 0
    assert observacao.buscar(conn, "001")["documentos"][0]["vinculos"][0]["decisao"] == "confirmado"


def test_rotina_desligada_e_status(tmp_path):
    with pytest.raises(omie.Falha, match="desligado"):
        rotina_omie.parametros({})
    rotina_omie.publicar(tmp_path, dict(estado="sucesso", em=banco.agora(), intervalo_min=30,
                                       quantidade=3, automaticos=2, livre="omitido"))
    ler = runpy.run_path(str(Path(__file__).parents[2] / "openclaw/skills/servmat-omie/scripts/estado.py"))["ler"]
    resumo = ler(tmp_path / "omie-status.json")
    assert resumo["estado"] == "sucesso" and resumo["automaticos"] == 2 and "livre" not in resumo

def test_revalidacao_numero_conflito_e_versao(conn):
    inserir(conn, "001234")
    ciclo(conn, compra())
    ciclo(conn, compra(cNumero="00088"))
    atual, = observacao.buscar(conn, "00088")["documentos"][0]["vinculos"]
    assert atual["versao"] == 2
    assert not observacao.revisar(conn, atual["id"], 1, "rejeitado", "teste")
    assert ciclo(conn, compra(cObsInt="SOULMV 555556"))["automaticos"] == 0
    assert not observacao.buscar(conn, "001234")["locais"][0]["observados"]


def test_migracao_pr_anterior(tmp_path):
    from contextlib import closing

    with closing(banco.conectar(tmp_path / "antigo.sqlite")) as c:
        c.executescript(banco.ESQUEMA + banco.RASTREIO)
        c.execute("INSERT INTO os(os,cliente,coletada_em,atualizada_em) VALUES('001234','DEMO','x','x')")
        c.execute("INSERT INTO omie_documentos(id,empresa,tipo,codigo) VALUES(1,'demo','compra','1')")
        c.execute("INSERT INTO omie_vinculos(documento,os,estado) VALUES(1,'001234','rejeitado')")
        banco.criar(c)
        banco.criar(c)
        v, = c.execute("SELECT * FROM omie_vinculos").fetchall()
        assert v["origem"] == "manual" and v["decisao"] == "rejeitado" and v["em"] is None
        assert not c.execute("PRAGMA foreign_key_check").fetchall()


def test_rotina_cli(conn, cfg, tmp_path, monkeypatch):
    import sys

    pasta = tmp_path / "resumo"
    pasta.mkdir()
    inserir(conn, "001234")
    for nome, valor in dict(ROTINA="1", OBSERVAR="1", EMPRESA="exemplo", CLIENTE="DEMO", COD_CLIENTE="11",
                            APP_KEY="teste", APP_SECRET="simulado", AUVO_CLIENTES="22", CONTRATO="CT-01",
                            FORNECEDORES="33", CAMPO_OS="cObs", CONTRATO_COMPRA="CP-1", STATUS_DIR=str(pasta)).items():
        monkeypatch.setenv("SERVMAT_OMIE_" + nome, valor)
    monkeypatch.setenv("SERVMAT_BANCO", str(cfg.banco))
    monkeypatch.setattr(sys, "argv", ["rotina_omie", "--uma-vez"])
    monkeypatch.setattr(omie, "_enviar", lambda *_: resposta(compra()))
    assert rotina_omie.main() == 0
    arquivo = (pasta / "omie-status.json").read_text()
    assert json.loads(arquivo)["automaticos"] == 1
    assert "simulado" not in arquivo and "001234" not in arquivo
    monkeypatch.setenv("SERVMAT_OMIE_INTERVALO_MIN", "1")
    assert rotina_omie.main() == 2
