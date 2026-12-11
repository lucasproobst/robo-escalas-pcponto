"""Robô de Escalas PcPonto – interface."""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, messagebox, ttk

import customtkinter as ctk

import driver as drv
from config import JANELAS, PONTOS, PADRAO, Config
from model import (DIAS, Funcionario, Job, Plano, candidatos_por_nome, data_dir, fmt_min,
                   ler_lista_pcponto, palpite, parse_codigos, parse_data)
import updater
from runner import ETAPAS, ETAPAS_PADRAO, Runner

APP_NOME = "Robô de Escalas – PcPonto"
VERSAO = "1.15.4"
ACCENT = "#3B82F6"
BG = "#0F1117"
CARD = "#171A23"
CARD2 = "#1E2230"
TXT2 = "#9AA3B5"
OK, ERRO, ALERTA = "#22C55E", "#EF4444", "#F59E0B"

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


def set_entry(e: ctk.CTkEntry, v):
    e.delete(0, "end")
    if v not in (None, ""):
        e.insert(0, str(v))


def int_ou_none(txt: str):
    txt = (txt or "").strip()
    return int(txt) if txt else None


def abrir_pasta(p):
    try:
        if sys.platform == "win32":
            os.startfile(p)  # noqa
        else:
            subprocess.Popen(["xdg-open", str(p)])
    except Exception:
        pass


# ============================================================ componentes
class Card(ctk.CTkFrame):
    def __init__(self, master, titulo=None, **kw):
        super().__init__(master, fg_color=CARD, corner_radius=14, **kw)
        if titulo:
            ctk.CTkLabel(self, text=titulo, font=ctk.CTkFont(size=15, weight="bold"),
                         anchor="w").pack(fill="x", padx=16, pady=(14, 6))


def campo(master, rotulo, largura=120, placeholder=""):
    f = ctk.CTkFrame(master, fg_color="transparent")
    ctk.CTkLabel(f, text=rotulo, text_color=TXT2, font=ctk.CTkFont(size=12), anchor="w").pack(fill="x")
    e = ctk.CTkEntry(f, width=largura, placeholder_text=placeholder, fg_color=CARD2, border_color="#2A3042")
    e.pack(fill="x", pady=(2, 0))
    return f, e


def tabela(master, colunas: list[tuple[str, str, int]], altura=12):
    estilo = ttk.Style()
    estilo.theme_use("clam")
    estilo.configure("Bot.Treeview", background=CARD2, fieldbackground=CARD2, foreground="#E5E7EB",
                     rowheight=30, borderwidth=0, font=("Segoe UI", 10))
    estilo.configure("Bot.Treeview.Heading", background="#232838", foreground=TXT2, relief="flat",
                     font=("Segoe UI", 10, "bold"), padding=6)
    estilo.layout("Bot.Treeview", [("Bot.Treeview.treearea", {"sticky": "nswe"})])
    estilo.map("Bot.Treeview", background=[("selected", ACCENT)], foreground=[("selected", "white")])
    estilo.map("Bot.Treeview.Heading", background=[("active", "#2A3042")])
    fr = ctk.CTkFrame(master, fg_color=CARD2, corner_radius=10)
    tv = ttk.Treeview(fr, columns=[c[0] for c in colunas], show="headings", height=altura,
                      style="Bot.Treeview", selectmode="extended")
    for cid, txt, w in colunas:
        tv.heading(cid, text=txt)
        tv.column(cid, width=w, anchor="w", stretch=True)
    sb = ctk.CTkScrollbar(fr, command=tv.yview)
    tv.configure(yscrollcommand=sb.set)
    tv.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=6)
    sb.pack(side="right", fill="y", pady=6)
    tv.tag_configure("ok", foreground=OK)
    tv.tag_configure("erro", foreground=ERRO)
    tv.tag_configure("parcial", foreground=ALERTA)
    return fr, tv


