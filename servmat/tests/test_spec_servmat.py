from __future__ import annotations

import asyncio
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import httpx
import pytest

from conftest import AGENTE, RUN, entrar
from servmat import agente, audio, banco, envio, regras
from servmat.api import COOKIE, montar_painel
from servmat.central import Central
from test_agente import CAT, item, nova_os
from test_api import _item, decidir
from test_pedidos import aprovar_os, cfg_real, linha


def test_audio_em_thread_e_corpo_em_stream(cliente, cfg, monkeypatch):
    h = entrar(cliente, "hely")
    _, it = _item(cliente, "82150519", "Condensador")
    inicio, liberar = threading.Event(), threading.Event()

    def transcrever(*_):
        inicio.set()
        assert liberar.wait(2), "a transcrição não pode bloquear o loop"
        return "Áudio processado"

    monkeypatch.setattr(audio, "transcrever", transcrever)
    monkeypatch.setattr(audio, "MAX_BYTES", 8)

    async def testar():
        rota = f"/api/itens/{it['id']}/audio"
        async def trechos_acima_do_limite():
            yield b"12345"
            yield b"6789"

        transporte = httpx.ASGITransport(app=cliente.app)
        async with httpx.AsyncClient(transport=transporte, base_url="http://teste",
                                     cookies=dict(cliente.cookies)) as cli:
            headers = {**h, "Content-Type": "audio/ogg"}
            assert (await cli.post(rota, headers=headers, content=trechos_acima_do_limite())).status_code == 413
            assert (await cli.post(rota, headers={**headers, "Content-Length": "1"},
                                   content=trechos_acima_do_limite())).status_code == 413
            assert not cfg.pasta_audios.exists()
            upload = asyncio.create_task(cli.post(rota, headers=headers, content=b"teste"))
            try:
                pronto = await asyncio.to_thread(inicio.wait, 1)
                assert pronto and not upload.done()
                assert (await asyncio.wait_for(cli.get("/health"), 1)).json() == {"ok": True}
            finally:
                liberar.set()
            assert (await upload).json()["transcricao"] == "Áudio processado"

    asyncio.run(testar())


def test_duas_devolucoes_compartilham_rodada_e_stale_falha(cliente):
    h = entrar(cliente, "hely")
    os_num = "71741916"
    a = {"Authorization": f"Bearer {AGENTE}"}
    s, it = _item(cliente, os_num, "Filtro secador")
    assert decidir(cliente, h, it, "devolver", "primeiro motivo").status_code == 200
    def ler():
        return next(p for p in cliente.get("/api/agente/pendentes", headers=a).json()["pendentes"] if p["os"] == os_num)
    primeiro = ler()
    outro = next(i for i in s["itens"] if i["id"] != it["id"])
    assert decidir(cliente, h, outro, "devolver", "segundo motivo").status_code == 200
    ambos = ler()
    assert ambos["rodada"] == primeiro["rodada"] == 2
    assert ambos["devolucoes_do_nivel_1"] == ["primeiro motivo", "segundo motivo"]
    payload = {"os": os_num, "rodada": primeiro["rodada"], "relato_hash": primeiro["relato_hash"],
               "devolucao_versao": primeiro["devolucao_versao"], "itens": [],
               "sem_itens": True, "motivo": "Itens já conferidos"}
    assert cliente.post("/api/agente/identificacoes", headers=a, json=payload).status_code == 409
    payload["devolucao_versao"] = ambos["devolucao_versao"]
    assert cliente.post("/api/agente/identificacoes", headers=a, json=payload).status_code == 200
    terceiro = next(i for i in s["itens"] if i["id"] not in (it["id"], outro["id"]))
    assert decidir(cliente, h, terceiro, "devolver", "após nova identificação").status_code == 200
    p = ler()
    assert p["rodada"] == 3
    assert p["devolucoes_do_nivel_1"] == ["após nova identificação"]


