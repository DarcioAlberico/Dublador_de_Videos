# DubStudio Local

Aplicativo desktop para gerar legendas com WhisperX e criar uma faixa dublada
em português brasileiro a partir dos timecodes de arquivos SRT ou VTT.

## Como abrir

1. Na primeira vez, dê dois cliques em `instalar.bat`.
2. Depois, use sempre `iniciar.bat`.
3. Selecione o vídeo. Uma legenda de mesmo nome é carregada automaticamente.
4. Escolha o idioma original e `Português (Brasil)` como legenda final.
5. Importe uma legenda ou gere/traduza pelo WhisperX.
6. Clique em **Ativar dublagem durante o vídeo** e reproduza normalmente.

Ao avançar ou voltar, a voz acompanha os timecodes da legenda. Cada fala pode
ocupar a pausa até a próxima legenda; se ainda não couber, a voz é gerada mais
rápida (até 1,35×) e só o que sobrar é acelerado no áudio. Os pequenos
trechos de voz ficam em cache para que posições já ouvidas iniciem imediatamente.
O botão de exportar MP4 continua disponível apenas como alternativa.

Também é possível selecionar uma pasta inteira de aulas. O aplicativo encontra
vídeos nas subpastas, ordena números naturalmente e oferece botões de aula
anterior/próxima. O player possui velocidade de 0,5× a 3×, seleção de faixa de
áudio, volume/mudo, volume separado do áudio original e seletor de legenda.
Legendas são identificadas por idioma, como `Aula.es.srt` e `Aula.pt-BR.srt`.

O seletor de voz inclui vozes portuguesas, vozes premium de timbre mais natural
e combinações híbridas. Vozes premium podem apresentar leve sotaque; Dora e
Alex priorizam a pronúncia em português. Em telas menores, o painel lateral
possui rolagem e os botões mostram explicações completas ao passar o mouse.

## Tradução por inteligência artificial

O campo `Tradução` oferece dois motores:

- **IA local**: NLLB executado no computador, offline e privado.
- **Gemini contextual**: traduz blocos de falas com contexto, português brasileiro
  mais natural e frases ajustadas ao tempo disponível. Requer uma chave da API
  Gemini e envia somente o texto da legenda ao serviço do Google. A chave digitada
  não é salva pelo aplicativo.

## Vídeos de xadrez

A opção **Xadrez** (marcada por padrão) usa o arquivo `glossario_xadrez.json`,
editado pela janela **Glossário…** (botão ao lado da opção, ou Ferramentas →
Glossário de xadrez, Ctrl+G):

- **Gemini** recebe a terminologia obrigatória: cavalo (nunca cavaleiro), dama
  (nunca rainha), empate (nunca desenhar), coluna, fileira, casa, lance etc.
- **Depois da tradução** (Gemini e IA local), termos que nunca estão certos num
  vídeo de xadrez são corrigidos automaticamente, e a notação vira a brasileira
  (`Nf3` → `Cf3`, `Qxd5` → `Dxd5`).
- **A voz** lê os lances por extenso (`Cxf3+` → "cavalo toma éfe três xeque",
  `O-O` → "roque pequeno"); a legenda continua com a notação normal.
- **O WhisperX** recebe uma dica de vocabulário de xadrez quando o idioma
  original é escolhido na lista (com detecção automática a dica é omitida).
- **Lados e concordância:** "o branco joga" vira "as brancas jogam", "se o preto
  trocar" vira "se as pretas trocarem".

### Regras importadas de `glossario/Substituicoes.txt`

`ferramentas/extrair_substituicoes.py` lê o arquivo de substituições (feito para
traduções de livros) e grava `glossario_importado.json` com o que é seguro num
vídeo: cerca de 500 verbos singular → plural, usados na concordância de "as
brancas/as pretas", e cerca de 250 correções de termos (quadrado → casa, lado
do rei → ala do rei, variação → variante, movimento → lance). Regras que dependem
da ordem do arquivo original ou mudam o sentido fora do livro ficam de fora. Depois
de editar o `Substituicoes.txt`, rode:

    .venv\Scripts\python.exe ferramentas\extrair_substituicoes.py --listar

