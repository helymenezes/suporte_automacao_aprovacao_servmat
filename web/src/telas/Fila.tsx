import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ErroApi } from "../api";
import { Cabecalho } from "../componentes/Cabecalho";
import { classeCls, EtapaAtual, Etapas } from "../componentes/Etapas";
import type { Item, Painel, Servico, Usuario } from "../tipos";

interface Filtros {
  fase: string;
  cliente: string;
  tipo: string;
  cls: string;
  nat: string;
  busca: string;
}
const SEM_FILTRO: Filtros = { fase: "", cliente: "", tipo: "", cls: "", nat: "", busca: "" };
const CONF_SIMB: Record<string, string> = { Alta: "●", Média: "▲", Baixa: "▼" };

function unicos(lista: string[]): string[] {
  return Array.from(new Set(lista.filter(Boolean))).sort();
}

export function Fila({ eu, aoSair }: { eu: Usuario; aoSair: () => void }) {
  const [painel, setPainel] = useState<Painel | null>(null);
  const [erroCarga, setErroCarga] = useState("");
  const [f, setF] = useState<Filtros>(SEM_FILTRO);
  const [abertos, setAbertos] = useState<Set<string>>(new Set());
  const [selId, setSelId] = useState<number | null>(null);
  // Decidir primeiro: o detalhe já abre com o primeiro item da fila.
  const [mostrarDetalhe, setMostrarDetalhe] = useState(true);
  const [obs, setObs] = useState("");
  const [erroAcao, setErroAcao] = useState("");
  const [ocupado, setOcupado] = useState(false);

  const carregar = useCallback(async () => {
    try {
      setPainel(await api.painel());
      setErroCarga("");
    } catch (e) {
      if (e instanceof ErroApi && e.status === 401) return aoSair();
      setErroCarga(e instanceof Error ? e.message : "Falha ao carregar.");
    }
  }, [aoSair]);

  useEffect(() => {
    carregar();
    const t = window.setInterval(carregar, 60_000);
    return () => window.clearInterval(t);
  }, [carregar]);

  const servicos = painel?.servicos ?? [];
  const filtrados = useMemo(() => {
    const q = f.busca.trim().toLowerCase();
    const passaItem = (i: Item) => (!f.fase || i.fase_chave === f.fase) && (!f.cls || i.cls === f.cls) && (!f.nat || i.natureza === f.nat);
    return servicos.filter((s) =>
      (!f.cliente || s.cliente === f.cliente) &&
      (!f.tipo || s.tipo === f.tipo) &&
      (s.itens.length ? s.itens.some(passaItem) : !f.cls && !f.nat && (!f.fase || f.fase === "relatorio")) &&
      (!q || [s.os, s.equipamento, s.area, ...s.itens.map((i) => i.item)].join(" ").toLowerCase().includes(q)));
  }, [servicos, f]);

  // O detalhe só mostra item da lista filtrada (correção feita na VPS em 13/12): filtro que esconde a OS
  // não pode deixar decidir um item fora da vista. Sem escolha, abre no primeiro item da vez de quem está vendo.
  const visiveis = useMemo(() => filtrados.flatMap((s) => s.itens), [filtrados]);
  const sel: Item | undefined = visiveis.find((i) => i.id === selId) ?? visiveis.find((i) => i.minha_vez) ?? visiveis[0];
  const svSel: Servico | undefined = filtrados.find((s) => s.os === sel?.os);
  // Trocar de item (por clique, filtro ou nova versão) não leva a observação nem o erro do item anterior.
  useEffect(() => { setObs(""); setErroAcao(""); }, [sel?.id, sel?.versao]);

  const todosAbertos = filtrados.length > 0 && filtrados.every((s) => abertos.has(s.os));
  const totalItens = filtrados.reduce((t, s) => t + s.itens.length, 0);
  const filtrando = Object.values(f).some(Boolean);

  const alternar = (os: string) => {
    const n = new Set(abertos);
    if (n.has(os)) n.delete(os);
    else n.add(os);
    setAbertos(n);
  };
  const apresentar = (s: Servico) => {
    if (s.itens.length && sel?.os !== s.os) setSelId(s.itens[0].id);
    setMostrarDetalhe(true);
    setErroAcao("");
  };
  const escolherItem = (i: Item) => {
    setSelId(i.id);
    setMostrarDetalhe(true);
    setObs("");
    setErroAcao("");
  };

  async function acao(fn: () => Promise<unknown>) {
    setOcupado(true);
    setErroAcao("");
    try {
      await fn();
      setObs("");
      await carregar();
    } catch (e) {
      setErroAcao(e instanceof Error ? e.message : "Falha.");
      if (e instanceof ErroApi && e.status === 409) await carregar();
    } finally {
      setOcupado(false);
    }
  }

  const clientes = unicos(servicos.map((s) => s.cliente));
  const tipos = unicos(servicos.map((s) => s.tipo));

  return (
    <div style={{ minHeight: "100vh" }}>
      <Cabecalho eu={eu} aoSair={aoSair} pilulas={painel && <>
        <span className="pilula">Atualizado às {new Date(painel.gerado_em).toLocaleTimeString("pt-BR", { timeStyle: "short" })}</span>
        {painel.aguardando_agente > 0 && <span className="pilula aviso">{painel.aguardando_agente} OS com o agente</span>}
      </>} />

      <main className="fila">
        {erroCarga && <p className="erro-caixa" role="alert">{erroCarga}</p>}

        <section aria-label="Filtrar por fase" className="fases">
          {(painel?.fases ?? []).map((fa) => (
            <button key={fa.chave} type="button" className="fase" aria-pressed={f.fase === fa.chave}
              onClick={() => setF({ ...f, fase: f.fase === fa.chave ? "" : fa.chave })}>
              <span>{fa.nome}</span>
              <span className={`qtd num${fa.qtd ? "" : " zero"}`}>{fa.qtd}</span>
            </button>
          ))}
        </section>

        <section aria-label="Filtros" className="barra-filtros">
          <div className="campo largo">
            <label htmlFor="f-busca" className="sr">Buscar por OS, equipamento, área ou item</label>
            <input id="f-busca" type="search" value={f.busca} placeholder="Buscar OS, equipamento, área ou item"
              onChange={(e) => setF({ ...f, busca: e.target.value })} />
          </div>
          <div className="campo">
            <label htmlFor="f-cliente" className="sr">Cliente</label>
            <select id="f-cliente" value={f.cliente} onChange={(e) => setF({ ...f, cliente: e.target.value })}>
              <option value="">Todos os clientes</option>
              {clientes.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          </div>
          <div className="campo">
            <label htmlFor="f-tipo" className="sr">Tipo de OS</label>
            <select id="f-tipo" value={f.tipo} onChange={(e) => setF({ ...f, tipo: e.target.value })}>
              <option value="">Todos os tipos de OS</option>
              {tipos.map((t) => <option key={t} value={t}>{t}</option>)}
            </select>
          </div>
          <div className="campo">
            <label htmlFor="f-cls" className="sr">Classificação</label>
            <select id="f-cls" value={f.cls} onChange={(e) => setF({ ...f, cls: e.target.value })}>
              <option value="">Todas as classificações</option>
              <option>Contrato HGG</option>
              <option>Pedido de compra</option>
              <option>A definir</option>
            </select>
          </div>
          <div className="campo">
            <label htmlFor="f-nat" className="sr">Natureza</label>
            <select id="f-nat" value={f.nat} onChange={(e) => setF({ ...f, nat: e.target.value })}>
              <option value="">Peça, material e serviço</option>
              <option>Peça</option>
              <option>Material</option>
              <option>Serviço</option>
            </select>
          </div>
          {filtrando && <button type="button" className="btn sem-borda peq" onClick={() => setF(SEM_FILTRO)}>Limpar filtros</button>}
        </section>

        <div className="grade">
          <section aria-labelledby="titulo-lista" className="lista">
            <div className="lista-topo">
              <h2 id="titulo-lista" className="sub" style={{ fontSize: "var(--t-body)", fontWeight: 500 }}>
                {filtrados.length} serviços · {totalItens} itens
              </h2>
              <button type="button" className="btn sem-borda peq" aria-pressed={todosAbertos}
                onClick={() => setAbertos(todosAbertos ? new Set() : new Set(filtrados.map((s) => s.os)))}>
                {todosAbertos ? "Recolher etapas" : "Ver etapas de todos"}
              </button>
            </div>
            <div className="rolagem">
              <div className="tabela">
                <div className="cab-sv">
                  <span style={{ paddingLeft: 30 }}>OS</span><span>Equipamento</span><span>Item sugerido</span>
                  <span>Classificação</span><span>Fase</span>
                </div>
                {filtrados.map((s) => (
                  <LinhaServico key={s.os} s={s} aberto={abertos.has(s.os)} selecionado={mostrarDetalhe && sel?.os === s.os}
                    selId={sel?.id} aoAlternar={() => alternar(s.os)} aoApresentar={() => apresentar(s)}
                    aoEscolher={escolherItem} />
                ))}
                {painel && filtrados.length === 0 && (
                  <p className="vazio">Nenhum serviço com esses filtros.</p>
                )}
              </div>
            </div>
          </section>

          {mostrarDetalhe && sel && svSel && (
            <Detalhe key={`${sel.id}-${sel.versao}`} s={svSel} x={sel} eu={eu} obs={obs} setObs={setObs} erro={erroAcao} ocupado={ocupado}
              aoOcultar={() => setMostrarDetalhe(false)}
              aoDecidir={(a) => acao(() => api.decidir(sel.id, a, obs, sel.versao))}
              aoMigrarRota={() => acao(() => api.migrarRota(sel.id, sel.versao))}
              aoReclassificar={(c) => acao(() => api.reclassificar(sel.id, c, sel.versao))} />
          )}
        </div>
      </main>
    </div>
  );
}

function LinhaServico(p: {
  s: Servico; aberto: boolean; selecionado: boolean; selId?: number;
  aoAlternar: () => void; aoApresentar: () => void; aoEscolher: (i: Item) => void;
}) {
  const { s, aberto } = p;
  const bloco = `acomp-${s.os}`;
  const rotulo = `${aberto ? "Ocultar" : "Mostrar"} as etapas da OS ${s.os}`;
  const n = s.itens.length;
  return (
    <div className={`servico${p.selecionado ? " sel" : ""}`}>
      <div className="linha-sv">
        <span style={{ display: "flex", alignItems: "center", gap: 2 }}>
          <button type="button" className="seta" onClick={p.aoAlternar} aria-expanded={aberto} aria-controls={bloco}
            aria-label={rotulo} title={rotulo}>{aberto ? "▾" : "▸"}</button>
          <span style={{ display: "flex", flexDirection: "column" }}>
            <button type="button" className="os-btn num" onClick={p.aoApresentar} aria-controls="painel-detalhe">{s.os}</button>
            <span className="p12 sub" style={{ paddingLeft: 4 }}>{s.cliente}</span>
          </span>
        </span>
        <button type="button" className="celula-btn" onClick={p.aoApresentar} aria-controls="painel-detalhe">
          <span style={{ fontWeight: s.equipamento ? 600 : 500, color: s.equipamento ? "var(--tinta)" : "var(--sub)" }}>
            {s.equipamento || "Equipamento não informado"}
          </span>
          <span className="p12 sub">{s.area}</span>
        </button>
        <button type="button" className="celula-btn" onClick={p.aoApresentar} aria-controls="painel-detalhe">
          {n ? (
            <span style={{ fontWeight: 600 }}>
              {s.itens[0].item}{n > 1 && <span className="sub" style={{ fontWeight: 500 }}> e mais {n - 1}</span>}
            </span>
          ) : <span className="sub">{s.mix || "Aguardando o agente"}</span>}
        </button>
        <span><span className={`chip ${classeCls(s.cls)}`}>{s.cls}</span></span>
        <span><span className="chip fase-chip">{s.fase_nome}</span></span>
      </div>

      {aberto && (
        <div className="acomp-fora">
          <section id={bloco} aria-label={`Etapas da OS ${s.os}`} className="acomp">
            <Etapas etapas={s.etapas} />
            <EtapaAtual agora={s.agora} />
            {n > 1 && (
              <div style={{ display: "flex", flexDirection: "column" }}>
                <div className="itens-cab">
                  <span>Itens ({n})</span><span>Qtd.</span><span>Classificação</span><span>Confiança</span><span>Fase</span>
                </div>
                {s.itens.map((i) => (
                  <div key={i.id} className={`item-linha${i.id === p.selId ? " sel" : ""}`}>
                    <button type="button" className="celula-btn" onClick={() => p.aoEscolher(i)} aria-pressed={i.id === p.selId}>
                      <span style={{ fontWeight: 600 }}>{i.item}</span>
                    </button>
                    <span className="num">{i.qtd}</span>
                    <span><span className={`chip ${classeCls(i.cls)}`}>{i.cls}</span></span>
                    <span className={`conf-${i.conf}`} style={{ fontWeight: 700 }}>{CONF_SIMB[i.conf]} {i.conf}</span>
                    <span className="sub" style={{ fontWeight: 600 }}>{i.fase_nome}</span>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      )}
    </div>
  );
}

function Detalhe(p: {
  s: Servico; x: Item; eu: Usuario; obs: string; setObs: (v: string) => void; erro: string; ocupado: boolean;
  aoOcultar: () => void; aoDecidir: (a: "aprovar" | "devolver" | "reprovar") => void; aoReclassificar: (c: string) => void; aoMigrarRota: () => void;
}) {
  const { s, x, eu } = p;
  const [confirmarRota, setConfirmarRota] = useState(false);
  const podeMigrar = eu.admin && x.pode_migrar_rota;
  const pos = s.itens.findIndex((i) => i.id === x.id) + 1;
  const podeAgir = x.minha_vez;
  const ehN1 = x.pode_reclassificar;
  const bloqueado = ehN1 && x.cls === "A definir";
  const conflito = podeAgir && s.conflito;
  const contratoTxt = !s.contrato_avaliado ? "Contrato não avaliado para este cliente." : x.contrato_item;
  const status: Record<string, string> = {
    relatorio: "O relatório precisa ser corrigido no Auvo, ou o agente refaz a identificação na próxima rodada.",
    nivel: `Aguardando ${x.nivel_quem || "o aprovador"} no ${x.fase_nome}.`,
    whats: "Solicitação de orçamento pronta para o orçamentista.",
    pedido: "Aguardando o Pedido ser criado e vinculado à OS.",
    fim: "Item concluído.",
    reprovado: "Item reprovado.",
  };
  const aguardando = x.trilha.find((t) => t.estado === "Aguardando");
  return (
    <aside id="painel-detalhe" aria-label="Detalhe do item" className="detalhe">
      <div className="det-topo">
        <div style={{ display: "flex", flexDirection: "column", minWidth: 0 }}>
          <div style={{ display: "flex", flexWrap: "wrap", gap: "4px 16px", alignItems: "baseline" }}>
            <span className="os-titulo nunito num">OS {s.os}</span>
            {s.tem_link
              ? <a className="link-auvo" href={api.linkAuvo(s.os)} target="_blank" rel="noopener noreferrer">Abrir OS no Auvo ↗</a>
              : <span className="p12 sub">Sem link do Auvo</span>}
          </div>
          <span className="sub">{s.cliente} · {s.equipamento || "Equipamento não informado"} · {s.area}</span>
        </div>
        <button type="button" className="icone" aria-label="Ocultar o detalhe" onClick={p.aoOcultar}>✕</button>
      </div>

      <section aria-label="Sugestão do agente" style={{ display: "flex", flexDirection: "column", gap: 6 }}>
        {s.itens.length > 1 && <span className="p12 sub">Item {pos} de {s.itens.length}</span>}
        <h3 className="det-nome">{x.item}</h3>
        <span className="sub">{x.natureza} · {x.situacao} · {x.qtd}{x.presumida ? " (presumida)" : ""}</span>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "center" }}>
          <span className={`chip ${classeCls(x.cls)}`}>{x.cls}</span>
          <span className={`conf-${x.conf}`} style={{ fontWeight: 700 }}>{CONF_SIMB[x.conf]} Confiança {x.conf.toLowerCase()}</span>
        </div>
        {contratoTxt && <span className="sub">{contratoTxt}</span>}
      </section>

      <section aria-label="Evidência" style={{ display: "flex", flexDirection: "column", gap: 6 }}>
        <blockquote>{x.evidencia ? `“${x.evidencia}”` : (s.relato || "Relatório vazio no Auvo.")}</blockquote>
        {!x.val_ok && <span className="aviso">▲ {x.val_txt}</span>}
      </section>

      {p.erro && <span className="aviso" role="alert">▲ {p.erro}</span>}

      {podeAgir ? (
        <section aria-label="Sua decisão" className="decidir">
          {conflito && <span className="aviso">▲ Você é o técnico autor desta OS. A observação é obrigatória.</span>}
          {ehN1 && (
            <div className="campo">
              <label htmlFor="d-cls">Classificação</label>
              <select id="d-cls" value={x.cls} disabled={p.ocupado} onChange={(e) => p.aoReclassificar(e.target.value)}>
                {s.cliente === "HGG" && s.contrato_avaliado && <option>Contrato HGG</option>}
                <option>Pedido de compra</option>
                <option>A definir</option>
              </select>
            </div>
          )}
          <div className="campo">
            <label htmlFor="d-obs">Observação</label>
            <textarea id="d-obs" rows={2} value={p.obs} placeholder="Obrigatória para devolver ou reprovar" onChange={(e) => p.setObs(e.target.value)} />
          </div>
          {bloqueado && <span className="aviso">▲ Escolha Contrato HGG ou Pedido de compra para confirmar.</span>}
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
            <button type="button" className="btn cheio" style={{ flex: "1 1 150px" }} disabled={bloqueado || p.ocupado} onClick={() => p.aoDecidir("aprovar")}>
              {ehN1 ? "Confirmar sugestão" : "Aprovar"}
            </button>
            <button type="button" className="btn" style={{ flex: "1 1 150px" }} disabled={p.ocupado} onClick={() => p.aoDecidir("devolver")}>
              {ehN1 ? "Devolver ao agente" : "Devolver ao nível anterior"}
            </button>
            <button type="button" className="btn perigo" style={{ flex: "1 1 110px" }} disabled={p.ocupado} onClick={() => p.aoDecidir("reprovar")}>Reprovar</button>
          </div>
        </section>
      ) : (
        <p className="caixa-info">{status[x.fase]}</p>
      )}

      <details className="mais">
        <summary>Relato completo e trilha{aguardando ? ` · ${aguardando.nivel} aguardando` : ""}</summary>
        <div style={{ display: "flex", flexDirection: "column", gap: 8, paddingTop: 8 }}>
          {x.evidencia && <blockquote>{s.relato || "Relatório vazio no Auvo."}</blockquote>}
          <span className="sub">Campo "Utilizou peça": <strong style={{ color: "var(--tinta)" }}>{s.utilizou || "não preenchido"}</strong>
            {x.val_ok && x.val_txt ? ` · ${x.val_txt}` : ""}</span>
          <span className="sub">{s.tipo} · {s.prog_txt} {s.prog_meta}</span>
          {s.origem && <span className="sub">Pedido no WhatsApp: <strong style={{ color: "var(--tinta)" }}>{s.origem}</strong></span>}
          <div>
            {x.trilha.map((t) => (
              <div key={t.nivel} className="trilha-linha">
                <span><strong>{t.nivel}</strong> · {t.quem}</span>
                <span style={{ fontWeight: 700, color: t.estado === "Aprovado" ? "var(--ok)" : t.estado === "Reprovado" ? "var(--erro)" : t.estado === "Aguardando" ? "var(--atencao)" : "var(--sub)" }}>
                  {t.estado === "Aprovado" ? "● " : t.estado === "Reprovado" ? "▼ " : t.estado === "Aguardando" ? "▲ " : ""}{t.estado}
                </span>
              </div>
            ))}
          </div>
        </div>
      </details>

      {podeMigrar && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8, alignItems: "flex-start" }}>
          {confirmarRota ? <>
            <span className="aviso">O item volta ao primeiro nível da rota atual e precisa ser aprovado de novo. O histórico anterior será preservado.</span>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
              <button type="button" className="btn" disabled={p.ocupado} onClick={p.aoMigrarRota}>Confirmar troca de rota</button>
              <button type="button" className="btn fino" disabled={p.ocupado} onClick={() => setConfirmarRota(false)}>Cancelar</button>
            </div>
          </> : <button type="button" className="btn" disabled={p.ocupado} onClick={() => setConfirmarRota(true)}>Passar para a rota atual</button>}
        </div>
      )}
    </aside>
  );
}
