import pytest

from servmat import agente, banco

CAT = {"HGG": {"_incompleto": True, "itens": {"57": "FILTRO SECADOR"}}}


def nova_os(conn, os_="90000001", cliente="HGG", relato="Foi trocado o filtro secador 210x1/2 e precisa trocar a contatora 40A",
            utilizou="Nao"):
    agora = banco.agora()
    conn.execute("INSERT INTO os (os, cliente, relato, utilizou, relato_hash, coletada_em, atualizada_em) "
                 "VALUES (?,?,?,?,?,?,?)", (os_, cliente, relato, utilizou, agente.hash_relato(relato, utilizou), agora, agora))
    return conn.execute("SELECT * FROM os WHERE os = ?", (os_,)).fetchone()


def item(**k):
    base = dict(item="Filtro secador 210 × 1/2", natureza="Peça", situacao="Aplicado", qtd="1 un", cls="Contrato HGG",
                contrato_num=57, conf="Alta", evidencia="trocado o filtro secador 210x1/2")
    base.update(k)
    return base


def test_aceita_e_grava_no_nivel_1(conn):
    o = nova_os(conn)
    r = agente.aplicar(conn, {"os": o["os"], "relato_hash": o["relato_hash"], "itens": [
        item(), item(item="Contatora 220 V 40 A", situacao="Necessário", cls="Pedido de compra", contrato_num=None,
                     conf="Média", evidencia="precisa trocar a contatora 40A")]}, "agente:t", CAT)
    assert r == {"os": "90000001", "repetida": False, "itens": 2, "sem_informacao": False}
    linhas = conn.execute("SELECT * FROM itens WHERE os = '90000001' ORDER BY id").fetchall()
    assert [(x["fase"], x["nivel_pos"]) for x in linhas] == [("nivel", 0), ("nivel", 0)]
    assert linhas[0]["rota_versao"] == 1
    assert linhas[0]["contrato_item"] == "Item do contrato: 57 · FILTRO SECADOR"
    # campo "Nao" + troca aplicada = divergência, mesmo que o agente diga que está coerente
    assert linhas[0]["val_ok"] == 0 and linhas[0]["val_txt"].startswith("Divergência")
    assert conn.execute("SELECT identificacao FROM os WHERE os = '90000001'").fetchone()[0] == "feita"


def test_repeticao_nao_duplica(conn):
    o = nova_os(conn)
    p = {"os": o["os"], "relato_hash": o["relato_hash"], "itens": [item()]}
    agente.aplicar(conn, p, "agente:t", CAT)
    assert agente.aplicar(conn, p, "agente:t", CAT)["repetida"] is True
    assert conn.execute("SELECT COUNT(*) FROM itens WHERE os = '90000001'").fetchone()[0] == 1


def test_recusa_evidencia_inventada(conn):
    o = nova_os(conn)
    with pytest.raises(agente.ErroIdentificacao, match="evidência não está no relato"):
        agente.aplicar(conn, {"os": o["os"], "relato_hash": o["relato_hash"],
                              "itens": [item(evidencia="trocado o compressor")]}, "agente:t", CAT)
    assert conn.execute("SELECT COUNT(*) FROM itens WHERE os = '90000001'").fetchone()[0] == 0


def test_contrato_hgg_so_para_hgg(conn):
    o = nova_os(conn, cliente="IBIS")
    with pytest.raises(agente.ErroIdentificacao, match="só vale para OS do HGG"):
        agente.aplicar(conn, {"os": o["os"], "relato_hash": o["relato_hash"], "itens": [item()]}, "agente:t", CAT)


def test_relato_mudou_conflito(conn):
    o = nova_os(conn)
    with pytest.raises(agente.Conflito):
        agente.aplicar(conn, {"os": o["os"], "relato_hash": "velho", "itens": [item()]}, "agente:t", CAT)


def test_sem_informacao_fica_no_relatorio(conn):
    o = nova_os(conn, relato="Materiais na imagem")
    agente.aplicar(conn, {"os": o["os"], "relato_hash": o["relato_hash"], "itens": [], "sem_informacao": True,
                          "motivo": "lista só na foto anexada"}, "agente:t", CAT)
    it = conn.execute("SELECT * FROM itens WHERE os = '90000001'").fetchone()
    assert (it["fase"], it["natureza"]) == ("relatorio", "Não identificado")


