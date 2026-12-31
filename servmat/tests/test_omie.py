"""Casos sintéticos. O transporte é sempre injetado, sem acesso ao ERP."""
import json
from datetime import date

import pytest
from conftest import entrar, INTEG
from servmat import banco, coleta, observacao, omie, pedidos

CONTA = omie.Conta("demo", "chave-teste", "segredo-teste", "TESTE", "88", ("42",), "CT", ("77",))
DIA = date(2026, 1, 1)


def os_local(conn, num="100001", cliente=42, ref="SOUL MV 003222"):
    linha = coleta.mapear(dict(taskID=num, customerId=cliente, customerDescription="TESTE", taskStatus=5,
                              externalId="A-" + num, report=ref), {"clientes": {"TESTE": ["TESTE"]}})
    coleta.gravar(conn, linha, coleta.Relatorio())


def venda(doc=1, obs="SOULMV: 003222", parceiro=88):
    return {"cabecalho": dict(codigo_pedido=doc, numero_pedido=f"000{doc}", codigo_cliente=parceiro),
            "observacoes": {"obs_venda": obs}}


def pagina(itens, pag=1, pags=1, total=None, tipo="venda"):
    return 200, json.dumps({"pagina": pag, "total_de_paginas": pags, "registros": len(itens),
                            "total_de_registros": len(itens) if total is None else total,
                            omie.OPERACOES[tipo][2]: itens}).encode()


def ler(*paginas):
    fila = iter(paginas)
    return omie.listar(CONTA, "venda", DIA, DIA, lambda *_: next(fila))


def test_paginacao():
    assert [d["numero"] for d in ler(pagina([venda()], 1, 2, 2), pagina([venda(2)], 2, 2, 2))] == ["0001", "0002"]
    assert ler(pagina([], pags=0)) == []
    with pytest.raises(omie.Falha, match="duplicado"):
        ler(pagina([venda()], 1, 2, 2), pagina([venda()], 2, 2, 2))
    with pytest.raises(omie.Falha, match="incompleto"):
        ler(pagina([venda()], 1, 2, 2), pagina([], 2, 2, 2))
    with pytest.raises(omie.Falha, match="parametros"):
        omie.listar(CONTA, "IncluirPedido", DIA, DIA, lambda *_: pytest.fail("escrita"))
    with pytest.raises(omie.Falha, match="parametros"):
        omie.listar(CONTA, "os", DIA, date(2026, 2, 1), lambda *_: pytest.fail("janela"))
    assert "segredo-teste" not in repr(CONTA)
    with pytest.raises(omie.Falha, match="desligado"):
        omie.Conta.carregar({})
    with pytest.raises(omie.Falha, match="configuracao"):
        omie.Conta.carregar({"SERVMAT_OMIE_OBSERVAR": "1"})


@pytest.mark.parametrize("resposta,erro", [
    ((401, b""), "autenticacao"), ((403, b""), "permissao"), ((429, b""), "limite"),
    ((500, b'{"faultstring":"App_Key segredo-teste"}'), "autenticacao"),
    ((200, b'{"faultcode":1}'), "falha_erp"), ((404, b""), "http"),
    ((200, b"{}"), "formato"), (pagina([{}]), "formato"),
    (pagina([venda(parceiro=89)]), "cliente_divergente"),
    (pagina([], total=1), "incompleto"), (pagina([], pag=2), "incompleto")
])
def test_falhas(resposta, erro):
    with pytest.raises(omie.Falha) as falha:
        ler(resposta)
    assert str(falha.value) == erro


def test_quatro_operacoes():
    respostas = {
        "ListarPedidos": pagina([venda()]),
        "PesquisarPedCompra": (200, json.dumps(dict(nPagina=1, nTotalPaginas=1, nTotalRegistros=2,
            pedidos_pesquisa=[dict(cabecalho_consulta=dict(nCodPed=i, nCodFor=i, cNumero="01"))
                              for i in (77, 78)])).encode()),
        "ListarOS": pagina([dict(Cabecalho=dict(nCodOS=7, cNumOS="02", nCodCli=88))], tipo="os"),
        "ListarNF": pagina([dict(compl=dict(nIdNF=5, nIdPedido=1), ide=dict(nNF="03", tpNF="1"),
                                 nfDestInt=dict(nCodCli=88))], tipo="nfe"),
    }

    def transporte(url, corpo):
        assert url.startswith("https://app.omie.com.br/api/v1/")
        assert corpo["app_key"] == CONTA.chave and corpo["app_secret"] == CONTA.segredo
        return respostas.pop(corpo["call"])

    for tipo in omie.OPERACOES:
        doc, = omie.listar(CONTA, tipo, DIA, DIA, transporte)
        assert doc["tipo"] == tipo
        if tipo == "nfe":
            assert doc["pedido_pai"] == "1"
    assert not respostas


