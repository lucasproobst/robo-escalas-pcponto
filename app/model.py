"""Modelo de dados do PcPonto Bot: planos de horário, funcionários e cálculo das etapas."""
from __future__ import annotations

import base64
import hashlib
import hmac
import itertools
import json
import os
import secrets
import re
import uuid
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

DIAS = ["Dom", "Seg", "Ter", "Qua", "Qui", "Sex", "Sáb"]


def data_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    p = Path(base) / "PcPontoBot"
    p.mkdir(parents=True, exist_ok=True)
    (p / "logs").mkdir(exist_ok=True)
    return p


# ---------------------------------------------------------------- utilidades
_HORA = re.compile(r"^\s*(\d{1,2})[:hH.]?(\d{2})\s*$")


def norm_hora(txt: str) -> str:
    """'7:00', '0700', '07h00' -> '07:00'. Vazio -> ''."""
    txt = (txt or "").strip()
    if not txt:
        return ""
    m = _HORA.match(txt)
    if not m:
        raise ValueError(f"Hora inválida: '{txt}' (use HH:MM)")
    h, mi = int(m.group(1)), int(m.group(2))
    if h > 23 or mi > 59:
        raise ValueError(f"Hora inválida: '{txt}'")
    return f"{h:02d}:{mi:02d}"


def minutos(h: str) -> int:
    hh, mm = h.split(":")
    return int(hh) * 60 + int(mm)


def fmt_min(m: int) -> str:
    sinal = "-" if m < 0 else ""
    m = abs(m)
    return f"{sinal}{m // 60:02d}:{m % 60:02d}"