# ============================================================ app
class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_NOME}  v{VERSAO}")
        self.geometry("1280x800")
        self.minsize(1100, 700)
        self.configure(fg_color=BG)
        try:
            ico = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icone.ico")
            if sys.platform == "win32" and os.path.exists(ico):
                self.iconbitmap(ico)
        except Exception:
            pass
        self.cfg = Config()
        self.job = Job.load()
        self._dados_iniciais()
        if not self.cfg.data["opcoes"].get("fix_1_7"):
            for f in self.job.funcionarios:
                p = self.job.plano(f.plano_id)
                if f.nome and p and f.codigo and f.codigo in (p.cod_horario_dia, p.cod_quadro):
                    f.codigo, f.status, f.msg, f.etapa_ok = 0, "pendente", "", []
            self.cfg.data["opcoes"]["fix_1_7"] = True
            self.cfg.save()
            self.job.save()
        if not self.cfg.data["opcoes"].get("reset_1_3"):     # pedido: recomeçar do zero (uma vez)
            for p in self.job.planos:
                p.cod_horario_dia = p.cod_escala = p.cod_quadro = None
            for f in self.job.funcionarios:
                f.status, f.msg, f.etapa_ok = "pendente", "", []
            self.cfg.data["opcoes"]["reset_1_3"] = True
            self.cfg.save()
            self.job.save()
        self._aplicar_pacotes()
        if not self.cfg.data["opcoes"].get("memoria_semeada"):   # 1.15: a memória começa com o que já foi feito
            try:
                from model import Memoria
                Memoria().semear(self.job)
                self.cfg.data["opcoes"]["memoria_semeada"] = True
                self.cfg.save()
            except Exception:
                pass
        self.fila: queue.Queue = queue.Queue()
        self.controle: drv.Controle | None = None
        self.rodando = False
        self.passo_evento = threading.Event()
        self.mini = None
        self.assistente = None
        self._teclas_antes = {}
        self.arquivo_log = None

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._sidebar()
        self.area = ctk.CTkFrame(self, fg_color="transparent")
        self.area.grid(row=0, column=1, sticky="nsew", padx=18, pady=18)
        self.area.grid_columnconfigure(0, weight=1)
        self.area.grid_rowconfigure(0, weight=1)
        self.paginas = {
            "horarios": self._pg_horarios(),
            "funcionarios": self._pg_funcionarios(),
            "executar": self._pg_executar(),
            "calibracao": self._pg_calibracao(),
            "config": self._pg_config(),
            "ajuda": self._pg_ajuda(),
        }
        self.mostrar("horarios")
        self.after(100, self._loop)
        self.protocol("WM_DELETE_WINDOW", self._sair)
        self._ultimo_uso = 0.0
        self._upd_pendente = None
        self._verificando = False
        self.bind_all("<Key>", self._uso, add="+")
        self.bind_all("<Button>", self._uso, add="+")
        self.after(300, self._restaurar_reinicio)
        if self.cfg.data["opcoes"].get("atualizar_auto", True):
            self.after(2000, self._ciclo_atualizacao)

    def _dados_iniciais(self):
        """Na primeira abertura depois de instalar, junta à lista os horários que vieram no instalador."""
        import hashlib
        import json
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dados_iniciais.json")
        if not os.path.exists(p):
            return
        bruto = open(p, "rb").read()
        marca = hashlib.sha256(bruto).hexdigest()[:16]
        if self.cfg.data["opcoes"].get("dados_iniciais") == marca:
            return
        try:
            novos = Job.from_dict(json.loads(bruto.decode("utf-8")))
        except Exception:
            return
        for n in novos.planos:
            n.normalizar()
            igual = next((x for x in self.job.planos if (x.e1, x.s1, x.e2, x.s2) == (n.e1, n.s1, n.e2, n.s2)), None)
            if igual:
                if not igual.funcionarios_txt:
                    igual.funcionarios_txt = n.funcionarios_txt
            else:
                self.job.planos.append(n)
        self.cfg.data["opcoes"]["dados_iniciais"] = marca
        self.cfg.save()
        self.job.save()

    # ------------------------------------------------------------ atualização
    INTERVALO_ATUALIZACAO_MS = 3 * 60 * 1000

    def _uso(self, _ev=None):
        import time
        self._ultimo_uso = time.time()

    def _ciclo_atualizacao(self):
        """Procura versão nova a cada 3 minutos, em segundo plano."""
        if self.cfg.data["opcoes"].get("atualizar_auto", True) and not self._verificando \
                and not self._upd_pendente:
            self._checar_atualizacao(manual=False)
        self.after(self.INTERVALO_ATUALIZACAO_MS, self._ciclo_atualizacao)

    def _toast(self, texto, cor=OK, segundos=8):
        try:
            t = ctk.CTkFrame(self, fg_color=CARD2, corner_radius=12, border_width=1, border_color=cor)
            ctk.CTkLabel(t, text=texto, wraplength=420, justify="left").pack(padx=16, pady=10)
            t.place(relx=1.0, rely=1.0, x=-20, y=-20, anchor="se")
            self.after(segundos * 1000, t.destroy)
        except Exception:
            pass

    def _tentar_aplicar(self):
        """Reabre o robô na versão nova sozinho, quando ele não está ocupado."""
        import time
        if not self._upd_pendente:
            return
        ocupado = self.rodando or self.assistente or (time.time() - self._ultimo_uso) < 20
        if ocupado:
            self.after(5000, self._tentar_aplicar)
            return
        self._reiniciar_silencioso()

    def _reiniciar_silencioso(self):
        import json
        ver, notas = self._upd_pendente
        try:
            estado = {"pagina": getattr(self, "pagina_atual", "horarios"), "geometria": self.geometry(),
                      "maximizado": self.state() == "zoomed", "versao": ver, "notas": notas}
            (data_dir() / "reinicio.json").write_text(json.dumps(estado, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
        self._reiniciar()

    def _restaurar_reinicio(self):
        import json
        p = data_dir() / "reinicio.json"
        if not p.exists():
            return
        try:
            est = json.loads(p.read_text(encoding="utf-8"))
            p.unlink()
            self.geometry(est.get("geometria", ""))
            if est.get("maximizado"):
                self.state("zoomed")
            self.mostrar(est.get("pagina", "horarios"))
            self._toast(f"✔ Atualizado para a versão {VERSAO}. {est.get('notas', '')}")
        except Exception:
            pass

    def _checar_atualizacao(self, manual=True):
        self._upd_manual = manual
        if self._verificando:
            if manual:
                messagebox.showinfo(APP_NOME, "Já estou procurando atualização agora. Aguarde um instante.")
            return
        self._verificando = True

        def trabalho():
            trava = None
            try:
                import msvcrt
                trava = open(data_dir() / "atualizando.lock", "w")
                msvcrt.locking(trava.fileno(), msvcrt.LK_NBLCK, 1)   # só um robô aberto atualiza por vez
            except ImportError:
                pass
            except OSError:
                self.fila.put(("upd_nada", False))
                return
            try:
                man = updater.verificar(VERSAO)
                if not man:
                    self.fila.put(("upd_nada", manual))
                    return
                pasta = os.path.dirname(os.path.abspath(__file__))
                arqs = updater.aplicar(man, __import__("pathlib").Path(pasta))
                self.fila.put(("upd_ok", (man.get("versao"), man.get("notas", ""), arqs)))
            except Exception as e:
                self.fila.put(("upd_erro", (manual, str(e))))
            finally:
                if trava:
                    try:
                        trava.close()
                    except OSError:
                        pass
        threading.Thread(target=trabalho, daemon=True).start()

    def _reiniciar(self):
        self.salvar_job()
        self.cfg.save()
        subprocess.Popen([sys.executable, os.path.abspath(__file__)])
        self.destroy()

    # ------------------------------------------------------------ layout base
    def _sidebar(self):
        sb = ctk.CTkFrame(self, width=230, fg_color=CARD, corner_radius=0)
        sb.grid(row=0, column=0, sticky="nsw")
        sb.grid_propagate(False)
        ctk.CTkLabel(sb, text="⏱  Robô de Escalas", font=ctk.CTkFont(size=19, weight="bold")).pack(
            anchor="w", padx=20, pady=(24, 0))
        ctk.CTkLabel(sb, text=f"PcPonto · versão {VERSAO}", text_color=TXT2).pack(anchor="w", padx=20)
        self.nav = {}
        itens = [("horarios", "🕘  Horários novos"), ("funcionarios", "👥  Funcionários"),
                 ("executar", "🚀  Executar"), ("calibracao", "🎯  Calibração"),
                 ("config", "⚙  Configurações"), ("ajuda", "❓  Como funciona")]
        ctk.CTkFrame(sb, height=1, fg_color="#262B3A").pack(fill="x", padx=16, pady=18)
        for k, t in itens:
            b = ctk.CTkButton(sb, text=t, anchor="w", height=40, corner_radius=10, fg_color="transparent",
                              hover_color=CARD2, font=ctk.CTkFont(size=14),
                              command=lambda k=k: self.mostrar(k))
            b.pack(fill="x", padx=12, pady=2)
            self.nav[k] = b
        self.lbl_status = ctk.CTkLabel(sb, text="", text_color=TXT2, justify="left", anchor="w",
                                       font=ctk.CTkFont(size=12))
        self.lbl_status.pack(side="bottom", fill="x", padx=20, pady=20)
        self._atualiza_status()

    def mostrar(self, k):
        self.pagina_atual = k
        for nome, pg in self.paginas.items():
            pg.grid_forget()
        self.paginas[k].grid(row=0, column=0, sticky="nsew")
        for nome, b in self.nav.items():
            b.configure(fg_color=ACCENT if nome == k else "transparent")
        if k == "executar":
            self._resumo_execucao()
        if k == "funcionarios":
            self._planos_no_menu()
        if k == "calibracao":
            self._lista_pontos()

    def _atualiza_status(self):
        tot = len(PONTOS)
        cal = sum(1 for k in PONTOS if self.cfg.calibrado(k))
        ok = sum(1 for f in self.job.funcionarios if f.status == "ok")
        self.lbl_status.configure(
            text=f"Horários: {len(self.job.planos)}\nFuncionários: {len(self.job.funcionarios)} "
                 f"({ok} prontos)\nCalibração: {cal}/{tot} pontos\nPeríodo: {self.job.periodo}")

    def salvar_job(self):
        self.job.save()

    def _cabecalho(self, pai, titulo, sub):
        h = ctk.CTkFrame(pai, fg_color="transparent")
        h.pack(fill="x", pady=(0, 12))
        ctk.CTkLabel(h, text=titulo, font=ctk.CTkFont(size=24, weight="bold"), anchor="w").pack(fill="x")
        ctk.CTkLabel(h, text=sub, text_color=TXT2, anchor="w", justify="left").pack(fill="x")
        return h

    # ============================================================ HORÁRIOS
    def _pg_horarios(self):
        pg = ctk.CTkFrame(self.area, fg_color="transparent")
        self._cabecalho(pg, "Horários novos",
                        "Cada linha vira um cadastro em Cadastros › Horários por dia no PcPonto. "
                        "Horários iguais são cadastrados uma vez só.")
        corpo = ctk.CTkFrame(pg, fg_color="transparent")
        corpo.pack(fill="both", expand=True)
        corpo.grid_columnconfigure(0, weight=1)
        corpo.grid_columnconfigure(1, weight=0, minsize=400)
        corpo.grid_rowconfigure(0, weight=1)

        esq = Card(corpo)
        esq.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        topo = ctk.CTkFrame(esq, fg_color="transparent")
        topo.pack(fill="x", padx=14, pady=(14, 8))
        ctk.CTkLabel(topo, text="Horários cadastrados no robô", font=ctk.CTkFont(size=15, weight="bold")).pack(
            side="left")
        ctk.CTkButton(topo, text="📥 Importar lista", width=120, fg_color=CARD2, hover_color="#2A3042",
                      command=self._importar).pack(side="right")
        ctk.CTkButton(topo, text="↺ Zerar códigos", width=120, fg_color="#3A1F25", hover_color="#5A2A33",
                      command=self._zerar_codigos).pack(side="right", padx=8)
        fr, self.tv_planos = tabela(esq, [("faixa", "Horário", 175), ("dia", "Por dia", 60),
                                          ("quem", "Funcionários", 230), ("cod", "Código no PcPonto", 120)])
        fr.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        self.tv_planos.bind("<<TreeviewSelect>>", lambda e: self._carrega_plano())

        dir_ = ctk.CTkScrollableFrame(corpo, fg_color=CARD, corner_radius=14, width=380)
        dir_.grid(row=0, column=1, sticky="nsew")
        ctk.CTkLabel(dir_, text="Dados do horário", font=ctk.CTkFont(size=15, weight="bold"),
                     anchor="w").pack(fill="x", padx=10, pady=(8, 8))
        linha = ctk.CTkFrame(dir_, fg_color="transparent")
        linha.pack(fill="x", padx=10, pady=4)
        self.p_horas = []
        for i, r in enumerate(["Entrada", "Saída intervalo", "Retorno", "Saída final"]):
            f, e = campo(linha, r, 70, "HH:MM")
            f.grid(row=0, column=i, padx=(0 if i == 0 else 6, 0), sticky="ew")
            linha.grid_columnconfigure(i, weight=1)
            e.bind("<KeyRelease>", lambda ev: self._resumo_plano())
            self.p_horas.append(e)
        self.p_resumo = ctk.CTkLabel(dir_, text="", anchor="w", justify="left",
                                     font=ctk.CTkFont(size=13, weight="bold"), text_color=ACCENT)
        self.p_resumo.pack(fill="x", padx=10, pady=(8, 4))
        f, self.p_quem = campo(dir_, "Funcionários que usam (só para você se achar)", 300, "Ex.: Ana, Bruno")
        f.pack(fill="x", padx=10, pady=4)
        f, self.p_codhd = campo(dir_, "Código no PcPonto (preenchido pelo robô; informe se já existir)", 300,
                                "vazio = o robô cadastra")
        f.pack(fill="x", padx=10, pady=4)

        self.p_av_var = tk.BooleanVar(value=False)
        ctk.CTkSwitch(dir_, text="Folgas / escala / quadro existente (opcional)", variable=self.p_av_var,
                      command=self._mostra_avancado).pack(anchor="w", padx=10, pady=(14, 4))
        self.p_av = ctk.CTkFrame(dir_, fg_color=CARD2, corner_radius=10)
        ctk.CTkLabel(self.p_av, text="Folgas (DSR) da escala", text_color=TXT2, anchor="w").pack(
            fill="x", padx=10, pady=(8, 2))
        dl = ctk.CTkFrame(self.p_av, fg_color="transparent")
        dl.pack(fill="x", padx=10)
        self.p_dsr = []
        for i, d in enumerate(DIAS):
            v = tk.BooleanVar()
            ctk.CTkCheckBox(dl, text=d, variable=v, width=60, checkbox_width=18, checkbox_height=18,
                            command=self._resumo_plano).grid(row=i // 4, column=i % 4, sticky="w", pady=3)
            self.p_dsr.append(v)
        l2 = ctk.CTkFrame(self.p_av, fg_color="transparent")
        l2.pack(fill="x", padx=10, pady=4)
        f, self.p_coddsr = campo(l2, "Código do horário DSR", 100, "2")
        f.grid(row=0, column=0, sticky="ew")
        f, self.p_base = campo(l2, "Quadro a copiar", 100, "1")
        f.grid(row=0, column=1, sticky="ew", padx=(8, 0))
        l2.grid_columnconfigure((0, 1), weight=1)
        l3 = ctk.CTkFrame(self.p_av, fg_color="transparent")
        l3.pack(fill="x", padx=10, pady=(4, 10))
        self.p_cods = []
        for i, r in enumerate(["Escala existente", "Quadro existente"]):
            f, e = campo(l3, r, 100, "auto")
            f.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 8, 0))
            l3.grid_columnconfigure(i, weight=1)
            self.p_cods.append(e)
        self.p_bt = ctk.CTkFrame(dir_, fg_color="transparent")
        self.p_bt.pack(fill="x", padx=10, pady=(14, 10))
        ctk.CTkButton(self.p_bt, text="＋ Novo", width=90, fg_color=CARD2, hover_color="#2A3042",
                      command=self._novo_plano).pack(side="left")
        ctk.CTkButton(self.p_bt, text="💾 Salvar horário", command=self._salva_plano).pack(side="left", padx=8)
        ctk.CTkButton(self.p_bt, text="Excluir", width=80, fg_color="#3A1F25", hover_color="#5A2A33",
                      command=self._exclui_plano).pack(side="right")
        self._plano_sel = None
        self._novo_plano()
        self._lista_planos()
        return pg

    def _zerar_codigos(self):
        sel = set(self.tv_planos.selection())
        alvo = [p for p in self.job.planos if not sel or p.id in sel]
        if not alvo or not messagebox.askyesno(
                APP_NOME, f"Zerar os códigos de {len(alvo)} horário(s)?\n\nO robô vai esquecer o que já "
                          f"cadastrou e cadastrar de novo no PcPonto, como se fosse a primeira vez.\n"
                          f"(Se o horário ainda existir no PcPonto, ele fica duplicado.)"):
            return
        for p in alvo:
            p.cod_horario_dia = p.cod_escala = p.cod_quadro = None
        self.salvar_job()
        self._lista_planos()
        self._novo_plano()

    def _mostra_avancado(self):
        if self.p_av_var.get():
            self.p_av.pack(fill="x", padx=10, pady=4, before=self.p_bt)
        else:
            self.p_av.pack_forget()

    def _lista_planos(self):
        tv = self.tv_planos
        tv.delete(*tv.get_children())
        for p in self.job.planos:
            try:
                dia = fmt_min(p.minutos_dia())
            except Exception:
                dia = "?"
            cod = str(p.cod_horario_dia) if p.cod_horario_dia else "a cadastrar"
            if p.cod_quadro:
                cod += f"  (quadro {p.cod_quadro})"
            tv.insert("", "end", iid=p.id, values=(p.faixa(), dia, p.funcionarios_txt, cod),
                      tags=("ok" if p.cod_horario_dia else "",))
        self._atualiza_status()

    def _preenche_plano(self, p: Plano):
        for e, v in zip(self.p_horas, (p.e1, p.s1, p.e2, p.s2)):
            set_entry(e, v)
        set_entry(self.p_quem, p.funcionarios_txt)
        set_entry(self.p_codhd, p.cod_horario_dia)
        for i, v in enumerate(self.p_dsr):
            v.set(i in p.dsr_dias)
        set_entry(self.p_coddsr, p.cod_dsr)
        set_entry(self.p_base, p.quadro_base)
        for e, v in zip(self.p_cods, (p.cod_escala, p.cod_quadro)):
            set_entry(e, v)
        self._resumo_plano()

    def _novo_plano(self):
        self._plano_sel = None
        if hasattr(self, "tv_planos"):
            self.tv_planos.selection_remove(self.tv_planos.selection())
        p = Plano()
        self._preenche_plano(p)
        for e in self.p_horas:
            set_entry(e, "")
        self._resumo_plano()

    def _carrega_plano(self):
        sel = self.tv_planos.selection()
        if not sel:
            return
        p = self.job.plano(sel[0])
        self._plano_sel = p.id
        self._preenche_plano(p)

    def _form_plano(self) -> Plano:
        p = Plano(e1=self.p_horas[0].get(), s1=self.p_horas[1].get(),
                  e2=self.p_horas[2].get(), s2=self.p_horas[3].get(),
                  funcionarios_txt=self.p_quem.get().strip(),
                  dsr_dias=[i for i, v in enumerate(self.p_dsr) if v.get()],
                  cod_dsr=int_ou_none(self.p_coddsr.get()) or 2,
                  quadro_base=int_ou_none(self.p_base.get()) or 1,
                  cod_horario_dia=int_ou_none(self.p_codhd.get()),
                  cod_escala=int_ou_none(self.p_cods[0].get()),
                  cod_quadro=int_ou_none(self.p_cods[1].get()))
        p.normalizar()
        return p

    def _resumo_plano(self):
        try:
            p = self._form_plano()
            txt = f"{fmt_min(p.minutos_dia())} por dia"
            if p.dsr_dias:
                txt += f" × {p.dias_trabalhados()} dias = {fmt_min(p.minutos_semana())} semanais"
            else:
                txt += f"  ·  em 5 dias: {fmt_min(p.minutos_semana())}"
            self.p_resumo.configure(text=txt, text_color=ALERTA if p.minutos_semana() > 42 * 60 else OK)
        except Exception as e:
            self.p_resumo.configure(text=str(e), text_color=TXT2)

    def _salva_plano(self):
        try:
            p = self._form_plano()
            p.normalizar()
        except Exception as e:
            messagebox.showerror(APP_NOME, str(e))
            return
        if self._plano_sel:
            p.id = self._plano_sel
            antigo = self.job.plano(p.id)
            if antigo and (antigo.e1, antigo.s1, antigo.e2, antigo.s2) == (p.e1, p.s1, p.e2, p.s2):
                p.nome = antigo.nome
            self.job.planos = [p if x.id == p.id else x for x in self.job.planos]
        else:
            self.job.planos.append(p)
        self._plano_sel = p.id
        self.salvar_job()
        self._lista_planos()
        self.tv_planos.selection_set(p.id)

    def _exclui_plano(self):
        sel = self.tv_planos.selection()
        if not sel:
            return
        usados = [f.codigo for f in self.job.funcionarios if f.plano_id in sel]
        if usados and not messagebox.askyesno(APP_NOME, f"Este horário está em {len(usados)} funcionário(s). "
                                                         f"Excluir mesmo assim (eles também saem da lista)?"):
            return
        self.job.planos = [p for p in self.job.planos if p.id not in sel]
        self.job.funcionarios = [f for f in self.job.funcionarios if f.plano_id not in sel]
        self.salvar_job()
        self._novo_plano()
        self._lista_planos()
        self._lista_funcs()

    # ============================================================ FUNCIONÁRIOS
    def _pg_funcionarios(self):
        pg = ctk.CTkFrame(self.area, fg_color="transparent")
        self._cabecalho(pg, "Funcionários",
                        "Diga quais funcionários vão para cada horário novo. Dá para colocar vários de uma vez "
                        "(ex.: 1, 4, 10-25).")
        corpo = ctk.CTkFrame(pg, fg_color="transparent")
        corpo.pack(fill="both", expand=True)
        corpo.grid_columnconfigure(0, weight=1)
        corpo.grid_columnconfigure(1, weight=0, minsize=400)
        corpo.grid_rowconfigure(0, weight=1)

        esq = Card(corpo)
        esq.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        topo = ctk.CTkFrame(esq, fg_color="transparent")
        topo.pack(fill="x", padx=14, pady=(14, 8))
        ctk.CTkLabel(topo, text="Período do cartão (MM/AAAA):", text_color=TXT2).pack(side="left")
        self.e_periodo = ctk.CTkEntry(topo, width=90, fg_color=CARD2)
        self.e_periodo.pack(side="left", padx=8)
        set_entry(self.e_periodo, self.job.periodo)
        self.e_periodo.bind("<FocusOut>", lambda e: self._salva_periodo())
        self.e_periodo.bind("<Return>", lambda e: self._salva_periodo())
        ctk.CTkButton(topo, text="Zerar status", width=100, fg_color=CARD2, hover_color="#2A3042",
                      command=self._zera_status).pack(side="right")
        ctk.CTkButton(topo, text="Excluir", width=80, fg_color="#3A1F25", hover_color="#5A2A33",
                      command=self._exclui_funcs).pack(side="right", padx=6)
        fr, self.tv_funcs = tabela(esq, [("cod", "Cód. func.", 70), ("nome", "Nome", 90), ("plano", "Horário novo", 200),
                                         ("antigo", "Q. antigo", 65), ("ini", "Início cartão", 85),
                                         ("vig", "Novo a partir", 85), ("st", "Status", 65),
                                         ("msg", "Observação", 150)])
        fr.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        self.tv_funcs.bind("<<TreeviewSelect>>", lambda e: self._carrega_func())

        dir_ = ctk.CTkScrollableFrame(corpo, fg_color=CARD, corner_radius=14, width=380)
        dir_.grid(row=0, column=1, sticky="nsew")
        ctk.CTkLabel(dir_, text="Adicionar / editar", font=ctk.CTkFont(size=15, weight="bold"),
                     anchor="w").pack(fill="x", padx=10, pady=(8, 8))
        f, self.f_cods = campo(dir_, "Código(s) no PcPonto (vazio = pesquisa pelo nome)", 300, "Ex.: 1, 4, 10-25")
        f.pack(fill="x", padx=10, pady=4)
        f, self.f_nome = campo(dir_, "Nome (opcional, só para você se achar)", 300)
        f.pack(fill="x", padx=10, pady=4)
        ctk.CTkLabel(dir_, text="Horário novo", text_color=TXT2, anchor="w").pack(fill="x", padx=10, pady=(8, 0))
        self.f_plano = ctk.CTkOptionMenu(dir_, values=["—"], fg_color=CARD2, button_color="#2A3042")
        self.f_plano.pack(fill="x", padx=10, pady=(2, 4))
        l = ctk.CTkFrame(dir_, fg_color="transparent")
        l.pack(fill="x", padx=10, pady=4)
        f, self.f_ini = campo(l, "1º dia do cartão", 110, "01/12/2026")
        f.grid(row=0, column=0, sticky="ew")
        f, self.f_vig = campo(l, "Horário novo a partir de", 110, "16/12/2026")
        f.grid(row=0, column=1, sticky="ew", padx=(8, 0))
        l.grid_columnconfigure((0, 1), weight=1)
        f, self.f_antigo = campo(dir_, "Quadro antigo (vazio = o robô lê no cadastro)", 300, "auto")
        f.pack(fill="x", padx=10, pady=4)
        f, self.f_aj = campo(dir_, "Trocar DSR em dias específicos (passo 19, opcional)", 300,
                             "Ex.: 24/12=2; 25/12=2; 21/12=3; 27/12=3")
        f.pack(fill="x", padx=10, pady=4)
        ctk.CTkLabel(dir_, text="No ajuste use o código do horário por dia: o de DSR (ex.: 2) para folga e o do "
                                "horário novo para dia trabalhado.", text_color=TXT2, wraplength=360,
                     justify="left", anchor="w", font=ctk.CTkFont(size=11)).pack(fill="x", padx=10)
        bt = ctk.CTkFrame(dir_, fg_color="transparent")
        bt.pack(fill="x", padx=10, pady=(14, 10))
        ctk.CTkButton(dir_, text="👥 Criar a partir dos horários (usa os nomes da tela Horários)",
                      fg_color=OK, hover_color="#16A34A", command=self._funcs_dos_horarios).pack(
            fill="x", padx=10, pady=(0, 6))
        ctk.CTkButton(dir_, text="📄 Importar códigos da lista do PcPonto (.txt)", fg_color=ACCENT,
                      command=self._importar_lista_pcponto).pack(fill="x", padx=10, pady=(0, 6))
        ctk.CTkButton(bt, text="＋ Adicionar à lista", command=self._add_funcs).pack(side="left")
        ctk.CTkButton(bt, text="Salvar selecionado", fg_color=CARD2, hover_color="#2A3042",
                      command=self._salva_func_sel).pack(side="left", padx=8)
        self._lista_funcs()
        return pg

    def _planos_no_menu(self):
        nomes = [f"{p.nome}" for p in self.job.planos] or ["— cadastre um horário primeiro —"]
        self.f_plano.configure(values=nomes)
        if self.f_plano.get() not in nomes:
            self.f_plano.set(nomes[0])

    def _plano_por_nome(self, nome):
        return next((p for p in self.job.planos if p.nome == nome), None)

    def _salva_periodo(self):
        self.job.periodo = self.e_periodo.get().strip()
        self.salvar_job()
        self._atualiza_status()

    def _lista_funcs(self):
        tv = self.tv_funcs
        tv.delete(*tv.get_children())
        for i, f in enumerate(self.job.funcionarios):
            p = self.job.plano(f.plano_id)
            tv.insert("", "end", iid=str(i), tags=(f.status,),
                      values=(f.codigo or "—", f.nome,
                              (f"{p.faixa()}  [cód. {p.cod_quadro or p.cod_horario_dia or '?'}]") if p
                              else "— sem horário novo —",
                              f.quadro_antigo or "auto",
                              f.inicio_cartao, f.inicio_vigencia or f.inicio_cartao, f.status if p else "—",
                              f.msg or (f"ajustes: {f.ajustes}" if f.ajustes else "")))
        self._atualiza_status()

    def _form_func_base(self):
        p = self._plano_por_nome(self.f_plano.get())
        if not p:
            raise ValueError("Escolha um horário novo (cadastre na tela 'Horários novos').")
        ini = self.f_ini.get().strip()
        vig = self.f_vig.get().strip() or ini
        parse_data(ini)
        parse_data(vig)
        f = Funcionario(plano_id=p.id, nome=self.f_nome.get().strip(), inicio_cartao=ini,
                        inicio_vigencia=vig, quadro_antigo=int_ou_none(self.f_antigo.get()),
                        ajustes=self.f_aj.get().strip())
        f.datas()
        f.ajustes_resolvidos()
        return f

    def _add_funcs(self):
        try:
            base = self._form_func_base()
            cods = parse_codigos(self.f_cods.get())
            if not cods and not base.nome:
                raise ValueError("Informe o código ou o nome do funcionário.")
        except Exception as e:
            messagebox.showerror(APP_NOME, str(e))
            return
        if not cods:   # só o nome: o robô pesquisa pelo nome na lista do PcPonto
            self.job.funcionarios = [f for f in self.job.funcionarios
                                     if f.codigo or f.nome.lower() != base.nome.lower()]
            self.job.funcionarios.append(base)
            self.salvar_job()
            self._lista_funcs()
            return
        existentes = {f.codigo for f in self.job.funcionarios}
        repetidos = [c for c in cods if c in existentes]
        if repetidos and not messagebox.askyesno(
                APP_NOME, f"Os códigos {repetidos[:10]} já estão na lista. Substituir?"):
            return
        self.job.funcionarios = [f for f in self.job.funcionarios if f.codigo not in cods]
        for c in cods:
            self.job.funcionarios.append(Funcionario(codigo=c, nome=base.nome if len(cods) == 1 else "",
                                                     plano_id=base.plano_id, quadro_antigo=base.quadro_antigo,
                                                     inicio_cartao=base.inicio_cartao,
                                                     inicio_vigencia=base.inicio_vigencia, ajustes=base.ajustes))
        self.salvar_job()
        self._lista_funcs()

    def _escolher_candidato(self, f, cands, sugestao):
        """Janela para escolher qual cadastro do PcPonto é o funcionário (nomes repetidos)."""
        p = self.job.plano(f.plano_id)
        win = ctk.CTkToplevel(self)
        win.title("Qual é o funcionário?")
        win.geometry("980x480")
        win.configure(fg_color=CARD)
        win.transient(self)
        win.grab_set()
        ctk.CTkLabel(win, text=f"Qual destes é '{f.nome}'?", font=ctk.CTkFont(size=17, weight="bold"),
                     anchor="w").pack(fill="x", padx=18, pady=(16, 2))
        ctk.CTkLabel(win, text=f"Horário novo: {p.faixa() if p else '?'}  ·  sugestão marcada pelo horário atual "
                               f"mais parecido", text_color=TXT2, anchor="w").pack(fill="x", padx=18)
        var = tk.IntVar(value=sugestao)
        box = ctk.CTkScrollableFrame(win, fg_color=CARD2)
        box.pack(fill="both", expand=True, padx=18, pady=10)
        for i, (cod, nome, resto) in enumerate(cands):
            ctk.CTkRadioButton(box, text=f"{cod:>4}  {nome[:30]:<30}  {resto[:80]}", variable=var, value=i,
                               font=ctk.CTkFont(family="Consolas", size=12)).pack(anchor="w", pady=4, padx=6)
        res = {"i": None}
        l = ctk.CTkFrame(win, fg_color="transparent")
        l.pack(fill="x", padx=18, pady=(0, 14))
        ctk.CTkButton(l, text="Usar este", command=lambda: (res.update(i=var.get()), win.destroy())).pack(side="right")
        ctk.CTkButton(l, text="Pular", fg_color=CARD2, command=win.destroy).pack(side="right", padx=8)
        self.wait_window(win)
        return res["i"]

    def _importar_lista_pcponto(self):
        p = filedialog.askopenfilename(title="Lista de funcionários exportada do PcPonto",
                                       filetypes=[("Texto", "*.txt"), ("Todos", "*.*")])
        if not p:
            return
        bruto = open(p, "rb").read()
        for enc in ("utf-8", "cp1252", "latin-1"):
            try:
                texto = bruto.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        lista = ler_lista_pcponto(texto)
        if not lista:
            messagebox.showerror(APP_NOME, "Não achei funcionários nesse arquivo (esperava 'Código  Nome ...').")
            return
        try:
            from model import Memoria
            Memoria().guardar_lista(lista)
        except Exception:
            pass
        feitos, pulados = [], []
        for f in self.job.funcionarios:
            if not f.nome:
                continue
            cands = candidatos_por_nome(f.nome, lista)
            p_ = self.job.plano(f.plano_id)
            if len(cands) == 1:
                i = 0
            elif cands:
                i = self._escolher_candidato(f, cands, palpite(cands, p_))
            else:
                i = None
            if i is None:
                pulados.append(f.nome)
                continue
            cod, nome, _ = cands[i]
            if f.codigo != cod:
                f.status, f.msg, f.etapa_ok = "pendente", "", []
            f.codigo, f.nome = cod, nome
            feitos.append(f"{cod} – {nome}")
        self.salvar_job()
        self._lista_funcs()
        messagebox.showinfo(APP_NOME, f"{len(feitos)} funcionário(s) com código:\n" + "\n".join(feitos)
                            + (f"\n\nSem código (confira o nome): {', '.join(pulados)}" if pulados else ""))

    def _funcs_dos_horarios(self):
        ini, vig = self.f_ini.get().strip(), self.f_vig.get().strip()
        try:
            parse_data(ini)
            parse_data(vig or ini)
        except Exception:
            messagebox.showerror(APP_NOME, "Preencha '1º dia do cartão' e 'Horário novo a partir de' "
                                           "(valem para todos os funcionários criados).")
            return
        from model import _fonetico
        existentes = {_fonetico(f.nome.strip()) for f in self.job.funcionarios}
        existentes |= {_fonetico(f.nome.strip().split()[0]) for f in self.job.funcionarios if f.nome.strip()}
        novos = 0
        for p in self.job.planos:
            for nome in [n.strip() for n in p.funcionarios_txt.split(",") if n.strip()]:
                if _fonetico(nome) in existentes:
                    continue
                self.job.funcionarios.append(Funcionario(codigo=0, nome=nome, plano_id=p.id, inicio_cartao=ini,
                                                         inicio_vigencia=vig or ini,
                                                         quadro_antigo=int_ou_none(self.f_antigo.get())))
                existentes.add(_fonetico(nome))
                novos += 1
        self.salvar_job()
        self._lista_funcs()
        messagebox.showinfo(APP_NOME, f"{novos} funcionário(s) criados a partir dos horários.\n\n"
                                      f"Sem código: o robô pesquisa pelo NOME na lista de funcionários do "
                                      f"PcPonto e anota o código que encontrar.")

    def _carrega_func(self):
        sel = self.tv_funcs.selection()
        if len(sel) != 1:
            return
        f = self.job.funcionarios[int(sel[0])]
        p = self.job.plano(f.plano_id)
        set_entry(self.f_cods, f.codigo)
        set_entry(self.f_nome, f.nome)
        if p:
            self._planos_no_menu()
            self.f_plano.set(p.nome)
        set_entry(self.f_ini, f.inicio_cartao)
        set_entry(self.f_vig, f.inicio_vigencia)
        set_entry(self.f_antigo, f.quadro_antigo)
        set_entry(self.f_aj, f.ajustes)

    def _salva_func_sel(self):
        sel = self.tv_funcs.selection()
        if len(sel) != 1:
            messagebox.showinfo(APP_NOME, "Selecione um funcionário na lista.")
            return
        try:
            base = self._form_func_base()
            cods = parse_codigos(self.f_cods.get())
            if len(cods) != 1:
                raise ValueError("Para editar, deixe um único código.")
        except Exception as e:
            messagebox.showerror(APP_NOME, str(e))
            return
        f = self.job.funcionarios[int(sel[0])]
        f.codigo, f.nome, f.plano_id = cods[0], base.nome, base.plano_id
        f.inicio_cartao, f.inicio_vigencia = base.inicio_cartao, base.inicio_vigencia
        f.quadro_antigo, f.ajustes = base.quadro_antigo, base.ajustes
        self.salvar_job()
        self._lista_funcs()

    def _exclui_funcs(self):
        sel = {int(i) for i in self.tv_funcs.selection()}
        if not sel:
            return
        self.job.funcionarios = [f for i, f in enumerate(self.job.funcionarios) if i not in sel]
        self.salvar_job()
        self._lista_funcs()

    def _zera_status(self):
        sel = {int(i) for i in self.tv_funcs.selection()} or set(range(len(self.job.funcionarios)))
        if not messagebox.askyesno(APP_NOME, f"Zerar o status de {len(sel)} funcionário(s)? "
                                             f"O robô vai refazer todas as etapas deles."):
            return
        for i in sel:
            f = self.job.funcionarios[i]
            f.status, f.msg, f.etapa_ok = "pendente", "", []
        self.salvar_job()
        self._lista_funcs()

    # ============================================================ EXECUTAR
    def _pg_executar(self):
        pg = ctk.CTkFrame(self.area, fg_color="transparent")
        self._cabecalho(pg, "Executar",
                        "Deixe o PcPonto aberto e logado. Durante a execução não mexa no mouse e no teclado. "
                        "F9 pausa/continua · F10 para.")
        corpo = ctk.CTkFrame(pg, fg_color="transparent")
        corpo.pack(fill="both", expand=True)
        corpo.grid_columnconfigure(1, weight=1)
        corpo.grid_rowconfigure(0, weight=1)

        esq = Card(corpo, "O que fazer")
        esq.grid(row=0, column=0, sticky="nsw", padx=(0, 12))
        esq.configure(width=360)
        self.ex_etapas = {}
        for k, t in ETAPAS.items():
            v = tk.BooleanVar(value=k in ETAPAS_PADRAO)
            ctk.CTkCheckBox(esq, text=t, variable=v, font=ctk.CTkFont(size=12),
                            command=self._resumo_execucao).pack(anchor="w", padx=16, pady=4)
            self.ex_etapas[k] = v
        self.ex_verificar = tk.BooleanVar(value=bool(self.cfg.data["opcoes"].get("verificar_horarios", False)))
        ctk.CTkSwitch(esq, text="🔎 VERIFICAR HORÁRIOS", variable=self.ex_verificar,
                      font=ctk.CTkFont(size=12, weight="bold"), command=self._mudou_verificar).pack(
            anchor="w", padx=16, pady=(10, 0))
        ctk.CTkLabel(esq, text="Ligado: abre de novo quem o robô já alterou e confere (só salva se estiver "
                               "diferente). Desligado: pula quem já foi feito.",
                     text_color=TXT2, wraplength=320, justify="left", anchor="w",
                     font=ctk.CTkFont(size=11)).pack(fill="x", padx=16)
        self.ex_memoria = ctk.CTkLabel(esq, text="", text_color=TXT2, wraplength=320, justify="left", anchor="w",
                                       font=ctk.CTkFont(size=11))
        self.ex_memoria.pack(fill="x", padx=16, pady=(6, 0))
        self._mostrar_memoria()
        ctk.CTkLabel(esq, text="Modo", text_color=TXT2, anchor="w").pack(fill="x", padx=16, pady=(14, 2))
        self.ex_modo = ctk.CTkSegmentedButton(esq, values=["Simulação", "Passo a passo", "Automático"])
        self.ex_modo.set("Simulação")
        self.ex_modo.pack(fill="x", padx=16)
        ctk.CTkLabel(esq, text="Simulação: só mostra o roteiro.  Passo a passo: você libera cada etapa (F8).",
                     text_color=TXT2, wraplength=320, justify="left", anchor="w",
                     font=ctk.CTkFont(size=11)).pack(fill="x", padx=16, pady=(4, 0))
        ctk.CTkLabel(esq, text="Velocidade (esperas)", text_color=TXT2, anchor="w").pack(fill="x", padx=16,
                                                                                         pady=(14, 2))
        self.ex_vel = ctk.CTkSlider(esq, from_=0.5, to=3.0, number_of_steps=10, command=self._vel)
        self.ex_vel.set(float(self.cfg.data["tempos"]["velocidade"]))
        self.ex_vel.pack(fill="x", padx=16)
        self.ex_vel_lbl = ctk.CTkLabel(esq, text="", text_color=TXT2)
        self.ex_vel_lbl.pack(anchor="w", padx=16)
        self._vel(self.ex_vel.get())
        self.ex_resumo = ctk.CTkLabel(esq, text="", justify="left", anchor="w", wraplength=320)
        self.ex_resumo.pack(fill="x", padx=16, pady=12)
        bt = ctk.CTkFrame(esq, fg_color="transparent")
        bt.pack(fill="x", padx=16, pady=(4, 16), side="bottom")
        self.bt_iniciar = ctk.CTkButton(bt, text="▶  Iniciar", height=44, font=ctk.CTkFont(size=15, weight="bold"),
                                        fg_color=OK, hover_color="#16A34A", command=self.iniciar)
        self.bt_iniciar.pack(fill="x")
        l = ctk.CTkFrame(bt, fg_color="transparent")
        l.pack(fill="x", pady=(8, 0))
        self.bt_pausa = ctk.CTkButton(l, text="⏸ Pausar (F9)", fg_color=CARD2, state="disabled",
                                      command=self.pausar)
        self.bt_pausa.pack(side="left", expand=True, fill="x")
        self.bt_parar = ctk.CTkButton(l, text="⏹ Parar (F10)", fg_color="#3A1F25", hover_color="#5A2A33",
                                      state="disabled", command=self.parar)
        self.bt_parar.pack(side="left", expand=True, fill="x", padx=(8, 0))

        dir_ = Card(corpo, "Andamento")
        dir_.grid(row=0, column=1, sticky="nsew")
        self.ex_prog = ctk.CTkProgressBar(dir_, height=10)
        self.ex_prog.set(0)
        self.ex_prog.pack(fill="x", padx=16)
        self.ex_prog_lbl = ctk.CTkLabel(dir_, text="Pronto para começar", text_color=TXT2, anchor="w")
        self.ex_prog_lbl.pack(fill="x", padx=16, pady=(4, 8))
        self.ex_log = ctk.CTkTextbox(dir_, fg_color="#0B0D12", font=ctk.CTkFont(family="Consolas", size=12),
                                     wrap="word")
        self.ex_log.pack(fill="both", expand=True, padx=16, pady=(0, 8))
        rod = ctk.CTkFrame(dir_, fg_color="transparent")
        rod.pack(fill="x", padx=16, pady=(0, 14))
        ctk.CTkButton(rod, text="📂 Pasta de logs e prints", fg_color=CARD2, hover_color="#2A3042",
                      command=lambda: abrir_pasta(data_dir() / "logs")).pack(side="left")
        ctk.CTkButton(rod, text="Limpar", width=70, fg_color=CARD2, hover_color="#2A3042",
                      command=lambda: self.ex_log.delete("1.0", "end")).pack(side="right")
        if sys.platform == "win32" and not drv.eu_admin():
            ctk.CTkButton(rod, text="🛡 Reabrir como administrador", fg_color=CARD2, hover_color="#2A3042",
                          command=self._reabrir_admin).pack(side="left", padx=8)
        return pg

    def _mudou_verificar(self):
        self.cfg.data["opcoes"]["verificar_horarios"] = bool(self.ex_verificar.get())
        self.cfg.save()

    def _mostrar_memoria(self):
        try:
            from model import Memoria
            txt = "🧠 O robô lembra: " + Memoria().resumo() + " já feitos"
        except Exception:
            txt = ""
        if hasattr(self, "ex_memoria"):
            self.ex_memoria.configure(text=txt)

    def _esquecer_memoria(self):
        from model import Memoria
        m = Memoria()
        if not messagebox.askyesno(APP_NOME, "O robô lembra " + m.resumo() + " que já fez no PcPonto.\n\n"
                                   "Se esquecer, ele pode CADASTRAR DE NOVO horários e quadros que já existem. "
                                   "Esquecer mesmo assim?"):
            return
        m.esquecer()
        self._mostrar_memoria()
        messagebox.showinfo(APP_NOME, "Memória apagada.")

    def _reabrir_admin(self):
        import ctypes
        self.salvar_job()
        self.cfg.save()
        r = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable,
                                                f'"{os.path.abspath(__file__)}"', None, 1)
        if r > 32:
            self.destroy()
        else:
            messagebox.showwarning(APP_NOME, "Não foi possível abrir como administrador.")

    def _vel(self, v):
        self.cfg.data["tempos"]["velocidade"] = round(float(v), 2)
        self.ex_vel_lbl.configure(text=f"{float(v):.2f}x  ({'mais devagar' if v > 1 else 'normal/rápido'})")

    def _pontos_necessarios(self):
        etapas = {k for k, v in self.ex_etapas.items() if v.get()} if hasattr(self, "ex_etapas") else {"horario_dia"}
        jan = {"principal"}
        if "horario_dia" in etapas:
            jan.add("horario_dia")
        if "quadro" in etapas:
            jan.add("quadro")
            if any(p.dsr_dias for p in self.job.planos):
                jan.add("escala")
        for e in ("funcionario", "gerar", "manutencao"):
            if e in etapas:
                jan.add(e)
        if "funcionario" in etapas and self.cfg.o("funcionario_modo") != "principal":
            jan.add("funcionario_busca")
        pr_func = {"pr_pesquisar", "pr_primeiro_func", "pr_item_cadastro"}
        return [k for k, v in PONTOS.items() if v[0] in jan and not k.startswith("mi_")
                and (k not in pr_func or "funcionario" in etapas)]

    def _resumo_execucao(self):
        nec = self._pontos_necessarios()
        cal = sum(1 for k in nec if self.cfg.calibrado(k))
        a_cad = [p for p in self.job.planos if not p.cod_horario_dia]
        pend = [f for f in self.job.funcionarios if f.status != "ok"]
        self.ex_resumo.configure(
            text=f"• {len(a_cad)} horário(s) por dia a cadastrar\n• {len(pend)} funcionário(s) na lista\n"
                 f"• Calibração necessária: {cal}/{len(nec)} pontos"
                 + ("\n\n⚠ Calibre os pontos antes do modo real." if cal < len(nec) else ""))

    def log(self, msg):
        self.fila.put(("log", msg))

    def iniciar(self):
        if self.rodando:
            return
        self._salva_periodo()
        etapas = {k for k, v in self.ex_etapas.items() if v.get()}
        erros = self.job.validar(etapas)
        if erros:
            messagebox.showerror(APP_NOME, "Corrija antes de começar:\n\n" + "\n".join(erros[:15]))
            return
        if not self.job.planos:
            messagebox.showinfo(APP_NOME, "Cadastre ao menos um horário novo.")
            return
        if not etapas:
            return
        modo = self.ex_modo.get()
        real = modo != "Simulação"
        if real:
            if sys.platform != "win32":
                messagebox.showerror(APP_NOME, "O modo real só funciona no Windows.")
                return
            faltam = [k for k in self._pontos_necessarios() if not self.cfg.calibrado(k)
                      and k not in drv.Driver.OBRIGATORIOS and not k.startswith(("pr_", "fu_"))]
            if faltam and not messagebox.askyesno(
                    APP_NOME, f"{len(faltam)} ponto(s) ainda não foram calibrados e vão usar a posição "
                              f"aproximada do tutorial. Isso pode clicar no lugar errado.\n\n"
                              f"Recomendo calibrar primeiro (tela Calibração). Continuar mesmo assim?"):
                return
            hp = drv.procurar("principal", os.getpid())
            if not hp:
                messagebox.showerror(APP_NOME, "Não encontrei o PcPonto aberto. Abra e faça login primeiro.")
                return
            if drv.pcponto_admin(drv.pid_de(hp)) and not drv.eu_admin():
                if messagebox.askyesno(APP_NOME, "O PcPonto está aberto como ADMINISTRADOR e o robô não.\n"
                                                 "Assim o Windows bloqueia os cliques do robô.\n\n"
                                                 "Reabrir o robô como administrador agora?"):
                    self._reabrir_admin()
                return
            if not messagebox.askyesno(
                    APP_NOME, "O robô vai alterar cadastros no PcPonto.\n\n"
                              "• Faça backup do banco antes, se possível.\n"
                              "• Deixe o PcPonto aberto, logado e sem outras janelas abertas.\n"
                              "• Não use o mouse/teclado durante a execução.\n\nComeçar?"):
                return
        self.cfg.save()
        self.controle = drv.Controle()
        self.rodando = True
        self.arquivo_log = data_dir() / "logs" / f"execucao-{datetime.now():%Y%m%d-%H%M%S}.txt"
        self.bt_iniciar.configure(state="disabled")
        self.bt_pausa.configure(state="normal")
        self.bt_parar.configure(state="normal")
        self.log(f"=== {APP_NOME} — {modo} — {datetime.now():%d/%m/%Y %H:%M} ===")
        confirmar = self._confirmar_passo if modo == "Passo a passo" else None
        if real:
            self._abre_mini()
        t = threading.Thread(target=self._thread, args=(real, etapas, confirmar), daemon=True)
        t.start()

    def _thread(self, real, etapas, confirmar):
        try:
            import copy
            d = (drv.Driver if real else drv.DriverSimulado)(self.cfg, self.log, self.controle)
            # Simulação trabalha numa cópia: não grava códigos fictícios nem marca ninguém como pronto
            job = self.job if real else copy.deepcopy(self.job)
            r = Runner(job, self.cfg, d, self.controle, self.log, etapas, confirmar=confirmar,
                       progresso=lambda a, b, t: self.fila.put(("prog", (a, b, t))),
                       salvar=self.salvar_job if real else (lambda: None))
            res = r.run()
        except Exception as e:
            self.log(f"⛔ {e}")
            res = "erro"
        self.fila.put(("fim", res))

    def _confirmar_passo(self, texto):
        self.passo_evento.clear()
        self.fila.put(("passo", texto))
        while not self.passo_evento.wait(0.1):
            if self.controle.parar:
                raise drv.Parado()

    def pausar(self):
        if not self.controle:
            return
        if self.controle.pausado:
            self.controle.continuar()
            self.log("▶ continuando")
            self.bt_pausa.configure(text="⏸ Pausar (F9)")
        else:
            self.controle.pausar()
            self.log("⏸ pausado (F9 para continuar)")
            self.bt_pausa.configure(text="▶ Continuar (F9)")
        self._mini_estado()

    def parar(self):
        if self.controle:
            self.controle.parar = True
            self.controle.continuar()
            self.passo_evento.set()

    def _abre_mini(self):
        self.iconify()
        m = ctk.CTkToplevel(self)
        m.title("Robô de Escalas – executando")
        m.attributes("-topmost", True)
        m.resizable(False, False)
        w, h = 380, 150
        sw, sh = m.winfo_screenwidth(), m.winfo_screenheight()
        m.geometry(f"{w}x{h}+{sw - w - 16}+{sh - h - 70}")
        m.configure(fg_color=CARD)
        self.mini_lbl = ctk.CTkLabel(m, text="Iniciando…", wraplength=350, justify="left", anchor="w")
        self.mini_lbl.pack(fill="x", padx=12, pady=(10, 4))
        self.mini_prog = ctk.CTkProgressBar(m, height=8)
        self.mini_prog.set(0)
        self.mini_prog.pack(fill="x", padx=12)
        l = ctk.CTkFrame(m, fg_color="transparent")
        l.pack(fill="x", padx=12, pady=10)
        self.mini_passo = ctk.CTkButton(l, text="Executar passo (F8)", state="disabled", width=150,
                                        command=self.passo_evento.set)
        self.mini_passo.pack(side="left")
        ctk.CTkButton(l, text="⏸ F9", width=60, fg_color=CARD2, command=self.pausar).pack(side="left", padx=6)
        ctk.CTkButton(l, text="⏹ F10", width=60, fg_color="#3A1F25", command=self.parar).pack(side="left")
        m.protocol("WM_DELETE_WINDOW", self.parar)
        self.mini = m

    def _mini_estado(self):
        if self.mini and self.controle and self.controle.pausado:
            self.mini_lbl.configure(text="⏸ PAUSADO — F9 para continuar")

    def _fim(self, res):
        self._mostrar_memoria()
        self.rodando = False
        import time
        self._ultimo_uso = time.time() + 120     # dá tempo de ler o resultado antes de atualizar
        if self._upd_pendente:
            self.after(3000, self._tentar_aplicar)
        self.bt_iniciar.configure(state="normal")
        self.bt_pausa.configure(state="disabled", text="⏸ Pausar (F9)")
        self.bt_parar.configure(state="disabled")
        if self.mini:
            self.mini.destroy()
            self.mini = None
            self.deiconify()
        self._lista_funcs()
        self._lista_planos()
        self._resumo_execucao()
        msg = {"ok": "Concluído sem erros ✅", "parado": "Execução parada.",
               "nada": "Nada foi feito — veja o motivo no quadro Andamento.",
               "erro": "Terminou com erro(s). Veja o log e a coluna Observação."}.get(res, res)
        self.log(f"=== {msg} ===")
        self.ex_prog_lbl.configure(text=msg)
        if res != "parado":
            messagebox.showinfo(APP_NOME, msg)

    # ------------------------------------------------------------ loop principal
    def _loop(self):
        try:
            while True:
                tipo, val = self.fila.get_nowait()
                if tipo == "log":
                    self.ex_log.insert("end", val + "\n")
                    self.ex_log.see("end")
                    if self.mini and not val.startswith("  "):
                        self.mini_lbl.configure(text=val[:140])
                    if self.arquivo_log:
                        with open(self.arquivo_log, "a", encoding="utf-8") as fh:
                            fh.write(f"{datetime.now():%H:%M:%S} {val}\n")
                elif tipo == "prog":
                    a, b, t = val
                    frac = a / b if b else 0
                    self.ex_prog.set(frac)
                    self.ex_prog_lbl.configure(text=f"{a}/{b} · {t}")
                    if self.mini:
                        self.mini_prog.set(frac)
                    self._lista_funcs()
                elif tipo == "passo":
                    if self.mini:
                        self.mini_lbl.configure(text=f"Próximo: {val}")
                        self.mini_passo.configure(state="normal")
                    else:
                        self.passo_evento.set()
                elif tipo == "fim":
                    self._fim(val)
                elif tipo == "upd_ok":
                    self._verificando = False
                    ver, notas, arqs = val
                    if arqs and getattr(self, "_upd_manual", False) and not self.rodando:
                        self._upd_pendente = (ver, notas)
                        if messagebox.askyesno(APP_NOME, f"Versão {ver} baixada.\n\n{notas}\n\nReabrir agora?"):
                            self._reiniciar_silencioso()
                    elif arqs:
                        self._upd_pendente = (ver, notas)
                        if self.rodando:
                            self._toast(f"Versão {ver} baixada. Entra sozinha quando esta execução terminar.",
                                        cor=ACCENT)
                        self._tentar_aplicar()
                elif tipo == "upd_nada":
                    self._verificando = False
                    if val:
                        messagebox.showinfo(APP_NOME, f"Você já está na versão mais nova ({VERSAO}).")
                elif tipo == "upd_erro":
                    self._verificando = False
                    if val[0]:
                        messagebox.showwarning(APP_NOME, f"Não consegui verificar atualizações agora.\n\n{val[1]}")
        except queue.Empty:
            pass
        self._teclas_globais()
        self.after(60, self._loop)

    def _borda(self, vk):
        agora = drv.tecla_apertada(vk)
        antes = self._teclas_antes.get(vk, False)
        self._teclas_antes[vk] = agora
        return agora and not antes

    def _teclas_globais(self):
        if sys.platform != "win32":
            return
        f8, f9, f10 = self._borda(drv.VK_F8), self._borda(drv.VK_F9), self._borda(drv.VK_F10)
        if self.rodando:
            if f9:
                self.pausar()
            if f10:
                self.parar()
            if f8 and self.mini:
                self.mini_passo.configure(state="disabled")
                self.passo_evento.set()
        elif self.assistente and f8:
            self._captura()

    # ============================================================ CALIBRAÇÃO
    def _pg_calibracao(self):
        pg = ctk.CTkFrame(self.area, fg_color="transparent")
        self._cabecalho(pg, "Calibração",
                        "Ensine ao robô onde fica cada botão/campo na SUA tela. Abra a janela no PcPonto, "
                        "clique em 'Iniciar assistente', pare o mouse em cima de cada item pedido e aperte F8.")
        corpo = Card(pg)
        corpo.pack(fill="both", expand=True)
        topo = ctk.CTkFrame(corpo, fg_color="transparent")
        topo.pack(fill="x", padx=14, pady=14)
        ctk.CTkLabel(topo, text="Janela:", text_color=TXT2).pack(side="left")
        self.cal_janela = ctk.CTkOptionMenu(topo, values=[j["nome"] for j in JANELAS.values()], width=300,
                                            fg_color=CARD2, button_color="#2A3042",
                                            command=lambda v: self._lista_pontos())
        self.cal_janela.pack(side="left", padx=8)
        ctk.CTkButton(topo, text="🎯 Iniciar assistente (F8)", command=self._assistente).pack(side="left", padx=6)
        ctk.CTkButton(topo, text="Recalibrar selecionado", fg_color=CARD2, hover_color="#2A3042",
                      command=lambda: self._assistente(so_sel=True)).pack(side="left")
        ctk.CTkButton(topo, text="Testar (move o mouse)", fg_color=CARD2, hover_color="#2A3042",
                      command=self._testar_ponto).pack(side="left", padx=6)
        ctk.CTkButton(topo, text="Voltar ao padrão", fg_color="#3A1F25", hover_color="#5A2A33",
                      command=self._reset_pontos).pack(side="right")
        fr, self.tv_pontos = tabela(corpo, [("desc", "Item", 420), ("st", "Situação", 140), ("val", "Posição", 220)],
                                    altura=14)
        fr.pack(fill="both", expand=True, padx=14)
        rod = ctk.CTkFrame(corpo, fg_color="transparent")
        rod.pack(fill="x", padx=14, pady=14)
        ctk.CTkButton(rod, text="🩺 Diagnóstico das janelas abertas", fg_color=CARD2, hover_color="#2A3042",
                      command=self._diagnostico).pack(side="left")
        ctk.CTkLabel(rod, text="Gera um arquivo com a estrutura das janelas do PcPonto (útil para suporte).",
                     text_color=TXT2).pack(side="left", padx=10)
        return pg

    def _janela_sel(self):
        nome = self.cal_janela.get()
        return next(k for k, j in JANELAS.items() if j["nome"] == nome)

    def _lista_pontos(self):
        jan = self._janela_sel()
        tv = self.tv_pontos
        tv.delete(*tv.get_children())
        for k, (j, desc, fx, fy) in PONTOS.items():
            if j != jan:
                continue
            p = self.cfg.ponto(k)
            cal = self.cfg.calibrado(k)
            val = f"{p['px']}, {p['py']} px" if "px" in p else f"{p['fx']:.0%}, {p['fy']:.0%} da janela"
            tv.insert("", "end", iid=k, values=(desc, "✔ calibrado" if cal else "padrão (aprox.)", val),
                      tags=("ok" if cal else "parcial",))
        self._atualiza_status()

    def _rect_janela(self, jan):
        if sys.platform != "win32":
            return None
        h = drv.procurar(jan, os.getpid(), classes=self.cfg.data.get("classes"))
        return drv.ret(h) if h else None

    def _assistente(self, so_sel=False):
        if sys.platform != "win32":
            messagebox.showinfo(APP_NOME, "A calibração só funciona no Windows, com o PcPonto aberto.")
            return
        jan = self._janela_sel()
        if not drv.procurar("principal", os.getpid()):
            messagebox.showwarning(APP_NOME, "Abra o PcPonto e faça login primeiro.")
            return
        if jan != "principal" and not messagebox.askokcancel(
                APP_NOME, f"Abra no PcPonto a tela '{JANELAS[jan]['nome']}' e deixe-a visível.\n\n"
                          f"Depois pare o mouse em cada item pedido e aperte F8 (não precisa clicar)."):
            return
        chaves = list(self.tv_pontos.selection()) if so_sel else [k for k, v in PONTOS.items() if v[0] == jan]
        if not chaves:
            return
        a = ctk.CTkToplevel(self)
        a.title("Assistente de calibração")
        a.attributes("-topmost", True)
        a.geometry(f"420x150+{a.winfo_screenwidth() - 440}+20")
        a.configure(fg_color=CARD)
        self.ass_lbl = ctk.CTkLabel(a, text="", wraplength=390, justify="left",
                                    font=ctk.CTkFont(size=14, weight="bold"))
        self.ass_lbl.pack(fill="x", padx=14, pady=(14, 4))
        self.ass_sub = ctk.CTkLabel(a, text="", text_color=TXT2, wraplength=390, justify="left")
        self.ass_sub.pack(fill="x", padx=14)
        ctk.CTkButton(a, text="Pular", width=80, fg_color=CARD2, command=lambda: self._captura(pular=True)).pack(
            side="left", padx=14, pady=10)
        ctk.CTkButton(a, text="Cancelar", width=80, fg_color="#3A1F25", command=self._fim_assistente).pack(
            side="right", padx=14, pady=10)
        a.protocol("WM_DELETE_WINDOW", self._fim_assistente)
        self.assistente = {"jan": jan, "fila": chaves, "win": a}
        self._teclas_antes[drv.VK_F8] = True
        self._prox_captura()

    def _prox_captura(self):
        a = self.assistente
        if not a["fila"]:
            self._fim_assistente()
            messagebox.showinfo(APP_NOME, "Calibração desta janela concluída ✅")
            return
        k = a["fila"][0]
        self.ass_lbl.configure(text=f"Pare o mouse sobre:\n{PONTOS[k][1]}")
        self.ass_sub.configure(text=f"Janela: {JANELAS[a['jan']]['nome']} · faltam {len(a['fila'])} · "
                                    f"aperte F8 (não clique)")

    def _captura(self, pular=False):
        a = self.assistente
        if not a or not a["fila"]:
            return
        k = a["fila"].pop(0)
        if not pular:
            x, y = drv.cursor()
            main = drv.procurar("principal", os.getpid())
            if not main:
                a["fila"].insert(0, k)
                self.ass_sub.configure(text="Não achei o PcPonto aberto.")
                return
            if a["jan"] == "principal":
                h = main
            else:
                h = drv.janela_sob_cursor(x, y, main)
                if not h or h == main or drv.eh_principal(h) or drv.pid_de(h) != drv.pid_de(main):
                    a["fila"].insert(0, k)
                    self.ass_sub.configure(text=f"Pare o mouse em cima da tela '{JANELAS[a['jan']]['nome']}' "
                                                f"do PcPonto e aperte F8.")
                    return
                self.cfg.data.setdefault("classes", {})[a["jan"]] = drv.classe(h)
            l, t, rr, b = drv.ret(h)
            if not (k.startswith("mi_") or k == "pr_item_cadastro") and not (l <= x <= rr and t <= y <= b):
                a["fila"].insert(0, k)
                self.ass_sub.configure(text="O mouse está fora da janela certa. Tente de novo.")
                return
            self.cfg.data["pontos"][k] = {"px": x - l, "py": y - t}
            self.cfg.save()
        self._lista_pontos()
        self._prox_captura()

    def _fim_assistente(self):
        if self.assistente:
            self.assistente["win"].destroy()
        self.assistente = None
        self._lista_pontos()

    def _testar_ponto(self):
        sel = self.tv_pontos.selection()
        if not sel or sys.platform != "win32":
            return
        k = sel[0]
        r = self._rect_janela(PONTOS[k][0])
        if not r:
            messagebox.showwarning(APP_NOME, "Abra essa janela no PcPonto para testar.")
            return
        x, y = self.cfg.resolver(k, r)
        from pywinauto import mouse
        mouse.move(coords=(x, y))

    def _reset_pontos(self):
        jan = self._janela_sel()
        if not messagebox.askyesno(APP_NOME, f"Apagar a calibração da janela '{JANELAS[jan]['nome']}'?"):
            return
        for k, v in PONTOS.items():
            if v[0] == jan:
                self.cfg.data["pontos"].pop(k, None)
        self.cfg.save()
        self._lista_pontos()

    def _diagnostico(self):
        if sys.platform != "win32":
            return
        eu = os.getpid()
        linhas = [f"Diagnóstico {datetime.now():%d/%m/%Y %H:%M}  versão {VERSAO}",
                  f"classes aprendidas: {self.cfg.data.get('classes')}"]
        for h in drv.candidatos(eu):
            t = drv.titulo(h)
            l, tp, r, b = drv.ret(h)
            linhas.append(f"\n=== '{t}' classe={drv.classe(h)} ret=({l},{tp},{r},{b})")
            for c in drv.filhos(h):
                cl, ct, cr, cb = drv.ret(c)
                txt = drv.texto_hwnd(c)[:60].replace("\n", " ")
                linhas.append(f"  {drv.classe(c):<28} ({cl - l},{ct - tp})-({cr - l},{cb - tp})  '{txt}'")
        p = data_dir() / "logs" / f"diagnostico-{datetime.now():%Y%m%d-%H%M%S}.txt"
        p.write_text("\n".join(linhas), encoding="utf-8")
        messagebox.showinfo(APP_NOME, f"Arquivo salvo em:\n{p}")
        abrir_pasta(p.parent)

    # ============================================================ CONFIGURAÇÕES
    def _pg_config(self):
        pg = ctk.CTkFrame(self.area, fg_color="transparent")
        self._cabecalho(pg, "Configurações", "Ajustes finos. Os padrões seguem o tutorial da Simix.")
        sc = ctk.CTkScrollableFrame(pg, fg_color=CARD, corner_radius=14)
        sc.pack(fill="both", expand=True)
        self.cfg_campos = {}

        def secao(t):
            ctk.CTkLabel(sc, text=t, font=ctk.CTkFont(size=15, weight="bold"), anchor="w").pack(
                fill="x", padx=12, pady=(14, 4))
            g = ctk.CTkFrame(sc, fg_color="transparent")
            g.pack(fill="x", padx=12)
            return g

        rotulos_t = {"acao": "Espera após cada ação (s)", "abrir_janela": "Espera ao abrir janela (s)",
                     "abrir_funcionario": "Espera a tela do funcionário (s)",
                     "salvar_funcionario": "Espera depois de salvar o funcionário (s)",
                     "salvar": "Espera após Salvar (s)", "digitar": "Pausa entre teclas (s)",
                     "timeout_janela": "Tempo máx. esperando janela (s)",
                     "timeout_gerar": "Tempo máx. do Gerar escala (s)"}
        g = secao("Tempos")
        for i, (k, r) in enumerate(rotulos_t.items()):
            f, e = campo(g, r, 140)
            f.grid(row=i // 3, column=i % 3, sticky="ew", padx=6, pady=4)
            g.grid_columnconfigure(i % 3, weight=1)
            set_entry(e, self.cfg.data["tempos"][k])
            self.cfg_campos[("tempos", k)] = e

        rotulos_o = {"limpar_fixa_segunda": "Passos 5–6: limpar a aba Fixa do quadro copiado",
                     "usar_lampada_descricao": "Clicar na lâmpada para preencher descrições",
                     "sobrescrever_escala": "Marcar 'Sobrescrever' no Gerar escala",
                     "definir_periodo_manutencao": "Digitar o período na Manutenção do cartão",
                     "confirmar_avisos": "Confirmar (Enter) janelas de aviso do PcPonto",
                     "parar_no_erro": "Parar tudo no primeiro erro",
                     "fechar_janelas_no_erro": "Fechar janelas abertas após um erro",
                     "atualizar_auto": "Atualizar o robô sozinho (procura a cada 3 minutos)",
                     "funcionario_duplo_clique": "Funcionários: abrir a edição com dois cliques na lista",
                     "conferir_grade": "Conferir a grade do funcionário na tela depois de salvar (leitura da tela)",
                     "usar_periodo_antigo": "Preencher a aba Horários com o período antigo (passos 13–14)",
                     "conferir_reabrindo": "Depois de salvar, reabrir o funcionário para conferir o Horário"}
        g = secao("Opções")
        self.cfg_switch = {}
        for k, r in rotulos_o.items():
            v = tk.BooleanVar(value=bool(self.cfg.data["opcoes"][k]))
            ctk.CTkSwitch(g, text=r, variable=v).pack(anchor="w", pady=3)
            self.cfg_switch[k] = v
        lm = ctk.CTkFrame(g, fg_color="transparent")
        lm.pack(fill="x", pady=6)
        ctk.CTkLabel(lm, text="Como abrir os menus:", text_color=TXT2).pack(side="left")
        self.cfg_menu = ctk.CTkSegmentedButton(lm, values=["auto", "clique_e_setas"])
        self.cfg_menu.set(self.cfg.data["opcoes"]["estrategia_menu"])
        self.cfg_menu.pack(side="left", padx=8)

        g = secao("Empresas (árvore Filtros da tela principal do PcPonto)")
        for i, (k, r) in enumerate({"empresa_principal": "Empresa onde procurar primeiro",
                                    "outras_empresas": "Se não achar, procurar em (separe com ;)"}.items()):
            f, e = campo(g, r, 260)
            f.grid(row=0, column=i, sticky="ew", padx=6, pady=4)
            g.grid_columnconfigure(i, weight=1)
            set_entry(e, self.cfg.data["opcoes"].get(k, ""))
            self.cfg_campos[("opcoes", k)] = e

        g = secao("Posição dos itens nos menus (0 = primeiro item)")
        nomes_m = {"horario_dia": "Cadastros › Horários por dia", "escala": "Cadastros › Escalas",
                   "quadro": "Cadastros › Quadro de horários", "funcionario_busca": "Cadastros › Funcionários",
                   "gerar": "Ponto › Gerar escalas", "manutencao": "Ponto › Manutenção do cartão"}
        for i, (k, r) in enumerate(nomes_m.items()):
            f, e = campo(g, r, 100)
            f.grid(row=i // 3, column=i % 3, sticky="ew", padx=6, pady=4)
            g.grid_columnconfigure(i % 3, weight=1)
            set_entry(e, self.cfg.data["menus"][k])
            self.cfg_campos[("menus", k)] = e

        g = secao("Teclas usadas (formato pywinauto: {ENTER}, {TAB}, {DOWN}, ^ = Ctrl, + = Shift)")
        for i, k in enumerate(PADRAO["teclas"]):
            f, e = campo(g, k, 200)
            f.grid(row=i // 2, column=i % 2, sticky="ew", padx=6, pady=4)
            g.grid_columnconfigure(i % 2, weight=1)
            set_entry(e, self.cfg.data["teclas"][k])
            self.cfg_campos[("teclas", k)] = e

        bt = ctk.CTkFrame(sc, fg_color="transparent")
        bt.pack(fill="x", padx=12, pady=16)
        ctk.CTkButton(bt, text="💾 Salvar configurações", command=self._salva_cfg).pack(side="left")
        ctk.CTkButton(bt, text="Exportar backup", fg_color=CARD2, command=self._exportar).pack(side="left", padx=8)
        ctk.CTkButton(bt, text="Importar backup", fg_color=CARD2, command=self._importar).pack(side="left")
        ctk.CTkButton(bt, text="🧠 Esquecer memória", fg_color=CARD2,
                      command=self._esquecer_memoria).pack(side="left", padx=(8, 0))
        ctk.CTkButton(bt, text="🔄 Procurar atualização", fg_color=CARD2,
                      command=lambda: self._checar_atualizacao(manual=True)).pack(side="left", padx=8)
        ctk.CTkLabel(bt, text=f"versão {VERSAO}", text_color=TXT2).pack(side="left", padx=8)
        return pg

    def _salva_cfg(self):
        try:
            for (sec, k), e in self.cfg_campos.items():
                v = e.get().strip()
                if sec == "tempos":
                    self.cfg.data[sec][k] = float(v.replace(",", "."))
                elif sec == "menus":
                    self.cfg.data[sec][k] = int(v)
                else:
                    self.cfg.data[sec][k] = v
            for k, v in self.cfg_switch.items():
                self.cfg.data["opcoes"][k] = bool(v.get())
            self.cfg.data["opcoes"]["estrategia_menu"] = self.cfg_menu.get()
            self.cfg.save()
            messagebox.showinfo(APP_NOME, "Configurações salvas.")
        except Exception as e:
            messagebox.showerror(APP_NOME, f"Valor inválido: {e}")

    def _exportar(self):
        import json
        p = filedialog.asksaveasfilename(defaultextension=".json", initialfile="robo-escalas-backup.json",
                                         filetypes=[("JSON", "*.json")])
        if p:
            with open(p, "w", encoding="utf-8") as fh:
                json.dump({"config": self.cfg.data, "trabalho": self.job.to_dict()}, fh, ensure_ascii=False,
                          indent=2)

    def _importar(self):
        import json
        p = filedialog.askopenfilename(filetypes=[("JSON", "*.json")])
        if not p:
            return
        with open(p, encoding="utf-8") as fh:
            d = json.load(fh)
        if "config" in d:
            for sec, val in d["config"].items():
                if sec in self.cfg.data and isinstance(val, dict):
                    self.cfg.data[sec].update(val)
            self.cfg.save()
        if "trabalho" in d and d.get("mesclar"):
            resumo = self._mesclar(d["trabalho"])
            self.salvar_job()
            self._lista_planos()
            self._lista_funcs()
            messagebox.showinfo(APP_NOME, resumo)
            return
        if "trabalho" in d:
            if not messagebox.askyesno(APP_NOME, "Este arquivo é um BACKUP completo e vai SUBSTITUIR todos os "
                                                 "horários e funcionários do robô. Continuar?"):
                return
            self.job = Job.from_dict(d["trabalho"])
            self.salvar_job()
        self._lista_planos()
        self._lista_funcs()
        messagebox.showinfo(APP_NOME, "Backup importado. Reabra o programa para recarregar todas as telas.")

    def _aplicar_pacotes(self):
        """Aplica alterações de horários que chegaram pela atualização automática (uma vez cada)."""
        from model import PACOTES, abrir_pacote
        feitos = self.cfg.data["opcoes"].setdefault("pacotes", [])
        for pac in PACOTES:
            if pac.get("id") in feitos:
                continue
            try:
                d = abrir_pacote(pac, [p.faixa() for p in self.job.planos])
            except Exception:
                d = None
            if d is None:
                continue
            resumo = self._mesclar(d["trabalho"]) if "trabalho" in d else ""
            if d.get("lista_pcponto"):
                from model import Memoria, corrigir_codigos
                mem = Memoria()
                mem.guardar_lista(d["lista_pcponto"])
                por_cod = {c: n for c, n, _ in mem.lista()}
                from model import _fonetico
                for fx in d.get("fixar", []):          # escolhas feitas pelo Lucas (nomes repetidos)
                    for f in self.job.funcionarios:
                        if f.nome.strip() and _fonetico(f.nome.split()[0]) == _fonetico(fx["primeiro"]) \
                                and f.codigo not in por_cod and fx["codigo"] in por_cod:
                            f.codigo, f.nome = fx["codigo"], por_cod[fx["codigo"]]
                feitos, duvidas = corrigir_codigos(self.job, mem.lista())
                resumo += (f"{len(feitos)} funcionário(s) com código e nome acertados pela lista do PcPonto "
                           f"({len(mem.lista())} funcionários).")
                if duvidas:
                    resumo += "\n\nConfira na tela Funcionários:\n• " + "\n• ".join(duvidas)
            usados = {f.plano_id for f in self.job.funcionarios}
            tirar = set(d.get("remover_faixas", []))
            self.job.planos = [p for p in self.job.planos
                               if not (p.faixa() in tirar and not p.cod_horario_dia and p.id not in usados)]
            feitos.append(pac["id"])
            self.cfg.save()
            self.job.save()
            aviso = d.get("aviso", "Horários atualizados.") + "\n\n" + resumo
            self.after(1200, lambda t=aviso: messagebox.showinfo(APP_NOME, t))

    def _mesclar(self, dados: dict) -> str:
        """Junta horários e funcionários de um arquivo de alterações sem apagar o que já existe."""
        novo = Job.from_dict(dados)
        mapa, h_novos, h_iguais = {}, 0, 0
        for p in novo.planos:
            p.normalizar()
            igual = next((x for x in self.job.planos if (x.e1, x.s1, x.e2, x.s2) == (p.e1, p.s1, p.e2, p.s2)), None)
            if igual:
                mapa[p.id] = igual.id
                nomes = [n.strip() for n in (igual.funcionarios_txt + "," + p.funcionarios_txt).split(",") if n.strip()]
                igual.funcionarios_txt = ", ".join(dict.fromkeys(nomes))
                h_iguais += 1
            else:
                self.job.planos.append(p)
                mapa[p.id] = p.id
                h_novos += 1
        f_novos, f_alterados = 0, 0
        for f in novo.funcionarios:
            f.plano_id = mapa.get(f.plano_id, f.plano_id)
            from model import _fonetico
            prim = _fonetico(f.nome.split()[0]) if f.nome.strip() else ""
            ex = next((x for x in self.job.funcionarios if (f.codigo and x.codigo == f.codigo)), None) or \
                next((x for x in self.job.funcionarios if prim and x.nome.strip()
                      and not (f.codigo and x.codigo and f.codigo != x.codigo)
                      and _fonetico(x.nome.split()[0]) == prim), None)
            if ex and not ex.inicio_cartao and f.inicio_cartao:
                ex.inicio_cartao, ex.inicio_vigencia = f.inicio_cartao, f.inicio_vigencia
            if ex and not self.job.plano(f.plano_id):   # arquivo sem horário: só acerta código e nome
                if f.codigo:
                    ex.codigo = f.codigo
                if len(f.nome.split()) > len(ex.nome.split()):
                    ex.nome = f.nome
                continue
            if ex and ex.plano_id == f.plano_id:         # mesmo horário: não refaz quem já foi feito
                if f.codigo:
                    ex.codigo = f.codigo
                if len(f.nome.split()) > len(ex.nome.split()):
                    ex.nome = f.nome
                continue
            if ex:
                if ex.plano_id != f.plano_id:      # tira o nome da lista do horário antigo
                    velho = self.job.plano(ex.plano_id)
                    if velho:
                        velho.funcionarios_txt = ", ".join(
                            n.strip() for n in velho.funcionarios_txt.split(",")
                            if n.strip() and _fonetico(n.strip().split()[0]) != prim)
                ex.plano_id = f.plano_id
                ex.status, ex.msg, ex.etapa_ok = "pendente", "", []
                if f.codigo:
                    ex.codigo = f.codigo
                if len(f.nome.split()) > len(ex.nome.split()):
                    ex.nome = f.nome
                f_alterados += 1
            else:
                self.job.funcionarios.append(f)
                f_novos += 1
        try:
            from model import Memoria, corrigir_codigos
            if Memoria().lista():
                corrigir_codigos(self.job, Memoria().lista())
        except Exception:
            pass
        return (f"Alterações importadas:\n• {h_novos} horário(s) novo(s), {h_iguais} já existiam\n"
                f"• {f_novos} funcionário(s) novo(s), {f_alterados} com horário trocado\n\n"
                f"Nada que já estava no robô foi apagado.")

    # ============================================================ AJUDA
    def _pg_ajuda(self):
        pg = ctk.CTkFrame(self.area, fg_color="transparent")
        self._cabecalho(pg, "Como funciona", "O robô repete o tutorial da Simix no seu PcPonto.")
        tb = ctk.CTkTextbox(pg, fg_color=CARD, corner_radius=14, font=ctk.CTkFont(size=13), wrap="word")
        tb.pack(fill="both", expand=True)
        tb.insert("1.0", AJUDA)
        tb.configure(state="disabled")
        return pg

    def _sair(self):
        if self.rodando and not messagebox.askyesno(APP_NOME, "O robô está rodando. Parar e sair?"):
            return
        self.parar()
        self.salvar_job()
        self.cfg.save()
        self.destroy()


AJUDA = """PRIMEIRA VEZ (uma vez só)
1. Abra o PcPonto e faça login.
2. Tela Calibração: para cada janela da lista, abra a mesma janela no PcPonto, clique em
   "Iniciar assistente", pare o mouse sobre o item pedido e aperte F8. Use "Testar" para conferir.
   Dica: deixe o PcPonto sempre do mesmo tamanho (de preferência maximizado) quando for usar o robô.
   Na janela "PcPonto (janela principal)" calibre também os ITENS dos menus: clique no menu
   (ex.: Cadastros) para abri-lo, pare o mouse sobre o item pedido e aperte F8.
   Para trocar o horário do funcionário: na janela principal calibre o campo "Pesquisar", o NOME do
   funcionário na lista e o item "Cadastro" do menu do botão direito (clique com o botão direito no
   nome, pare o mouse em "Cadastro" e aperte F8). Depois calibre "Cadastro de funcionários (edição)"
   com a tela aberta, incluindo os dois cantos da grade de horários. O robô confere o NOME antes de
   alterar e lê a grade na tela depois de salvar.
3. Rode primeiro em "Passo a passo" com 1 funcionário de teste e confira no PcPonto.

NO DIA A DIA
1. Horários novos: cadastre cada horário (ex.: 07:00–12:00 / 13:00–16:24), marque os dias de DSR
   (ex.: Sáb e Dom, ou Dom e Seg como no tutorial), o código do horário "DSR" (no tutorial é 2) e
   o quadro vigente que será copiado.
2. Funcionários: informe os códigos (pode ser 1, 4, 10-25), escolha o horário novo, o 1º dia do
   cartão e a partir de quando vale o horário novo (ex.: cartão 01/12, novo a partir de 16/12).
3. Executar: escolha o modo e clique em Iniciar. F9 pausa, F10 para.

O QUE O ROBÔ FAZ (mesmos passos do tutorial)
• Passo 1  – Cadastros > Horários por dia > Novo > horários > lâmpada > Salvar.
• Passos 7–9 – Cadastros > Escalas > Novo > Inserir semana > código do horário em cada dia
  (DSR nos dias marcados) > lâmpada > Salvar.
• Passos 3–10 – Cadastros > Quadro de horários > abre o quadro vigente > copiar > apaga a segunda
  da aba Fixa > Copiar horários "De segunda à sábado" > aba Variável > Escala > Salvar.
• Passos 11–15 – Cadastro do funcionário > Horário = quadro novo > aba Horários: do 1º dia do
  cartão até a véspera da vigência com o quadro antigo > Salvar.
• Passo 16 – Ponto > Gerar escalas (somente aquele funcionário) > Salvar.
• Passos 17–18 – Manutenção do cartão > apaga o horário por dia dos dias antigos > Salvar.
• Passo 19 (opcional) – troca o código do horário em dias específicos (mudar o DSR).

O robô guarda os códigos que o PcPonto gerou. Se algo der errado, ele salva um print da tela na
pasta de logs e você pode continuar depois de onde parou (os funcionários prontos ficam com
status "ok" e são pulados).

SEGURANÇA
• Faça backup do banco do PcPonto antes de rodar em muitos funcionários.
• O robô só aperta Enter em janelas de confirmação se a opção estiver ligada em Configurações.
• Se o PcPonto rodar como administrador, abra o robô também como administrador.
"""


def main():
    try:
        app = App()
        app.mainloop()
    except Exception:
        import traceback
        p = data_dir() / "logs" / "erro-ao-abrir.txt"
        p.write_text(traceback.format_exc(), encoding="utf-8")
        try:
            r = tk.Tk()
            r.withdraw()
            messagebox.showerror(APP_NOME, f"Erro ao abrir o programa. Detalhes em:\n{p}")
        except Exception:
            pass


if __name__ == "__main__":
    main()
