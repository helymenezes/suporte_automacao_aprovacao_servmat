# Implantação na VPS02

Entregue **sem nada ligado**: o contêiner sobe, mas as agendas do OpenClaw só entram depois dos itens S-01 a S-04.

## Antes (conferências)

- **S-01 · Central:** confirmar que a central expõe na listagem de tarefas os campos do relato do técnico, das
  respostas do questionário ("Utilizou peça") e o nome do equipamento. Ajustar `servmat/config/coleta.json`
  (`campo_relato`, `campo_equipamento`, `pergunta_utilizou`). Sem o nome do equipamento na listagem, a coluna mostra
  "Equipamento não informado" até a central ganhar uma rota só de leitura para equipamentos.
- **S-02 · Rede:** confirmar `SERVMAT_SHARED_NETWORK` (historicamente `ia-stack_default`) como rede Docker
  existente do OpenClaw. O ServMat entra nessa rede com o alias exclusivo `servmat`; o agente usa
  `http://servmat:8792`. No host, a porta publicada é **somente** `127.0.0.1:8792`, destino do Tailscale.
  Confirme que a porta e o alias estão livres, que o Docker implementa isolamento de publicação em loopback
  (Docker Engine 28+; se não, bloqueie a implantação até validar uma alternativa) e que nenhum proxy público
  encaminha a porta. Não altere a rede ou a agenda dos outros serviços.
- **S-02b · Leitura da central:** o servmat lê a central pela rede interna, sem passar pelo Cloudflare (que recusa o
  `urllib` com erro 1010): `SERVMAT_CENTRAL_URL=http://central-otp-test-gateway-1:8080` e
  `SERVMAT_CENTRAL_HOST=login.hyperthinking.digital` (o gateway escolhe o site pelo nome). O token é o
  `LEITURA_TOKEN` da central, que só vale para `GET /api/auvo/*`; o `PROPOSAL_TOKEN` do robô não é usado.
- **S-03 · Catálogo:** trocar `servmat/config/catalogo.json` pelo `itens.json` validado do contrato HGG e tirar o
  `_incompleto` apenas após confirmar conteúdo e quantidade. Não presuma 39 ou 64 itens.
- **S-05 · WhatsApp:** decidir a instância WAHA e o número que falam com o orçamentista. Confirme que o endereço é alcançável pelo contêiner (loopback não aponta para o host). Pode ser a dedicada do
  fechamento-os ou uma nova, como na D-07. Confira o número do orçamentista. Ligar `SERVMAT_ENVIO_REAL=1` só depois
  de uma mensagem de teste.
- **S-06 · Transcrição:** escolher o serviço (API da OpenAI, Groq ou Whisper local; o local pesa na VPS02). Áudio de
  avaliação é dado pessoal (voz): fica em `dados/audios/`, fora do backup MEGA, até decidir a retenção.
- **S-07 · Integrações:** o sistema comercial e a planilha do cliente ainda não têm leitor. A rota
  `/api/integracao/comercial|planilha` está pronta; até lá, o PCM usa "Registrar" na tela do Pedido.
- **S-04 · Memória:** a VPS02 usa swap todo dia. O contêiner fica limitado a 256 MB e 0,5 CPU.

## Subir (somente após aprovação de implantação)

Se já houver instalação, faça o backup validado do banco e preserve a configuração vigente antes de alterar
qualquer arquivo. Não substitua o `.env` existente pelo exemplo.

```bash
sudo install -d -m 0700 -o 1000 -g 1000 /opt/servmat/dados /opt/servmat/backups
if [ ! -e /opt/servmat/.env ]; then
  install -m 0600 deploy/servmat/.env.example /opt/servmat/.env  # preencher os segredos
fi
export SERVMAT_HOST_DIR=/opt/servmat
export SERVMAT_SHARED_NETWORK=ia-stack_default  # valor confirmado no checklist, não crie outra rede aqui
docker network inspect "$SERVMAT_SHARED_NETWORK" --format '{{range .Containers}}{{println .Name}}{{end}}'
docker compose -f deploy/servmat/docker-compose.yml config --quiet
docker compose -f deploy/servmat/docker-compose.yml build
docker compose -f deploy/servmat/docker-compose.yml up -d
docker compose -f deploy/servmat/docker-compose.yml exec servmat python -m servmat usuario --usuario hely --nome "Hely R Menezes" --admin
docker compose -f deploy/servmat/docker-compose.yml exec servmat python -m servmat usuario --usuario renato --nome "Renato Bonfim"
docker compose -f deploy/servmat/docker-compose.yml exec servmat python -m servmat usuario --usuario celso --nome "Celso"   # se for entrar num nível
tailscale serve --bg --https=8443 http://127.0.0.1:8792
```