def parse_data(txt: str) -> date:
    txt = (txt or "").strip()
    for f in ("%d/%m/%Y", "%d/%m/%y", "%d%m%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(txt, f).date()
        except ValueError:
            pass
    raise ValueError(f"Data inválida: '{txt}' (use dd/mm/aaaa)")


def fmt_data(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def parse_codigos(txt: str) -> list[int]:
    """'1, 2, 5-8; 10' -> [1, 2, 5, 6, 7, 8, 10] (sem repetir, na ordem)."""
    out: list[int] = []
    for parte in re.split(r"[,;\s]+", (txt or "").strip()):
        if not parte:
            continue
        if "-" in parte:
            a, b = parte.split("-", 1)
            a, b = int(a), int(b)
            if b < a:
                a, b = b, a
            if b - a > 5000:
                raise ValueError(f"Intervalo grande demais: {parte}")
            rng = range(a, b + 1)
        else:
            rng = [int(parte)]
        for c in rng:
            if c not in out:
                out.append(c)
    return out


def parse_ajustes(txt: str) -> list[tuple[date | str, int]]:
    """'24/12=2; 25/12=2; 21/12/2026=3' -> lista (data_texto, codigo).
    A data sem ano é resolvida depois com o ano do cartão."""
    res = []
    for parte in re.split(r"[;\n]+", (txt or "").strip()):
        parte = parte.strip()
        if not parte:
            continue
        if "=" not in parte:
            raise ValueError(f"Ajuste inválido '{parte}' (use dd/mm=código)")
        d, c = parte.split("=", 1)
        res.append((d.strip(), int(c.strip())))
    return res


# ---------------------------------------------------------------- entidades
@dataclass
class Plano:
    """Um horário novo (ex.: 07:00-12:00 / 13:00-16:24) + escala + quadro."""
    nome: str = ""
    e1: str = "07:00"
    s1: str = "12:00"
    e2: str = "13:00"
    s2: str = "16:24"
    dsr_dias: list[int] = field(default_factory=list)  # 0=Dom ... 6=Sáb (só para criar escala)
    cod_dsr: int = 2              # código do "horário por dia" que significa DSR
    quadro_base: int = 1          # quadro vigente que será copiado (passo 4)
    # Códigos já existentes/criados no PcPonto (vazios = o bot cria)
    cod_horario_dia: int | None = None
    cod_escala: int | None = None
    cod_quadro: int | None = None
    funcionarios_txt: str = ""   # quem usa este horário (só para referência)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])

    def normalizar(self) -> None:
        self.e1, self.s1 = norm_hora(self.e1), norm_hora(self.s1)
        self.e2, self.s2 = norm_hora(self.e2), norm_hora(self.s2)
        if not self.e1 or not self.s1:
            raise ValueError("Informe ao menos a 1ª entrada e a 1ª saída.")
        if bool(self.e2) != bool(self.s2):
            raise ValueError("Preencha a 2ª entrada e a 2ª saída juntas (ou deixe as duas vazias).")
        if not (0 <= len(self.dsr_dias) <= 6):
            raise ValueError("Escolha de 0 a 6 dias de DSR.")
        if not self.nome.strip():
            self.nome = self.descricao_padrao()

    # ---- cálculos
    def minutos_dia(self) -> int:
        tot = (minutos(self.s1) - minutos(self.e1)) % (24 * 60)
        if self.e2 and self.s2:
            tot += (minutos(self.s2) - minutos(self.e2)) % (24 * 60)
        return tot

    def dias_trabalhados(self) -> int:
        return 7 - len(self.dsr_dias)

    def minutos_semana(self) -> int:
        dias = self.dias_trabalhados() if self.dsr_dias else 5
        return self.minutos_dia() * dias

    def faixa(self) -> str:
        t = f"{self.e1}-{self.s1}"
        if self.e2:
            t += f", {self.e2}-{self.s2}"
        return t

    def descricao_padrao(self) -> str:
        if not self.dsr_dias:
            return f"{self.faixa()} ({fmt_min(self.minutos_dia())})"
        trab = [DIAS[i] for i in range(7) if i not in self.dsr_dias]
        dias = f"{trab[0]} a {trab[-1]}" if trab else "Sem dias"
        return f"{dias}: {self.faixa()} ({fmt_min(self.minutos_dia())})"

    def dsr_texto(self) -> str:
        return ", ".join(DIAS[i] for i in sorted(self.dsr_dias)) or "—"

    def codigos_escala(self, cod_horario: int) -> list[int]:
        """Código do 'horário por dia' para cada linha da escala (Dom..Sáb)."""
        return [self.cod_dsr if i in self.dsr_dias else cod_horario for i in range(7)]


@dataclass
class Funcionario:
    codigo: int = 0
    nome: str = ""
    plano_id: str = ""
    quadro_antigo: int | None = None   # vazio = o bot lê no cadastro
    inicio_cartao: str = ""            # dd/mm/aaaa (1º dia do cartão)
    inicio_vigencia: str = ""          # dd/mm/aaaa (1º dia do horário novo)
    ajustes: str = ""                  # opcional: '24/12=2; 21/12=3'  (passo 19)
    status: str = "pendente"           # pendente | ok | erro | parcial
    etapa_ok: list[str] = field(default_factory=list)
    msg: str = ""

    def datas(self) -> tuple[date, date]:
        ini = parse_data(self.inicio_cartao)
        vig = parse_data(self.inicio_vigencia) if self.inicio_vigencia.strip() else ini
        if vig < ini:
            raise ValueError("O início do horário novo não pode ser antes do início do cartão.")
        return ini, vig

    def dias_antigos(self) -> int:
        """Quantos dias do cartão continuam no horário antigo (passos 14 e 17)."""
        ini, vig = self.datas()
        return (vig - ini).days

    def periodo_antigo(self) -> tuple[str, str] | None:
        ini, vig = self.datas()
        if vig <= ini:
            return None
        return fmt_data(ini), fmt_data(vig - timedelta(days=1))

    def ajustes_resolvidos(self) -> list[tuple[int, int, str]]:
        """-> [(indice_da_linha_no_cartao, codigo, data_txt)]"""
        ini, _ = self.datas()
        out = []
        for dtxt, cod in parse_ajustes(self.ajustes):
            partes = dtxt.split("/")
            if len(partes) == 2:
                d = date(ini.year, int(partes[1]), int(partes[0]))
                if d < ini:
                    d = date(ini.year + 1, d.month, d.day)
            else:
                d = parse_data(dtxt)
            idx = (d - ini).days
            if idx < 0 or idx > 45:
                raise ValueError(f"Ajuste {dtxt} fora do cartão que começa em {fmt_data(ini)}")
            out.append((idx, cod, fmt_data(d)))
        return out


@dataclass
class Job:
    periodo: str = ""                  # MM/AAAA usado em Gerar escala / Manutenção
    planos: list[Plano] = field(default_factory=list)
    funcionarios: list[Funcionario] = field(default_factory=list)

    def __post_init__(self):
        if not self.periodo:
            hoje = date.today()
            self.periodo = f"{hoje.month:02d}/{hoje.year}"

    def plano(self, pid: str) -> Plano | None:
        return next((p for p in self.planos if p.id == pid), None)

    # ---- persistência
    def to_dict(self) -> dict:
        return {"periodo": self.periodo,
                "planos": [asdict(p) for p in self.planos],
                "funcionarios": [asdict(f) for f in self.funcionarios]}

    @classmethod
    def from_dict(cls, d: dict) -> "Job":
        pk = Plano.__dataclass_fields__.keys()
        fk = Funcionario.__dataclass_fields__.keys()
        return cls(periodo=d.get("periodo", ""),
                   planos=[Plano(**{k: v for k, v in p.items() if k in pk}) for p in d.get("planos", [])],
                   funcionarios=[Funcionario(**{k: v for k, v in f.items() if k in fk})
                                 for f in d.get("funcionarios", [])])

    def save(self, path: Path | None = None) -> Path:
        path = path or data_dir() / "trabalho.json"
        tmp = Path(str(path) + ".tmp")
        tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
        return path

    @classmethod
    def load(cls, path: Path | None = None) -> "Job":
        path = path or data_dir() / "trabalho.json"
        if path.exists():
            try:
                return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))
            except Exception:
                pass
        return cls()

    def validar(self, etapas: set | None = None) -> list[str]:
        erros = []
        com_func = etapas is None or bool(etapas & {"funcionario", "gerar", "manutencao"})
        if com_func and not re.match(r"^\d{2}/\d{4}$", self.periodo.strip()):
            erros.append("Período deve estar no formato MM/AAAA (ex.: 12/2026).")
        for p in self.planos:
            try:
                p.normalizar()
            except ValueError as e:
                erros.append(f"Horário '{p.nome}': {e}")
        for f in (self.funcionarios if com_func else []):
            if not f.codigo and not f.nome.strip():
                erros.append("Há um funcionário sem código e sem nome.")
            if not self.plano(f.plano_id):
                continue                            # sem horário: o robô pula (não é erro)
            try:
                f.datas()
                f.ajustes_resolvidos()
            except ValueError as e:
                erros.append(f"Funcionário {f.codigo}: {e}")
        return erros