def test_nova_solicitacao_inclui_apenas_novos_itens_e_preserva_idempotencia(cliente, conn):
    os_num = "82150519"
    aprovar_os(cliente, os_num)
    h = entrar(cliente, "hely")
    url = f"/api/pedidos/{os_num}/compra/solicitar"
    p1 = cliente.post(url, headers=h, json={"urgencia": 2}).json()
    assert p1["estado"] == "SIMULADO"
    assert cliente.post(url, headers=h, json={"urgencia": 2}).status_code == 422
    cur = conn.execute("INSERT INTO itens (os,item,natureza,situacao,qtd,cls,conf,fase,rota_versao,sugerido_por,criado_em) "
                       "VALUES (?, 'Motor adicional', 'Peça', 'Necessário', '2 un', 'Pedido de compra', 'Alta', "
                       "'whats', 1, 'teste', ?)", (os_num, banco.agora()))
    assert linha(cliente, os_num, "compra")["pode_solicitar"]
    p2 = cliente.post(url, headers=h, json={"urgencia": 2}).json()
    assert p2["id"] != p1["id"]
    assert p2["itens_ids"] == f"[{cur.lastrowid}]"
    assert "Motor adicional" in p2["texto"] and "Condensador" not in p2["texto"]
    assert cliente.post(url, headers=h, json={"urgencia": 2}).status_code == 422
    assert conn.execute("SELECT count(*) FROM envios").fetchone()[0] == 2


def test_pendente_antigo_aparece_incerto_e_nunca_reenvia(cliente, conn):
    os_num = "82150519"
    aprovar_os(cliente, os_num)
    h = entrar(cliente, "hely")
    url = f"/api/pedidos/{os_num}/compra/solicitar"
    passado = (datetime.now(banco.FUSO) - timedelta(minutes=6)).isoformat(timespec="seconds")
    cur = conn.execute("INSERT INTO envios (chave, os, tipo, acao, destino, texto, estado, quem, criado_em, atualizado_em) "
                       "VALUES (?, ?, 'compra', 'solicitacao', 'teste', 'teste', 'PENDENTE', 'hely', ?, ?)",
                       (f"solicitacao:{os_num}:compra:1", os_num, passado, passado))
    e = linha(cliente, os_num, "compra")
    assert [x["id"] for x in e["confere_envios"]] == [cur.lastrowid]
    assert not e["pode_solicitar"]
    assert cliente.post(url, headers=h, json={"urgencia": 2}).status_code == 422
    assert conn.execute("SELECT count(*) FROM envios").fetchone()[0] == 1
    r = cliente.post(f"/api/envios/{cur.lastrowid}/conferir", headers=h, json={"decisao": "entregue"})
    assert r.json()["estado"] == "ENVIADO"
    legacy = linha(cliente, os_num, "compra")
    assert legacy["solicitacao_legada_sem_escopo"] and not legacy["pode_solicitar"]


def test_reuso_de_id_nao_perde_uma_nova_geracao(cliente, conn):
    os_num = "82150519"
    aprovar_os(cliente, os_num)
    h = entrar(cliente, "hely")
    url = f"/api/pedidos/{os_num}/compra/solicitar"
    anterior = cliente.post(url, headers=h, json={"urgencia": 2}).json()
    it = conn.execute("SELECT id FROM itens WHERE os = ?", (os_num,)).fetchone()[0]
    conn.execute("DELETE FROM itens WHERE id = ?", (it,))
    conn.execute("INSERT INTO itens (id,os,item,natureza,situacao,qtd,cls,conf,fase,rota_versao,sugerido_por,criado_em) "
                 "VALUES (?, ?, 'Outro motor', 'Peça', 'Necessário', '2 un', 'Pedido de compra', 'Alta', "
                 "'whats', 1, 'teste', ?)", (it, os_num, banco.agora()))
    depois = cliente.post(url, headers=h, json={"urgencia": 2}).json()
    assert depois["estado"] == "SIMULADO" and depois["id"] != anterior["id"]
    assert depois["itens_ids"] == anterior["itens_ids"]
    assert depois["itens_geracoes"] != anterior["itens_geracoes"]


