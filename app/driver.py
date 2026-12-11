"""Motor que opera o PcPonto (Windows) com mouse e teclado, seguindo as telas do tutorial.

Cada método corresponde a um bloco de passos do tutorial
"Criação de escalas PcPonto + Ajuste de horário por dia".
"""
from __future__ import annotations

import ctypes
import re
import sys
import time
from datetime import datetime

from config import JANELAS, MENUS, PONTOS, Config
from model import data_dir

IS_WIN = sys.platform == "win32"
POPUPS = ("TMessageForm", "#32770")


class Parado(Exception):
    """O usuário mandou parar."""


class ErroBot(Exception):
    pass


class Controle:
    """Pausa / parada compartilhadas entre a interface e o robô."""

    def __init__(self):
        import threading
        self._pausa = threading.Event()
        self._pausa.set()
        self.parar = False

    def pausar(self):
        self._pausa.clear()

    def continuar(self):
        self._pausa.set()

    @property
    def pausado(self):
        return not self._pausa.is_set()

    def checkpoint(self):
        while not self._pausa.wait(0.1):
            if self.parar:
                raise Parado()
        if self.parar:
            raise Parado()


# ====================================================================== Win32
if IS_WIN:
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass

    WM_GETTEXT, WM_GETTEXTLENGTH, WM_CLOSE = 0x000D, 0x000E, 0x0010
    BM_GETCHECK = 0x00F0
    SMTO_ABORTIFHUNG = 0x0002
    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def _send(h, msg, wp=0, lp=0):
        res = ctypes.c_size_t()
        ok = user32.SendMessageTimeoutW(h, msg, wp, lp, SMTO_ABORTIFHUNG, 2000, ctypes.byref(res))
        return res.value if ok else None

    def texto_hwnd(h) -> str:
        n = _send(h, WM_GETTEXTLENGTH) or 0
        buf = ctypes.create_unicode_buffer(n + 2)
        res = ctypes.c_size_t()
        user32.SendMessageTimeoutW(h, WM_GETTEXT, n + 1, buf, SMTO_ABORTIFHUNG, 2000, ctypes.byref(res))
        return buf.value

    def titulo(h) -> str:
        n = user32.GetWindowTextLengthW(h)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(h, buf, n + 1)
        return buf.value

    def classe(h) -> str:
        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(h, buf, 256)
        return buf.value

    def pid_de(h) -> int:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        return pid.value

    def janelas_topo() -> list[int]:
        out = []

        def cb(h, _):
            if user32.IsWindowVisible(h):
                out.append(h)
            return True
        user32.EnumWindows(EnumWindowsProc(cb), 0)
        return out

    def filhos(h) -> list[int]:
        out = []

        def cb(c, _):
            out.append(c)
            return True
        user32.EnumChildWindows(h, EnumWindowsProc(cb), 0)
        return out

    def ret(h) -> tuple[int, int, int, int]:
        r = wintypes.RECT()
        user32.GetWindowRect(h, ctypes.byref(r))
        return r.left, r.top, r.right, r.bottom

    def hwnd_no_ponto(x, y) -> int:
        return user32.WindowFromPoint(wintypes.POINT(x, y))

    def cursor() -> tuple[int, int]:
        p = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(p))
        return p.x, p.y

    def tecla_apertada(vk) -> bool:
        return bool(user32.GetAsyncKeyState(vk) & 0x8000)

    def eu_admin() -> bool:
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False

    def pcponto_admin(pid: int) -> bool:
        """True se o processo está elevado (ou se não dá para abrir o token dele, sinal de elevação)."""
        k32, adv = ctypes.windll.kernel32, ctypes.windll.advapi32
        k32.OpenProcess.restype = wintypes.HANDLE
        hp = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not hp:
            return False
        tok = wintypes.HANDLE()
        try:
            if not adv.OpenProcessToken(hp, 0x0008, ctypes.byref(tok)):  # TOKEN_QUERY
                return ctypes.GetLastError() == 5  # acesso negado
            elev = wintypes.DWORD()
            n = wintypes.DWORD()
            ok = adv.GetTokenInformation(tok, 20, ctypes.byref(elev), 4, ctypes.byref(n))  # TokenElevation
            k32.CloseHandle(tok)
            return bool(ok and elev.value)
        finally:
            k32.CloseHandle(hp)

    POPUPS = ("TMessageForm", "#32770")
    DICAS = ("THintWindow", "TToolTip", "tooltips_class32", "#32768", "TPUtilWindow", "TJvHintWindow",
             "TcxHintWindow", "SysShadow")
    IGNORAR = ("Chrome_WidgetWin_1", "MozillaWindowClass", "CabinetWClass", "Notepad", "ApplicationFrameWindow")

    GWL_STYLE, WS_CAPTION = -16, 0x00C00000

    def tem_titulo_barra(h) -> bool:
        return (user32.GetWindowLongW(h, GWL_STYLE) & WS_CAPTION) == WS_CAPTION

    def principal_pcponto(excluir_pid: int) -> int | None:
        rx = re.compile(JANELAS["principal"]["titulo"], re.I)
        for h in janelas_topo():
            if pid_de(h) != excluir_pid and classe(h) not in POPUPS + IGNORAR and rx.search(titulo(h)):
                return h
        return None

    def eh_principal(h) -> bool:
        """A janela principal do PcPonto: o robô NUNCA a fecha nem a confunde com outra tela."""
        try:
            return bool(h) and classe(h) not in POPUPS and bool(re.match(r"^PcPonto", titulo(h), re.I)) \
                and raiz(h) == h
        except Exception:
            return False

    def candidatos(excluir_pid: int, pid: int | None = None) -> list[int]:
        """Janelas do PcPonto: as de topo e as filhas com barra de título (janelas MDI)."""
        if pid is None:
            m = principal_pcponto(excluir_pid)
            if not m:
                return []
            pid = pid_de(m)
        topo = [h for h in janelas_topo() if pid_de(h) == pid and pid != excluir_pid
                and classe(h) not in DICAS and (tem_titulo_barra(h) or classe(h) in POPUPS)]
        out = [h for h in topo if not eh_principal(h)]
        for h in topo:
            out += [c for c in filhos(h) if user32.IsWindowVisible(c) and tem_titulo_barra(c)]
        return out

    def textos_filhos(h) -> str:
        return "\n".join(t for t in (texto_hwnd(c) for c in filhos(h)[:400]) if t)

    def bate(h, janela: str, classes: dict | None = None, forte: bool = False) -> bool:
        """forte=True: só título ou textos da tela (a classe pode ser comum a várias telas)."""
        if classe(h) in POPUPS:
            return False
        j, tit = JANELAS[janela], titulo(h)
        if tit and re.search(j["titulo"], tit, re.I):
            return True
        if janela == "principal":
            return False
        if eh_principal(h):
            return False
        cl = (classes or {}).get(janela)
        if not forte and cl and classe(h) == cl and list((classes or {}).values()).count(cl) == 1:
            return True
        if j.get("assinatura"):
            txt = textos_filhos(h)
            if all(re.search(a, txt, re.I | re.M) for a in j["assinatura"]) and \
                    not any(re.search(n, txt, re.I | re.M) for n in j.get("sem", [])):
                return True
        return False

    def procurar(janela: str, excluir_pid: int, pid: int | None = None, classes: dict | None = None,
                 forte: bool = False):
        """Acha a janela pelo título, pela classe aprendida na calibração ou pelos textos dela
        (algumas telas do PcPonto não têm título)."""
        if janela == "principal":
            return principal_pcponto(excluir_pid) if pid is None else next(
                (h for h in janelas_topo() if pid_de(h) == pid and bate(h, "principal")), None)
        for h in candidatos(excluir_pid, pid):
            if bate(h, janela, classes, forte):
                return h
        return None

    def janela_em_foco() -> int:
        return user32.GetForegroundWindow()

    def janela_sob_cursor(x: int, y: int, principal: int | None) -> int | None:
        """A tela (diálogo) que está debaixo do mouse."""
        h = hwnd_no_ponto(x, y)
        if not h:
            return None
        r = raiz(h)
        if principal and r == principal:      # janela MDI dentro da principal
            atual = h
            while atual and atual != principal:
                if tem_titulo_barra(atual):
                    return atual
                atual = user32.GetParent(atual)
            return principal
        return r

    def raiz(h) -> int:
        return user32.GetAncestor(h, 2)  # GA_ROOT
else:  # permite importar no Linux (modo simulação / testes)
    def cursor():
        return 0, 0

    def tecla_apertada(vk):
        return False


VK_F8, VK_F9, VK_F10 = 0x77, 0x78, 0x79

_HORA_OCR = re.compile(r"(?<!\d)([01]?\d|2[0-3])\s*[:.;,]\s*([0-5]\d)(?!\d)")


def horas_no_texto(txt: str) -> list[str]:
    """'Seg 06:30 10:30 11.30 14 :50' -> ['06:30', '10:30', '11:30', '14:50']"""
    return [f"{int(h):02d}:{m}" for h, m in _HORA_OCR.findall(txt or "")]


def conferir_horas(txt: str, esperado: list[str]) -> tuple[bool, list[str]]:
    """A grade confere se cada horário esperado aparece em quase todas as linhas lidas."""
    linhas = [horas_no_texto(l) for l in (txt or "").splitlines()]
    linhas = [l for l in linhas if l]
    if not linhas:
        return False, []
    boas = [l for l in linhas if all(h in l for h in esperado)]
    lidas = sorted({h for l in linhas for h in l})
    return len(boas) >= max(1, len(linhas) - 1), lidas


_PS_OCR = r"""
param([string]$path, [string]$modo = 'linhas')
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $type) { $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(-1) | Out-Null; $t.Result }
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
$res = Await ($eng.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
if ($modo -eq 'palavras') {
  $i = 0
  foreach ($l in $res.Lines) {
    foreach ($w in $l.Words) { $r = $w.BoundingRect; Write-Output ("{0}`t{1}`t{2}`t{3}`t{4}`t{5}" -f $w.Text,[int]$r.X,[int]$r.Y,[int]$r.Width,[int]$r.Height,$i) }
    $i++
  }
} else { foreach ($l in $res.Lines) { Write-Output $l.Text } }
"""


def _rodar_ocr(img, modo: str) -> str:
    import subprocess
    pasta = data_dir() / "logs"
    png = pasta / f"ocr_{modo}.png"
    img.save(png)
    ps1 = pasta / "ocr.ps1"
    ps1.write_text(_PS_OCR, encoding="utf-8-sig")
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1), str(png), modo],
                       capture_output=True, timeout=40, creationflags=0x08000000)
    return r.stdout.decode("utf-8", errors="replace")


def parse_palavras(saida: str, x0: int, y0: int, escala: float) -> list[tuple[str, int, int, int, int, int]]:
    """Saída do OCR -> [(texto, centro_x, centro_y, largura, altura, linha)] em coordenadas da tela."""
    out = []
    for l in (saida or "").splitlines():
        p = l.split("\t")
        if len(p) != 6:
            continue
        try:
            x, y, w, h, n = (int(float(v)) for v in p[1:])
        except ValueError:
            continue
        out.append((p[0], int(x0 + (x + w / 2) / escala), int(y0 + (y + h / 2) / escala),
                    int(w / escala), int(h / escala), n))
    return out


def ocr_palavras(x1: int, y1: int, x2: int, y2: int, escala: int = 2):
    """Palavras visíveis num pedaço da tela, com a posição de cada uma."""
    from PIL import Image, ImageGrab, ImageOps
    x1, x2 = min(x1, x2), max(x1, x2)
    y1, y2 = min(y1, y2), max(y1, y2)
    img = ImageGrab.grab(bbox=(x1, y1, x2, y2), all_screens=True)
    img = ImageOps.grayscale(img).resize((img.width * escala, img.height * escala), Image.LANCZOS)
    return parse_palavras(_rodar_ocr(img, "palavras"), x1, y1, escala)


def ocr_regiao(x1: int, y1: int, x2: int, y2: int) -> str:
    """Lê o texto de um pedaço da tela com o OCR do próprio Windows (sem instalar nada)."""
    import subprocess
    from PIL import Image, ImageGrab, ImageOps
    pasta = data_dir() / "logs"
    img = ImageGrab.grab(bbox=(min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)), all_screens=True)
    img = ImageOps.grayscale(img).resize((img.width * 3, img.height * 3), Image.LANCZOS)
    png = pasta / "ocr_grade.png"
    img.save(png)
    ps1 = pasta / "ocr.ps1"
    ps1.write_text(_PS_OCR, encoding="utf-8-sig")
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1), str(png)],
                       capture_output=True, text=True, timeout=40, creationflags=0x08000000)
    return r.stdout