def test_importacao_e_migracao(cliente, conn):
    os_local(conn)
    h = entrar(cliente, "hely")
    registro = "/api/pedidos/100001/compra/registro"
    assert cliente.post(registro, headers=h, json={"campos": {"pedido_num": "01"}}).status_code == 200
    conn.execute("DELETE FROM pedido_numeros WHERE os='100001'")
    banco.criar(conn)
    banco.criar(conn)

    def enviar(linhas, status):
        r = cliente.post("/api/integracao/comercial", headers={"Authorization": "Bearer " + INTEG},
                         json={"registros": linhas})
        assert r.status_code == status
        return r.json()

    valido = dict(os="100001", tipo="compra", pedido_num="02", vinculo="vinculado")
    assert enviar([], 422)["estado"] == "vazio"
    assert enviar([{}], 422)["estado"] == "falhou"
    assert enviar([valido, {}], 207)["estado"] == "parcial"
    assert not conn.execute("SELECT * FROM integracoes").fetchall()
    assert enviar([valido], 200)["inalteradas"] == 1
    assert enviar([dict(valido, nf="outra")], 422)["estado"] == "falhou"
    p = cliente.get("/api/pedidos").json()
    i = p["integracoes"]["comercial"]
    assert i["estado"] == "falhou" and i["ultima_em"]
    l, = [x for x in p["linhas"] if x["os"] == "100001"]
    assert l["numeros"] == ["01", "02"] and l["pedido_num"] == "01" and not l["vinculo"]
    assert not l["itens"] and not l["pode_solicitar"] and not l["pode_cobrar"]
    assert cliente.post(registro, headers=h, json={"campos": {"pedido_num": ""}}).status_code == 422
    assert not pedidos.situacao_para_etapas(conn, "100001")["vinculo"]


def test_rollback_registro(conn):
    os_local(conn)

    def falhar(*args):
        raise RuntimeError

    with pytest.raises(RuntimeError):
        pedidos.registrar_manual(conn, "100001", "compra", {"pedido_num": "001"}, "teste", falhar)
    assert not conn.execute("SELECT * FROM pedidos WHERE os='100001'").fetchall()


def test_conferencia(cliente, conn):
    for num in ("100001", "100002"):
        os_local(conn, num)
    os_local(conn, "100003", 99)
    os_local(conn, "100004", ref="apenas 003222")
    busca = "/api/omie/buscar"
    termo = {"termo": "003222"}
    assert cliente.post(busca, json=termo).status_code == 401
    h = entrar(cliente, "renato")
    assert cliente.post(busca, headers=h, json=termo).status_code == 403
    assert cliente.post("/api/omie/vinculos/1", headers=h, json={"versao": 1, "decisao": "confirmado"}).status_code == 403
    h = entrar(cliente, "hely")
    assert cliente.post(busca, json=termo).status_code == 403

    def consultar():
        return cliente.post(busca, headers=h, json=termo).json()

    def sync(*paginas):
        fila = iter(paginas)
        return observacao.sincronizar(conn, CONTA, "venda", DIA, DIA, lambda *_: next(fila))

    assert not consultar()["leituras"]
    dados = pagina([venda(), venda(2), venda(3, "cliente 003222")])
    assert sync(dados)["quantidade"] == 3
    r = consultar()
    assert len(r["documentos"]) == 2
    assert all({v["os"] for v in d["vinculos"]} == {"100001", "100002"} for d in r["documentos"])
    assert len(observacao.buscar(conn, "100001")["documentos"]) == 2
    v = r["documentos"][0]["vinculos"][0]

    def confirmar():
        return cliente.post(f"/api/omie/vinculos/{v['id']}", headers=h,
                            json={"versao": v["versao"], "decisao": "confirmado"}).status_code

    assert sync(pagina([venda(4)], 1, 2, 2), (401, b""))["erro"] == "autenticacao"
    assert confirmar() == 409
    assert consultar()["leituras"][0]["ultimo_sucesso"] == r["leituras"][0]["ultimo_sucesso"]
    assert not observacao.buscar(conn, "0004")["documentos"]
    sync(dados)
    assert confirmar() == 200
    assert confirmar() == 409
    sync(dados)
    assert consultar()["documentos"][0]["vinculos"][0]["estado"] == "confirmado"
    os_local(conn, "100001", ref="alterado")
    assert consultar()["documentos"][0]["vinculos"][0]["estado"] == "desatualizado"
    assert sync(pagina([]))["estado"] == "vazio"
    assert not consultar()["documentos"]
    assert not conn.execute("SELECT * FROM pedidos WHERE os='100001'").fetchall()
    assert not conn.execute("SELECT * FROM envios").fetchall()