Opcional, para conferir as telas antes da coleta real:
`... exec servmat python -m servmat seed-esboco` (depois, `seed-esboco --forcar` apaga e recarrega).

Antes de ligar agendas ou configurar integrações, valide a API nos dois caminhos, sem credenciais:

```bash
curl -fsS http://127.0.0.1:8792/health
# Apenas se o OpenClaw já estiver na rede compartilhada:
docker exec openclaw node -e 'fetch("http://servmat:8792/health").then(r => {if (!r.ok) process.exit(1)})'
docker compose -f deploy/servmat/docker-compose.yml port servmat 8792  # deve mostrar 127.0.0.1:8792
```

Confirme também a resposta pelo endereço do Tailscale e que o IP público não atende nessa porta. Valide
DNS/acesso da central e do WAHA separadamente, com a configuração aprovada; não enfraqueça a publicação
para contornar um endpoint que só escuta no loopback do host. Não use `docker compose config` sem
`--quiet` com segredos reais.

## Backup SQLite (não agendado por este PR)

O backup usa a API SQLite de backup online, equivalente a `.backup`: inclui transações confirmadas no
WAL, verifica integridade e só então publica o arquivo. Não copia arquivos de áudio nem segredos do
`.env`. O banco pode conter dados operacionais; mantenha os backups em diretório privado e não os envie
a serviços externos. A pasta `/opt/servmat/backups` deve pertencer ao UID/GID do contêiner e ter modo 0700.

```bash
docker compose -f deploy/servmat/docker-compose.yml exec -T servmat python /app/backup_sqlite.py
```

Depois da aprovação e de um ensaio de restauração, use os modelos
`servmat-backup.service` e `servmat-backup.timer` (03:00 no horário de Brasília, com trava).
Antes de instalar o timer, ajuste `WorkingDirectory` ao caminho do checkout aprovado e crie
`/etc/default/servmat-compose` apenas com `SERVMAT_HOST_DIR=/opt/servmat` e
`SERVMAT_SHARED_NETWORK=<rede confirmada>`. Se a implantação usar um nome de projeto Compose
explícito, defina também o mesmo `COMPOSE_PROJECT_NAME`. Teste primeiro uma execução manual da
unidade e verifique o resultado no journal. Só então habilite o timer, se aprovado. Não há
retenção automática; defina prazo e espaço reservado antes de agendar.

Antes de qualquer restauração real, valide o snapshot em serviço e diretório
isolados com as agendas desativadas. Não copie por cima de um banco em uso nem reaproveite WAL/SHM
antigos; pare só o ServMat e preserve os arquivos atuais em backup antes de uma restauração aprovada.

## Ligar o OpenClaw

1. Cofre do OpenClaw: `SERVMAT_URL`, `SERVMAT_AGENTE_TOKEN`, `SERVMAT_RUN_TOKEN`.
2. Copiar `openclaw/skills/servmat-identificar/` para as skills do workspace.
3. Testar à mão: `servmat.sh pendentes` dentro do contêiner do OpenClaw. Num banco de teste, `python -m servmat ensaio`
   põe OS pendentes para a primeira execução manual.
3b. Catálogo de uso: `python -m servmat historico --desde 2026-02-01 --clientes HGG,CAMIL` e a skill `servmat-catalogo`
   (ver `openclaw/AGENDAS.md`).
4. Criar as agendas `servmat-coleta` e `servmat-identificar` (`openclaw/AGENDAS.md`), primeiro com uma execução
   manual de cada e o Hely conferindo as sugestões no painel.

## Voltar atrás

Após aprovação, desative só as agendas do ServMat (preserve as definições) e pare só o projeto
ServMat com `docker compose -f deploy/servmat/docker-compose.yml down`. O banco fica em
`/opt/servmat/dados/servmat.sqlite` e os snapshots locais em `/opt/servmat/backups`. Nenhum envio ao MEGA é ativado.
