import { useEffect, useState } from "react";
import { api } from "../api";
import type { BuscaOmie } from "../tipos";

const nomes: Record<string, string> = {
  venda: "Pedido de venda", compra: "Pedido de compra", os: "OS Omie", nfe: "NF-e de saída",
};

export function Omie() {
  const [dados, setDados] = useState<BuscaOmie>();
  const [texto, setTexto] = useState("");
  const [fila, setFila] = useState(false);
  const [buscado, setBuscado] = useState("");
  const [erro, setErro] = useState("");
  const [ocupado, setOcupado] = useState(true);
  useEffect(() => {
    let ativo = true;
    api.buscarOmie("").then(r => { if (ativo) setDados(r); })
      .catch(() => { if (ativo) setErro("Falha ao carregar as leituras."); })
      .finally(() => { if (ativo) setOcupado(false); });
    return () => { ativo = false; };
  }, []);

  async function buscar(termo: string, pendentes = false, gravar?: () => Promise<unknown>) {
    setOcupado(true);
    setErro("");
    setDados(undefined);
    try {
      if (gravar) await gravar();
      setDados(await api.buscarOmie(termo, pendentes));
      setFila(pendentes);
      setBuscado(termo);
    } catch (e) {
      setErro(e instanceof Error ? e.message : "Falha na consulta. Repita a busca.");
    } finally { setOcupado(false); }
  }

  return (
    <section className="lista" aria-label="Observação do Omie" style={{ flex: "none", padding: 16, overflowWrap: "anywhere" }}>
      <form onSubmit={e => { e.preventDefault(); void buscar(texto.trim()); }}
        style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: 12 }}>
        <h2>Omie · conferência</h2>
        <input type="search" aria-label="OS Auvo, SOULMV ou documento" placeholder="OS Auvo, SOULMV ou documento"
          style={{ minWidth: 245, padding: 8 }} maxLength={120} value={texto}
          onChange={e => { setTexto(e.target.value); setBuscado(""); setFila(false); }} disabled={ocupado} />
        <button className="btn cheio" disabled={ocupado}>{ocupado ? "Consultando…" : "Buscar no espelho local"}</button>
        <button type="button" className="btn" disabled={ocupado} onClick={() => { setTexto(""); void buscar("", true); }}>
          Conferir pendências
        </button>
      </form>
      <p className="sub">Use o número completo. Uma ausência no espelho local não comprova ausência no Omie.
        Conferir um vínculo não autoriza cobrança nem altera o ERP.</p>
      {erro && <p role="alert" className="erro-caixa">{erro}</p>}
      {dados && <div aria-live="polite">
        {Object.entries(nomes).map(([tipo, nome]) => {
          const lista = dados.leituras.filter(l => l.tipo === tipo);
          return lista.length ? lista.map((l, i) => <div key={tipo+i} className="p12">
            <strong>{nome} · {l.empresa} · {l.cliente} {l.contrato}</strong> · {l.inicio} a {l.fim} · {l.estado}
            {l.erro && " (" + l.erro + ")"} {l.quantidade !== null && " · " + l.quantidade + " documento(s)"}
            {l.ultimo_sucesso && " · última consulta completa em " + new Date(l.ultimo_sucesso).toLocaleString("pt-BR") +
              " (" + l.de + " a " + l.ate + ")"}
          </div>) : <div className="p12 sub" key={tipo}>{nome} · sem consulta</div>;
        })}
        {(buscado || fila) && <>
          {!fila && <>
          <h3>Registros locais</h3>
          {!dados.locais.length && <p>Nenhuma OS encontrada no ServMat para este número.</p>}
          {dados.locais.map(o => <div key={o.os}><strong>OS {o.os} · {o.cliente}</strong>
            {o.soulmv.length > 0 && " · SOULMV " + o.soulmv.join(", ")}
            {" · " + (o.numeros.length ? "Pedido " + o.numeros.join(", ") : "Sem pedido comercial registrado")}
            {o.observados.map(p => <div key={p.empresa + "-" + p.codigo}>
              Pedido observado {p.numero} · {p.empresa} · {p.origem}{!p.atual && " · leitura anterior"}
            </div>)}
            {!o.cliente_id && " · identificação do cliente Auvo pendente"}</div>)}
          </>}
          <h3>{fila ? "Pedidos para conferência" : "Documentos observados"}</h3>
          {!dados.documentos.length && <p>Nenhum documento encontrado nas janelas disponíveis.</p>}
          {dados.documentos.map(d => <div key={d.id} style={{ marginBottom: 12 }}>
            <strong>{nomes[d.tipo]} {d.numero}</strong> · {d.empresa} · {d.cliente} {d.contrato} · ID {d.codigo}
            {d.tipo === "compra" ? " · fornecedor " : " · cliente "}{d.parceiro}
            {d.tipo === "compra" && (d.contrato_compra ? " · contrato de compra " + d.contrato_compra :
              " · contrato de compra ausente, confira a origem")}
            {d.pedido_pai && " · ID do pedido de venda " + d.pedido_pai}
            {!d.atual && " · leitura anterior, revisão bloqueada"}
            {!d.vinculos.length && " · sem sugestão de vínculo"}
            {d.vinculos.map(v => <div key={v.id} style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", padding: 6 }}>
              <span>OS {v.os} · {v.evidencia} · {v.estado} · {v.origem}
                {v.em && " · " + new Date(v.em).toLocaleString("pt-BR")}
                {v.decisao && v.estado === "desatualizado" && " · decisão anterior preservada (" + v.decisao + ")"}
              </span>
              {!!d.atual && (v.estado === "pendente" || d.tipo === "compra") && <>
                <button className="btn" disabled={ocupado || (v.origem === "manual" && v.estado === "confirmado")} onClick={() => buscar(buscado, fila, () => api.revisarOmie(v.id, v.versao, "confirmado"))}>Confirmar vínculo</button>
                <button className="btn" disabled={ocupado || (v.origem === "manual" && v.estado === "rejeitado")} onClick={() => buscar(buscado, fila, () => api.revisarOmie(v.id, v.versao, "rejeitado"))}>Rejeitar vínculo</button>
              </>}
            </div>)}
            {!!d.atual && d.tipo === "compra" && <form onSubmit={e => {
              e.preventDefault();
              const os = String(new FormData(e.currentTarget).get("os") || "");
              void buscar(buscado, fila, () => api.associarOmie(d.id, d.leitura, os));
            }} style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <input name="os" required pattern="[0-9]{4,20}" inputMode="numeric" placeholder="OS Auvo completa"
                aria-label={"OS para pedido " + d.numero} />
              <button className="btn" disabled={ocupado}>Vincular manualmente</button>
            </form>}
          </div>)}
          {dados.truncado && <p>Resultado limitado aos primeiros 100 registros por lista.</p>}
        </>}
      </div>}
    </section>
  );
}
