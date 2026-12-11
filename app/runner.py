"""Orquestra o tutorial inteiro para todos os horários e funcionários cadastrados no robô."""
from __future__ import annotations

import traceback

from driver import ErroBot, Parado
from model import Job, fmt_min

ETAPAS = {
    "horario_dia": "Passo 1: cadastrar os horários por dia",
    "quadro":      "Passos 3–10: criar o quadro de horário (grade Seg–Sáb com o horário novo)",
    "funcionario": "Funcionários: trocar o código no campo Horário e Salvar",
    "gerar":       "Passo 16: gerar escala",
    "manutencao":  "Passos 17–19: limpar dias antigos e ajustes de DSR na manutenção",
}
ETAPAS_PADRAO = {"horario_dia", "quadro", "funcionario"}
FUNC = {"funcionario", "gerar", "manutencao"}


class Runner:
    def __init__(self, job: Job, cfg, driver, controle, log, etapas: set[str],
                 confirmar=None, progresso=None, salvar=None):
        self.job, self.cfg, self.d, self.ctl, self.log = job, cfg, driver, controle, log
        self.etapas = etapas
        self.confirmar = confirmar            # função(texto) -> bloqueia até o usuário liberar
        self.progresso = progresso or (lambda feito, total, texto: None)
        self.salvar = salvar or (lambda: None)
        self.erros = 0

    def passo(self, texto: str):
        self.log(f"▶ {texto}")
        if self.confirmar:
            self.confirmar(texto)
        self.ctl.checkpoint()

    # --------------------------------------------------------------
    def run(self) -> str:
        from model import Memoria
        self.mem = Memoria()
        if self.mem.lista():                       # códigos pela lista oficial do PcPonto
            from model import corrigir_codigos
            feitos, _ = corrigir_codigos(self.job, self.mem.lista())
            for t in feitos:
                self.log(f"🧠 código pela lista do PcPonto: {t}")
            if feitos:
                self.salvar()
        com_func = bool(self.etapas & FUNC)
        if com_func and not self.job.funcionarios:
            self.log("⛔ A lista de Funcionários está vazia. Vá na tela Funcionários e use "
                     "'Criar a partir dos horários' (ou adicione os códigos).")
            return "nada"
        pend = [f for f in self.job.funcionarios if f.status != "ok"] if com_func else []
        sem = [f for f in pend if not self.job.plano(f.plano_id)]
        if sem:
            self.log(f"ℹ {len(sem)} funcionário(s) sem horário novo – não mexo neles: "
                     + ", ".join(f"{f.codigo or ''} {f.nome.split()[0] if f.nome.strip() else ''}".strip() for f in sem))
            pend = [f for f in pend if self.job.plano(f.plano_id)]
        ids = [p.id for p in self.job.planos] if self.etapas & {"horario_dia", "quadro"} else []
        for f in pend:
            if f.plano_id not in ids:
                ids.append(f.plano_id)
        planos = [self.job.plano(i) for i in ids if self.job.plano(i)]
        usados = {f.plano_id for f in pend}
        total = len(planos) + len(pend)
        if not total:
            self.log("Nada para fazer: os horários já têm código e não há funcionários pendentes. "
                     "Use '↺ Zerar códigos' ou 'Zerar status' para refazer.")
            return "nada"
        feito = 0
        try:
            self.d.conectar()
            for p in planos:
                self.progresso(feito, total, f"Horário {p.faixa()}")
                try:
                    self.garantir_plano(p, p.id in usados)
                except ErroBot:
                    self.erros += 1
                    if self.cfg.o("parar_no_erro"):
                        self.log("⛔ Parei por causa do erro (opção 'parar no erro').")
                        return "erro"
                self.salvar()
                feito += 1
            for f in pend:
                p = self.job.plano(f.plano_id)
                self.progresso(feito, total, f"Funcionário {f.codigo or f.nome}")
                lembra = self.mem.funcionario(f) if p.cod_quadro else None
                if lembra and lembra.get("quadro") == p.cod_quadro and not self.cfg.o("verificar_horarios"):
                    f.status, f.msg = "ok", f"Já alterado em {lembra.get('quando')} (memória)"
                    if "funcionario" not in f.etapa_ok:
                        f.etapa_ok.append("funcionario")
                    f.codigo = f.codigo or lembra.get("codigo") or 0
                    self.log(f"🧠 {f.codigo or ''} {f.nome}: já está no quadro {p.cod_quadro} "
                             f"(alterado em {lembra.get('quando')}) – não abro de novo")
                elif p.cod_quadro:
                    self.processar(f, p)
                else:
                    f.status, f.msg = "erro", "O horário não tem quadro de horário."
                    self.log(f"✖ {f.nome or f.codigo}: o horário {p.faixa()} não tem QUADRO. Não mexi no funcionário: "
                             f"o quadro desse horário não foi criado (veja o erro do horário acima).")
                    self.erros += 1
                self.salvar()
                feito += 1
                if f.status == "erro" and self.cfg.o("parar_no_erro"):
                    self.log("⛔ Parei por causa do erro (opção 'parar no erro').")
                    return "erro"
            self.progresso(total, total, "Concluído")
            return "erro" if self.erros else "ok"
        except Parado:
            self.log("⏹ Parado pelo usuário.")
            return "parado"
        except ErroBot as e:
            self.log(f"⛔ {e}")
            return "erro"
        finally:
            self.salvar()

    # --------------------------------------------------------------
    def _igual(self, p):
        """Outro horário idêntico que já tem código: reaproveita em vez de cadastrar de novo."""
        return next((o for o in self.job.planos if o is not p and o.cod_horario_dia
                     and (o.e1, o.s1, o.e2, o.s2) == (p.e1, p.s1, p.e2, p.s2)), None)

    def _tentar(self, nome, fn, *args):
        """Se a tela fechar ou se perder no meio, abre de novo e refaz aquele cadastro (até 3 vezes)."""
        for n in range(1, 4):
            try:
                return fn(*args)
            except Parado:
                raise
            except Exception as e:
                if n == 3:
                    raise
                self.log(f"  ↻ {nome}: {e} — abrindo de novo e repetindo ({n + 1}/3)")
                self.d.print_tela("repeticao")
                try:
                    self.d.fechar_tudo()
                except Exception:
                    pass
                for _ in range(20):
                    self.ctl.checkpoint()
                    __import__("time").sleep(0.1)

    def garantir_plano(self, p, precisa_quadro: bool = True):
        quem = f" — {p.funcionarios_txt}" if p.funcionarios_txt else ""
        self.log(f"══ Horário {p.faixa()} ({fmt_min(p.minutos_dia())}/dia){quem}")
        try:
            if not p.cod_horario_dia and self.mem.horario(p):
                p.cod_horario_dia = self.mem.horario(p)
                self.log(f"  🧠 horário já criado antes (código {p.cod_horario_dia}) – não recadastro")
            if "horario_dia" in self.etapas and not p.cod_horario_dia:
                igual = self._igual(p)
                if igual:
                    p.cod_horario_dia = igual.cod_horario_dia
                    self.log(f"  = mesmo horário já cadastrado (código {p.cod_horario_dia})")
                else:
                    self.passo(f"Cadastrar horário por dia {p.faixa()}")
                    p.cod_horario_dia = self._tentar("horário por dia", self.d.criar_horario_dia, p.e1, p.s1, p.e2, p.s2)
                    self.log(f"  ✔ horário por dia cadastrado: código {p.cod_horario_dia}")
                self.mem.lembrar_horario(p, p.cod_horario_dia)
                self.salvar()
            elif p.cod_horario_dia:
                self.log(f"  já cadastrado antes (código {p.cod_horario_dia})")
            # quadro que falta é sempre criado pelo menu Cadastros > Quadro de horários (caminho que funciona),
            # nunca por dentro da tela do funcionário
            if p.cod_horario_dia:
                self.mem.lembrar_horario(p, p.cod_horario_dia)
            if not p.cod_quadro and self.mem.quadro(p):
                p.cod_quadro = self.mem.quadro(p)
                self.log(f"  🧠 quadro já criado antes (código {p.cod_quadro}) – não recadastro")
            if not p.cod_quadro and ("quadro" in self.etapas or (self.etapas & FUNC and precisa_quadro)):
                igual = next((o for o in self.job.planos if o is not p and o.cod_quadro and not o.dsr_dias
                              and not p.dsr_dias and (o.e1, o.s1, o.e2, o.s2) == (p.e1, p.s1, p.e2, p.s2)), None)
                if igual:
                    p.cod_quadro = igual.cod_quadro
                    self.log(f"  = mesmo quadro já criado (código {p.cod_quadro})")
                elif not p.dsr_dias:
                    self.passo(f"Criar quadro de horário Seg–Sáb {p.faixa()} (copiando o quadro {p.quadro_base})")
                    p.cod_quadro = self._tentar("quadro", self.d.criar_quadro_fixo, p.quadro_base,
                                                (p.e1, p.s1, p.e2, p.s2), p.nome)
                    self.log(f"  ✔ quadro de horário criado: código {p.cod_quadro}")
                else:
                    if not p.cod_horario_dia:
                        raise ErroBot("Cadastre o horário por dia primeiro (ou informe o código dele).")
                    if not p.cod_escala:
                        cods = p.codigos_escala(p.cod_horario_dia)
                        self.passo(f"Criar escala semanal {cods} (Dom→Sáb)")
                        p.cod_escala = self._tentar("escala", self.d.criar_escala, cods)
                        self.log(f"  ✔ escala criada: código {p.cod_escala}")
                        self.salvar()
                    self.passo(f"Copiar quadro {p.quadro_base} e ligar à escala {p.cod_escala}")
                    p.cod_quadro = self._tentar("quadro", self.d.criar_quadro, p.quadro_base, p.cod_escala, p.nome)
                    self.log(f"  ✔ quadro de horário criado: código {p.cod_quadro}")
                self.salvar()
            elif p.cod_quadro:
                self.log(f"  quadro de horário: código {p.cod_quadro}")
            if p.cod_quadro:
                self.mem.lembrar_quadro(p, p.cod_quadro)
            elif self.etapas & FUNC and precisa_quadro and not p.cod_quadro \
                    and not self.cfg.o("quadro_pelo_funcionario"):
                raise ErroBot(f"O horário '{p.nome}' ainda não tem quadro. Marque a etapa de quadro "
                              f"ou informe o código do quadro existente.")
        except Parado:
            raise
        except ErroBot as e:
            self._falha(f"Horário {p.faixa()}", e)
            raise
        except Exception as e:
            self._falha(f"Horário {p.faixa()}", e)
            raise ErroBot(f"Não foi possível cadastrar o horário {p.faixa()}: {e}")

    def processar(self, f, p):
        nome = f" {f.nome}" if f.nome else ""
        self.log(f"── Funcionário {f.codigo or ''}{nome} → {p.faixa()}")
        try:
            if "funcionario" in self.etapas and "funcionario" not in f.etapa_ok:
                per = f.periodo_antigo() if self.cfg.data["opcoes"].get("usar_periodo_antigo", False) else None
                alvo = f"quadro {p.cod_quadro}" if p.cod_quadro else "quadro dele com " + p.faixa()
                self.passo(f"Funcionário {f.codigo or f.nome}: trocar para {alvo}"
                           + (f" (antigo até {per[1]})" if per else ""))
                self.d.horas_esperadas = [h for h in (p.e1, p.s1, p.e2, p.s2) if h]
                self.d.horas_quadro = (p.e1, p.s1, p.e2, p.s2)
                self.d.descricao_quadro = p.nome
                antigo, cod = self.d.trocar_quadro_funcionario(f.codigo, p.cod_quadro, f.quadro_antigo, per,
                                                               f.nome)
                f.codigo = cod or f.codigo
                if not f.quadro_antigo:
                    f.quadro_antigo = antigo
                f.etapa_ok.append("funcionario")
                self.mem.lembrar_funcionario(f, p.cod_quadro, p)
                self.salvar()
            if not f.codigo and self.etapas & {"gerar", "manutencao"}:
                raise ErroBot(f"'{f.nome}' ainda não tem código: marque também os passos 11–15 "
                              f"(o robô descobre o código pelo nome).")
            if "gerar" in self.etapas and "gerar" not in f.etapa_ok:
                self.passo(f"Funcionário {f.codigo or f.nome}: gerar escala {self.job.periodo}")
                self._tentar("gerar escala", self.d.gerar_escala, f.codigo, self.job.periodo)
                f.etapa_ok.append("gerar")
                self.salvar()
            if "manutencao" in self.etapas and "manutencao" not in f.etapa_ok:
                dias, aj = f.dias_antigos(), f.ajustes_resolvidos()
                if dias or aj:
                    self.passo(f"Funcionário {f.codigo or f.nome}: manutenção ({dias} dia(s) antigos"
                               + (f", {len(aj)} ajuste(s)" if aj else "") + ")")
                    self.d.manutencao(f.codigo, self.job.periodo, dias, aj, f.nome, f.inicio_cartao)
                f.etapa_ok.append("manutencao")
            faltam = [e for e in ("funcionario", "gerar", "manutencao") if e in self.etapas and e not in f.etapa_ok]
            f.status = "ok" if not faltam else "parcial"
            f.msg = "" if not faltam else "Falta: " + ", ".join(faltam)
            self.log(f"  ✔ funcionário {f.codigo} {f.nome}: {f.status}")
        except Parado:
            f.status, f.msg = "parcial", "Interrompido"
            raise
        except Exception as e:
            f.status, f.msg = "erro", str(e)[:200]
            self.erros += 1
            self._falha(f"Funcionário {f.codigo or f.nome}", e)

    def _falha(self, onde, e):
        self.log(f"  ✖ {onde}: {e}")
        if not isinstance(e, ErroBot):
            self.log(traceback.format_exc(limit=3))
        shot = self.d.print_tela("erro")
        if shot:
            self.log(f"  print da tela: {shot}")
        if self.cfg.o("fechar_janelas_no_erro"):
            try:
                self.d.fechar_tudo()
            except Exception:
                pass