As `correcoes_automaticas` do `glossario_xadrez.json` têm prioridade sobre as importadas.
Na janela do glossário, aba **Importadas**, dá para desmarcar uma regra importada
que atrapalhe (fica em `importadas_desativadas`) ou reimportar o arquivo.

## Revisar a legenda antes de dublar

A dublagem lê exatamente o texto de `aula.pt-BR.srt`. O caminho recomendado é:
traduzir, revisar e só então dublar.

- **Ferramentas → Revisar legenda…** (Ctrl+R): original e tradução lado a lado, com a
  tradução editável e avisos do que conferir primeiro: casas diferentes do original,
  notação em inglês, sobras de inglês, português de Portugal, falas longas demais para o
  tempo e falas que o WhisperX pode ter inventado. F4 vai ao próximo aviso, F5 toca o
  trecho no player, Ctrl+S salva. *Remover / manter fala* tira uma fala inventada das duas legendas.
- **Exportar pacote de revisão por IA…**: para uma pasta de aulas, grava tabelas
  (`tabelas/`), as instruções com o seu glossário (`INSTRUCOES.md`) e o lugar das respostas
  (`respostas/`). Nada é enviado pelo programa: você entrega a pasta à IA que quiser.
- **Importar revisão da IA…**: mostra o que vai mudar e aplica as respostas. Uma aula só é
  aplicada com todas as partes respondidas, e se a legenda não mudou depois da exportação.

A revisão não se perde: a fila dubla a legenda PT-BR que já existe, sem traduzir de novo
(opção **Dublar a legenda PT-BR já existente**), e tudo que substitui uma legenda guarda a
anterior em `.bak`, `.bak2`... Se a legenda mudar depois da dublagem, a fila mostra
"↻ Legenda mudou" e refaz essa aula. O vídeo dublado antigo só é trocado depois que o novo
fica pronto e é conferido; **Conferir dublados** compara todos com os originais.

Pela linha de comando:

    .venv\Scripts\python.exe ferramentas\revisar_legendas.py avisos "PASTA"
    .venv\Scripts\python.exe ferramentas\revisar_legendas.py exportar "PASTA" "PACOTE"
    .venv\Scripts\python.exe ferramentas\revisar_legendas.py importar "PACOTE" --gravar
    .venv\Scripts\python.exe ferramentas\revisar_legendas.py conferir "PASTA"

## Menus e janelas

- **Arquivo**: abrir vídeo (Ctrl+O), pasta de aulas (Ctrl+Shift+O), legenda (Ctrl+L).
- **Ferramentas → Dublar pasta inteira…** (Ctrl+B): fila que transcreve, traduz e
  dubla todos os vídeos de uma pasta, um por vez. Mostra a situação de cada aula
  (pendente, transcrita, traduzida, dublada), pula as já dubladas, reaproveita
  transcrições existentes e pode parar depois do vídeo atual. Duplo clique numa
  aula dublada abre o MP4.
- **Ferramentas → Glossário de xadrez…** (Ctrl+G), com abas:
  *Correções* (errado → certo), *Termos* (o que o Gemini deve usar),
  *Concordância* (verbos singular → plural de "as brancas/as pretas"),
  *Importadas*, *Transcrição* (dica de vocabulário do WhisperX) e *Testar*, que
  mostra na hora como uma frase fica na legenda e como a voz vai lê-la.
  Tem busca, adicionar/remover, aviso de duplicadas e Ctrl+S para salvar.
- **Ferramentas → Adicionar correção rápida…** (Ctrl+Shift+G): acrescenta um par
  errado → certo, já testando na fala que está na tela.
- **Ferramentas → Reaplicar glossário à legenda aberta**: corrige a legenda PT-BR
  com o glossário atual sem traduzir de novo (guarda uma cópia `.bak`).
