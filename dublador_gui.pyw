"""Interface gráfica do Dublador (Tkinter), feita para dublar pastas com dezenas de vídeos."""
import asyncio
import io
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

# pythonw não tem console: evita erros de bibliotecas que escrevem em stdout/stderr.
if sys.stdout is None:
    sys.stdout = io.StringIO()
if sys.stderr is None:
    sys.stderr = io.StringIO()

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dublar  # noqa: E402

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    Base = TkinterDnD.Tk
except ImportError:  # arrastar-e-soltar é opcional
    DND_FILES, Base = None, tk.Tk

CONFIG = os.path.join(dublar.APP_DIR, "config.json")
VOZES = {"Antonio (masculina)": "antonio", "Francisca (feminina)": "francisca",
         "Thalita (feminina)": "thalita"}
MODELOS = {"small – rápido": "small", "medium – recomendado": "medium",
           "large-v3 – melhor, bem mais lento": "large-v3"}
IDIOMAS = {"Detectar automaticamente": "", "Inglês": "en", "Espanhol": "es", "Alemão": "de",
           "Francês": "fr", "Italiano": "it", "Russo": "ru", "Holandês": "nl", "Polonês": "pl"}
TRADUTORES = {"Google (grátis)": "google", "Claude (melhor para xadrez, pago)": "claude"}
AUDIOS_PRINCIPAIS = {"Somente português do Brasil": "somente_portugues", "Português do Brasil": "portugues",
                     "Áudio original": "original"}
ROTULOS = {"dublado": "✔ dublado", "srt_editado": "✎ legenda editada", "traduzido": "✎ pronto p/ revisar",
           "transcrito": "transcrito", "novo": "na fila"}
FINAIS = ("✔ dublado", "✎ pronto p/ revisar", "✖ erro", "cancelado")
AMOSTRA = "Olá! Esta é a voz que vai narrar o seu vídeo de xadrez. 1.e4 e5 2.Cf3 Cc6 3.Bb5, e as brancas fazem O-O."
CARACTERES_POR_SEGUNDO = 15.5  # ritmo médio das vozes em português, para estimar se a fala cabe


def chave_por_valor(mapa, valor, padrao=0):
    for k, v in mapa.items():
        if v == valor:
            return k
    return list(mapa)[padrao]


def fmt_dur(seg):
    seg = int(seg)
    return f"{seg // 3600}h{seg // 60 % 60:02d}" if seg >= 3600 else f"{seg // 60}:{seg % 60:02d}"


def tocar_wav(wav):
    import winsound
    winsound.PlaySound(wav, winsound.SND_FILENAME | winsound.SND_ASYNC)


def tocar_texto(texto, voz, velocidade=0):
    """Gera a fala (com a notação de xadrez convertida, como na dublagem) e toca."""
    tmp = tempfile.gettempdir()
    mp3, wav = os.path.join(tmp, "dublador_amostra.mp3"), os.path.join(tmp, "dublador_amostra.wav")
    asyncio.run(dublar._tts(dublar.texto_falado(texto), dublar.VOZES[voz], velocidade, mp3))
    dublar.run(["ffmpeg", "-v", "error", "-y", "-i", mp3, wav], capture_output=True)
    tocar_wav(wav)


def tocar_trecho(video, inicio, fim):
    wav = os.path.join(tempfile.gettempdir(), "dublador_original.wav")
    dublar.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{max(inicio - 0.2, 0):.2f}", "-t",
                f"{fim - inicio + 0.4:.2f}", "-i", video, "-vn", "-ac", "1", wav], capture_output=True)
    tocar_wav(wav)


class EventosGUI(dublar.Eventos):
    def __init__(self, fila):
        self.fila = fila

    def log(self, msg):
        self.fila.put(("log", msg))

    def status(self, video, texto):
        self.fila.put(("status", video, texto))

    def progresso(self, video, frac, etapa):
        self.fila.put(("prog", video, frac, etapa))

    def concluido(self, video, saida):
        self.fila.put(("concluido", video, saida))