def test_solicitacoes_concorrentes_nao_enviam_duas_vezes(cliente, conn, cfg):
    os_num = "82150519"
    aprovar_os(cliente, os_num)
    inicio, fim = threading.Event(), threading.Event()
    class WahaFalso:
        def chat_id(self, telefone):
            return "teste"
        def enviar_texto(self, chat, texto):
            inicio.set()
            assert fim.wait(2), "transporte falso não foi desbloqueado"
            return "teste"
    def disparar():
        c = banco.conectar(cfg.banco)
        try:
            return envio.solicitar(c, cfg_real(), os_num, "compra", "solicitacao", "hely", None, WahaFalso())
        finally:
            c.close()
    with ThreadPoolExecutor(max_workers=1) as pool:
        pendente = pool.submit(disparar)
        try:
            assert inicio.wait(1)
            with pytest.raises(envio.SemItensParaEnvio, match="precisa de confirmação"):
                disparar()
        finally:
            fim.set()
        assert pendente.result(timeout=2)["estado"] == "ENVIADO"
    assert conn.execute("SELECT count(*) FROM envios").fetchone()[0] == 1


def test_evidencia_exige_trecho_relevante_na_mesma_fonte(conn):
    o = nova_os(conn, relato="gás recolhido antes da troca de filtro secador", utilizou="contatora")
    for ev, expected in [
        ("gás", "duas palavras"),
        ("recolhido antes", "palavra do item"),
        ("secador contatora", "não está no relato"),
    ]:
        with pytest.raises(agente.ErroIdentificacao, match=expected):
            agente.validar({"itens": [item(evidencia=ev)]}, o, CAT)
    assert agente.validar({"itens": [item(evidencia="filtro secador")]}, o, CAT)[0]


def test_logout_e_troca_invalidam_cookie_anterior(cliente, conn):
    h = entrar(cliente, "hely")
    velho = cliente.cookies[COOKIE]
    assert cliente.post("/api/logout", headers=h).status_code == 200
    cliente.cookies.set(COOKIE, velho)
    assert cliente.get("/api/eu").status_code == 401
    cliente.cookies.clear()
    entrar(cliente, "hely")
    assert cliente.get("/api/eu").status_code == 200
    conn.execute("UPDATE usuarios SET sessao_versao = sessao_versao+1 WHERE usuario = 'hely'")
    assert cliente.get("/api/eu").status_code == 401


def test_admin_reinicia_item_na_rota_atual_com_evento(cliente, conn):
    h = entrar(cliente, "hely")
    _, it = _item(cliente, "82150519", "Condensador")
    assert decidir(cliente, h, it).status_code == 200
    with banco.Transacao(conn):
        banco.salvar_rota(conn, [
            {"papel": "Novo", "usuario": "celso", "compra": True, "contrato": True, "ativo": True},
        ], "hely")
    _, antes = _item(cliente, "82150519", "Condensador")
    assert antes["pode_migrar_rota"] and antes["nivel_pos"] == 1
    url = f"/api/itens/{it['id']}/rota-atual"
    assert cliente.post(url, headers=entrar(cliente, "renato"), json={"versao": antes["versao"]}).status_code == 403
    h = entrar(cliente, "hely")
    assert cliente.post(url, headers=h, json={"versao": it["versao"]}).status_code == 409
    assert cliente.post(url, headers=h, json={"versao": antes["versao"]}).json()["nivel_pos"] == 0
    _, depois = _item(cliente, "82150519", "Condensador")
    assert depois["rota_versao"] == 2 and depois["nivel_quem"] == "Celso Lima"
    assert cliente.get(f"/api/itens/{it['id']}/eventos").json()[-1]["tipo"] == "rota_migrada"