- **Ferramentas → Exportar traduções (CSV / TMX)…** (Ctrl+E) e **Exportar glossário
  para o PGN Tradutor Pro…**: uma janela com duas abas.
  - *Traduções das aulas*: lê as aulas de uma pasta (e subpastas) que têm as duas
    legendas, `aula.en.srt` e `aula.pt-BR.srt`, casa as falas pelo timecode e as
    junta em frases completas (ou uma por fala). Mostra os pares com filtro antes
    de gravar. **CSV** vai para o **PGN Tradutor Pro → Importar CSV** (colunas
    `original_comment`, `translated_comment`, `source_language`, `target_language`,
    `verified`; tudo entra como não revisado). **TMX 1.4** é uma memória de
    tradução para OmegaT, Trados, memoQ e afins (`en` → `pt-BR`, com a aula de
    cada par em `x-aula`). Frases repetidas saem uma vez só.
  - *Glossário*: grava um CSV para o **Importar CSV** do editor de glossário do PGN
    Tradutor Pro (`original, replacement, type, priority, lang`). Correções
    automáticas viram regras `automatic` para `pt`; os termos (queen → dama)
    viram `suggestion` só para o par do idioma (`en>pt`, `es>pt`); as traduções
    proibidas (rainha → dama) viram `suggestion` para `pt`. As correções
    importadas do Substituicoes.txt (que vieram de lá) e a concordância das
    brancas/pretas ficam desmarcadas por padrão. O PGN Tradutor Pro mostra
    novas, repetidas e conflitos antes de gravar.

  Pela linha de comando:

      .venv\Scripts\python.exe ferramentas\exportar_pares_traducao.py "Videos_de_Xadrez" -o pares.csv --tmx
      .venv\Scripts\python.exe ferramentas\exportar_pares_traducao.py --glossario glossario_pgn.csv

  (`--por-fala` grava cada fala da legenda separada, sem juntar em frases.)
- **Configurações → Preferências…** (Ctrl+,): modelo do WhisperX, idioma, GPU/CPU,
  motor de tradução e modelo do Gemini, voz (com botão para ouvir uma amostra),
  velocidade, volume do áudio original, tempo da dublagem e opções da fila.
  Ficam em `configuracoes.json`, na pasta do programa; a chave do Gemini nunca é
  salva (se a variável `GEMINI_API_KEY` existir no Windows, ela é usada).

Os modelos são baixados somente no primeiro uso e ficam em `models/cache`.
O arquivo de transcrição usa exatamente o nome-base do vídeo: `video.mp4`
gera `video.srt`. A sugestão de saída da dublagem é `video_DUBLADO.mp4`.

## Desempenho

Para uma RTX 3050 de 6 GB, os modelos WhisperX `small` e `medium` são os mais
seguros. `large-v3` pode ficar sem memória em vídeos longos. A voz Kokoro roda
localmente e não envia texto ou mídia para serviços externos.

## Estrutura portátil

- `runtime/python/`: Python 3.12 local, sem alterar o PATH do Windows
- `bin/`: FFmpeg e FFprobe locais
- `.venv/`: dependências Python isoladas
- `models/cache/`: modelos WhisperX, alinhamento e Kokoro
- `dubstudio/`: código dos motores
- `app.py`: interface

Na primeira execução, `instalar.bat` baixa automaticamente o Python 3.12.10
oficial e o pacote FFmpeg Essentials para dentro desta pasta. Nada é adicionado
ao PATH permanente do Windows. Depois ele cria a `.venv` usando esse Python.

Para levar o projeto a outro computador, copie a pasta sem a `.venv` e execute
`instalar.bat` no computador de destino. É necessária conexão com a internet na
primeira instalação. Os modelos em `models/cache` podem ser copiados para evitar
novos downloads, mas ocupam bastante espaço. A placa NVIDIA e seu driver são
opcionais; sem eles, o processamento funciona pela CPU e será mais lento.
