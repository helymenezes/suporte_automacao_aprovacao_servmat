import type { ReactNode } from "react";
import type { Usuario } from "../tipos";

const ABAS = [
  { href: "/", nome: "Fila de aprovação" },
  { href: "/pedido", nome: "Acompanhamento do Pedido" },
  { href: "/niveis", nome: "Níveis de aprovação" },
];
// ponytail: a tela do celular não tem aba; abre sozinha no telefone (main.tsx) ou direto em /celular.

/** Topo das telas de mesa: marca, abas e conta numa linha; abaixo, o nome da tela e a situação (`pilulas`) em texto. */
export function Cabecalho({ eu, aoSair, pilulas }: { eu: Usuario; aoSair: () => void; pilulas?: ReactNode }) {
  const atual = location.pathname.replace(/\/$/, "") || "/";
  const tela = ABAS.find((a) => a.href === atual)?.nome ?? ABAS[0].nome;
  return (
    <>
      <header className="topo">
        <a className="marca" href="/">Peças, materiais e serviços</a>
        <nav aria-label="Seções do painel" className="abas">
          {ABAS.map((a) => (
            <a key={a.href} href={a.href} aria-current={atual === a.href ? "page" : undefined}>{a.nome}</a>
          ))}
        </nav>
        <div className="conta">
          <span className="quem">
            <strong>{eu.nome}</strong>{eu.niveis.length ? ` · Nível ${eu.niveis.join(" e ")}` : ""}{eu.admin ? " · Admin" : ""}
          </span>
          <button type="button" className="pilula" onClick={aoSair}>Sair</button>
        </div>
      </header>
      <div className="cabeca-tela">
        <h1>{tela}</h1>
        {pilulas && <p className="situacao" aria-label="Situação">{pilulas}</p>}
      </div>
    </>
  );
}