def test_pendentes_traz_relato_e_hash(conn):
    o = nova_os(conn)
    p = agente.pendentes(conn)
    assert [x["os"] for x in p] == ["90000001"]
    assert p[0]["relato_hash"] == o["relato_hash"] and p[0]["ja_registrados"] == []


def test_normalizar_tolera_acento_e_pontuacao():
    assert agente.normalizar("Condesador  muito amassado,") in agente.normalizar("o condesador muito AMASSADO, com...")


def test_contrato_desligado_recusa_contrato(conn):
    conn.execute("UPDATE contratos_cliente SET ligado = 0 WHERE cliente = 'HGG'")
    o = nova_os(conn)
    with pytest.raises(agente.ErroIdentificacao, match="critério de contrato do HGG está desligado"):
        agente.aplicar(conn, {"os": o["os"], "relato_hash": o["relato_hash"], "itens": [item()]}, "agente:t", CAT)



def test_sem_itens_conclui_a_os_sem_aprovacao_e_tira_da_fila(conn, cliente):
    from conftest import entrar
    rel = "Realizado a preventiva mensal com produto bactericida, equipamento funcionando normal"
    o = nova_os(conn, relato=rel, utilizou="")
    r = agente.aplicar(conn, {"os": o["os"], "relato_hash": o["relato_hash"], "itens": [], "sem_itens": True,
                              "motivo": "PMOC de rotina: limpeza e produto bactericida"}, "agente:t", CAT)
    assert r == {"os": "90000001", "repetida": False, "itens": 0, "sem_informacao": False}
    assert conn.execute("SELECT identificacao FROM os WHERE os = '90000001'").fetchone()[0] == "feita"
    assert conn.execute("SELECT COUNT(*) FROM itens WHERE os = '90000001'").fetchone()[0] == 0
    entrar(cliente, "hely")
    p = cliente.get("/api/painel").json()
    assert "90000001" not in [s["os"] for s in p["servicos"]]
    assert p["sem_itens"] == 1


@pytest.mark.parametrize("extra", [
    {"itens": [], "sem_itens": True},
    {"itens": [item()], "sem_itens": True, "motivo": "rotina"},
    {"itens": [], "sem_itens": True, "sem_informacao": True, "motivo": "rotina"},
    {"itens": []},
])
def test_sem_itens_exige_motivo_lista_vazia_e_nao_combina_com_sem_informacao(conn, extra):
    o = nova_os(conn)
    with pytest.raises(agente.ErroIdentificacao):
        agente.validar({"os": o["os"], "relato_hash": o["relato_hash"], **extra}, o, CAT)


def test_reabrir_volta_para_o_agente_na_frente_da_fila_e_preserva_decisao_humana(conn):
    o1 = nova_os(conn, os_="90000001")
    o2 = nova_os(conn, os_="90000002")
    o3 = nova_os(conn, os_="90000003")
    for o in (o1, o2):
        agente.aplicar(conn, {"os": o["os"], "relato_hash": o["relato_hash"], "itens": [item()]}, "agente:t", CAT)
    conn.execute("UPDATE itens SET versao = 2 WHERE os = '90000002'")  # como uma decisão do Hely
    r = agente.reabrir(conn, ["90000001", "90000002", "90000003", "99999999"], "skill mudou", "hely")
    assert r["reabertas"] == ["90000001"]
    assert set(r["recusadas"]) == {"90000002", "90000003", "99999999"}
    assert conn.execute("SELECT COUNT(*) FROM itens WHERE os = '90000001'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM itens WHERE os = '90000002'").fetchone()[0] == 1
    fila = agente.pendentes(conn, 10)
    assert fila[0]["os"] == "90000001" and fila[0]["rodada"] == 2
    assert "90000003" in [x["os"] for x in fila]
    o = fila[0]
    r = agente.aplicar(conn, {"os": o["os"], "relato_hash": o["relato_hash"], "rodada": o["rodada"],
                              "devolucao_versao": o["devolucao_versao"], "itens": [], "sem_itens": True,
                              "motivo": "rotina"}, "agente:t", CAT)
    assert r["repetida"] is False