@pytest.mark.parametrize("status,ids,total,completa", [
    (404, [], 0, False), (200, [1], 2, False), (200, [1, 1], 2, False),
    (200, [], 0, True), (200, [1, 2], 2, True)
])
def test_central(status, ids, total, completa):
    from servmat.central import Central

    def transporte(*args):
        return status, json.dumps({"result": {"entityList": [{"taskID": i} for i in ids],
                                              "pagedSearchReturnData": {"totalItems": total}}}).encode()

    r = Central("https://example.invalid", "teste", transporte=transporte).listar_tarefas(DIA, DIA, "taskID")
    assert r.completa is completa
    assert len(r.tarefas) == len(set(ids))


def test_sem_envio_mesmo_se_tela_desatualizada(conn, cfg):
    from servmat import envio

    os_local(conn)
    for num in ("0001", "0002"):
        pedidos.registrar_manual(conn, "100001", "compra", {"pedido_num": num}, "teste")
    with pytest.raises(envio.SemItensParaEnvio, match="vários pedidos"):
        envio.solicitar(conn, cfg.envio, "100001", "compra", "cobranca", "teste", "simulado")
    assert conn.execute("SELECT count(*) FROM envios").fetchone()[0] == 0


def test_restauracao(tmp_path):
    import sqlite3
    from contextlib import closing

    arquivo = tmp_path / "origem.sqlite"
    copia = tmp_path / "backup.sqlite"
    restaurado = tmp_path / "restaurado.sqlite"
    with closing(banco.conectar(arquivo)) as origem:
        origem.executescript(banco.ESQUEMA)
        origem.execute("INSERT INTO os(os,cliente,coletada_em,atualizada_em) VALUES('100001','TESTE','x','x')")
        origem.execute("INSERT INTO pedidos(os,tipo,pedido_num,atualizado_em) VALUES('100001','compra','0001','x')")
        with closing(sqlite3.connect(copia)) as backup:
            origem.backup(backup)
        banco.criar(origem)
        banco.criar(origem)
        pedidos.registrar_manual(origem, "100001", "compra", {"pedido_num": "0002"}, "teste")
        assert origem.execute("SELECT count(*) FROM pedido_numeros").fetchone()[0] == 2
        assert not origem.execute("PRAGMA foreign_key_check").fetchall()
    with closing(sqlite3.connect(copia)) as backup, closing(sqlite3.connect(restaurado)) as volta:
        backup.backup(volta)
        assert volta.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert volta.execute("SELECT pedido_num FROM pedidos").fetchall() == [("0001",)]
        assert not volta.execute("SELECT 1 FROM sqlite_master WHERE name='pedido_numeros'").fetchall()


def test_conflito_de_escopo(conn):
    from dataclasses import replace

    os_local(conn)
    for conta, esperado in [(CONTA, "sucesso"), (replace(CONTA, contrato="OUTRO"), "falhou")]:
        resposta = observacao.sincronizar(conn, conta, "venda", DIA, DIA, lambda *_: pagina([venda()]))
        assert resposta["estado"] == esperado
    d, = observacao.buscar(conn, "0001")["documentos"]
    assert d["contrato"] == "CT" and len(d["vinculos"]) == 1


def test_timeout_sem_segredo():
    def transporte(*args):
        raise TimeoutError("segredo-teste")

    with pytest.raises(omie.Falha) as falha:
        omie.listar(CONTA, "os", DIA, DIA, transporte)
    assert str(falha.value) == "rede"
