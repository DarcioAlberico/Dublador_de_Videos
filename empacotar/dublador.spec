# PyInstaller: gera dist\Dublador\ com Dublador.exe (janela) e dublar-cli.exe (linha de comando).
# Use gerar_exe.bat na pasta do Dublador.
import os
from PyInstaller.utils.hooks import collect_all

RAIZ = os.path.abspath(os.path.join(SPECPATH, ".."))
FFMPEG = os.environ.get("DUBLADOR_FFMPEG", r"C:\ffmpeg\ffmpeg.exe")

datas = [(os.path.join(RAIZ, "glossario.txt"), "."),
         (os.path.join(RAIZ, "LEIA-ME.txt"), "."),
         (os.path.join(SPECPATH, "dublador.ico"), "."),
         (os.path.join(SPECPATH, "LICENCAS.txt"), ".")]
binaries = [(FFMPEG, "ffmpeg")]
hidden = []
for pacote in ("faster_whisper", "ctranslate2", "onnxruntime", "tokenizers", "av", "tkinterdnd2",
               "edge_tts", "anthropic", "certifi", "hf_xet"):
    d, b, h = collect_all(pacote)
    datas += d
    binaries += b
    hidden += h

EXCLUIR = ["torch", "tensorflow", "matplotlib", "scipy", "pandas", "IPython", "jupyter", "pytest",
           "PyInstaller", "pyflakes", "PIL", "pefile"]


def analise(script):
    return Analysis([os.path.join(RAIZ, script)], pathex=[RAIZ], binaries=binaries, datas=datas,
                    hiddenimports=hidden, excludes=EXCLUIR, noarchive=False)


a_gui = analise("dublador_gui.pyw")
a_cli = analise("dublar.py")

exe_gui = EXE(PYZ(a_gui.pure), a_gui.scripts, [], exclude_binaries=True, name="Dublador",
              console=False, icon=os.path.join(SPECPATH, "dublador.ico"), upx=False)
exe_cli = EXE(PYZ(a_cli.pure), a_cli.scripts, [], exclude_binaries=True, name="dublar-cli",
              console=True, icon=os.path.join(SPECPATH, "dublador.ico"), upx=False)

COLLECT(exe_gui, a_gui.binaries, a_gui.datas,
        exe_cli, a_cli.binaries, a_cli.datas,
        upx=False, name="Dublador")