def test_reabrir_exige_motivo(conn):
    with pytest.raises(ValueError):
        agente.reabrir(conn, ["90000001"], "  ", "hely")


ROTINA = "Realizado a preventiva mensal com produto bactericida, equipamento funcionando normal"


def _estado(conn, os_):
    return conn.execute("SELECT identificacao FROM os WHERE os = ?", (os_,)).fetchone()[0]


def _sem_itens(conn, o, **k):
    return agente.aplicar(conn, {"os": o["os"], "relato_hash": o["relato_hash"], "itens": [], "sem_itens": True,
                                 "motivo": "PMOC de rotina", **k}, "agente:t", CAT)


def test_sem_itens_vale_para_as_pendentes_com_o_mesmo_relato(conn):
    o1 = nova_os(conn, "90000001", relato=ROTINA, utilizou="")
    o2 = nova_os(conn, "90000002", relato=ROTINA, utilizou="")
    nova_os(conn, "90000003", relato=ROTINA, utilizou="", cliente="CAMIL")
    nova_os(conn, "90000004", relato=ROTINA, utilizou="1 correia")
    nova_os(conn, "90000005", relato=ROTINA, utilizou="")
    conn.execute("UPDATE os SET tipo = 'Manutenção Corretiva' WHERE os = '90000005'")
    assert _sem_itens(conn, o1)["reaproveitadas"] == 1
    assert _estado(conn, "90000002") == "feita"
    assert [_estado(conn, x) for x in ("90000003", "90000004", "90000005")] == ["pendente"] * 3
    e = conn.execute("SELECT obs, json_extract(dados, '$.reaproveitada_de') de FROM eventos "
                     "WHERE os = '90000002' AND tipo = 'identificacao_agente'").fetchone()
    assert e["de"] == "90000001" and e["obs"].startswith("Mesmo relato da OS 90000001.")
    # O agente já tinha a cópia na mão: o envio dela vira repetição, não conflito.
    assert _sem_itens(conn, o2) == {"os": "90000002", "repetida": True, "itens": 0}


@pytest.mark.parametrize("payload", [
    {"itens": [item()]},
    {"itens": [], "sem_informacao": True, "motivo": "não diz o que foi feito"},
])
def test_so_sem_itens_e_reaproveitado(conn, payload):
    o = nova_os(conn, "90000001")
    nova_os(conn, "90000002")
    r = agente.aplicar(conn, {"os": o["os"], "relato_hash": o["relato_hash"], **payload}, "agente:t", CAT)
    assert "reaproveitadas" not in r and _estado(conn, "90000002") == "pendente"


@pytest.mark.parametrize("com_decisao", ["90000001", "90000002"])
def test_os_com_decisao_humana_nao_empresta_nem_recebe_resposta(conn, com_decisao):
    o = nova_os(conn, "90000001", relato=ROTINA, utilizou="")
    nova_os(conn, "90000002", relato=ROTINA, utilizou="")
    banco.evento(conn, com_decisao, "decisao", "hely", obs="não cobrar", dados={"acao": "devolver"})
    versao = conn.execute("SELECT max(id) FROM eventos").fetchone()[0] if com_decisao == o["os"] else 0
    assert "reaproveitadas" not in _sem_itens(conn, o, devolucao_versao=versao)
    assert _estado(conn, "90000002") == "pendente"


def test_fila_traz_um_relato_de_cada_e_deixa_as_copias_para_o_fim(conn):
    for n in (1, 2, 3):
        nova_os(conn, f"9000000{n}", relato=ROTINA, utilizou="")
    nova_os(conn, "90000004", relato="Outro relato qualquer", utilizou="")
    nova_os(conn, "90000005", relato=ROTINA, utilizou="")
    conn.execute("UPDATE os SET rodada = 2 WHERE os = '90000005'")  # reaberta continua na frente
    assert [x["os"] for x in agente.pendentes(conn, 10)] == ["90000005", "90000004", "90000001", "90000002", "90000003"]