class App(Base):
    def __init__(self, arquivos):
        super().__init__()
        self.title("Dublador – vídeos de xadrez para português do Brasil")
        for ico in (os.path.join(dublar.RECURSOS, "dublador.ico"),
                    os.path.join(dublar.RECURSOS, "empacotar", "dublador.ico")):
            if os.path.exists(ico):
                try:
                    self.iconbitmap(default=ico)
                except tk.TclError:
                    pass
                break
        self.geometry("1080x820")
        self.minsize(940, 700)
        self.cfg = dublar.Config.carregar(CONFIG)
        self.fila = queue.Queue()
        self.lote = None
        self.lote_info = {}
        self.duracoes = {}
        self.ultimo_saida = None
        self._estilo()
        self._montar()
        self._carregar_opcoes()
        self.adicionar(arquivos)
        self.after(100, self._ler_fila)
        self.after(1000, self._relogio)
        self.protocol("WM_DELETE_WINDOW", self._fechar)
        self.bind("<FocusIn>", self._ao_focar)
        if dublar.CONGELADO and not self.cfg.atalho_perguntado:
            self.after(1200, self._oferecer_atalho)

    def _oferecer_atalho(self):
        """Na primeira vez que o Dublador.exe abre, oferece um atalho na Área de Trabalho."""
        self.cfg.atalho_perguntado = True
        self._salvar_opcoes()
        if not messagebox.askyesno("Dublador", "Criar um atalho do Dublador na Área de Trabalho?", parent=self):
            return
        ps = ("$d=[Environment]::GetFolderPath('Desktop');"
              "$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Dublador.lnk'));"
              f"$s.TargetPath='{sys.executable}';$s.WorkingDirectory='{os.path.dirname(sys.executable)}';"
              "$s.Description='Dublar vídeos para português do Brasil';$s.Save()")
        try:
            subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True, creationflags=dublar.SEM_JANELA)
        except Exception as e:
            self.escrever(f"Não foi possível criar o atalho: {e}")

    # ================================================================= layout
    def _estilo(self):
        s = ttk.Style(self)
        if "vista" in s.theme_names():
            s.theme_use("vista")
        s.configure("Grande.TButton", font=("Segoe UI", 11, "bold"), padding=(16, 7))
        s.configure("Titulo.TLabel", font=("Segoe UI", 10, "bold"))
        s.configure("Dica.TLabel", foreground="#666")

    def _montar(self):
        raiz = ttk.Frame(self, padding=10)
        raiz.pack(fill="both", expand=True)

        # ---- lista de vídeos
        topo = ttk.Frame(raiz)
        topo.pack(fill="x")
        ttk.Label(topo, text="Vídeos", style="Titulo.TLabel").pack(side="left")
        self.resumo_lista = tk.StringVar()
        ttk.Label(topo, textvariable=self.resumo_lista, style="Dica.TLabel").pack(side="left", padx=10)
        for texto, cmd in (("Limpar lista", self._limpar), ("Remover", self._remover),
                           ("+ Pasta…", self._escolher_pasta), ("+ Vídeos…", self._escolher)):
            b = ttk.Button(topo, text=texto, command=cmd)
            b.pack(side="right", padx=(4, 0))
            setattr(self, "bt_" + texto.strip("+ …").split()[0].lower(), b)

        fv = ttk.Frame(raiz)
        fv.pack(fill="both", expand=True, pady=(4, 2))
        self.lista = ttk.Treeview(fv, columns=("video", "pasta", "dur", "status"), show="headings",
                                  height=11, selectmode="extended")
        for c, t, w, st in (("video", "Vídeo", 330, True), ("pasta", "Pasta", 260, True),
                            ("dur", "Duração", 70, False), ("status", "Situação", 170, False)):
            self.lista.heading(c, text=t)
            self.lista.column(c, width=w, stretch=st, anchor="w" if c != "dur" else "e")
        self.lista.tag_configure("ok", foreground="#1a7f37")
        self.lista.tag_configure("erro", foreground="#b42318")
        self.lista.tag_configure("revisar", foreground="#9a6700")
        self.lista.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(fv, orient="vertical", command=self.lista.yview)
        sb.pack(side="left", fill="y")
        self.lista.configure(yscrollcommand=sb.set)
        self.lista.bind("<Double-1>", self._duplo_clique)
        self.lista.bind("<Button-3>", self._menu_contexto)
        self.lista.bind("<Delete>", lambda e: self._remover())
        if DND_FILES:
            self.lista.drop_target_register(DND_FILES)
            self.lista.dnd_bind("<<Drop>>", lambda e: self.adicionar(self.tk.splitlist(e.data)))
        dica = ("Arraste vídeos ou pastas para a lista. " if DND_FILES else "") + \
            "Duplo clique: revisar a tradução (ou assistir, se já dublado). Botão direito: mais opções."
        ttk.Label(raiz, text=dica, style="Dica.TLabel").pack(anchor="w")

        # ---- opções
        fo = ttk.Frame(raiz)
        fo.pack(fill="x", pady=(8, 0))
        fo.columnconfigure(0, weight=1)
        fo.columnconfigure(1, weight=1)
        self._opcoes_voz(fo)
        self._opcoes_saida(fo)

        # ---- ações
        fa = ttk.Frame(raiz)
        fa.pack(fill="x", pady=(10, 4))
        self.bt_dublar = ttk.Button(fa, text="Dublar tudo", style="Grande.TButton",
                                    command=lambda: self._iniciar("completo"))
        self.bt_dublar.pack(side="left")
        self.bt_preparar = ttk.Button(fa, text="Só preparar traduções (para revisar)",
                                      command=lambda: self._iniciar("preparar"))
        self.bt_preparar.pack(side="left", padx=8)
        self.bt_cancelar = ttk.Button(fa, text="Cancelar", command=self._cancelar, state="disabled")
        self.bt_cancelar.pack(side="left")
        self.desligar = tk.BooleanVar(value=False)
        ttk.Checkbutton(fa, text="Desligar o computador ao terminar", variable=self.desligar).pack(
            side="left", padx=14)
        ttk.Button(fa, text="Registro…", command=self._abrir_log).pack(side="right")
        self.bt_pasta = ttk.Button(fa, text="Abrir pasta do resultado", state="disabled",
                                   command=lambda: self._mostrar_arquivo(self.ultimo_saida))
        self.bt_pasta.pack(side="right", padx=6)

        # ---- progresso
        self.status = tk.StringVar(value="Adicione vídeos ou pastas e clique em “Dublar tudo”.")
        ttk.Label(raiz, textvariable=self.status, font=("Segoe UI", 10)).pack(anchor="w")
        self.barra = ttk.Progressbar(raiz, maximum=1000)
        self.barra.pack(fill="x", pady=(2, 2))
        self.etapas = tk.StringVar()
        ttk.Label(raiz, textvariable=self.etapas, style="Dica.TLabel").pack(anchor="w")

        fl = ttk.Frame(raiz)
        fl.pack(fill="both", expand=False, pady=(4, 0))
        self.registro = tk.Text(fl, height=7, wrap="word", font=("Consolas", 9), state="disabled",
                                background="#fbfbfb")
        self.registro.pack(side="left", fill="both", expand=True)
        sl = ttk.Scrollbar(fl, orient="vertical", command=self.registro.yview)
        sl.pack(side="left", fill="y")
        self.registro.configure(yscrollcommand=sl.set)

    def _opcoes_voz(self, pai):
        f = ttk.LabelFrame(pai, text="Voz e tradução", padding=8)
        f.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        f.columnconfigure(1, weight=1)
        r = 0
        ttk.Label(f, text="Voz:").grid(row=r, column=0, sticky="w")
        fv = ttk.Frame(f)
        fv.grid(row=r, column=1, sticky="w", padx=6)
        self.voz = ttk.Combobox(fv, values=list(VOZES), state="readonly", width=22)
        self.voz.pack(side="left")
        self.bt_ouvir = ttk.Button(fv, text="▶ Ouvir", width=8, command=self._ouvir_amostra)
        self.bt_ouvir.pack(side="left", padx=4)

        r += 1
        ttk.Label(f, text="Velocidade da voz:").grid(row=r, column=0, sticky="w", pady=(6, 0))
        fvel = ttk.Frame(f)
        fvel.grid(row=r, column=1, sticky="w", padx=6, pady=(6, 0))
        self.velocidade = tk.IntVar(value=0)
        ttk.Scale(fvel, from_=-10, to=25, variable=self.velocidade, length=160,
                  command=lambda v: self.vel_txt.set(f"{int(float(v)):+d}%")).pack(side="left")
        self.vel_txt = tk.StringVar(value="+0%")
        ttk.Label(fvel, textvariable=self.vel_txt, width=6).pack(side="left", padx=4)

        r += 1
        ttk.Label(f, text="Tradutor:").grid(row=r, column=0, sticky="w", pady=(6, 0))
        self.tradutor = ttk.Combobox(f, values=list(TRADUTORES), state="readonly", width=34)
        self.tradutor.grid(row=r, column=1, sticky="w", padx=6, pady=(6, 0))
        self.tradutor.bind("<<ComboboxSelected>>", lambda e: self._atualizar_chave())

        r += 1
        self.lb_chave = ttk.Label(f, text="Chave da API (Claude):")
        self.lb_chave.grid(row=r, column=0, sticky="w", pady=(6, 0))
        fk = ttk.Frame(f)
        fk.grid(row=r, column=1, sticky="w", padx=6, pady=(6, 0))
        self.chave_var = tk.StringVar()
        self.chave = ttk.Entry(fk, show="•", width=36, textvariable=self.chave_var)
        self.chave.pack(side="left")
        self.chave_ok = tk.StringVar()
        ttk.Label(fk, textvariable=self.chave_ok, foreground="#1a7f37").pack(side="left", padx=6)
        self._salvar_agendado = None
        r += 1
        self.lb_chave_dica = ttk.Label(f, style="Dica.TLabel", text="Crie em console.anthropic.com. "
                                       "Custo aproximado: alguns centavos de dólar por vídeo.")
        self.lb_chave_dica.grid(row=r, column=1, sticky="w", padx=6)

        r += 1
        ttk.Label(f, text="Idioma dos vídeos:").grid(row=r, column=0, sticky="w", pady=(6, 0))
        self.idioma = ttk.Combobox(f, values=list(IDIOMAS), state="readonly", width=24)
        self.idioma.grid(row=r, column=1, sticky="w", padx=6, pady=(6, 0))

        r += 1
        ttk.Label(f, text="Transcrição:").grid(row=r, column=0, sticky="w", pady=(6, 0))
        self.modelo = ttk.Combobox(f, values=list(MODELOS), state="readonly", width=30)
        self.modelo.grid(row=r, column=1, sticky="w", padx=6, pady=(6, 0))

        r += 1
        ttk.Button(f, text="Editar glossário de xadrez…",
                   command=lambda: os.startfile(dublar.caminho_glossario())).grid(
            row=r, column=0, columnspan=2, sticky="w", pady=(8, 0))

    def _opcoes_saida(self, pai):
        f = ttk.LabelFrame(pai, text="Resultado", padding=8)
        f.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        f.columnconfigure(1, weight=1)
        r = 0
        ttk.Label(f, text="Salvar em:").grid(row=r, column=0, sticky="nw")
        fs = ttk.Frame(f)
        fs.grid(row=r, column=1, sticky="ew", padx=6)
        self.saida_modo = tk.StringVar(value="lado")
        ttk.Radiobutton(fs, text="pasta “Dublados” ao lado de cada vídeo", value="lado",
                        variable=self.saida_modo, command=self._saida_mudou).pack(anchor="w")
        fs2 = ttk.Frame(fs)
        fs2.pack(anchor="w", fill="x")
        ttk.Radiobutton(fs2, text="esta pasta:", value="fixa", variable=self.saida_modo,
                        command=self._saida_mudou).pack(side="left")
        self.saida_pasta = tk.StringVar()
        ttk.Entry(fs2, textvariable=self.saida_pasta, width=24).pack(side="left", padx=4, fill="x", expand=True)
        ttk.Button(fs2, text="…", width=3, command=self._escolher_saida).pack(side="left")

        r += 1
        ttk.Label(f, text="Faixas de áudio:").grid(row=r, column=0, sticky="w", pady=(6, 0))
        self.audio_principal = ttk.Combobox(f, values=list(AUDIOS_PRINCIPAIS), state="readonly", width=28)
        self.audio_principal.grid(row=r, column=1, sticky="w", padx=6, pady=(6, 0))

        r += 1
        ttk.Label(f, text="Som original na fala:").grid(row=r, column=0, sticky="w", pady=(6, 0))
        ff = ttk.Frame(f)
        ff.grid(row=r, column=1, sticky="w", padx=6, pady=(6, 0))
        self.fundo = tk.IntVar(value=0)
        ttk.Scale(ff, from_=0, to=50, variable=self.fundo, length=140,
                  command=lambda v: self.fundo_txt.set(self._txt_fundo())).pack(side="left")
        self.fundo_txt = tk.StringVar(value=self._txt_fundo())
        ttk.Label(ff, textvariable=self.fundo_txt, width=10).pack(side="left", padx=4)

        r += 1
        self.sons_pausas = tk.BooleanVar()
        self.legendas = tk.BooleanVar()
        self.pular = tk.BooleanVar()
        self.limpar = tk.BooleanVar()
        for var, texto in ((self.sons_pausas, "Manter o som original nas pausas (vinhetas, música)"),
                           (self.legendas, "Legendas em português (arquivo .srt e dentro do MP4)"),
                           (self.pular, "Pular vídeos que já foram dublados"),
                           (self.limpar, "Apagar áudios temporários ao terminar cada vídeo")):
            ttk.Checkbutton(f, text=texto, variable=var).grid(row=r, column=0, columnspan=2, sticky="w",
                                                             pady=(4, 0))
            r += 1

    def _txt_fundo(self):
        v = int(float(self.fundo.get()))
        return "desligado" if v == 0 else f"{v}%"

    def _atualizar_chave(self):
        estado = "normal" if TRADUTORES[self.tradutor.get()] == "claude" else "disabled"
        self.chave.configure(state=estado)

    # ================================================================= configuração
    def _carregar_opcoes(self):
        c = self.cfg
        self.voz.set(chave_por_valor(VOZES, c.voz))
        self.velocidade.set(c.velocidade)
        self.vel_txt.set(f"{c.velocidade:+d}%")
        self.tradutor.set(chave_por_valor(TRADUTORES, c.tradutor))
        self.chave_var.set(c.chave_claude)
        self.chave_ok.set("✓ salva" if c.chave_claude else "")
        self.chave_var.trace_add("write", lambda *a: self._agendar_salvar())
        self.tradutor.bind("<<ComboboxSelected>>", lambda e: (self._atualizar_chave(), self._agendar_salvar()),
                           add="+")
        self.idioma.set(chave_por_valor(IDIOMAS, c.idioma))
        self.modelo.set(chave_por_valor(MODELOS, c.modelo, 1))
        self.audio_principal.set(chave_por_valor(AUDIOS_PRINCIPAIS, c.audio_principal))
        self.fundo.set(int(c.fundo * 100))
        self.fundo_txt.set(self._txt_fundo())
        self.sons_pausas.set(c.sons_pausas)
        self.legendas.set(c.legendas)
        self.pular.set(c.pular_dublados)
        self.limpar.set(c.limpar_temporarios)
        self.saida_modo.set("fixa" if c.pasta_saida else "lado")
        self.saida_pasta.set(c.pasta_saida)
        self._atualizar_chave()

    def _ler_opcoes(self):
        fixa = self.saida_modo.get() == "fixa" and self.saida_pasta.get().strip()
        return dublar.Config(
            voz=VOZES[self.voz.get()], velocidade=int(float(self.velocidade.get())),
            modelo=MODELOS[self.modelo.get()], idioma=IDIOMAS[self.idioma.get()],
            tradutor=TRADUTORES[self.tradutor.get()], chave_claude=self.chave.get().strip(),
            audio_principal=AUDIOS_PRINCIPAIS[self.audio_principal.get()], legendas=self.legendas.get(),
            fundo=float(self.fundo.get()) / 100, sons_pausas=self.sons_pausas.get(),
            pasta_saida=os.path.normpath(self.saida_pasta.get().strip()) if fixa else "",
            pular_dublados=self.pular.get(), limpar_temporarios=self.limpar.get(),
            atalho_perguntado=self.cfg.atalho_perguntado)

    def _salvar_opcoes(self):
        self.cfg = self._ler_opcoes()
        try:
            self.cfg.salvar(CONFIG)
        except OSError as e:
            self.escrever(f"Não foi possível salvar as opções em {CONFIG}: {e}")
            return False
        return True

    def _agendar_salvar(self):
        """Salva logo depois de digitar (não depende de fechar a janela)."""
        if self._salvar_agendado:
            self.after_cancel(self._salvar_agendado)
        self.chave_ok.set("")

        def salvar():
            self._salvar_agendado = None
            if self._salvar_opcoes() and self.chave_var.get().strip():
                self.chave_ok.set("✓ salva")
        self._salvar_agendado = self.after(700, salvar)

    def _saida_mudou(self):
        self.cfg = self._ler_opcoes()
        self._atualizar_estados()

    def _escolher_saida(self):
        p = filedialog.askdirectory(title="Pasta onde salvar os vídeos dublados", parent=self)
        if p:
            self.saida_pasta.set(os.path.normpath(p))
            self.saida_modo.set("fixa")
            self._saida_mudou()

    # ================================================================= lista
    def adicionar(self, entradas):
        novos = [v for v in dublar.listar_videos(entradas) if not self.lista.exists(v)]
        for v in novos:
            self.lista.insert("", "end", iid=v, values=(os.path.basename(v), os.path.dirname(v), "…", ""))
        self._atualizar_estados(novos)
        if novos:
            threading.Thread(target=self._medir_duracoes, args=(novos,), daemon=True).start()
        elif entradas:
            self.escrever("Nenhum vídeo novo encontrado.")
        self._atualizar_resumo()

    def _medir_duracoes(self, videos):
        for v in videos:
            try:
                self.fila.put(("dur", v, dublar.duracao(v)))
            except Exception:
                self.fila.put(("dur", v, 0))

    def _atualizar_estados(self, videos=None):
        cfg = self._ler_opcoes()
        for v in videos or self.lista.get_children():
            if self.lote and v in self.lote_info.get("videos", ()):
                continue
            self._mostrar_status(v, ROTULOS[dublar.estado(v, cfg)])

    def _mostrar_status(self, v, texto):
        if not self.lista.exists(v):
            return
        self.lista.set(v, "status", texto)
        tag = "ok" if texto.startswith("✔") else "erro" if texto.startswith("✖") else \
            "revisar" if texto.startswith("✎") else ""
        self.lista.item(v, tags=(tag,) if tag else ())

    def _atualizar_resumo(self):
        itens = self.lista.get_children()
        total = sum(self.duracoes.get(v, 0) for v in itens)
        dub = sum(1 for v in itens if self.lista.set(v, "status").startswith("✔"))
        rev = sum(1 for v in itens if self.lista.set(v, "status").startswith("✎"))
        partes = [f"{len(itens)} vídeo(s)", fmt_dur(total) if total else ""]
        if dub:
            partes.append(f"{dub} dublado(s)")
        if rev:
            partes.append(f"{rev} p/ revisar")
        self.resumo_lista.set(" · ".join(p for p in partes if p))

    def _escolher(self):
        arqs = filedialog.askopenfilenames(
            title="Escolha os vídeos", parent=self,
            filetypes=[("Vídeos", " ".join("*" + e for e in dublar.VIDEO_EXT)), ("Todos os arquivos", "*.*")])
        self.adicionar(arqs)

    def _escolher_pasta(self):
        p = filedialog.askdirectory(title="Pasta com vídeos (subpastas incluídas)", parent=self)
        if p:
            self.adicionar([p])

    def _em_uso(self, v):
        return self.lote is not None and v in self.lote_info.get("videos", ())

    def _remover(self):
        for v in self.lista.selection():
            if not self._em_uso(v):
                self.lista.delete(v)
        self._atualizar_resumo()

    def _limpar(self):
        for v in self.lista.get_children():
            if not self._em_uso(v):
                self.lista.delete(v)
        self._atualizar_resumo()

    # ================================================================= menu e revisão
    def _duplo_clique(self, e):
        v = self.lista.identify_row(e.y)
        if not v:
            return
        cam = dublar.caminhos(v, self._ler_opcoes())
        if os.path.exists(cam["traducao"]):
            self._revisar(v)
        elif os.path.exists(cam["mp4"]):
            os.startfile(cam["mp4"])

    def _menu_contexto(self, e):
        v = self.lista.identify_row(e.y)
        if not v:
            return
        if v not in self.lista.selection():
            self.lista.selection_set(v)
        cam = dublar.caminhos(v, self._ler_opcoes())
        livre = not self._em_uso(v)
        m = tk.Menu(self, tearoff=0)
        m.add_command(label="Revisar tradução…", command=lambda: self._revisar(v),
                      state="normal" if os.path.exists(cam["traducao"]) else "disabled")
        m.add_command(label="Assistir vídeo dublado", command=lambda: os.startfile(cam["mp4"]),
                      state="normal" if os.path.exists(cam["mp4"]) else "disabled")
        m.add_command(label="Assistir original", command=lambda: os.startfile(v))
        m.add_command(label="Mostrar na pasta", command=lambda: self._mostrar_arquivo(
            cam["mp4"] if os.path.exists(cam["mp4"]) else v))
        m.add_separator()
        sel = list(self.lista.selection())
        tem_srt = [x for x in sel if os.path.exists(dublar.caminhos(x, self._ler_opcoes())["srt"])]
        m.add_command(label="Editar legenda (.srt)…", command=lambda: self._editar_srt(cam["srt"]),
                      state="normal" if os.path.exists(cam["srt"]) else "disabled")
        m.add_command(label=f"Refazer dublagem com a legenda ({len(tem_srt)})",
                      state="normal" if tem_srt and livre and not self.lote else "disabled",
                      command=lambda: self._refazer_pela_legenda(tem_srt))
        m.add_command(label=f"Refazer tradução ({len(sel)})", state="normal" if livre else "disabled",
                      command=lambda: self._refazer(sel, "traducao"))
        m.add_command(label=f"Refazer tudo – transcrição e tradução ({len(sel)})",
                      state="normal" if livre else "disabled", command=lambda: self._refazer(sel, "tudo"))
        m.add_separator()
        m.add_command(label="Remover da lista", command=self._remover)
        m.tk_popup(e.x_root, e.y_root)

    def _refazer(self, videos, desde):
        videos = [v for v in videos if not self._em_uso(v)]
        o_que = "a tradução" if desde == "traducao" else "a transcrição e a tradução"
        if not videos or not messagebox.askyesno(
                "Refazer", f"Apagar {o_que} e o vídeo dublado de {len(videos)} vídeo(s)?\n"
                "Eles serão refeitos na próxima vez que você clicar em Dublar.", parent=self):
            return
        cfg = self._ler_opcoes()
        for v in videos:
            dublar.refazer(v, cfg, desde)
        self._atualizar_estados(videos)
        self._atualizar_resumo()

    def _pode_revisar(self, v):
        if not self._em_uso(v):
            return True
        # Durante "só preparar", dá para revisar o que já ficou pronto.
        return self.lote_info.get("modo") == "preparar" and self.lista.set(v, "status").startswith("✎")

    def _revisar(self, v):
        if not self._pode_revisar(v):
            messagebox.showinfo("Revisar", "Este vídeo está sendo dublado agora. Aguarde terminar.", parent=self)
            return
        cfg = self._ler_opcoes()
        ed = EditorTraducao(self, v, cfg)
        if ed.alterado:
            cam = dublar.caminhos(v, cfg)
            if os.path.exists(cam["mp4"]) and messagebox.askyesno(
                    "Revisar", "Este vídeo já tinha sido dublado com a tradução antiga.\n"
                    "Apagar o vídeo dublado para refazê-lo com a revisão na próxima vez que clicar em Dublar?",
                    parent=self):
                for p in (cam["mp4"], cam["srt"]):
                    if os.path.exists(p):
                        os.remove(p)
            if not self._em_uso(v):
                self._atualizar_estados([v])
            self._atualizar_resumo()

    # ================================================================= registro
    def escrever(self, msg):
        self.registro.configure(state="normal")
        self.registro.insert("end", msg + "\n")
        if int(self.registro.index("end-1c").split(".")[0]) > 3000:
            self.registro.delete("1.0", "500.0")
        self.registro.see("end")
        self.registro.configure(state="disabled")

    def _abrir_log(self):
        if self.lote_info.get("log") and os.path.exists(self.lote_info["log"]):
            os.startfile(self.lote_info["log"])
        else:
            pasta = os.path.join(dublar.APP_DIR, "logs")
            os.makedirs(pasta, exist_ok=True)
            os.startfile(pasta)

    def _mostrar_arquivo(self, path):
        if path and os.path.exists(path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])

    # ================================================================= fila de eventos
    def _ler_fila(self):
        try:
            for _ in range(500):
                tipo, *d = self.fila.get_nowait()
                if tipo == "log":
                    self.escrever(d[0])
                elif tipo == "status":
                    self._evento_status(*d)
                elif tipo == "prog":
                    self._evento_prog(*d)
                elif tipo == "dur":
                    v, seg = d
                    self.duracoes[v] = seg
                    if self.lista.exists(v):
                        self.lista.set(v, "dur", fmt_dur(seg) if seg else "?")
                    self._atualizar_resumo()
                elif tipo == "concluido":
                    self.ultimo_saida = d[1]
                    self.bt_pasta.configure(state="normal")
                elif tipo == "fim":
                    self._terminou(d[0])
                elif tipo == "chamar":
                    d[0]()
        except queue.Empty:
            pass
        self.after(100, self._ler_fila)

    def _evento_status(self, v, texto):
        info = self.lote_info
        self._mostrar_status(v, texto)
        if not info:
            return
        if texto in FINAIS or texto == "✔ já dublado":
            info.setdefault("finais", set()).add(v)
            if texto == "✔ já dublado":
                info["pulados"].add(v)
            info["frac"][v] = 1.0
            info.get("ativos", {}).pop(v, None)
        self._atualizar_resumo()

    def _evento_prog(self, v, frac, etapa):
        info = self.lote_info
        if not info:
            return
        if info["modo"] == "preparar":
            frac = min(frac / 0.66, 1.0)
        info["frac"][v] = frac
        info.setdefault("ativos", {})[v] = (etapa, frac)
        if not self.lista.set(v, "status").startswith(("✔", "✎", "✖")):
            self._mostrar_status(v, f"{etapa.split(' ')[0].lower()} {frac:.0%}")

    def _relogio(self):
        info = self.lote_info
        if self.lote and info:
            vids = [v for v in info["videos"] if v not in info["pulados"]]
            pesos = {v: max(self.duracoes.get(v, 0), 1) for v in vids}
            total = sum(pesos.values()) or 1
            feito = sum(pesos[v] * info["frac"].get(v, 0) for v in vids)
            p = feito / total
            self.barra["value"] = 1000 * p
            n_fim = len([v for v in info.get("finais", ()) if v in pesos])
            texto = f"{n_fim} de {len(vids)} vídeo(s) – {p:.0%}"
            dec = time.time() - info["t0"]
            if p > 0.02 and dec > 60:
                texto += f" – faltam ~{fmt_dur(dec * (1 - p) / p)}"
            self.status.set(texto + (" – cancelando…" if self.lote.cancelar.is_set() else ""))
            ativos = info.get("ativos", {})
            self.etapas.set("   |   ".join(f"{os.path.basename(v)}: {e}" for v, (e, f) in list(ativos.items())[-2:]))
        self.after(1000, self._relogio)

    # ================================================================= execução
    def _ouvir_amostra(self):
        self.bt_ouvir.configure(state="disabled")
        voz, vel = VOZES[self.voz.get()], int(float(self.velocidade.get()))

        def tarefa():
            try:
                tocar_texto(AMOSTRA, voz, vel)
            except Exception as e:
                self.fila.put(("log", f"Não foi possível tocar a amostra: {e}"))
            finally:
                self.fila.put(("chamar", lambda: self.bt_ouvir.configure(state="normal")))
        threading.Thread(target=tarefa, daemon=True).start()

    def _editar_srt(self, srt):
        """Abre a legenda no programa associado a .srt (ou no Bloco de Notas)."""
        messagebox.showinfo(
            "Editar legenda",
            "Corrija o texto das falas e salve o arquivo.\n\n"
            "• Apagar um bloco inteiro tira aquela fala da dublagem.\n"
            "• Mudar o horário de um bloco faz a fala começar no novo horário.\n"
            "• Os lances podem ficar em notação (Cf3, O-O): a voz lê por extenso.\n\n"
            "Depois volte aqui: o vídeo aparece como “✎ legenda editada” e é refeito em “Dublar tudo”.",
            parent=self)
        try:
            os.startfile(srt)
        except OSError:
            subprocess.Popen(["notepad", srt])

    def _refazer_pela_legenda(self, videos):
        """Marca as legendas como editadas e dubla de novo só esses vídeos."""
        cfg = self._ler_opcoes()
        agora = time.time() + 2
        for v in videos:
            os.utime(dublar.caminhos(v, cfg)["srt"], (agora, agora))
        self._iniciar("completo", videos)

    def _ao_focar(self, e):
        """Ao voltar para a janela (ex.: depois de editar uma legenda), atualiza as situações."""
        if e.widget is self and not self.lote:
            self._atualizar_estados()
            self._atualizar_resumo()

    def _iniciar(self, modo, videos=None):
        if self.lote:
            return
        videos = videos or list(self.lista.get_children())
        if not videos:
            messagebox.showinfo("Dublador", "Adicione vídeos ou uma pasta.", parent=self)
            return
        cfg = self._ler_opcoes()
        if self.saida_modo.get() == "fixa" and not cfg.pasta_saida:
            messagebox.showinfo("Dublador", "Escolha a pasta onde salvar os vídeos dublados.", parent=self)
            return
        if cfg.tradutor == "claude" and not cfg.chave_claude and not os.environ.get("ANTHROPIC_API_KEY"):
            if not messagebox.askyesno("Claude", "Nenhuma chave da API do Claude informada.\n"
                                       "Continuar mesmo assim? (sem chave válida, o Google será usado)",
                                       parent=self):
                return
        self._salvar_opcoes()
        if modo == "completo" and not cfg.pular_dublados:
            ja = [v for v in videos if dublar.estado(v, cfg) == "dublado"]
            if ja and not messagebox.askyesno(
                    "Dublador", f"{len(ja)} vídeo(s) já dublado(s) serão refeitos (a tradução existente é "
                    "reaproveitada). Continuar?", parent=self):
                return
            for v in ja:  # remove o MP4 antigo para que seja gerado de novo
                c = dublar.caminhos(v, cfg)
                os.remove(c["mp4"])
        self.lote = dublar.Lote(videos, cfg, modo, EventosGUI(self.fila))
        self.lote_info = {"videos": set(videos), "modo": modo, "t0": time.time(), "frac": {},
                          "pulados": set(), "finais": set(), "ativos": {}, "log": self.lote.arquivo_log}
        for w in (self.bt_dublar, self.bt_preparar, self.bt_remover, self.bt_limpar):
            w.configure(state="disabled")
        self.bt_cancelar.configure(state="normal")
        self.barra["value"] = 0
        for v in videos:
            self._mostrar_status(v, "aguardando")

        def rodar():
            try:
                r = self.lote.executar()
            except Exception as e:  # não deve acontecer, mas não deixa a janela travada
                self.fila.put(("log", f"ERRO inesperado: {e}"))
                r = {"feitos": 0, "preparados": 0, "erros": 1, "pulados": 0, "ultimo": None}
            self.fila.put(("fim", r))
        threading.Thread(target=rodar, daemon=True).start()

    def _cancelar(self):
        if self.lote and messagebox.askyesno(
                "Cancelar", "Parar o lote? O que já foi feito fica salvo e é reaproveitado depois.", parent=self):
            self.lote.cancelar.set()

    def _terminou(self, r):
        cancelado = self.lote.cancelar.is_set()
        modo = self.lote_info["modo"]
        self.lote = None
        for w in (self.bt_dublar, self.bt_preparar, self.bt_remover, self.bt_limpar):
            w.configure(state="normal")
        self.bt_cancelar.configure(state="disabled")
        self._atualizar_estados()
        self._atualizar_resumo()
        self.etapas.set("")
        partes = []
        if r["feitos"]:
            partes.append(f"{r['feitos']} dublado(s)")
        if r["preparados"]:
            partes.append(f"{r['preparados']} pronto(s) para revisar")
        if r["pulados"]:
            partes.append(f"{r['pulados']} já estavam dublados")
        if r["erros"]:
            partes.append(f"{r['erros']} com erro (veja o registro)")
        dec = time.time() - self.lote_info["t0"]
        msg = ("Cancelado. " if cancelado else "Concluído: ") + (", ".join(partes) or "nada a fazer") + \
            f". Tempo: {fmt_dur(dec)}."
        self.status.set(msg)
        if not cancelado:
            self.barra["value"] = 1000
        self.bell()
        if modo == "preparar" and r["preparados"] and not cancelado:
            msg += "\n\nDê duplo clique nos vídeos “✎ pronto p/ revisar” para revisar e depois clique em “Dublar tudo”."
        if self.desligar.get() and not cancelado:
            self._desligar()
        else:
            messagebox.showinfo("Dublador", msg, parent=self)

    def _desligar(self):
        subprocess.Popen(["shutdown", "/s", "/t", "120", "/c", "Dublador: lote concluído."],
                         creationflags=dublar.SEM_JANELA)
        if messagebox.askyesno("Desligar", "O computador será desligado em 2 minutos.\n\n"
                               "Cancelar o desligamento?", parent=self):
            subprocess.Popen(["shutdown", "/a"], creationflags=dublar.SEM_JANELA)

    def _fechar(self):
        if self.lote and not messagebox.askyesno(
                "Sair", "Um lote está em andamento. Sair mesmo assim?\n"
                "(o que já foi feito é reaproveitado na próxima vez)", parent=self):
            return
        if self.lote:
            self.lote.cancelar.set()
        self._salvar_opcoes()
        self.destroy()