_ESPECIAIS = re.compile(r"([{}+^%~()])")


def escapar(txt: str) -> str:
    return _ESPECIAIS.sub(lambda m: "{" + m.group(1) + "}", str(txt))


# ====================================================================== Driver
class Driver:
    def __init__(self, cfg: Config, log, controle: Controle):
        if not IS_WIN:
            raise ErroBot("O modo real só funciona no Windows. Use o modo Simulação.")
        from pywinauto import keyboard, mouse  # noqa: import tardio (só Windows)
        self._kb, self._mouse = keyboard, mouse
        self.cfg, self.log, self.ctl = cfg, log, controle
        self.meu_pid = __import__("os").getpid()
        self.horas_esperadas: list[str] = []
        self.horas_quadro: tuple = ()
        self.descricao_quadro = ""
        self.pid = None
        self.atual: dict[str, int] = {}

    # ------------------------------------------------------------- básicos
    def espera(self, seg: float):
        fim = time.time() + seg
        while time.time() < fim:
            self.ctl.checkpoint()
            time.sleep(min(0.05, max(0, fim - time.time())))
        self.ctl.checkpoint()

    def achar(self, janela: str, timeout: float | None = None, obrigatorio=True) -> int | None:
        timeout = self.cfg.t("timeout_janela") if timeout is None else timeout
        fim = time.time() + timeout
        while True:
            h = self.atual.get(janela)
            if not (h and user32.IsWindow(h) and user32.IsWindowVisible(h)):
                h = procurar(janela, self.meu_pid, self.pid, self.cfg.data.get("classes"))
            if h:
                if janela == "principal" and self.pid is None:
                    self.pid = pid_de(h)
                self.atual[janela] = h
                return h
            if time.time() >= fim:
                break
            self.espera(0.25)
        if obrigatorio:
            raise ErroBot(f"Janela '{JANELAS[janela]['nome']}' não apareceu.")
        return None

    def conectar(self):
        h = self.achar("principal", timeout=3, obrigatorio=False)
        if not h:
            raise ErroBot("Não encontrei o PcPonto aberto. Abra o PcPonto e faça login antes de iniciar.")
        self.log(f"PcPonto encontrado: '{titulo(h)}'")
        cl_main = classe(h)
        classes = self.cfg.data.setdefault("classes", {})
        for j in [j for j, c in classes.items() if c == cl_main]:
            classes.pop(j)                      # nunca reconhecer a principal como outra tela
            self.log(f"  (esqueci o reconhecimento de '{JANELAS.get(j, {}).get('nome', j)}': era a janela principal)")
        self.atual["principal"] = h
        if pcponto_admin(pid_de(h)) and not eu_admin():
            raise ErroBot("O PcPonto está aberto como ADMINISTRADOR e o robô não. O Windows bloqueia os "
                          "cliques do robô nesse caso. Feche o robô e abra com o botão direito > "
                          "'Executar como administrador' (ou use o botão que aparece na tela Executar).")
        return h

    def foco(self, h: int):
        from pywinauto.controls.hwndwrapper import HwndWrapper
        r = raiz(h)
        if r and r != h:          # janela MDI dentro do PcPonto
            self.foco(r)
            user32.BringWindowToTop(h)
            time.sleep(0.1)
            return
        try:
            w = HwndWrapper(h)
            if w.is_minimized():
                w.restore()
            w.set_focus()
        except Exception:
            user32.SetForegroundWindow(h)
        time.sleep(0.15)

    def xy(self, chave: str) -> tuple[int, int]:
        janela = PONTOS[chave][0]
        if chave in self.OBRIGATORIOS and not self.cfg.calibrado(chave):
            self._tentar_achar(chave)
        if chave in self.OBRIGATORIOS and not self.cfg.calibrado(chave):
            raise ErroBot(f"Segurança: o ponto '{PONTOS[chave][1]}' ({JANELAS[janela]['nome']}) ainda não foi "
                          f"calibrado. Não cliquei em nada. Calibre essa tela e rode de novo.")
        h = self.atual.get(janela)
        if h and not (user32.IsWindow(h) and user32.IsWindowVisible(h)):
            self.atual.pop(janela, None)
            raise ErroBot(f"A tela '{JANELAS[janela]['nome']}' fechou no meio do cadastro.")
        if not h:
            h = self.achar(janela, timeout=3)
        return self.cfg.resolver(chave, ret(h))

    def _tentar_achar(self, chave: str):
        try:
            janela = PONTOS[chave][0]
            if janela == "funcionario" and self.atual.get("funcionario"):
                self.auto_edicao(self.atual["funcionario"])
            elif chave == "pr_pesquisar":
                self.auto_pesquisar(self.achar("principal"))
        except Exception as e:
            self.log(f"  (não consegui ler a tela: {e})")

    # Pontos da tela principal precisam ser achados/calibrados; os da tela do funcionário foram medidos
    # numa tela real do PcPonto (tamanho fixo), então valem sem calibrar.
    OBRIGATORIOS = {"pr_pesquisar"}

    BOTOES = {k: rx for k, rx in [
        ("fu_salvar", r"Salvar"), ("fu_sair", r"Sair"), ("hd_salvar", r"Salvar"), ("hd_sair", r"Sair"),
        ("hd_novo", r"Novo"), ("es_salvar", r"Salvar"), ("es_sair", r"Sair"), ("es_novo", r"Novo"),
        ("qh_salvar", r"Salvar"), ("qh_sair", r"Sair"), ("ge_salvar", r"Salvar"), ("ge_sair", r"Sair"),
        ("mc_salvar", r"Salvar"), ("mc_sair", r"Sair"), ("qb_ok", r"OK"), ("qb_sair", r"Sair")]}

    def clicar(self, chave: str, duplo=False):
        self.ctl.checkpoint()
        janela = PONTOS[chave][0]
        if chave in self.OBRIGATORIOS and not self.cfg.calibrado(chave):
            self._tentar_achar(chave)
        if chave in self.OBRIGATORIOS and not self.cfg.calibrado(chave):
            raise ErroBot(f"Segurança: o ponto '{PONTOS[chave][1]}' ({JANELAS[janela]['nome']}) ainda não foi "
                          f"calibrado. Não cliquei em nada. Calibre essa tela e rode de novo.")
        h = self.atual.get(janela) or self.achar(janela, timeout=3)
        if janela != "principal" and eh_principal(h):
            self.atual.pop(janela, None)
            raise ErroBot(f"Segurança: confundi a janela principal do PcPonto com '{JANELAS[janela]['nome']}'. "
                          f"Não cliquei em nada. Recalibre essa tela.")
        if not (user32.IsWindow(h) and user32.IsWindowVisible(h)):
            self.atual.pop(janela, None)
            raise ErroBot(f"A tela '{JANELAS[janela]['nome']}' fechou no meio do cadastro.")
        self.foco(h)
        x, y = self.xy(chave)
        rx_bt = self.BOTOES.get(chave)
        if rx_bt:                                  # botão: acha pelo texto escrito nele (não pela posição)
            b = self._botao(h, rx_bt)
            if b:
                l, t, r, bb = ret(b)
                x, y = (l + r) // 2, (t + bb) // 2
        alvo = hwnd_no_ponto(x, y)
        txt_alvo = self._limpo(texto_hwnd(alvo)) if alvo else ""
        if re.search(r"exclu|apagar|delet|remover", txt_alvo, re.I):
            raise ErroBot(f"Segurança: no lugar de '{PONTOS[chave][1]}' está o botão '{txt_alvo}'. "
                          f"Não cliquei. Nada foi excluído.")
        if rx_bt and alvo and txt_alvo and not re.fullmatch(rx_bt, txt_alvo, re.I) and \
                re.search(r"button", classe(alvo), re.I):
            raise ErroBot(f"Segurança: ia clicar em '{PONTOS[chave][1]}', mas o botão ali é '{txt_alvo}'. "
                          f"Não cliquei.")
        self.log(f"    · {PONTOS[chave][1]}")
        if duplo:
            self._mouse.double_click(coords=(x, y))
        else:
            self._mouse.click(coords=(x, y))
        self.espera(self.cfg.t("acao"))

    def teclas(self, seq: str):
        self.ctl.checkpoint()
        if seq:
            self._kb.send_keys(seq, pause=self.cfg.t("digitar"))
            self.espera(self.cfg.t("acao"))

    def digitar(self, txt: str):
        self.ctl.checkpoint()
        self._kb.send_keys(escapar(txt), with_spaces=True, pause=self.cfg.t("digitar"))
        self.espera(self.cfg.t("acao"))

    def preencher(self, chave: str, valor, depois: str = ""):
        """Clica no campo, seleciona tudo e digita o valor."""
        self.clicar(chave)
        self.teclas("{HOME}+{END}")
        self.digitar(str(valor))
        if depois:
            self.teclas(depois)

    CAMPOS_OCR = {"fu_codigo", "fu_nome", "fu_horario"}

    def _clipboard(self, novo: str | None = None) -> str:
        import win32clipboard
        import win32con
        for _ in range(5):
            try:
                win32clipboard.OpenClipboard()
                break
            except Exception:
                time.sleep(0.1)
        else:
            return ""
        try:
            if novo is not None:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardText(novo, win32con.CF_UNICODETEXT)
                return novo
            if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT) or ""
            return ""
        finally:
            win32clipboard.CloseClipboard()

    def ler_copiando(self, chave: str) -> str:
        """Lê um campo como uma pessoa: clica, seleciona tudo e copia (Ctrl+C). Não altera nada."""
        try:
            self._clipboard("\u2063")
            self.clicar(chave)
            self.teclas("{HOME}+{END}")
            self.teclas("^c")
            self.espera(0.3)
            txt = self._clipboard()
            self.teclas("{HOME}")
            return "" if txt == "\u2063" else txt.strip()
        except Exception:
            return ""

    def ler(self, chave: str) -> str:
        x, y = self.xy(chave)
        h = hwnd_no_ponto(x, y)
        txt = texto_hwnd(h).strip() if h else ""
        eh_campo = bool(h) and re.search(r"edit|text|combo|memo", classe(h), re.I)
        if chave not in self.CAMPOS_OCR or (eh_campo and txt):
            return txt
        copiado = self.ler_copiando(chave)
        tela = ""
        if not copiado:
            try:                                   # campo desenhado: lê o que aparece na tela
                pal = ocr_palavras(x - 40, y - 13, x + 300, y + 13, escala=3)
                tela = " ".join(p[0] for p in sorted(pal, key=lambda p: p[1])).strip()
            except Exception as e:
                tela = f"<erro {e}>"
        self.log(f"    (lendo {PONTOS[chave][1]}: controle={classe(h) if h else '-'} texto='{txt}' "
                 f"copiado='{copiado}' tela='{tela}')")
        return copiado or (tela if not tela.startswith("<erro") else "") or txt

    def ler_int(self, chave: str) -> int | None:
        m = re.search(r"\d+", self.ler(chave))
        return int(m.group()) if m else None

    def marcar(self, chave: str, marcado: bool):
        x, y = self.xy(chave)
        h = hwnd_no_ponto(x, y)
        estado = _send(h, BM_GETCHECK) if h else None
        if estado in (0, 1):
            if bool(estado) != marcado:
                self.clicar(chave)
        else:
            self.log(f"  (não consegui ler a caixa '{PONTOS[chave][1]}'; deixei como está)")

    def print_tela(self, nome: str) -> str | None:
        try:
            from PIL import ImageGrab
            p = data_dir() / "logs" / f"{datetime.now():%Y%m%d-%H%M%S}-{nome}.png"
            ImageGrab.grab(all_screens=True).save(p)
            return str(p)
        except Exception:
            return None

    # ------------------------------------------------------------- avisos
    def avisos(self, esperar: float = 0.0, nao_salvar: bool = False) -> list[str]:
        """Trata janelas de confirmação/aviso do PcPonto. Retorna os títulos vistos."""
        vistos = []
        fim = time.time() + esperar
        conhecidos = [re.compile(j["titulo"], re.I) for j in JANELAS.values()]
        while True:
            achou = False
            for h in janelas_topo():
                if pid_de(h) != self.pid:
                    continue
                cls, tit = classe(h), titulo(h)
                popup = cls in ("TMessageForm", "#32770")
                if not popup and (any(rx.search(tit) for rx in conhecidos) or not tit
                                  or h in self.atual.values()):
                    continue
                if popup or re.search(r"confirma|aten..o|aviso|erro|error|informa|warning", tit, re.I):
                    textos = [texto_hwnd(c) for c in filhos(h)]
                    msg = " | ".join(t for t in textos if t and len(t) > 2)[:300]
                    shot = self.print_tela("aviso")
                    self.log(f"  ⚠ Janela '{tit}' {('– ' + msg) if msg else ''}"
                             f"{(' (print: ' + shot + ')') if shot else ''}")
                    vistos.append(f"{tit} {msg}".strip())
                    tudo = tit + " " + msg
                    if re.search(r"exclu|apag|delet|remov|elimin", tudo, re.I):
                        self.foco(h)
                        self.teclas("n")                  # NÃO
                        self.espera(0.6)
                        if user32.IsWindow(h) and user32.IsWindowVisible(h):
                            self.teclas("{ESC}")
                        raise ErroBot(f"Segurança: o PcPonto perguntou '{msg or tit}'. Respondi NÃO e parei.")
                    if re.search(r"\berro\b|error", tudo, re.I):
                        self.foco(h)
                        self.teclas("{ENTER}")
                        raise ErroBot(f"O PcPonto mostrou um erro: {tit} {msg}")
                    if nao_salvar and re.search(r"salv|grav|alter|modific", tudo, re.I):
                        self.foco(h)
                        self.teclas("n")                  # NÃO salva o funcionário errado
                        self.espera(0.6)
                        if user32.IsWindow(h) and user32.IsWindowVisible(h):
                            self.teclas("{ESC}")
                        self.log("  respondi NÃO (não salvar) ao trocar de funcionário")
                        achou = True
                        continue
                    seguro = re.search(r"salv|grava|sucesso|conclu|atualiz|gerad|alterad", msg, re.I)
                    if self.cfg.o("confirmar_avisos") and seguro:
                        self.foco(h)
                        self.teclas("{ENTER}")
                        achou = True
                    else:
                        raise ErroBot(f"O PcPonto abriu um aviso que não reconheço ('{msg or tit}'). "
                                      f"Não respondi; parei para você ver.")
            if not achou and time.time() >= fim:
                break
            self.espera(0.3)
        return vistos

    # ------------------------------------------------------------- janelas
    SAIR = {"horario_dia": "hd_sair", "escala": "es_sair", "quadro": "qh_sair", "funcionario": "fu_sair",
            "gerar": "ge_sair", "manutencao": "mc_sair"}

    def _popups(self) -> list[int]:
        return [h for h in janelas_topo() if pid_de(h) == self.pid and classe(h) in POPUPS]

    def _descartar_popup(self) -> bool:
        """Responde 'Não' a uma pergunta tipo 'Deseja salvar as alterações?'."""
        pops = self._popups()
        if not pops:
            return False
        self.log(f"  havia alterações não salvas ('{titulo(pops[0])}') – respondi Não")
        self.foco(pops[0])
        self.teclas("n")
        self.espera(0.5)
        if self._popups():
            self.teclas("{ESC}")
            self.espera(0.5)
        return True

    def fechar_descartando(self, janela: str, h: int):
        """Fecha uma tela que ficou aberta (de uma execução interrompida) sem salvar nada."""
        if eh_principal(h) or h == self.atual.get("principal"):
            self.log("  (segurança: não fecho a janela principal do PcPonto)")
            return
        self.log(f"  '{JANELAS[janela]['nome']}' tinha ficado aberta – fechando para começar limpo")
        self.atual[janela] = h
        self.foco(h)
        botao = self.SAIR.get(janela)
        if botao:
            self.clicar(botao)
        else:
            self.teclas(self.cfg.k("fechar_janela"))
        fim = time.time() + 6
        while time.time() < fim and user32.IsWindow(h) and user32.IsWindowVisible(h):
            if not self._descartar_popup():
                self.espera(0.3)
        if user32.IsWindow(h) and user32.IsWindowVisible(h):
            user32.PostMessageW(h, WM_CLOSE, 0, 0)
            self.espera(1.0)
            self._descartar_popup()
        if user32.IsWindow(h) and user32.IsWindowVisible(h):
            raise ErroBot(f"Não consegui fechar a tela '{JANELAS[janela]['nome']}'. Feche-a no PcPonto "
                          f"e rode de novo.")
        self.atual.pop(janela, None)

    def abrir(self, janela: str) -> int:
        aberta = procurar(janela, self.meu_pid, self.pid, self.cfg.data.get("classes"), forte=True)
        if aberta:
            if janela == "funcionario_busca":
                self.log(f"  '{JANELAS[janela]['nome']}' já estava aberta")
                self.atual[janela] = aberta
                self.foco(aberta)
                return aberta
            self.fechar_descartando(janela, aberta)
        principal = self.achar("principal")
        menu, item, _ = MENUS[janela]
        idx = int(self.cfg.data["menus"].get(janela, MENUS[janela][2]))
        cabecalho = "menu_cadastros" if menu == "Cadastros" else "menu_ponto"
        item_ponto = {"funcionario_busca": "mi_funcionario"}.get(janela, f"mi_{janela}")
        extra = int(self.cfg.data["opcoes"].get("menu_setas_extra", 1))
        tentativas = []
        if self.cfg.calibrado(item_ponto):
            tentativas.append(("clique no item calibrado", "item"))
        if self.cfg.o("estrategia_menu") == "auto":
            tentativas.append(("menu padrão do Windows", "nativo"))
        tentativas.append((f"clique em '{menu}' + {idx + extra} setas", idx + extra))
        alt = idx + (0 if extra else 1)
        tentativas.append((f"clique em '{menu}' + {alt} setas", alt))

        chave_ok = f"menu_ok_{menu}"
        ok_antes = self.cfg.data["opcoes"].get(chave_ok)
        tentativas.sort(key=lambda t: 0 if str(t[1]) == str(ok_antes)
                        or (ok_antes == "setas" and isinstance(t[1], int)) else 1)
        if not self.cfg.calibrado(cabecalho):
            try:                                   # acha o menu lendo a barra de cima da tela principal
                l, t, r, b = ret(principal)
                for txt, x, y, _, _, _ in ocr_palavras(l, t, r, t + 90):
                    if self._limpo(txt).lower() == menu.lower():
                        self._ponto_auto(cabecalho, principal, x, y)
                        self.log(f"  (achei o menu '{menu}' na tela)")
                        break
            except Exception:
                pass
        for nome, modo in tentativas:
            self.foco(principal)
            antes = set(candidatos(self.meu_pid, self.pid))
            try:
                if modo == "item":
                    self.clicar(cabecalho)
                    self.espera(0.6)
                    x, y = self.xy(item_ponto)
                    self._mouse.click(coords=(x, y))
                elif modo == "nativo":
                    from pywinauto import Application
                    app = Application(backend="win32").connect(handle=principal)
                    app.window(handle=principal).menu_select(f"{menu}->{item}")
                else:
                    self.clicar(cabecalho)
                    self.espera(0.6)
                    self.teclas("{DOWN}" * modo + "{ENTER}")
            except Parado:
                raise
            except Exception:
                pass
            h = self._janela_nova(janela, antes, principal, 4)
            if h:
                self.log(f"  '{JANELAS[janela]['nome']}' aberta ({nome})")
                marca = "setas" if isinstance(modo, int) else modo
                if ok_antes != marca:
                    self.cfg.data["opcoes"][chave_ok] = marca
                    self.cfg.save()
                self.espera(self.cfg.t("abrir_janela"))
                self.foco(h)
                return h
            self.log(f"  tentativa '{nome}' não abriu a janela")
            self.foco(principal)
            self.teclas("{ESC}{ESC}")
            self.espera(0.5)
        self.print_tela("menu")
        raise ErroBot(
            f"Não consegui abrir '{menu} > {item}'. Vá em Calibração > janela 'PcPonto (janela principal)' "
            f"e calibre o menu '{menu}' e o item '{item}' (abra o menu clicando, pare o mouse no item e "
            f"aperte F8). Se o PcPonto roda como administrador, abra o robô como administrador também.")

    def _janela_nova(self, janela, antes, principal, timeout):
        """Espera a tela abrir: reconhece pelo título/classe/textos ou por ser a janela nova que surgiu."""
        fim = time.time() + timeout
        while True:
            novas = [w for w in candidatos(self.meu_pid, self.pid)
                     if w not in antes and w != principal and classe(w) not in POPUPS]
            h = novas[0] if novas else None
            if not h:
                f = janela_em_foco()
                if f and f != principal and pid_de(f) == self.pid and classe(f) not in POPUPS:
                    h = f
            if not h:
                h = procurar(janela, self.meu_pid, self.pid, self.cfg.data.get("classes"), forte=True)
            if h and eh_principal(h):
                h = None
            if h:
                self.atual[janela] = h
                cl = classe(h)
                if not titulo(h) and self.cfg.data.setdefault("classes", {}).get(janela) != cl:
                    self.cfg.data["classes"][janela] = cl
                    try:
                        self.cfg.save()
                    except Exception:
                        pass
                return h
            if time.time() >= fim:
                return None
            self.espera(0.25)

    def fechar(self, janela: str, botao: str | None = None):
        h = self.atual.get(janela)
        if not h or not user32.IsWindow(h) or not user32.IsWindowVisible(h):
            self.atual.pop(janela, None)
            return
        if eh_principal(h):
            self.atual.pop(janela, None)
            return
        if botao:
            self.clicar(botao)
        else:
            self.foco(h)
            self.teclas(self.cfg.k("fechar_janela"))
        fim = time.time() + 5
        while user32.IsWindow(h) and user32.IsWindowVisible(h) and time.time() < fim:
            self.avisos()
            self.espera(0.25)
        if user32.IsWindow(h) and user32.IsWindowVisible(h):
            raise ErroBot(f"A janela '{JANELAS[janela]['nome']}' não fechou.")
        self.atual.pop(janela, None)

    def fechar_tudo(self):
        """Usado depois de um erro: fecha as janelas de cadastro abertas sem salvar."""
        principal = self.atual.get("principal")
        for j in ("manutencao", "gerar", "funcionario", "funcionario_busca", "quadro", "escala", "horario_dia"):
            h = self.atual.get(j)
            if not (h and user32.IsWindow(h) and user32.IsWindowVisible(h)):
                h = procurar(j, self.meu_pid, self.pid, self.cfg.data.get("classes"), forte=True)
            if h and (eh_principal(h) or h == principal):
                continue
            if h:
                self.log(f"  fechando '{JANELAS[j]['nome']}'")
                user32.PostMessageW(h, WM_CLOSE, 0, 0)
                time.sleep(1)
                for w in janelas_topo():
                    if pid_de(w) == self.pid and classe(w) in ("TMessageForm", "#32770"):
                        self.log("  janela pedindo confirmação ao fechar – deixei para você decidir")
                        return

    def salvar(self, botao: str):
        self.clicar(botao)
        self.espera(self.cfg.t("salvar"))
        self.avisos(esperar=0.6)

    # ================================================================ passos
    def criar_horario_dia(self, e1, s1, e2, s2) -> int:
        """Passo 1: Cadastros -> Horários por dia -> Novo."""
        self.abrir("horario_dia")
        self.clicar("hd_novo")
        if self._descartar_popup():
            self.clicar("hd_novo")
        for chave, val in (("hd_h1", e1), ("hd_h2", s1), ("hd_h3", e2), ("hd_h4", s2)):
            if val:
                self.preencher(chave, val)
        self.teclas("{TAB}")
        if self.cfg.o("usar_lampada_descricao"):
            self.clicar("hd_lampada")
        cod = self.ler_int("hd_codigo")
        self.salvar("hd_salvar")
        cod = self.ler_int("hd_codigo") or cod
        if not cod:
            raise ErroBot("Não consegui ler o código do horário por dia. Calibre o campo Código.")
        self.fechar("horario_dia", "hd_sair")
        return cod

    def criar_escala(self, codigos_dia: list[int]) -> int:
        """Passos 7-9: Cadastro de escalas -> Novo -> Inserir semana -> horários por dia -> lâmpada."""
        self.abrir("escala")
        self.clicar("es_novo")
        if self._descartar_popup():
            self.clicar("es_novo")
        self.clicar("es_inserir_semana")
        self.espera(0.5)
        self.clicar("es_linha1_horario")
        for i, cod in enumerate(codigos_dia):
            self.digitar(str(cod))
            self.teclas(self.cfg.k("es_proxima_linha") if i < 6 else self.cfg.k("es_fim_grade"))
        if self.cfg.o("usar_lampada_descricao"):
            self.clicar("es_lampada")
        cod = self.ler_int("es_codigo")
        self.salvar("es_salvar")
        cod = self.ler_int("es_codigo") or cod
        if not cod:
            raise ErroBot("Não consegui ler o código da escala. Calibre o campo Código.")
        self.fechar("escala", "es_sair")
        return cod

    def criar_quadro(self, base: int, cod_escala: int, descricao: str) -> int:
        """Passos 3-10: copia o quadro vigente, limpa a Fixa, coloca a escala na Variável e salva."""
        self.abrir("quadro")
        self.preencher("qh_codigo", base, self.cfg.k("carregar_codigo"))
        self.espera(0.8)
        self.avisos()
        lido = self.ler_int("qh_codigo")
        if lido is not None and lido != base:
            raise ErroBot(f"Não consegui abrir o quadro base {base} (o campo mostra {lido}).")
        self.clicar("qh_copiar")                     # passo 4
        self.espera(0.8)
        self.avisos()
        novo = self.ler_int("qh_codigo")
        if novo == base:
            raise ErroBot("A cópia do quadro não gerou código novo. Confira o botão copiar na calibração.")
        if self.cfg.o("limpar_fixa_segunda"):        # passos 5 e 6
            self.clicar("qh_aba_fixa")
            for c in ("qh_seg_e1", "qh_seg_s1", "qh_seg_e2", "qh_seg_s2"):
                self.clicar(c)
                self.teclas(self.cfg.k("qh_apagar_celula"))
            self.clicar("qh_copiar_seta")
            self.espera(0.4)
            self.teclas(self.cfg.k("qh_menu_seg_a_sab"))
            self.avisos(esperar=0.4)
        if descricao:
            self.preencher("qh_descricao", descricao[:60])
        self.clicar("qh_aba_variavel")               # passo 7
        self.preencher("qh_escala", cod_escala, "{TAB}")   # passo 9
        self.salvar("qh_salvar")                     # passo 10
        novo = self.ler_int("qh_codigo") or novo
        if not novo:
            raise ErroBot("Não consegui ler o código do quadro novo.")
        self.fechar("quadro", "qh_sair")
        return novo

    def criar_quadro_fixo(self, base: int, horas: tuple[str, str, str, str], descricao: str) -> int:
        """Quadro de horário só com a aba Fixa: copia o quadro base, coloca o horário novo na segunda
        e usa 'Copiar horários > De segunda à sábado'. Folgas/escala ficam por conta do usuário."""
        self.abrir("quadro")
        self.preencher("qh_codigo", base, self.cfg.k("carregar_codigo"))
        self.espera(1.0)
        self.avisos()
        lido = self.ler_int("qh_codigo")
        if lido is not None and lido != base:
            raise ErroBot(f"Não consegui abrir o quadro base {base} (o campo mostra {lido}).")
        return self.copiar_quadro_aberto(base, horas, descricao)

    def copiar_quadro_aberto(self, base: int | None, horas, descricao: str) -> int:
        """Passos 4–10 com a tela do quadro já aberta: copiar, horário novo na Fixa (Seg→Sáb), salvar."""
        self.clicar("qh_copiar")
        self.espera(1.0)
        self.avisos()
        novo = self.ler_int("qh_codigo")
        if base and novo == base:
            raise ErroBot("A cópia do quadro não gerou código novo. Confira o botão copiar.")
        self.clicar("qh_aba_fixa")
        self.espera(0.5)
        hq = self.atual.get("quadro")
        esperado = [v for v in horas if v]
        grade = self._grade_quadro(hq) if hq else None
        if not grade:
            self.log("  (não consegui ler a grade na tela – preenchendo pelas posições calibradas)")
            for chave, valor in zip(("qh_seg_e1", "qh_seg_s1", "qh_seg_e2", "qh_seg_s2"), horas):
                self.clicar(chave)
                self.teclas(self.cfg.k("qh_apagar_celula"))
                if valor:
                    self.digitar(valor)
                self.teclas("{TAB}")
        else:
            cols, dias = grade
            ok = False
            for jeito in range(len(self.JEITOS_CELULA)):
                self._preencher_linha(hq, cols, dias["seg"], horas, jeito, dias)
                lido = self._ler_linha(hq, "seg")
                if lido == esperado:
                    self.log(f"  ✔ segunda-feira conferida na tela: {' '.join(lido)}")
                    ok = True
                    break
                prox = (f" – tentando outro jeito de digitar ({jeito + 2}/{len(self.JEITOS_CELULA)})"
                        if jeito + 1 < len(self.JEITOS_CELULA) else "")
                self.log(f"  a segunda ficou {' '.join(lido) or '(vazia)'} em vez de {' '.join(esperado)}{prox}")
            if not ok:
                self.print_tela("quadro_grade")
                self.fechar_descartando("quadro", hq)
                raise ErroBot("Não consegui colocar o horário na grade do quadro (a segunda não ficou "
                              f"{' '.join(esperado)}). Fechei SEM salvar. Mande o print/log para ajustar.")
        self.clicar("qh_copiar_seta")
        self.espera(0.4)
        self.teclas(self.cfg.k("qh_menu_seg_a_sab"))
        self.avisos(esperar=0.4)
        if grade:
            self.espera(0.6)
            ruins = [d_ for d_ in ("ter", "qua", "qui", "sex", "sab")
                     if d_ in grade[1] and self._ler_linha(hq, d_) != esperado]
            if ruins:
                self.print_tela("quadro_grade")
                self.fechar_descartando("quadro", hq)
                raise ErroBot(f"Depois de 'Copiar horários', {', '.join(ruins)} não ficaram com "
                              f"{' '.join(esperado)}. Fechei SEM salvar.")
            self.log("  ✔ terça a sábado conferidos na tela")
        if descricao:
            self.preencher("qh_descricao", descricao[:60])
        self.salvar("qh_salvar")
        novo = self.ler_int("qh_codigo") or novo
        if not novo:
            raise ErroBot("Não consegui ler o código do quadro novo.")
        self.fechar("quadro", "qh_sair")
        return novo

    # ---------------------------------------------------------------- grade Fixa do quadro (pela tela)
    # jeitos de digitar numa célula da grade (o PcPonto às vezes pula sozinho para a próxima célula)
    JEITOS_CELULA = ("clique+apaga+digita+tab", "clique+digita", "2cliques+digita+enter", "clique+F2+digita+enter")

    def _grade_quadro(self, h: int):
        """Lê a grade Fixa: posição x das 4 colunas (Entrada, Saída, Entrada, Saída) e y de cada dia."""
        try:
            pal = self._ler_tela(h)
        except Exception as e:
            self.log(f"  (leitura da tela falhou: {e})")
            return None
        dias = {}
        for t, x, y, *_ in pal:
            k = re.sub(r"[^a-z]", "", self._sem_acento_txt(t))
            if k in ("dom", "seg", "ter", "qua", "qui", "sex", "sab") and k not in dias:
                dias[k] = y
        cab = [p for p in pal if re.fullmatch(r"dia", self._sem_acento_txt(p[0]).strip(" .:"))
               and "seg" in dias and p[2] < dias["seg"]]
        if "seg" not in dias or not cab:
            return None
        hx, hy = cab[-1][1], cab[-1][2]
        tit = sorted([p for p in pal if abs(p[2] - hy) < 9 and p[1] > hx + 8], key=lambda p: p[1])
        tit = [p for p in tit if re.match(r"(entr|sa[ií]|said)", self._sem_acento_txt(p[0]))]
        if len(tit) < 4:
            return None
        self._colunas_quadro = [p[1] for p in tit[:4]]
        self._dias_quadro = dias
        return self._colunas_quadro, dias

    @staticmethod
    def _sem_acento_txt(t: str) -> str:
        import unicodedata
        return "".join(c for c in unicodedata.normalize("NFD", (t or "").lower()) if unicodedata.category(c) != "Mn")

    def _ler_linha(self, h: int, dia: str) -> list[str]:
        """Horários escritos numa linha da grade (lidos na tela), da esquerda para a direita."""
        cols, dias = getattr(self, "_colunas_quadro", None), getattr(self, "_dias_quadro", {})
        if not cols or dia not in dias:
            return []
        l, t, r, b = ret(h)
        y = dias[dia]
        try:
            pal = ocr_palavras(min(cols) - 40, y - 10, max(cols) + 40, y + 10)
        except Exception:
            return []
        out = []
        for txt, x, *_ in sorted(pal, key=lambda p: p[1]):
            out += horas_no_texto(txt)
        return out

    def _preencher_linha(self, h: int, cols, y: int, horas, jeito: int, dias):
        nome = self.JEITOS_CELULA[jeito]
        neutro = (cols[0] - 60, dias.get("dom", y - 20))      # nome do dia: tira o foco da célula
        for x, valor in zip(cols, horas):
            if nome == "2cliques+digita+enter":
                self._mouse.double_click(coords=(x, y))
            else:
                self._mouse.click(coords=(x, y))
            self.espera(0.15)
            if nome == "clique+F2+digita+enter":
                self.teclas("{F2}")
            if nome == "clique+apaga+digita+tab":                 # o jeito antigo, igual ao de antes
                self.teclas(self.cfg.k("qh_apagar_celula"))
            elif nome != "clique+digita":
                self.teclas("{END}" + "{BACKSPACE}" * 6 + self.cfg.k("qh_apagar_celula"))
            if valor:
                self.digitar(valor)
            if nome == "clique+apaga+digita+tab":
                self.teclas("{TAB}")
            elif nome != "clique+digita":
                self.teclas("{ENTER}")
            self.espera(0.15)
        self._mouse.click(coords=neutro)
        self.espera(0.4)

    # ================================================================ achar sozinho (leitura da tela)
    def _ponto_auto(self, chave: str, h: int, x: int, y: int):
        l, t, _, _ = ret(h)
        self.cfg.data["pontos"][chave] = {"px": x - l, "py": y - t, "auto": True}
        self.cfg.save()

    def _ler_tela(self, h: int):
        self.foco(h)
        l, t, r, b = ret(h)
        return ocr_palavras(l, t, r, b)

    @staticmethod
    def _limpo(txt: str) -> str:
        return txt.replace("&", "").strip()

    def _botao(self, h: int, rx: str) -> int | None:
        for c in filhos(h):
            if user32.IsWindowVisible(c) and re.fullmatch(rx, self._limpo(texto_hwnd(c)), re.I):
                return c
        return None

    def _edit_a_direita(self, h: int, x: int, y: int, max_dist: int = 400) -> int | None:
        melhor, md = None, 10 ** 9
        for c in filhos(h):
            if not user32.IsWindowVisible(c) or not re.search(r"edit|text", classe(c), re.I):
                continue
            l, t, r, b = ret(c)
            if t - 6 <= y <= b + 6 and l >= x - 5 and l - x < max_dist and (l - x) < md:
                melhor, md = c, l - x
        return melhor

    def auto_edicao(self, h: int) -> list[str]:
        """Acha na tela do funcionário: Código, Nome, Horário (o campo ao lado de cada rótulo), as abas,
        Salvar e Sair. Primeiro pelos controles do Windows; se não der, pela leitura da tela."""
        achados = []
        for chave, rx in (("fu_salvar", r"Salvar"), ("fu_sair", r"Sair")):
            b = self._botao(h, rx)
            if b:
                l, t, r, bb = ret(b)
                self._ponto_auto(chave, h, (l + r) // 2, (t + bb) // 2)
                achados.append(chave)
        pal = self._ler_tela(h)
        l0, t0, r0, b0 = ret(h)
        for chave, rx in (("fu_salvar", r"Salvar"), ("fu_sair", r"Sair")):
            if chave in achados:
                continue
            ms = [p for p in pal if re.fullmatch(rx, self._limpo(p[0]), re.I) and p[2] > t0 + (b0 - t0) * 0.6]
            if ms:
                _, x, y, _, _, _ = max(ms, key=lambda p: p[2])
                self._ponto_auto(chave, h, x, y)
                achados.append(chave + "(tela)")
        for chave, rx in (("fu_codigo", r"C.d[il1]go:?"), ("fu_nome", r"Nome:?"), ("fu_horario", r"Hor.r[il1]o:?")):
            for txt, x, y, w, hh, _ in sorted(pal, key=lambda p: (p[2], p[1])):
                if not re.fullmatch(rx, txt, re.I):
                    continue
                e = self._edit_a_direita(h, x + w // 2, y)
                if e:
                    l, t, r, b = ret(e)
                    self._ponto_auto(chave, h, l + min(30, (r - l) // 2), (t + b) // 2)
                    achados.append(chave)
                else:                              # campo desenhado: um pouco à direita do rótulo
                    self._ponto_auto(chave, h, x + w // 2 + 45, y)
                    achados.append(chave + "(tela)")
                break
        for chave, rx in (("fu_aba_principal", r"Principal"), ("fu_aba_horarios", r"Hor.rios")):
            ms = [p for p in pal if re.fullmatch(rx, p[0], re.I)]
            if ms:
                _, x, y, _, _, _ = min(ms, key=lambda p: p[2])
                self._ponto_auto(chave, h, x, y)
                achados.append(chave)
        self.log(f"  (achei sozinho na tela do funcionário: {', '.join(achados) or 'nada'})")
        if not {"fu_codigo", "fu_horario"} <= {a.split("(")[0] for a in achados}:
            classes = sorted({classe(c) for c in filhos(h) if user32.IsWindowVisible(c)})[:15]
            self.log(f"  (diagnóstico: li na tela: {' '.join(p[0] for p in pal[:45])})")
            self.log(f"  (diagnóstico: controles: {', '.join(classes)})")
        return achados

    def auto_pesquisar(self, principal: int) -> bool:
        for txt, x, y, w, _, _ in self._ler_tela(principal):
            if re.fullmatch(r"Pesquisar", txt, re.I):
                alvo = hwnd_no_ponto(x, y)
                if not (alvo and re.search(r"edit|text", classe(alvo), re.I)):
                    e = self._edit_a_direita(principal, x + w // 2, y, 300)
                    if e:
                        l, t, r, b = ret(e)
                        x, y = (l + r) // 2, (t + b) // 2
                self._ponto_auto("pr_pesquisar", principal, x, y)
                self.log("  (achei sozinho o campo Pesquisar)")
                return True
        return False

    @staticmethod
    def _norm(t: str) -> str:
        import unicodedata
        t = "".join(c for c in unicodedata.normalize("NFD", (t or "").lower()) if unicodedata.category(c) != "Mn")
        t = t.translate(str.maketrans({"0": "o", "1": "i", "|": "i", "l": "i", "5": "s", "8": "b"}))
        return re.sub(r"[^a-z]", "", t)

    def _parece(self, palavra: str, alvo: str) -> bool:
        import difflib
        p, a = self._norm(palavra), self._norm(alvo)
        if len(p) < 3 or len(a) < 3:
            return False
        return p == a or (len(a) >= 4 and (p.startswith(a[:4]) or a.startswith(p) and len(p) >= 4)) or \
            difflib.SequenceMatcher(None, p, a).ratio() >= 0.75

    def _lista_principal(self, principal: int) -> int | None:
        """A lista de funcionários da tela principal (o maior controle de lista/árvore)."""
        melhor, area = None, 0
        for c in filhos(principal):
            if not user32.IsWindowVisible(c):
                continue
            if re.search(r"tree|list|grid|virtual", classe(c), re.I):
                l, t, r, b = ret(c)
                if (r - l) * (b - t) > area:
                    melhor, area = c, (r - l) * (b - t)
        return melhor

    def achar_nome_na_lista(self, principal: int, busca: str, plano_b: bool = True) -> tuple[int, int] | None:
        """Depois de pesquisar, lê a tela principal e acha o nome do funcionário na lista."""
        partes = [p for p in busca.split() if len(p) >= 3]
        if not partes or busca.isdigit():
            alvos = [busca]
        else:
            alvos = partes[:2]
        lista = self._lista_principal(principal)
        for tentativa in range(3):
            if lista:
                l, t, r, b = ret(lista)
                self.foco(principal)
                pal = ocr_palavras(l, t, r, b)
            else:
                pal = self._ler_tela(principal)
            achados = []
            for txt, x, y, _, _, _ in pal:
                alvo_ok = any(self._parece(txt, a) for a in alvos) if not busca.isdigit() else txt.strip() == busca
                if not alvo_ok:
                    continue
                h = hwnd_no_ponto(x, y)
                if h and re.search(r"edit|text", classe(h), re.I):
                    continue                      # é o próprio campo Pesquisar
                achados.append((x, y))
            if achados:
                return min(achados, key=lambda p: (p[1], p[0]))
            if tentativa == 0:
                lidas = [p[0] for p in pal if re.search(r"[A-Za-z]{3}", p[0])][:20]
                self.log(f"  (li na lista: {' '.join(lidas) or 'nada'})")
            self.espera(1.2)
        if lista and plano_b:                     # plano B: 1º item da lista
            l, t, r, b = ret(lista)
            self.log("  não li o nome; usando o 1º item da lista (o robô confere o nome depois)")
            return l + 70, t + 10
        return None

    def clicar_empresa(self, principal: int, nome: str) -> bool:
        """Clica no estabelecimento (ex.: 'Doces da Praia') na árvore de Filtros da tela principal."""
        partes = [p for p in re.split(r"[\s\-–()]+", nome) if len(p) >= 3]
        if not partes:
            return False
        try:
            pal = self._ler_tela(principal)
        except Exception as e:
            self.log(f"  (não consegui ler a tela principal: {e})")
            return False
        melhor, nota = None, 0
        for txt, x, y, *_ in pal:
            if not self._parece(txt, partes[0]):
                continue
            linha = [w for w in pal if abs(w[2] - y) < 10 and 0 < w[1] - x < 450]
            n = sum(1 for p in partes[1:] if any(self._parece(w[0], p) for w in linha))
            if re.search(r"produ|capao|canoa|\(\d", " ".join(w[0] for w in linha), re.I):
                n += 0.5                         # linha da árvore (não um nome na lista de funcionários)
            if (n >= 1 or len(partes) == 1) and n > nota:
                melhor, nota = (x, y), n
        if not melhor:
            self.log(f"  não achei '{nome}' na árvore de Filtros")
            return False
        self.foco(principal)
        self._mouse.click(coords=melhor)
        self.log(f"  · cliquei em '{nome}' (Filtros)")
        self.espera(2.5)
        self.avisos()
        return True

    def clicar_cadastro_no_menu(self, x: int, y: int) -> bool:
        for txt, cx, cy, _, _, _ in ocr_palavras(x - 40, y - 60, x + 420, y + 480):
            if re.fullmatch(r"Cadastro", txt, re.I):
                self.log("    · item 'Cadastro' do menu")
                self._mouse.click(coords=(cx, cy))
                return True
        return False

    def conferir_grade(self, horas: list[str]) -> tuple[bool | None, str]:
        """Lê a grade Seg–Sáb do cadastro do funcionário na tela e compara com o horário novo."""
        try:
            self.clicar("fu_aba_principal")
            self.espera(0.8)
            if self.cfg.calibrado("fu_grade_ini") and self.cfg.calibrado("fu_grade_fim"):
                x1, y1 = self.xy("fu_grade_ini")
                x2, y2 = self.xy("fu_grade_fim")
            else:
                x1, y1, x2, y2 = ret(self.atual["funcionario"])
            txt = "\n".join(l for l in ocr_regiao(x1, y1, x2, y2).splitlines()
                            if re.match(r"\s*(Seg|Ter|Qua|Qui|Sex|S.b|Dom)\b", l, re.I))
        except Exception as e:
            return None, f"não consegui ler a grade ({e})"
        ok, lidas = conferir_horas(txt, [h for h in horas if h])
        if not lidas:
            return None, "o leitor de tela não achou horários na grade (confira a calibração da grade)"
        return ok, "grade mostra " + " ".join(lidas)

    def quadro_pela_grade(self, horas, descricao: str) -> tuple[int, int]:
        """Passos 3–10 do tutorial a partir do cadastro do funcionário: dois cliques na grade de horários
        abrem o quadro DELE; copia, coloca o horário novo, salva e volta. -> (quadro_antigo, quadro_novo)"""
        hf = self.atual["funcionario"]
        self.clicar("fu_aba_principal")
        self.espera(0.6)
        x1, y1 = self.xy("fu_grade_ini")
        x2, y2 = self.xy("fu_grade_fim")
        antes = set(candidatos(self.meu_pid, self.pid))
        self.foco(hf)
        self.log("    · dois cliques na grade de horários (abre o quadro do funcionário)")
        self._mouse.double_click(coords=((x1 + x2) // 2, (y1 + y2) // 2 + 10))
        hq = None
        fim = time.time() + 12
        while time.time() < fim and not hq:
            hq = procurar("quadro", self.meu_pid, self.pid, None, forte=True)
            if not hq:
                novas = [w for w in candidatos(self.meu_pid, self.pid)
                         if w not in antes and w != hf and classe(w) not in POPUPS and not eh_principal(w)]
                hq = novas[0] if novas else None
            if hq == hf:
                hq = None
            if not hq:
                self.espera(0.3)
        if not hq:
            self.print_tela("grade")
            raise ErroBot("Dei dois cliques na grade de horários, mas a tela do quadro não abriu.")
        self.espera(self.cfg.t("abrir_janela") + 1)
        if not (user32.IsWindow(hq) and user32.IsWindowVisible(hq)):
            hq = procurar("quadro", self.meu_pid, self.pid, None, forte=True)
            if not hq:
                self.print_tela("grade")
                raise ErroBot("A tela do quadro abriu e fechou sozinha depois dos dois cliques na grade.")
        self.log(f"  tela do quadro: '{titulo(hq)}'")
        self.atual["quadro"] = hq
        self.foco(hq)
        antigo = self.ler_int("qh_codigo")
        self.log(f"  quadro do funcionário aberto: {antigo}")
        novo = self.copiar_quadro_aberto(antigo, horas, descricao)
        self.log(f"  ✔ quadro novo dele: {novo} (cópia do {antigo} com {' '.join(h for h in horas if h)})")
        self.atual["funcionario"] = hf
        self.foco(hf)
        self.espera(1.0)
        return antigo, novo

    def preencher_aba_horarios(self, hf: int, periodo: tuple[str, str], antigo: int):
        """Passo 14 clicando em cada célula (o Tab do PcPonto sai da grade): Data inicial, Data final e
        Código na linha do período (ou na linha nova). Confere lendo a tela antes de seguir."""
        l, t, r, b = ret(hf)
        esc = (b - t) / 566.0
        pal = ocr_palavras(l, t + int((b - t) * 0.12), r, t + int((b - t) * 0.6))
        cab = {k: [p for p in pal if re.fullmatch(rx, p[0], re.I)] for k, rx in
               (("ini", r"inicial"), ("fim", r"final"), ("cod", r"C.d[il1]go"))}
        if not all(cab.values()):
            self.print_tela("aba_horarios")
            self.fechar_descartando("funcionario", hf)
            raise ErroBot("Passo 14: não achei as colunas 'Data inicial / Data final / Código' na aba Horários. "
                          "Não salvei nada.")
        y_cab = min(p[2] for v in cab.values() for p in v)
        x_ini = min(cab["ini"], key=lambda p: p[2])[1]
        x_fim = min(cab["fim"], key=lambda p: p[2])[1] - int(20 * esc)
        x_cod = min(cab["cod"], key=lambda p: p[2])[1] - int(22 * esc)
        alt = int(17 * esc) or 17
        datas = sorted({p[2] for p in pal if re.fullmatch(r"\d{2}/\d{2}/\d{4}", p[0]) and p[2] > y_cab + 5})
        y_linha = None
        for p in pal:                                   # linha que já começa com a data inicial (incompleta)
            if p[0] == periodo[0] and p[2] > y_cab + 5:
                y_linha = p[2]
        if y_linha is None:
            y_linha = (max(datas) if datas else y_cab) + alt
        self.log(f"  aba Horários: colunas em x={x_ini},{x_fim},{x_cod}; linha y={y_linha}")
        for x, valor in ((x_ini, periodo[0]), (x_fim, periodo[1]), (x_cod, str(antigo))):
            self.foco(hf)
            self._mouse.click(coords=(x, y_linha))
            self.espera(0.4)
            self.teclas("{HOME}+{END}")
            self.digitar(valor)
            self.espera(0.3)
        self._mouse.click(coords=(x_ini, y_linha))      # sai da última célula (grava o Código)
        self.espera(0.8)
        self.avisos()
        self.conferir_aba_horarios(hf, periodo, antigo)

    @staticmethod
    def _aberta(h) -> bool:
        return bool(h) and bool(user32.IsWindow(h)) and bool(user32.IsWindowVisible(h))

    def _conferir_reabrindo(self, cod_func: int, nome: str, quadro_novo: int):
        """Reabre o cadastro do funcionário, lê o campo Horário e fecha sem mexer."""
        self.espera(1.0)
        self.avisos()
        self.abrir_funcionario(cod_func, nome)
        hf = self.atual["funcionario"]
        self.clicar("fu_aba_principal")
        v = self.ler_int("fu_horario")
        if self._aberta(hf):
            self.clicar("fu_sair")
            fim = time.time() + 5
            while time.time() < fim and self._aberta(hf):
                if not self._descartar_popup():
                    self.espera(0.3)
        self.atual.pop("funcionario", None)
        if v != quadro_novo:
            self.print_tela("nao_gravou")
            raise ErroBot(f"Reabri o funcionário e o Horário está {v}, não {quadro_novo}: o PcPonto não gravou.")
        self.log(f"  Passo 15 ✔ conferido reabrindo: Horário = {quadro_novo} gravado")

    def conferir_aba_horarios(self, hf: int, periodo: tuple[str, str], antigo: int):
        """Passo 14: confere na tela a linha digitada (data inicial, data final e código antigo)."""
        try:
            l, t, r, b = ret(hf)
            pal = ocr_palavras(l, t + (b - t) // 6, r, t + (b - t) // 2)
        except Exception as e:
            self.log(f"  ⚠ não consegui ler a aba Horários ({e}); seguindo")
            return
        texto = " ".join(p[0] for p in pal)
        if not texto.strip():
            self.log("  ⚠ a leitura da aba Horários veio vazia; seguindo")
            return
        faltam = [v for v in (periodo[0][:5], periodo[1][:5]) if v not in texto]
        if faltam or not re.search(rf"(?<!\d){antigo}(?!\d)", texto):
            self.print_tela("aba_horarios")
            self.fechar_descartando("funcionario", hf)
            raise ErroBot(f"Passo 14: a aba Horários não mostra {periodo[0]}–{periodo[1]} = {antigo} "
                          f"(li: '{texto[:120]}'). Não salvei nada.")

    def ler_quadro_atual(self) -> int | None:
        """Número do quadro atual do funcionário: lê o campo Horário; se não der, abre o quadro pela
        grade, lê o código e fecha sem mexer."""
        self.clicar("fu_aba_principal")
        v = self.ler_int("fu_horario")
        if v:
            return v
        hf = self.atual["funcionario"]
        x1, y1 = self.xy("fu_grade_ini")
        x2, y2 = self.xy("fu_grade_fim")
        self.foco(hf)
        self.log("    · dois cliques na grade só para ver o número do quadro atual")
        self._mouse.double_click(coords=((x1 + x2) // 2, (y1 + y2) // 2 + 10))
        hq, fim = None, time.time() + 12
        while time.time() < fim and not hq:
            hq = procurar("quadro", self.meu_pid, self.pid, None, forte=True)
            if not hq:
                self.espera(0.3)
        if not hq:
            return None
        self.atual["quadro"] = hq
        self.espera(self.cfg.t("abrir_janela") + 1)
        v = self.ler_int("qh_codigo")
        self.log(f"  quadro atual do funcionário: {v}")
        self.fechar_descartando("quadro", hq)
        self.atual["funcionario"] = hf
        self.foco(hf)
        self.espera(0.8)
        return v

    def _fechar_janelas_novas(self, antes: set, manter: set):
        """Fecha (Esc) qualquer janela que abriu sem querer, como o filtro avançado."""
        for w in candidatos(self.meu_pid, self.pid):
            if w in antes or w in manter or classe(w) in POPUPS or eh_principal(w):
                continue
            self.log(f"  (fechei uma janela que abriu sem querer: '{titulo(w)}')")
            self.foco(w)
            self.teclas("{ESC}")
            self.espera(0.6)
            if user32.IsWindow(w) and user32.IsWindowVisible(w):
                user32.PostMessageW(w, WM_CLOSE, 0, 0)
                self.espera(0.6)

    def fechar_lista(self, hd: int):
        """Fecha a lista 'Quadro de horários' sem escolher nada (Esc; se não der, o botão Sair)."""
        self.foco(hd)
        self.teclas("{ESC}")
        self.espera(0.8)
        if user32.IsWindow(hd) and user32.IsWindowVisible(hd):
            l, t, r, b = ret(hd)
            for txt, x, y, _, _, _ in ocr_palavras(l, t + int((b - t) * 0.8), r, b):
                if re.fullmatch(r"Sair", self._limpo(txt), re.I):
                    self._mouse.click(coords=(x, y))
                    break
            self.espera(0.8)
        self.atual.pop("quadro_busca", None)

    def escolher_quadro_na_lupa(self, cod: int):
        """Lupa do campo Horário > Procurar por 'Código do horário' > código > Filtrar > OK."""
        hf = self.atual["funcionario"]
        self.clicar("fu_aba_principal")
        antes = set(candidatos(self.meu_pid, self.pid))
        self.clicar("fu_horario_lupa")
        hd, fim = None, time.time() + 10
        while time.time() < fim and not hd:
            hd = procurar("quadro_busca", self.meu_pid, self.pid, None, forte=True)
            if not hd:
                novas = [w for w in candidatos(self.meu_pid, self.pid)
                         if w not in antes and w != hf and classe(w) not in POPUPS and not eh_principal(w)]
                hd = novas[0] if novas else None
            if not hd:
                self.espera(0.3)
        if not hd:
            self.print_tela("lupa")
            raise ErroBot("Cliquei na lupa do campo Horário, mas a lista 'Quadro de horários' não abriu.")
        self.atual["quadro_busca"] = hd
        self.espera(1.0)
        self.log(f"  lista aberta: '{titulo(hd)}'")
        self.clicar("qb_procurar_por")
        self.espera(0.5)
        self.teclas("{HOME}{ENTER}")
        self.espera(0.4)
        txt = self.ler("qb_procurar_por")
        if txt and not re.search(r"c.digo", txt, re.I):
            for _ in range(8):
                self.clicar("qb_procurar_por")
                self.teclas("{DOWN}{ENTER}")
                self.espera(0.3)
                txt = self.ler("qb_procurar_por")
                if re.search(r"c.digo", txt, re.I):
                    break
        self.log(f"  procurar por: '{txt or '?'}'")
        antes_txt = set(candidatos(self.meu_pid, self.pid))
        self.preencher("qb_texto", cod)       # sem 'Filtrar' (abre o filtro avançado): a lista vai até o código
        self.espera(1.5)
        self._fechar_janelas_novas(antes_txt, manter={hd, hf})
        alvo = None
        l, t, r, b = ret(hd)
        larg = r - l
        rx_cod = re.compile(rf"^\D?{cod}(?!\d)")
        cabecalho_y = None
        for tentativa in range(3):
            try:
                pal = ocr_palavras(l, t + 25, r, t + int((b - t) * 0.88), escala=3)
            except Exception as e:
                self.log(f"  (não consegui ler a lista: {e})")
                pal = []
            for p in pal:
                if re.fullmatch(r"C.digo|Descri..o", p[0], re.I):
                    cabecalho_y = p[2] if cabecalho_y is None else min(cabecalho_y, p[2])
            achados = [p for p in pal if rx_cod.match(p[0]) and p[1] < l + larg * 0.3]
            if achados:
                alvo = min(achados, key=lambda p: (p[2], p[1]))
                break
            if tentativa == 0:
                self.log(f"  (li na lista: {' '.join(p[0] for p in pal[:30])})")
            self.espera(1.0)
        if not alvo:
            # a pesquisa já deixa a linha do código marcada: OK escolhe ela (e o campo é conferido depois)
            self.log("  não li o número na lista; confirmando a linha marcada pela pesquisa (OK)")
            self.clicar("qb_ok")
            fim = time.time() + 5
            while time.time() < fim and user32.IsWindow(hd) and user32.IsWindowVisible(hd):
                self.espera(0.3)
            if not (user32.IsWindow(hd) and user32.IsWindowVisible(hd)):
                alvo = "ok"
        if alvo == "ok":
            pass
        elif not alvo:
            self.print_tela("lista_quadros")
            self.fechar_lista(hd)
            raise ErroBot(f"Não achei o código {cod} na lista de quadros. Não escolhi nada.")
        else:
            _, x, y, _, _, _ = alvo
            self.foco(hd)
            self.log(f"    · dois cliques no código {cod} da lista")
            self._mouse.double_click(coords=(x, y))
        fim = time.time() + 6
        while time.time() < fim and user32.IsWindow(hd) and user32.IsWindowVisible(hd):
            self.espera(0.3)
        if user32.IsWindow(hd) and user32.IsWindowVisible(hd):       # 2 cliques só selecionou: OK
            self.clicar("qb_ok")
            fim = time.time() + 5
            while time.time() < fim and user32.IsWindow(hd) and user32.IsWindowVisible(hd):
                self.espera(0.3)
        if user32.IsWindow(hd) and user32.IsWindowVisible(hd):
            self.fechar_lista(hd)
            raise ErroBot("A lista de quadros não fechou depois de escolher o código.")
        self.atual["funcionario"] = hf
        self.foco(hf)
        self.espera(1.5)
        self.avisos()
        agora = self.ler_int("fu_horario")
        if agora is not None and agora != cod:
            self.print_tela("horario_errado")
            self.fechar_descartando("funcionario", hf)
            raise ErroBot(f"Depois dos dois cliques o campo Horário ficou {agora}, não {cod}. Não salvei nada.")
        self.log(f"  ✔ quadro {cod} escolhido na lista (campo Horário = {agora if agora is not None else '?'})")

    def _edicao_abriu(self, antes, excluir, timeout=15) -> int | None:
        classes = self.cfg.data.get("classes")
        fim = time.time() + timeout
        while time.time() < fim:
            novas = [w for w in candidatos(self.meu_pid, self.pid)
                     if w not in antes and w not in excluir and classe(w) not in POPUPS and not eh_principal(w)]
            h = novas[0] if novas else None
            if not h:
                h = procurar("funcionario", self.meu_pid, self.pid, classes, forte=True)
                h = None if (h in excluir or (h and eh_principal(h))) else h
            if h:
                self.atual["funcionario"] = h
                if not titulo(h):
                    self.cfg.data.setdefault("classes", {})["funcionario"] = classe(h)
                    self.cfg.save()
                espera = float(self.cfg.data["tempos"].get("abrir_funcionario", 5))
                self.log(f"  esperando a tela do funcionário carregar ({espera:.0f}s)")
                self.espera(espera * float(self.cfg.data["tempos"].get("velocidade", 1)))
                self.foco(h)
                fim2 = time.time() + 10          # e espera os campos aparecerem preenchidos
                while time.time() < fim2 and not self.ler_int("fu_codigo"):
                    self.espera(0.5)
                return h
            self.espera(0.25)
        return None

    def ir_para_codigo(self, cod: int) -> int:
        """Abriu OUTRO funcionário: digita o código certo no campo Código, dá Enter e espera carregar."""
        hf = self.atual["funcionario"]
        antes = titulo(hf)
        self.log(f"  abriu outro funcionário ({antes or '?'}) – digitando o código {cod} no campo Código + Enter")
        self.foco(hf)
        self.preencher("fu_codigo", cod, "{ENTER}")
        espera = float(self.cfg.data["tempos"].get("abrir_funcionario", 5)) * float(
            self.cfg.data["tempos"].get("velocidade", 1))
        self.log(f"  esperando o cadastro do código {cod} carregar ({espera:.0f}s)")
        self.espera(espera)
        self.avisos(nao_salvar=True)
        if not (user32.IsWindow(hf) and user32.IsWindowVisible(hf)):
            h2 = procurar("funcionario", self.meu_pid, self.pid, self.cfg.data.get("classes"), forte=True)
            if not h2 or eh_principal(h2):
                raise ErroBot(f"Digitei o código {cod} + Enter e a tela do funcionário fechou. Não alterei nada.")
            hf = self.atual["funcionario"] = h2
        fim = time.time() + 10
        lido = self.ler_int("fu_codigo")
        while time.time() < fim and lido != cod:
            self.espera(0.5)
            lido = self.ler_int("fu_codigo")
        self.foco(hf)
        if lido is not None and lido != cod:
            self.fechar_descartando("funcionario", hf)
            raise ErroBot(f"Digitei o código {cod} + Enter, mas o campo Código ficou {lido}. Não alterei nada.")
        self.log(f"  ✔ cadastro do código {cod} carregado ({titulo(hf) or 'sem título'})")
        return hf

    def abrir_funcionario_principal(self, busca: str, cod: int = 0) -> int:
        """Como se faz à mão: pesquisa o funcionário na tela principal e dá dois cliques nele."""
        principal = self.achar("principal")
        self.atual["principal"] = principal
        emp_principal = (self.cfg.data["opcoes"].get("empresa_principal") or "").strip()
        outras = [e.strip() for e in (self.cfg.data["opcoes"].get("outras_empresas") or "").split(";") if e.strip()]
        if getattr(self, "empresa_atual", None) and emp_principal:      # volta para a empresa principal
            if self.clicar_empresa(principal, emp_principal):
                self.empresa_atual = None
        self.preencher("pr_pesquisar", busca, "{ENTER}")
        self.espera(1.5)
        self.avisos()
        pos = None
        try:
            pos = self.achar_nome_na_lista(principal, busca, plano_b=not outras or busca.isdigit())
        except Exception as e:
            self.log(f"  (não consegui ler a lista: {e})")
        if not pos and outras and not busca.isdigit():
            for outra in outras:
                self.log(f"  '{busca}' não está em {emp_principal or 'na empresa aberta'} – procurando em {outra}")
                if not self.clicar_empresa(principal, outra):
                    continue
                self.empresa_atual = outra
                self.preencher("pr_pesquisar", busca, "{ENTER}")
                self.espera(1.5)
                self.avisos()
                try:
                    pos = self.achar_nome_na_lista(principal, busca, plano_b=False)
                except Exception as e:
                    self.log(f"  (não consegui ler a lista: {e})")
                if pos:
                    break
            if not pos and getattr(self, "empresa_atual", None) and emp_principal:
                if self.clicar_empresa(principal, emp_principal):
                    self.empresa_atual = None
                self.preencher("pr_pesquisar", busca, "{ENTER}")
                self.espera(1.5)
            if not pos and not cod and not self.cfg.calibrado("pr_primeiro_func"):
                self.print_tela("lista")
                raise ErroBot(f"Não achei '{busca}' nem em {emp_principal} nem em {', '.join(outras)}. "
                              f"Não cliquei em nada.")
            if not pos:
                try:
                    pos = self.achar_nome_na_lista(principal, busca)  # 1º da lista e vai pelo código
                except Exception:
                    pos = None
        if pos:
            self.log(f"  achei '{busca.split()[0]}' na lista")
        elif self.cfg.calibrado("pr_primeiro_func"):
            pos = self.xy("pr_primeiro_func")
        elif cod:
            self.log(f"  não achei '{busca}' na lista – abro o 1º da lista e vou pelo código {cod}")
            self.preencher("pr_pesquisar", "", "{ENTER}")
            self.espera(1.5)
            lista = self._lista_principal(principal)
            if lista:
                l, t, r, b = ret(lista)
                pos = (l + 70, t + 10)
        if not pos:
            self.print_tela("lista")
            raise ErroBot(f"Pesquisei '{busca}', mas não achei o nome na lista da tela principal. Não cliquei em nada.")
        for tentativa in ("botão direito > Cadastro", "dois cliques", "Enter"):
            antes = set(candidatos(self.meu_pid, self.pid))
            self.foco(principal)
            x, y = pos
            if tentativa == "dois cliques":
                self.log("    · dois cliques no nome do funcionário")
                self._mouse.double_click(coords=(x, y))
            elif tentativa == "Enter":
                self._mouse.click(coords=(x, y))
                self.teclas("{ENTER}")
            else:
                self.log("    · botão direito no nome do funcionário")
                self._mouse.click(coords=(x, y))
                self.espera(0.3)
                self._mouse.click(button="right", coords=(x, y))
                self.espera(0.8)
                ok = False
                try:
                    ok = self.clicar_cadastro_no_menu(x, y)
                except Exception:
                    pass
                if not ok and self.cfg.calibrado("pr_item_cadastro"):
                    xi, yi = self.xy("pr_item_cadastro")
                    self._mouse.click(coords=(xi, yi))
                elif not ok:
                    self.teclas(self.cfg.k("pr_menu_cadastro"))
            h = self._edicao_abriu(antes, {principal})
            if h:
                self.log(f"  edição de '{busca}' aberta ({tentativa})")
                return h
            self.teclas("{ESC}")
            self.log(f"  {tentativa} não abriu a edição")
        self.print_tela("funcionario")
        raise ErroBot(f"Não consegui abrir a edição de '{busca}' (botão direito > Cadastro, dois cliques e "
                      f"Enter não abriram).")

    def abrir_funcionario(self, cod_func: int, nome: str = "") -> int:
        """Abre a tela de edição do funcionário (pela tela principal ou pelo menu)."""
        classes = self.cfg.data.get("classes")
        velha = procurar("funcionario", self.meu_pid, self.pid, classes, forte=True)
        if velha:
            self.fechar_descartando("funcionario", velha)
        if self.cfg.o("funcionario_modo") == "principal":
            busca = nome or str(cod_func)
            if not busca:
                raise ErroBot("Funcionário sem código e sem nome.")
            return self.abrir_funcionario_principal(busca, cod_func)
        hb = self.abrir("funcionario_busca")
        busca = str(cod_func) if cod_func else nome
        if not busca:
            raise ErroBot("Funcionário sem código e sem nome.")
        if eh_principal(hb):
            raise ErroBot("Segurança: a tela de funcionários foi confundida com a janela principal do PcPonto.")
        if bate(hb, "funcionario", classes) or not self.cfg.o("funcionario_duplo_clique"):
            if not cod_func:
                raise ErroBot(f"Para '{nome}' preciso do código: esta tela só abre pelo código.")
            self.atual["funcionario"] = hb
            self.preencher("fu_codigo", cod_func, self.cfg.k("carregar_codigo"))
            self.espera(0.8)
            self.avisos()
            return hb
        self.preencher("fb_codigo", busca, self.cfg.k("carregar_codigo"))
        self.espera(1.0)
        self.avisos()
        for tentativa in ("dois cliques", "Enter"):
            antes = set(candidatos(self.meu_pid, self.pid))
            if tentativa == "dois cliques":
                self.foco(hb)
                x, y = self.xy("fb_abrir")
                self._mouse.double_click(coords=(x, y))
            else:
                self.foco(hb)
                self.teclas("{ENTER}")
            fim = time.time() + 6
            while time.time() < fim:
                novas = [w for w in candidatos(self.meu_pid, self.pid)
                         if w not in antes and w != hb and classe(w) not in POPUPS]
                h = novas[0] if novas else None
                if not h:
                    h = procurar("funcionario", self.meu_pid, self.pid, classes, forte=True)
                    h = h if h != hb else None
                if h and eh_principal(h):
                    h = None
                if h:
                    self.atual["funcionario"] = h
                    if not titulo(h) and h != hb:
                        self.cfg.data.setdefault("classes", {})["funcionario"] = classe(h)
                        self.cfg.save()
                    self.log(f"  edição do funcionário {busca} aberta ({tentativa})")
                    self.espera(self.cfg.t("abrir_janela"))
                    self.foco(h)
                    return h
                self.espera(0.25)
            self.log(f"  {tentativa} não abriu a edição")
        self.print_tela("funcionario")
        raise ErroBot("Achei a lista de funcionários, mas a tela de edição não abriu. Em Calibração, "
                      "janela 'Funcionários – lista/pesquisa', calibre o ponto onde dar os dois cliques.")

    def trocar_quadro_funcionario(self, cod_func: int, quadro_novo: int,
                                  quadro_antigo: int | None,
                                  periodo_antigo: tuple[str, str] | None, nome: str = "") -> tuple[int, int]:
        """Passos 11-15. Retorna (quadro antigo, código do funcionário)."""
        self.abrir_funcionario(cod_func, nome)
        if nome:
            import unicodedata

            def norm(t):
                return "".join(ch for ch in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(ch) != "Mn")
            tit = titulo(self.atual["funcionario"])          # 'Cadastro de funcionários - Alteração (NOME)'
            mt = re.search(r"\(([^)]+)\)\s*$", tit)
            lido_nome = mt.group(1) if mt else self.ler("fu_nome")
            def bate_nome(lido_):
                return bool(lido_) and (norm(nome.split()[0]) in norm(lido_) or any(
                    self._parece(p, nome.split()[0]) for p in lido_.split()[:2]))

            if lido_nome and not bate_nome(lido_nome) and cod_func:
                self.ir_para_codigo(cod_func)
                tit = titulo(self.atual["funcionario"])
                mt = re.search(r"\(([^)]+)\)\s*$", tit)
                lido_nome = mt.group(1) if mt else self.ler("fu_nome")
                if lido_nome and not bate_nome(lido_nome):
                    self.fechar_descartando("funcionario", self.atual["funcionario"])
                    raise ErroBot(f"O código {cod_func} é '{lido_nome}', não '{nome}'. Não alterei nada. "
                                  f"Confira o código desse funcionário.")
            if lido_nome and not bate_nome(lido_nome):
                self.fechar_descartando("funcionario", self.atual["funcionario"])
                raise ErroBot(f"Abriu '{lido_nome}' em vez de '{nome}' e ele não tem código no robô para eu "
                              f"digitar. Não alterei nada. Coloque o código dele na tela Funcionários.")
            if lido_nome:
                self.log(f"  conferido: '{lido_nome}'")
        lido = self.ler_int("fu_codigo")
        if cod_func and lido is not None and lido != cod_func and self.cfg.o("funcionario_modo") == "principal":
            # mesmo nome em mais de um cadastro: tenta pesquisar pelo código
            self.ir_para_codigo(cod_func)
            lido = self.ler_int("fu_codigo")
        if cod_func and lido is not None and lido != cod_func:
            self.fechar_descartando("funcionario", self.atual["funcionario"])
            raise ErroBot(f"Funcionário {cod_func} não abriu (o campo mostra {lido}). Não alterei nada.")
        if not cod_func:
            if not lido:
                raise ErroBot(f"Abri a edição de '{nome}' mas não consegui ler o código dele.")
            if not (nome and self.ler("fu_nome")):
                raise ErroBot(f"Não consegui conferir o nome de '{nome}' na tela. Calibre o campo Nome "
                              f"(Cadastro de funcionários) para eu ter certeza de que é a pessoa certa.")
            self.log(f"  '{nome}' é o código {lido} no PcPonto")
            cod_func = lido
        hf = self.atual["funcionario"]
        if quadro_novo:                       # quadro já criado pelo robô: só escolher na lupa
            atual = None if quadro_antigo or not periodo_antigo else self.ler_quadro_atual()
        elif self.cfg.o("quadro_pelo_funcionario") and self.horas_esperadas:
            atual, quadro_novo = self.quadro_pela_grade(self.horas_quadro, self.descricao_quadro)
        else:
            raise ErroBot("Esse horário ainda não tem quadro de horário.")
        antigo = quadro_antigo if quadro_antigo else atual
        if not antigo and periodo_antigo:
            self.print_tela("quadro_atual")
            raise ErroBot("Não consegui descobrir o quadro atual do funcionário. Na tela Funcionários, "
                          "preencha 'Quadro antigo' dele e salve – ou use o mesmo dia em '1º dia do cartão' "
                          "e 'Novo a partir' para não precisar do quadro antigo.")
        ja_estava = bool(atual) and atual == quadro_novo
        if ja_estava and periodo_antigo and not quadro_antigo:
            self.fechar_descartando("funcionario", hf)
            raise ErroBot(f"O funcionário JÁ está no quadro {quadro_novo} (salvo antes). Para o passo 14 preciso "
                          f"do quadro antigo: na tela Funcionários preencha 'Quadro antigo' dele e salve.")
        if antigo and antigo == quadro_novo:
            antigo = quadro_antigo
        self.log("  Passo 11 ✔ cadastro do funcionário aberto e conferido")
        self.log(f"  quadro atual: {atual or '?'}  ->  novo: {quadro_novo}  (antigo para o passo 14: {antigo or '-'})")
        self.atual["funcionario"] = hf
        if quadro_novo and not periodo_antigo and not ja_estava:
            no_campo = self.ler_int("fu_horario")
            if no_campo == quadro_novo:           # verificação: já está certo, não precisa salvar de novo
                self.log(f"  ✔ verificado: o campo Horário JÁ está com o quadro {quadro_novo} – não mudo nada")
                self.fechar_descartando("funcionario", hf)
                return antigo, cod_func
        if ja_estava:
            self.log(f"  Passo 12 ✔ o campo Horário já estava com o quadro {quadro_novo}")
        elif self.cfg.data["opcoes"].get("horario_modo", "digitar") == "lupa":
            self.escolher_quadro_na_lupa(quadro_novo)               # passo 12
            self.log(f"  Passo 12 ✔ campo Horário trocado para o quadro {quadro_novo}")
        else:
            self.clicar("fu_aba_principal")                          # passo 12: digita o código + Enter
            for tentativa in range(2):
                self.preencher("fu_horario", quadro_novo, "{ENTER}")
                self.espera(1.5)
                self.avisos()
                if not self._aberta(hf):
                    break
                agora = self.ler_int("fu_horario")
                if agora == quadro_novo:
                    break
            else:
                self.print_tela("horario_errado")
                self.fechar_descartando("funcionario", hf)
                raise ErroBot(f"Digitei {quadro_novo} + Enter no campo Horário, mas ele ficou {agora}. Não salvei nada.")
            if not self._aberta(hf):
                self.log("  a tela do funcionário fechou sozinha depois do Enter – vou reabrir para conferir")
                self.atual.pop("funcionario", None)
                self._conferir_reabrindo(cod_func, nome, quadro_novo)
                return antigo, cod_func
            self.log(f"  Passo 12 ✔ campo Horário = {quadro_novo} (digitado + Enter)")
        if self.horas_esperadas and self.cfg.o("conferir_grade"):  # confere ANTES de salvar
            ok, info = self.conferir_grade(self.horas_esperadas)
            if ok:
                self.log(f"  ✔ grade conferida antes de salvar: {info}")
            elif ok is None:
                self.log(f"  ⚠ {info}")
            elif not self.cfg.data["opcoes"].get("grade_bloqueia", False):
                self.print_tela("grade")
                self.log(f"  ⚠ a leitura da grade não bateu ({info}); o campo Horário está certo, sigo")
            else:
                self.print_tela("grade")
                self.fechar_descartando("funcionario", hf)
                raise ErroBot(f"Depois de escolher o quadro {quadro_novo}, a grade não mostra "
                              f"{' '.join(self.horas_esperadas)} ({info}). Não salvei nada.")
        if periodo_antigo:                                          # passos 13-14
            self.clicar("fu_aba_horarios")
            self.espera(0.8)
            self.preencher_aba_horarios(hf, periodo_antigo, antigo)
            self.log(f"  Passo 13–14 ✔ aba Horários: {periodo_antigo[0]} a {periodo_antigo[1]} = quadro {antigo}")
        if periodo_antigo:
            self.clicar("fu_aba_principal")
        self.clicar("fu_salvar")                                     # passo 15
        espera = float(self.cfg.data["tempos"].get("salvar_funcionario", 5))
        self.log(f"  salvando… esperando {espera:.0f}s (o PcPonto trava um pouco)")
        self.espera(espera * float(self.cfg.data["tempos"].get("velocidade", 1)))
        self.avisos(esperar=1.0)
        if not self._aberta(hf):
            self.atual.pop("funcionario", None)
            if self.cfg.data["opcoes"].get("conferir_reabrindo", False):
                self._conferir_reabrindo(cod_func, nome, quadro_novo)
            else:
                self.log(f"  Passo 15 ✔ salvo (a tela fechou depois do Salvar) – Horário = {quadro_novo}")
            return antigo, cod_func
        depois = self.ler_int("fu_horario")
        if depois is not None and depois != quadro_novo:
            raise ErroBot(f"Salvei, mas o campo Horário mostra {depois} em vez de {quadro_novo}. Confira no PcPonto.")
        self.log(f"  Passo 15 ✔ cadastro salvo com o quadro {quadro_novo}")
        self.fechar("funcionario", "fu_sair")
        return antigo, cod_func

    def gerar_escala(self, cod_func: int, periodo: str):
        """Passo 16: Ponto -> Gerar escalas (somente este funcionário)."""
        self.abrir("gerar")
        self.log(f"  Passo 16: Gerar escala do funcionário {cod_func}, período {periodo}")
        self.clicar("ge_aba_func")
        self.preencher("ge_intervalo_de", cod_func, "{TAB}")
        self.preencher("ge_intervalo_ate", cod_func, "{TAB}")
        self.preencher("ge_periodo", periodo, "{TAB}")
        self.marcar("ge_sobrescrever", bool(self.cfg.o("sobrescrever_escala")))
        h = self.atual["gerar"]
        self.clicar("ge_salvar")
        fim = time.time() + self.cfg.t("timeout_gerar")
        self.espera(self.cfg.t("salvar"))
        while time.time() < fim:
            self.avisos()
            if not user32.IsWindow(h) or not user32.IsWindowVisible(h):
                self.atual.pop("gerar", None)
                self.log("  Passo 16 ✔ escala gerada")
                return
            if user32.IsWindowEnabled(h):
                break
            self.espera(0.5)
        self.avisos(esperar=1.0)
        self.fechar("gerar", "ge_sair")
        self.log("  Passo 16 ✔ escala gerada")

    def manutencao(self, cod_func: int, periodo: str, dias_apagar: int,
                   ajustes: list[tuple[int, int, str]], nome: str = "", inicio: str = ""):
        """Passos 17–18: Manutenção do cartão > apaga o horário por dia dos dias que ficam no horário antigo.
        Acha tudo lendo a tela (Código, coluna Horário, linha de cada data) e confere antes de salvar."""
        from datetime import datetime as _dt, timedelta as _td
        h = self.abrir("manutencao")
        self.log(f"  Passo 17: Manutenção do cartão do funcionário {cod_func}")
        pal = self._ler_tela(h)
        l, t, r, b = ret(h)
        rot = [p for p in pal if re.fullmatch(r"C.d[il1]go:?", p[0], re.I) and p[2] < t + (b - t) * 0.2]
        if not rot:
            raise ErroBot("Passo 17: não achei o campo Código na Manutenção do cartão. Não mexi em nada.")
        _, x, y, w, _, _ = min(rot, key=lambda p: (p[2], p[1]))
        self._ponto_auto("mc_codigo", h, x + w // 2 + 55, y)
        self.preencher("mc_codigo", cod_func, self.cfg.k("carregar_codigo"))
        self.espera(2.5)
        self.avisos()
        pal = self._ler_tela(h)
        if nome:
            topo = [p[0] for p in pal if p[2] < t + (b - t) * 0.25 and p[1] < l + (r - l) * 0.3]
            if not any(self._parece(p, nome.split()[0]) for p in topo):
                self.fechar_descartando("manutencao", h)
                raise ErroBot(f"Passo 17: a Manutenção não mostra '{nome}' (li: {' '.join(topo)[:80]}). Não mexi em nada.")
        if dias_apagar > 0:
            cab = [p for p in pal if p[0] in ("Horário", "Horario")]
            if not cab:
                raise ErroBot("Passo 17: não achei a coluna 'Horário' na Manutenção. Não mexi em nada.")
            x_h = min(cab, key=lambda p: p[2])[1]
            d0 = _dt.strptime(inicio, "%d/%m/%Y")
            datas = [(d0 + _td(days=i)).strftime("%d/%m") for i in range(dias_apagar)]
            ys = {p[0][:5]: p[2] for p in pal if re.fullmatch(r"\d{2}/\d{2}", p[0][:5]) and p[1] < x_h}
            if datas[0] not in ys:
                raise ErroBot(f"Passo 17: não achei a linha do dia {datas[0]} na Manutenção. Não mexi em nada.")
            self.foco(h)
            self._mouse.click(coords=(x_h, ys[datas[0]]))
            self.espera(0.4)
            seq = self.cfg.k("mc_apagar_e_descer")
            for _ in datas:
                self.teclas(seq)
            self.espera(0.8)
            # confere: nenhum código na coluna Horário nesses dias
            pal = self._ler_tela(h)
            ys = {p[0][:5]: p[2] for p in pal if re.fullmatch(r"\d{2}/\d{2}", p[0][:5]) and p[1] < x_h}
            sobrou = [dt for dt in datas if dt in ys and any(
                abs(p[2] - ys[dt]) < 7 and abs(p[1] - x_h) < 30 and re.search(r"\d", p[0]) for p in pal)]
            if sobrou:
                self.print_tela("manutencao")
                self.fechar_descartando("manutencao", h)
                raise ErroBot(f"Passo 17: ainda há horário nos dias {', '.join(sobrou)}. Não salvei.")
            self.log(f"  Passo 17 ✔ horário por dia apagado de {datas[0]} a {datas[-1]}")
        for idx, cod, dtxt in ajustes:
            self.clicar("mc_linha1_horario")
            self.teclas(self.cfg.k("mc_inicio_grade"))
            self.clicar("mc_linha1_horario")
            if idx:
                self.teclas("{DOWN}" * idx)
            self.digitar(str(cod))
            self.teclas("{TAB}")
            self.log(f"  Passo 19: {dtxt} = horário {cod}")
        sv = [p for p in pal if re.fullmatch(r"Salvar", self._limpo(p[0]), re.I) and p[2] < t + (b - t) * 0.35]
        if sv:
            _, x, y, _, _, _ = min(sv, key=lambda p: p[2])
            self._ponto_auto("mc_salvar", h, x, y)
        sr = [p for p in pal if re.fullmatch(r"Sair", self._limpo(p[0]), re.I) and p[2] < t + (b - t) * 0.35]
        if sr:
            _, x, y, _, _, _ = min(sr, key=lambda p: p[2])
            self._ponto_auto("mc_sair", h, x, y)
        self.clicar("mc_salvar")
        espera = float(self.cfg.data["tempos"].get("salvar_funcionario", 5))
        self.espera(espera * float(self.cfg.data["tempos"].get("velocidade", 1)))
        self.avisos(esperar=1.0)
        self.log("  Passo 18 ✔ manutenção salva")
        self.fechar("manutencao", "mc_sair")


# ====================================================================== Simulação
class DriverSimulado:
    """Mesmo roteiro, sem tocar no PcPonto. Serve para conferir o plano antes de rodar."""

    def __init__(self, cfg, log, controle):
        self.cfg, self.log, self.ctl = cfg, log, controle
        self._n = {"hd": 900, "es": 900, "qh": 900}

    def _p(self, s=0.15):
        fim = time.time() + s
        while time.time() < fim:
            self.ctl.checkpoint()
            time.sleep(0.03)

    def conectar(self):
        self.log("[simulação] PcPonto fictício conectado")

    def criar_horario_dia(self, e1, s1, e2, s2):
        self._p()
        self._n["hd"] += 1
        self.log(f"  [sim] Cadastros > Horários por dia > Novo: {e1} {s1} {e2} {s2} > lâmpada > Salvar")
        return self._n["hd"]

    def criar_escala(self, codigos_dia):
        self._p()
        self._n["es"] += 1
        self.log(f"  [sim] Cadastros > Escalas > Novo > Inserir semana > {codigos_dia} > Salvar")
        return self._n["es"]

    horas_esperadas: list = []
    horas_quadro: tuple = ()
    descricao_quadro = ""

    def criar_quadro_fixo(self, base, horas, descricao):
        self._p()
        self._n["qh"] += 1
        self.log(f"  [sim] Quadro {base} > copiar > Fixa Seg = {' '.join(h for h in horas if h)} > "
                 f"Copiar horários Seg→Sáb > Salvar")
        return self._n["qh"]

    def criar_quadro(self, base, cod_escala, descricao):
        self._p()
        self._n["qh"] += 1
        self.log(f"  [sim] Quadro {base} > copiar > limpa Fixa > Variável: escala {cod_escala} > Salvar")
        return self._n["qh"]

    def trocar_quadro_funcionario(self, cod_func, quadro_novo, quadro_antigo, periodo_antigo, nome=""):
        self._p()
        if not quadro_novo:
            self._n["qh"] += 1
            quadro_novo = self._n["qh"]
            self.log(f"  [sim] 2 cliques na grade > copia o quadro dele > horário novo > Salvar = {quadro_novo}")
        self.log(f"  [sim] lupa do Horário > Código do horário = {quadro_novo} > Filtrar > OK > Salvar (5s)")
        antigo = quadro_antigo or 1
        if not cod_func:
            self._n["func"] = self._n.get("func", 100) + 1
            self.log(f"  [sim] pesquisa '{nome}' na lista > 2 cliques > código {self._n['func']}")
            cod_func = self._n["func"]
        extra = f" + aba Horários {periodo_antigo[0]}–{periodo_antigo[1]} = quadro {antigo}" if periodo_antigo else ""
        self.log(f"  [sim] Funcionário {cod_func}: quadro {antigo} -> {quadro_novo}{extra} > Salvar")
        return antigo, cod_func

    def gerar_escala(self, cod_func, periodo):
        self._p()
        self.log(f"  [sim] Ponto > Gerar escalas: func {cod_func}..{cod_func}, período {periodo} > Salvar")

    def manutencao(self, cod_func, periodo, dias_apagar, ajustes, nome="", inicio=""):
        self._p()
        aj = ", ".join(f"{d}={c}" for _, c, d in ajustes)
        self.log(f"  [sim] Manutenção {cod_func}: apaga horário dos {dias_apagar} primeiro(s) dia(s)"
                 f"{(' | ajustes: ' + aj) if aj else ''} > Salvar")

    def print_tela(self, nome):
        return None

    def fechar_tudo(self):
        pass
