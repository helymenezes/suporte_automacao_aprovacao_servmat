"""Leitor periódico independente. Nenhuma credencial passa pelo OpenClaw."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from . import banco, observacao, omie


def parametros(env):
    if env.get("SERVMAT_OMIE_ROTINA") != "1":
        raise omie.Falha("desligado")
    conta = omie.Conta.carregar(env)
    if not conta.fornecedores or not conta.campo_os or not conta.contrato_compra or not conta.contrato:
        raise omie.Falha("escopo_incompleto")
    try:
        dias = int(env.get("SERVMAT_OMIE_DIAS", "7"))
        minutos = int(env.get("SERVMAT_OMIE_INTERVALO_MIN", "60"))
    except ValueError:
        raise omie.Falha("intervalo_invalido") from None
    if not 1 <= dias <= 31 or not 15 <= minutos <= 1440:
        raise omie.Falha("intervalo_invalido")
    caminho = Path(env.get("SERVMAT_BANCO", ""))
    if not caminho.is_absolute() or not caminho.is_file():
        raise omie.Falha("banco_ausente")
    return conta, caminho, dias, minutos


def ciclo(conn, conta, dias, hoje, transporte=None):
    inicio = hoje - timedelta(days=dias - 1)
    resultado = observacao.sincronizar(conn, conta, "compra", inicio, hoje, transporte)
    chave = (conta.empresa, conta.cliente, conta.codigo, conta.contrato)
    ultima = conn.execute(observacao.ULTIMAS + """
        SELECT tentativa,completa,l.em FROM ult LEFT JOIN omie_leituras l ON l.id=completa
        WHERE ult.empresa=? AND ult.cliente=? AND ult.conta=? AND ult.contrato=? AND ult.tipo='compra'""",
        chave).fetchone()
    resultado["ultimo_sucesso"] = ultima["em"]
    if resultado["estado"] != "falhou":
        totais = conn.execute("""
            SELECT count(DISTINCT CASE WHEN v.id IS NULL OR v.estado IN ('pendente','desatualizado')
                         THEN d.id END) pendencias,
                   count(CASE WHEN v.estado='confirmado' AND v.origem=? THEN 1 END) automaticos,
                   count(CASE WHEN v.estado='confirmado' AND v.origem='manual' THEN 1 END) manuais
              FROM omie_documentos d LEFT JOIN omie_vinculos v ON v.documento=d.id WHERE d.leitura=?""",
            (observacao.AUTOMATICO, ultima["completa"])).fetchone()
        resultado.update(dict(totais))
    return resultado


def publicar(diretorio, resumo):
    # Diretório privado do processo. Compartilhar somente o resumo em leitura.
    with tempfile.NamedTemporaryFile("w", dir=diretorio, encoding="utf8", delete=False) as arquivo:
        json.dump(resumo, arquivo)
    os.replace(arquivo.name, diretorio / "omie-status.json")


def main():
    if sys.argv[1:] not in ([], ["--uma-vez"]):
        return 2
    try:
        conta, caminho, dias, minutos = parametros(os.environ)
        pasta = Path(os.environ.get("SERVMAT_OMIE_STATUS_DIR", ""))
        if not pasta.is_absolute() or not pasta.is_dir() or pasta.resolve() == caminho.parent.resolve():
            raise omie.Falha("diretorio_invalido")
    except omie.Falha as erro:
        print(json.dumps({"estado": str(erro)}), flush=True)
        return 2
    while True:
        try:
            with closing(banco.conectar(caminho)) as conn:
                if not conn.execute("SELECT 1 FROM pragma_table_info('omie_vinculos') WHERE name='origem'").fetchone():
                    raise omie.Falha("migracao_pendente")
                resumo = ciclo(conn, conta, dias, datetime.now(banco.FUSO).date())
        except (sqlite3.Error, OSError, omie.Falha):
            resumo = dict(estado="falhou", erro="banco_ou_migracao")
        resumo.update(em=banco.agora(), intervalo_min=minutos, dias=dias)
        print(json.dumps(resumo), flush=True)
        publicar(pasta, resumo)
        if sys.argv[1:]:
            return int(resumo["estado"] == "falhou")
        if resumo.get("erro") in ("autenticacao", "permissao", "banco_ou_migracao"):
            return 1
        time.sleep(minutos * 60)


if __name__ == "__main__":
    raise SystemExit(main())