class EditorTraducao(tk.Toplevel):
    """Revisão da tradução fala por fala, com estimativa de tempo, áudio e substituição em massa."""

    def __init__(self, mestre, video, cfg):
        super().__init__(mestre)
        self.title(f"Revisar tradução – {os.path.basename(video)}")
        self.geometry("1150x720")
        self.minsize(900, 560)
        self.transient(mestre)
        self.video, self.cfg = video, cfg
        self.alterado = False
        self.caminho = dublar.caminhos(video, cfg)["traducao"]
        self.dados = dublar.carregar_json(self.caminho)
        self.segs = self.dados["segments"]
        self.atual = None
        self._montar()
        for i in range(len(self.segs)):
            self._atualizar_linha(i)
        self._contar_longas()
        if self.segs:
            self.tabela.selection_set("0")
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self._cancelar)
        self.bind("<Control-Return>", lambda e: (self._mover(1), "break")[1])
        self.bind("<Control-s>", lambda e: self._salvar())
        self.wait_window()

    def _montar(self):
        r = ttk.Frame(self, padding=10)
        r.pack(fill="both", expand=True)

        fb = ttk.Frame(r)
        fb.pack(fill="x")
        ttk.Label(fb, text="Localizar:").pack(side="left")
        self.busca = ttk.Entry(fb, width=22)
        self.busca.pack(side="left", padx=4)
        ttk.Label(fb, text="Substituir por:").pack(side="left", padx=(8, 0))
        self.troca = ttk.Entry(fb, width=22)
        self.troca.pack(side="left", padx=4)
        self.no_glossario = tk.BooleanVar(value=True)
        ttk.Button(fb, text="Substituir em todas", command=self._substituir).pack(side="left", padx=4)
        ttk.Checkbutton(fb, text="e guardar no glossário (vale para os próximos vídeos)",
                        variable=self.no_glossario).pack(side="left", padx=6)

        ft = ttk.Frame(r)
        ft.pack(fill="both", expand=True, pady=6)
        self.tabela = ttk.Treeview(ft, columns=("n", "t", "orig", "pt", "cabe"), show="headings",
                                   selectmode="browse")
        for c, t, w, st in (("n", "#", 40, False), ("t", "Tempo", 64, False), ("orig", "Original", 420, True),
                            ("pt", "Português", 420, True), ("cabe", "Tempo", 90, False)):
            self.tabela.heading(c, text=t)
            self.tabela.column(c, width=w, stretch=st)
        self.tabela.tag_configure("longa", background="#fff4ce")
        self.tabela.tag_configure("muito", background="#ffd8d3")
        for i, s in enumerate(self.segs):
            self.tabela.insert("", "end", iid=str(i), values=(i + 1, self._tempo(s["start"]), s["text"], s["pt"], ""))
        self.tabela.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(ft, orient="vertical", command=self.tabela.yview)
        sb.pack(side="left", fill="y")
        self.tabela.configure(yscrollcommand=sb.set)
        self.tabela.bind("<<TreeviewSelect>>", self._selecionar)

        fe = ttk.LabelFrame(r, text="Fala selecionada", padding=8)
        fe.pack(fill="x")
        self.orig = tk.StringVar()
        ttk.Label(fe, textvariable=self.orig, wraplength=1080, foreground="#444").pack(anchor="w")
        self.texto = tk.Text(fe, height=3, wrap="word", font=("Segoe UI", 11), undo=True)
        self.texto.pack(fill="x", pady=6)
        self.texto.bind("<KeyRelease>", lambda e: self._medir_atual())
        fbt = ttk.Frame(fe)
        fbt.pack(fill="x")
        ttk.Button(fbt, text="◀ Anterior", command=lambda: self._mover(-1)).pack(side="left")
        ttk.Button(fbt, text="Próxima ▶  (Ctrl+Enter)", command=lambda: self._mover(1)).pack(side="left", padx=6)
        ttk.Button(fbt, text="🔊 Original", command=self._ouvir_original).pack(side="left", padx=(14, 4))
        ttk.Button(fbt, text="🔊 Português", command=self._ouvir_pt).pack(side="left")
        self.cabe = tk.StringVar()
        ttk.Label(fbt, textvariable=self.cabe).pack(side="left", padx=14)

        fz = ttk.Frame(r)
        fz.pack(fill="x", pady=(10, 0))
        self.longas = tk.StringVar()
        ttk.Label(fz, textvariable=self.longas, style="Dica.TLabel").pack(side="left")
        ttk.Button(fz, text="Salvar  (Ctrl+S)", style="Grande.TButton", command=self._salvar).pack(side="right")
        ttk.Button(fz, text="Cancelar", command=self._cancelar).pack(side="right", padx=8)

    @staticmethod
    def _tempo(seg):
        return f"{int(seg // 60)}:{seg % 60:04.1f}"

    def _medida(self, i, texto=None):
        """Estimativa da duração da fala em português x espaço disponível."""
        texto = self.segs[i]["pt"] if texto is None else texto
        espaco = (self.segs[i + 1]["start"] - self.segs[i]["start"]) if i + 1 < len(self.segs) else 99
        cps = CARACTERES_POR_SEGUNDO * (1 + self.cfg.velocidade / 100)
        return len(dublar.texto_falado(texto)) / cps, espaco

    def _atualizar_linha(self, i):
        est, esp = self._medida(i)
        r = est / esp if esp else 1
        tag = "muito" if r > 1.5 else "longa" if r > 1.2 else ""
        rotulo = "⚠⚠ longa" if tag == "muito" else "⚠ longa" if tag else "ok"
        self.tabela.item(str(i), values=(i + 1, self._tempo(self.segs[i]["start"]), self.segs[i]["text"],
                                         self.segs[i]["pt"], rotulo), tags=(tag,) if tag else ())

    def _contar_longas(self):
        n = sum(1 for i in range(len(self.segs)) if self.tabela.item(str(i), "tags"))
        self.longas.set(f"{len(self.segs)} falas · {n} provavelmente longas (serão aceleradas; "
                        "encurte as marcadas em vermelho se ficar rápido demais)" if n else f"{len(self.segs)} falas")

    def _medir_atual(self):
        if self.atual is None:
            return
        est, esp = self._medida(self.atual, " ".join(self.texto.get("1.0", "end").split()))
        self.cabe.set(f"Estimativa: {est:.1f}s de fala para {esp:.1f}s disponíveis" if esp < 99 else
                      f"Estimativa: {est:.1f}s de fala")

    def _guardar_atual(self):
        if self.atual is not None:
            novo = " ".join(self.texto.get("1.0", "end").split())
            if novo != self.segs[self.atual]["pt"]:
                self.segs[self.atual]["pt"] = novo
                self.alterado_pendente = True
                self._atualizar_linha(self.atual)
                self._contar_longas()

    def _selecionar(self, _=None):
        sel = self.tabela.selection()
        if not sel:
            return
        self._guardar_atual()
        self.atual = int(sel[0])
        s = self.segs[self.atual]
        self.orig.set(f"Original ({self._tempo(s['start'])}–{self._tempo(s['end'])}): {s['text']}")
        self.texto.delete("1.0", "end")
        self.texto.insert("1.0", s["pt"])
        self.texto.focus_set()
        self._medir_atual()

    def _mover(self, d):
        if self.atual is None:
            return
        i = min(max(self.atual + d, 0), len(self.segs) - 1)
        self.tabela.selection_set(str(i))
        self.tabela.see(str(i))

    def _substituir(self):
        de, para = self.busca.get().strip(), self.troca.get().strip()
        if not de:
            return
        self._guardar_atual()
        n = 0
        for i, s in enumerate(self.segs):
            novo = dublar.aplicar_glossario(s["pt"], [(de, para)])
            if novo != s["pt"]:
                s["pt"] = novo
                self._atualizar_linha(i)
                n += 1
        if n:
            self.alterado_pendente = True
        if self.atual is not None:
            self.texto.delete("1.0", "end")
            self.texto.insert("1.0", self.segs[self.atual]["pt"])
        if self.no_glossario.get():
            dublar.adicionar_ao_glossario(de, para)
        self._contar_longas()
        messagebox.showinfo("Substituir", f"{n} fala(s) alterada(s)." +
                            ("\nRegra guardada no glossário." if self.no_glossario.get() else ""), parent=self)

    def _tocar(self, f):
        threading.Thread(target=lambda: self._seguro(f), daemon=True).start()

    @staticmethod
    def _seguro(f):
        try:
            f()
        except Exception:
            pass

    def _ouvir_original(self):
        if self.atual is not None:
            s = self.segs[self.atual]
            self._tocar(lambda: tocar_trecho(self.video, s["start"], s["end"]))

    def _ouvir_pt(self):
        texto = " ".join(self.texto.get("1.0", "end").split())
        if texto:
            voz, vel = self.cfg.voz, self.cfg.velocidade
            self._tocar(lambda: tocar_texto(texto, voz, vel))

    def _salvar(self):
        self._guardar_atual()
        if getattr(self, "alterado_pendente", False):
            self.dados["revisado"] = True
            dublar.salvar_json(self.caminho, self.dados)
            self.alterado = True
        self.destroy()

    def _cancelar(self):
        self._guardar_atual()
        if getattr(self, "alterado_pendente", False) and not messagebox.askyesno(
                "Revisar", "Descartar as alterações?", parent=self):
            return
        self.destroy()


if __name__ == "__main__":
    App(sys.argv[1:]).mainloop()
