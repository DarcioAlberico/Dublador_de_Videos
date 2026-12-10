# Dublador de Vídeos

Dubla vídeos de xadrez para **português do Brasil**: um vídeo ou pastas inteiras com dezenas deles.

Transcreve a fala com o [Whisper](https://github.com/SYSTRAN/faster-whisper), traduz (Google, grátis, ou Claude, opcional),
gera a voz em português (vozes neurais do Microsoft Edge) e monta um MP4 com a dublagem sincronizada,
o áudio original como segunda faixa e legenda em português.

## Recursos

- **Lotes grandes**: arraste uma pasta (com subpastas) e clique em *Dublar tudo*. Enquanto um vídeo é transcrito,
  o anterior já ganha voz. Vídeos já dublados são pulados; se o lote for interrompido, o que foi feito é reaproveitado.
- **Revisão em duas etapas**: *Só preparar traduções* → revisar cada vídeo → *Dublar tudo*. A janela de revisão
  avisa falas que não cabem no tempo, toca o trecho original e a versão em português e faz substituições em massa.
- **Feito para xadrez**: lances como `2.Cf3`, `Nxd5+` e `O-O-O` são lidos como “2. Cavalo f3”, “Cavalo toma d5 xeque”,
  “grande roque”; glossário corrige termos que o tradutor erra (cavaleiro → cavalo, alfinete → cravada…);
  o Whisper recebe vocabulário de xadrez.
- **Sincronia**: quando a fala em português é mais longa, a voz é gerada mais rápida para caber no tempo original.
- **Corrigir pela legenda**: edite o `NomeDoVideo_PTBR.srt` em qualquer editor (texto, horários ou apague falas)
  e clique em *Dublar tudo*: os vídeos com legenda editada são refeitos com as correções. Falas cujo horário
  não foi mexido voltam ao tempo da fala original, então atrasos da dublagem anterior não ficam congelados.
- **Resultado**: `NomeDoVideo_PTBR.mp4` (+ `.srt`) numa pasta `Dublados` ao lado de cada vídeo, volume normalizado (-16 LUFS).
- Opções salvas, registro por lote, impede a suspensão do Windows e pode desligar o PC ao terminar.

## Usar (Windows 10/11, 64 bits)

Baixe o `Dublador-Windows.zip` em **Releases**, descompacte e abra `Dublador.exe`.
Não precisa de Python nem ffmpeg. Precisa de internet (tradução, voz e, na primeira vez, o modelo do Whisper).

## Rodar a partir do código

Requisitos: Python 3.12 e `ffmpeg` no PATH.

```bat
instalar.bat      :: cria o venv e instala as dependências
Dublador.bat      :: abre a interface
dublar.bat PASTA  :: linha de comando (dublar.bat --help para as opções)
```

Testes: `venv\Scripts\python -m unittest -v`

## Gerar o executável

```bat
gerar_exe.bat     :: cria dist\Dublador-Windows.zip (PyInstaller, com ffmpeg embutido)
```

Usa `C:\ffmpeg\ffmpeg.exe`; para outro caminho, defina a variável `DUBLADOR_FFMPEG`.

## Estrutura

| Arquivo | Conteúdo |
|---|---|
| `dublar.py` | núcleo: transcrição, tradução, notação de xadrez → fala, voz, mixagem, lote e linha de comando |
| `dublador_gui.pyw` | interface gráfica (Tkinter) e janela de revisão |
| `glossario.txt` | correções aplicadas depois da tradução (`errado = certo`) |
| `empacotar/` | spec do PyInstaller, ícone, licenças de terceiros e instruções do executável |
| `test_*.py` | testes automáticos |
| `DubStudio/` | **DubStudio Local**, um programa à parte (PySide6, WhisperX, NLLB/Gemini, voz Kokoro local): player com dublagem durante o vídeo, fila de pastas, glossário de xadrez e exportação de traduções (CSV/TMX) e do glossário para o PGN Tradutor Pro. Ver [`DubStudio/README.md`](DubStudio/README.md) |

## Licença

O código do Dublador é distribuído sob a [licença MIT](LICENSE).

O executável inclui também o FFmpeg (GPL v3) e outras bibliotecas de código aberto, cada uma com a sua
própria licença; veja [`empacotar/LICENCAS.txt`](empacotar/LICENCAS.txt).