# ---------------------------------------------------------------- lista de funcionários do PcPonto
def _sem_acento(t: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", (t or "").lower()) if unicodedata.category(c) != "Mn")


def ler_lista_pcponto(texto: str) -> list[tuple[int, str, str]]:
    """Relatório 'Código  Nome ... Horário' do PcPonto -> [(codigo, nome, resto_da_linha)]."""
    out = []
    for linha in (texto or "").splitlines():
        mm = re.match(r"^\s*(\d+)\s+(.+?)(?:\s{2,}(.*))?$", linha.rstrip())
        if mm and not linha.strip().startswith("-"):
            out.append((int(mm.group(1)), mm.group(2).strip(), (mm.group(3) or "").strip()))
    return out


def _fonetico(t: str) -> str:
    t = _sem_acento(t)
    for a, b in (("z", "s"), ("y", "i"), ("ph", "f"), ("ss", "s"), ("ll", "l")):
        t = t.replace(a, b)
    return t


def candidatos_por_nome(apelido: str, lista: list[tuple[int, str, str]]) -> list[tuple[int, str, str]]:
    """Quem na lista pode ser 'apelido'. Primeiro nome igual; senão parecido (z/s, y/i,
    letras trocadas); nome completo também funciona."""
    import difflib
    alvo = _sem_acento(apelido).split()
    if not alvo:
        return []
    if len(alvo) > 1:
        return [x for x in lista if _sem_acento(apelido) in _sem_acento(x[1])]
    primeiro = [(x, _sem_acento(x[1]).split()) for x in lista]
    primeiro = [(x, p) for x, p in primeiro if p]
    exatos = [x for x, p in primeiro if p[0] == alvo[0]]
    if exatos:
        return exatos
    fon = [x for x, p in primeiro if _fonetico(p[0]) == _fonetico(alvo[0])]
    if fon:
        return fon
    perto = [x for x, p in primeiro
             if difflib.SequenceMatcher(None, _fonetico(alvo[0]), _fonetico(p[0])).ratio() >= 0.85]
    if perto:
        return perto
    return [x for x, p in primeiro if _fonetico(alvo[0]) in [_fonetico(w) for w in p[1:]]]   # pelo 2º nome


def palpite(cands: list[tuple[int, str, str]], plano: "Plano | None") -> int:
    """Índice do candidato mais provável: horário atual mais perto do novo; empate = cadastro mais novo."""
    def nota(x):
        cod, _, resto = x
        hs = re.findall(r"(\d{2}):(\d{2})", resto)
        dif = 999
        if hs and plano and plano.e1:
            dif = abs(int(hs[0][0]) * 60 + int(hs[0][1]) - minutos(plano.e1))
        return (dif, -cod)
    return min(range(len(cands)), key=lambda i: nota(cands[i])) if cands else -1


# ------------------------------------------------------------------ memória do robô
class Memoria:
    """O que o robô já fez no PcPonto, guardado em memoria.json. Não é apagado por 'Zerar códigos',
    importações ou reinstalação: horários e quadros já criados nunca são recadastrados e funcionários
    já alterados para o mesmo quadro não são abertos de novo (só com 'Verificar horários' ligado)."""

    def __init__(self, path: Path | None = None):
        self.path = path or data_dir() / "memoria.json"
        self.d = {"horarios": {}, "quadros": {}, "funcionarios": {}, "lista": []}
        try:
            lido = json.loads(self.path.read_text(encoding="utf-8"))
            for k in ("horarios", "quadros", "funcionarios"):
                self.d[k].update(lido.get(k, {}))
            self.d["lista"] = lido.get("lista", [])
        except Exception:
            pass

    def save(self):
        tmp = self.path.with_name(f"memoria.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(self.d, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    @staticmethod
    def _faixa(p) -> str:
        t = f"{p.e1}-{p.s1}" + (f",{p.e2}-{p.s2}" if p.e2 else "")
        return t + (f"|dsr={sorted(p.dsr_dias)}" if p.dsr_dias else "")

    @staticmethod
    def _chaves(f) -> list[str]:
        ch = [f"c{f.codigo}"] if f.codigo else []
        if f.nome.strip():
            ch.append("n" + _fonetico(" ".join(f.nome.split())))
        return ch

    def horario(self, p) -> int | None:
        return self.d["horarios"].get(self._faixa(p))

    def quadro(self, p) -> int | None:
        return self.d["quadros"].get(self._faixa(p))

    def lembrar_horario(self, p, cod):
        if cod and self.d["horarios"].get(self._faixa(p)) != cod:
            self.d["horarios"][self._faixa(p)] = int(cod)
            self.save()

    def lembrar_quadro(self, p, cod):
        if cod and self.d["quadros"].get(self._faixa(p)) != cod:
            self.d["quadros"][self._faixa(p)] = int(cod)
            self.save()

    def funcionario(self, f) -> dict | None:
        for c in self._chaves(f):
            if c in self.d["funcionarios"]:
                return self.d["funcionarios"][c]
        return None

    def lembrar_funcionario(self, f, quadro, p):
        reg = {"codigo": f.codigo, "nome": f.nome, "quadro": quadro, "horario": p.faixa(),
               "quando": datetime.now().strftime("%d/%m/%Y %H:%M")}
        for c in self._chaves(f):
            self.d["funcionarios"][c] = reg
        self.save()

    def semear(self, job) -> None:
        """Primeira vez: guarda o que o robô já tinha feito antes de existir a memória."""
        for p in job.planos:
            if p.cod_horario_dia and not self.horario(p):
                self.d["horarios"][self._faixa(p)] = int(p.cod_horario_dia)
            if p.cod_quadro and not self.quadro(p):
                self.d["quadros"][self._faixa(p)] = int(p.cod_quadro)
        for f in job.funcionarios:
            p = job.plano(f.plano_id)
            if f.status == "ok" and p and p.cod_quadro and not self.funcionario(f):
                for c in self._chaves(f):
                    self.d["funcionarios"][c] = {"codigo": f.codigo, "nome": f.nome, "quadro": p.cod_quadro,
                                                 "horario": p.faixa(), "quando": "antes da memória"}
        self.save()

    def esquecer(self):
        lista = self.d.get("lista", [])          # a lista de funcionários do PcPonto continua
        self.d = {"horarios": {}, "quadros": {}, "funcionarios": {}, "lista": lista}
        self.save()

    def guardar_lista(self, lista) -> None:
        """Lista oficial de funcionários do PcPonto: [(código, nome completo), ...]."""
        self.d["lista"] = [[int(c), str(n)] for c, n, *_ in lista]
        self.save()

    def lista(self) -> list[tuple[int, str, str]]:
        return [(int(c), n, "") for c, n in self.d.get("lista", [])]

    def resumo(self) -> str:
        nf = len({(r.get("codigo"), r.get("nome")) for r in self.d["funcionarios"].values()})
        return f"{len(self.d['horarios'])} horário(s), {len(self.d['quadros'])} quadro(s), {nf} funcionário(s)"


def corrigir_codigos(job, lista) -> tuple[list[str], list[str]]:
    """Acerta código e nome completo de cada funcionário do robô pela lista oficial do PcPonto.
    Código que está na lista manda (só completa o nome); sem código, ou com código que não existe
    na lista, procura pelo nome e só usa se houver UM candidato. Retorna (alterados, dúvidas)."""
    por_cod = {c: n for c, n, *_ in lista}
    feitos, duvidas = [], []
    for f in job.funcionarios:
        antes = (f.codigo, f.nome)
        if f.codigo and f.codigo in por_cod:
            cands = candidatos_por_nome(f.nome, lista) if f.nome.strip() else []
            if not f.nome.strip() or any(c == f.codigo for c, *_ in cands) or not cands:
                f.nome = por_cod[f.codigo]
            else:                                   # código de outra pessoa: o nome decide, se for único
                if len(cands) == 1:
                    f.codigo, f.nome = cands[0][0], cands[0][1]
                else:
                    duvidas.append(f"{f.nome} (código {f.codigo} é de {por_cod[f.codigo]})")
        elif f.nome.strip():
            cands = candidatos_por_nome(f.nome, lista)
            if len(cands) == 1:
                f.codigo, f.nome = cands[0][0], cands[0][1]
            elif cands:
                duvidas.append(f"{f.nome}: " + " / ".join(f"{c} {n}" for c, n, *_ in cands))
            else:
                duvidas.append(f"{f.nome}: não está na lista do PcPonto")
        if (f.codigo, f.nome) != antes:
            if antes[0] and antes[0] != f.codigo:
                f.status, f.msg, f.etapa_ok = "pendente", "", []
            feitos.append(f"{f.codigo} – {f.nome}")
    return feitos, duvidas


# ------------------------------------------------------------------ pacotes de alterações
# Alterações enviadas pela atualização automática. Os dados vão CIFRADOS: só abrem num
# computador cujo robô já tem os horários da empresa (a chave sai de pares desses horários),
# então nomes e horários dos funcionários não ficam legíveis no GitHub.

def _fluxo(chave: bytes, n: int) -> bytes:
    out = b""
    i = 0
    while len(out) < n:
        out += hashlib.sha256(chave + i.to_bytes(8, "big")).digest()
        i += 1
    return out[:n]


def _chave_par(a: str, b: str) -> bytes:
    x, y = sorted((a.strip(), b.strip()))
    return hashlib.sha256(f"pcponto-bot|{x}|{y}".encode()).digest()


def selar(dados: dict, faixas: list[str]) -> dict:
    k = secrets.token_bytes(32)
    bruto = json.dumps(dados, ensure_ascii=False).encode()
    cif = bytes(a ^ b for a, b in zip(bruto, _fluxo(k, len(bruto))))
    portas = []
    for a, b in itertools.combinations(sorted(set(faixas)), 2):
        p = _chave_par(a, b)
        portas.append([hashlib.sha256(p + b"chk").hexdigest()[:12],
                       bytes(x ^ y for x, y in zip(k, p)).hex()])
    return {"portas": portas, "dados": base64.b64encode(cif).decode(),
            "tag": hmac.new(k, cif, hashlib.sha256).hexdigest()}


def abrir_pacote(pac: dict, faixas: list[str]) -> dict | None:
    portas = {c: w for c, w in pac.get("portas", [])}
    cif = base64.b64decode(pac["dados"])
    for a, b in itertools.combinations(sorted(set(faixas)), 2):
        p = _chave_par(a, b)
        w = portas.get(hashlib.sha256(p + b"chk").hexdigest()[:12])
        if not w:
            continue
        k = bytes(x ^ y for x, y in zip(bytes.fromhex(w), p))
        if hmac.compare_digest(hmac.new(k, cif, hashlib.sha256).hexdigest(), pac["tag"]):
            return json.loads(bytes(x ^ y for x, y in zip(cif, _fluxo(k, len(cif)))).decode())
    return None


# PACOTES-INICIO
PACOTES: list[dict] = []
# PACOTES-FIM