def test_reclassificacao_nao_aprova_por_rota_sem_nivel(cliente, conn):
    h = entrar(cliente, "hely")
    _, it = _item(cliente, "71741916", "Filtro secador")
    assert it["cls"] == regras.CONTRATO
    with banco.Transacao(conn):
        v = banco.salvar_rota(conn, [
            {"papel": "Confirma", "usuario": "hely", "compra": False, "contrato": True, "ativo": True},
        ], "hely")
        conn.execute("UPDATE itens SET rota_versao = ? WHERE id = ?", (v, it["id"]))
    r = cliente.post(f"/api/itens/{it['id']}/classificacao", headers=h,
                     json={"versao": it["versao"], "cls": regras.PEDIDO})
    assert r.status_code == 422
    assert _item(cliente, "71741916", "Filtro secador")[1]["fase"] == "nivel"


def test_painel_exclui_itens_antigos_e_usa_corte_no_fuso(conn, monkeypatch):
    from servmat import api
    class Hoje(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 13, 12, tzinfo=tz)
    monkeypatch.setattr(api, "datetime", Hoje)
    limite = Hoje.now(banco.FUSO) - timedelta(days=30)
    conn.execute("UPDATE os SET atualizada_em = ?", ((limite - timedelta(seconds=1)).isoformat(),))
    conn.execute("UPDATE os SET atualizada_em = ? WHERE os = '82150519'", (limite.isoformat(),))
    conn.execute("UPDATE itens SET fase = 'fim' WHERE os IN ('82150519','71741916')")
    painel = montar_painel(conn, "hely")
    oss = {s["os"] for s in painel["servicos"]}
    assert "82150519" in oss and "71741916" not in oss
    fim = next(f["qtd"] for f in painel["fases"] if f["chave"] == "fim")
    assert fim == 1


def test_limpeza_de_audio_so_remove_orfao_antigo_em_modo_explicito(conn, tmp_path):
    pasta = tmp_path / "audios"
    ident, antigo = audio.salvar(pasta, b"teste", "audio/ogg")
    _, novo = audio.salvar(pasta, b"teste", "audio/ogg")
    auditado, arquivo_auditado = audio.salvar(pasta, b"teste", "audio/ogg")
    banco.evento(conn, "82150519", "decisao", "hely", dados={"audio": auditado})
    for arq in (antigo, arquivo_auditado):
        os.utime(arq, (1, 1))
    assert audio.limpar_orfaos(pasta, conn) == {"candidatos": [antigo.name], "apagados": []}
    assert antigo.exists() and novo.exists()
    assert audio.limpar_orfaos(pasta, conn, apagar=True)["apagados"] == [antigo.name]
    assert not antigo.exists() and novo.exists() and arquivo_auditado.exists()


def test_central_aceita_host_literal_e_recusa_outro_host_http():
    assert Central("http://central:8080", "teste").base == "http://central:8080"
    with pytest.raises(ValueError, match="host interno autorizado"):
        Central("http://outro-host:8080", "teste")


def test_observabilidade_usa_rotulo_fixo_e_nao_expoe_query(cliente, conn, caplog):
    import json
    import logging
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    o = nova_os(conn)
    r = cliente.post("/api/agente/identificacoes?diagnostico=valor-privado", headers={"Authorization": f"Bearer {AGENTE}"},
                     json={"os": o["os"], "relato_hash": o["relato_hash"], "itens": [item(evidencia="filtro")]})
    assert r.status_code == 422
    status = cliente.get("/run/status", headers={"Authorization": f"Bearer {RUN}"}).json()
    assert status["identificacoes_recusadas_no_processo"] == {"evidencia": 1}
    log = next(json.loads(r.message) for r in caplog.records if '"status": 422' in r.message)
    assert log["rota"] == "/api/agente/identificacoes" and log["os"] == o["os"]
    assert "valor-privado" not in caplog.text and AGENTE not in caplog.text
