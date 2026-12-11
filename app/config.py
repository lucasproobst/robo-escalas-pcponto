"""Configuração: janelas do PcPonto, pontos de clique (calibráveis), atalhos e tempos."""
from __future__ import annotations

import copy
import json

from model import data_dir

# Título (regex) de cada janela do PcPonto, conforme as telas do tutorial
JANELAS = {
    "principal":   {"nome": "PcPonto (janela principal)",       "titulo": r"^PcPonto"},
    "horario_dia": {"nome": "Cadastro de horários por dia",     "titulo": r"^Cadastro de hor.rios por dia",
                    "assinatura": [r"Sobreaviso", r"Mais de 24h"]},
    "escala":      {"nome": "Cadastro de escalas",              "titulo": r"^Cadastro de escalas",
                    "assinatura": [r"^&?Ativa$"], "sem": [r"^&?Ativo$"]},
    "quadro":      {"nome": "Cadastro de quadro de horários",   "titulo": r"^Cadastro de quadro de hor.rios",
                    "assinatura": [r"Pegar primeiro hor"]},
    "funcionario_busca": {"nome": "Funcionários – lista/pesquisa (abre pelo menu)",
                          "titulo": r"^(Pesquisa|Consulta|Localizar).*funcion|^Funcion.rios$"},
    "funcionario": {"nome": "Cadastro de funcionários (edição)",         "titulo": r"^Cadastro de funcion.rios",
                    "assinatura": [r"Mensalista|Estagi.rio"]},
    "quadro_busca": {"nome": "Lista 'Quadro de horários' (lupa do campo Horário)",
                     "titulo": r"^Quadro de hor.rios\s*\("},
    "gerar":       {"nome": "Gerar escala",                     "titulo": r"^Gerar escala",
                    "assinatura": [r"Sobrescrever"], "sem": [r"Sobreaviso", r"Ignorar horas"]},
    "manutencao":  {"nome": "Manutenção do cartão",             "titulo": r"^Manuten..o do cart.o",
                    "assinatura": [r"Destacar inconsist|Exibir tipos de disp"]},
}

# Caminho de menu: (menu, item, posição do item no menu começando em 0, ignorando separadores)
MENUS = {
    "horario_dia": ("Cadastros", "Horários por dia", 13),
    "escala":      ("Cadastros", "Escalas", 14),
    "quadro":      ("Cadastros", "Quadro de horários", 12),
    "funcionario_busca": ("Cadastros", "Funcionários", 11),
    "funcionario": ("Cadastros", "Funcionários", 11),
    "gerar":       ("Ponto", "Gerar escalas", 6),
    "manutencao":  ("Ponto", "Manutenção do cartão", 7),
}

# Pontos de clique. Padrão = fração da largura/altura da janela (medido nas telas do tutorial).
# Depois da calibração vira deslocamento em pixels a partir do canto superior esquerdo.
#   chave: (janela, descrição para o usuário, fx, fy)
PONTOS = {
    "menu_cadastros":     ("principal", "Menu 'Cadastros' (barra de menus)", 0.109, 0.051),
    "menu_ponto":         ("principal", "Menu 'Ponto' (barra de menus)", 0.216, 0.051),
    # Itens dentro dos menus (opcional, mas resolve qualquer menu): abra o menu clicando,
    # pare o mouse sobre o item e aperte F8
    # Lista de funcionários da tela principal (onde se dá 2 cliques no funcionário)
    "pr_pesquisar":       ("principal", "Campo 'Pesquisar' (embaixo dos Filtros, à esquerda)", 0.061, 0.521),
    "pr_primeiro_func":   ("principal", "Nome do funcionário na lista (área branca da tela principal)", 0.218, 0.137),
    "pr_item_cadastro":   ("principal", "Item 'Cadastro' do menu do BOTÃO DIREITO (abra o menu e pare em cima)", 0.25, 0.19),
    "mi_funcionario":     ("principal", "Item 'Funcionários' (dentro do menu Cadastros aberto)", 0.13, 0.42),
    "mi_quadro":          ("principal", "Item 'Quadro de horários' (dentro do menu Cadastros aberto)", 0.13, 0.45),
    "mi_horario_dia":     ("principal", "Item 'Horários por dia' (dentro do menu Cadastros aberto)", 0.13, 0.48),
    "mi_escala":          ("principal", "Item 'Escalas' (dentro do menu Cadastros aberto)", 0.13, 0.51),
    "mi_gerar":           ("principal", "Item 'Gerar escalas' (dentro do menu Ponto aberto)", 0.24, 0.26),
    "mi_manutencao":      ("principal", "Item 'Manutenção do cartão' (dentro do menu Ponto aberto)", 0.24, 0.29),

    "hd_novo":            ("horario_dia", "Botão Novo", 0.208, 0.945),
    "hd_codigo":          ("horario_dia", "Campo Código", 0.215, 0.100),
    "hd_h1":              ("horario_dia", "Horários – 1º campo (entrada)", 0.217, 0.404),
    "hd_h2":              ("horario_dia", "Horários – 2º campo (saída)", 0.345, 0.404),
    "hd_h3":              ("horario_dia", "Horários – 3º campo (entrada)", 0.473, 0.404),
    "hd_h4":              ("horario_dia", "Horários – 4º campo (saída)", 0.601, 0.404),
    "hd_lampada":         ("horario_dia", "Lâmpada ao lado da Descrição", 0.867, 0.228),
    "hd_salvar":          ("horario_dia", "Botão Salvar", 0.444, 0.945),
    "hd_sair":            ("horario_dia", "Botão Sair", 0.874, 0.945),

    "es_novo":            ("escala", "Botão Novo", 0.497, 0.944),
    "es_codigo":          ("escala", "Campo Código", 0.137, 0.097),
    "es_inserir_semana":  ("escala", "'Inserir semana' (grade Fixo)", 0.919, 0.219),
    "es_linha1_horario":  ("escala", "Grade Fixo – coluna Horário da linha '1) Dom'", 0.647, 0.301),
    "es_lampada":         ("escala", "Lâmpada ao lado da Descrição", 0.667, 0.155),
    "es_salvar":          ("escala", "Botão Salvar", 0.641, 0.944),
    "es_sair":            ("escala", "Botão Sair", 0.922, 0.944),

    "qh_codigo":          ("quadro", "Campo Código", 0.115, 0.110),
    "qh_copiar":          ("quadro", "Botão copiar (ao lado da lupa do Código)", 0.210, 0.110),
    "qh_descricao":       ("quadro", "Descrição do quadro (aba Geral 1)", 0.224, 0.272),
    "qh_aba_fixa":        ("quadro", "Aba 'Fixa'", 0.057, 0.349),
    "qh_seg_e1":          ("quadro", "Fixa – Seg, 1ª Entrada", 0.123, 0.510),
    "qh_seg_s1":          ("quadro", "Fixa – Seg, 1ª Saída", 0.193, 0.510),
    "qh_seg_e2":          ("quadro", "Fixa – Seg, 2ª Entrada", 0.257, 0.510),
    "qh_seg_s2":          ("quadro", "Fixa – Seg, 2ª Saída", 0.320, 0.510),
    "qh_copiar_seta":     ("quadro", "Setinha de 'Copiar horários' (embaixo à esquerda)", 0.214, 0.802),
    "qh_aba_variavel":    ("quadro", "Aba 'Variável'", 0.131, 0.352),
    "qh_escala":          ("quadro", "Campo 'Escala' (aba Variável)", 0.129, 0.434),
    "qh_salvar":          ("quadro", "Botão Salvar", 0.659, 0.947),
    "qh_sair":            ("quadro", "Botão Sair", 0.932, 0.947),

    "fb_codigo":          ("funcionario_busca", "Campo onde digita o código (ou pesquisa) do funcionário", 0.15, 0.10),
    "fb_abrir":           ("funcionario_busca", "Onde dar DOIS cliques para abrir a edição (linha do funcionário)", 0.40, 0.30),
    "fu_codigo":          ("funcionario", "Campo Código", 0.1415, 0.0813),
    "fu_nome":            ("funcionario", "Campo Nome", 0.318, 0.1855),
    "fu_aba_principal":   ("funcionario", "Aba 'Principal'", 0.0695, 0.134),
    "fu_horario":         ("funcionario", "Campo 'Horário' (código do quadro)", 0.607, 0.263),
    "fu_horario_lupa":    ("funcionario", "Lupa ao lado do campo 'Horário'", 0.658, 0.262),
    "fu_aba_horarios":    ("funcionario", "Aba 'Horários'", 0.624, 0.136),
    "fu_hor_linha1":      ("funcionario", "Aba Horários – 1ª linha, coluna 'Data inicial'", 0.133, 0.204),
    "fu_grade_ini":       ("funcionario", "Grade de horários – canto de CIMA à ESQUERDA (no 'Dia')", 0.524, 0.297),
    "fu_grade_fim":       ("funcionario", "Grade de horários – canto de BAIXO à DIREITA (último 'Total')", 0.805, 0.535),
    "fu_salvar":          ("funcionario", "Botão Salvar", 0.701, 0.954),
    "fu_sair":            ("funcionario", "Botão Sair", 0.928, 0.954),

    "qb_procurar_por":    ("quadro_busca", "Caixa 'Procurar por' (embaixo à esquerda)", 0.201, 0.955),
    "qb_texto":           ("quadro_busca", "Campo de texto ao lado do 'Procurar por'", 0.50, 0.955),
    "qb_filtrar":         ("quadro_busca", "Botão Filtrar", 0.714, 0.955),
    "qb_linha1":          ("quadro_busca", "1ª linha da lista", 0.277, 0.094),
    "qb_ok":              ("quadro_busca", "Botão OK", 0.856, 0.955),
    "qb_sair":            ("quadro_busca", "Botão Sair", 0.957, 0.955),
    "ge_aba_func":        ("gerar", "Aba 'Func.'", 0.107, 0.252),
    "ge_intervalo_de":    ("gerar", "Intervalo – 1º campo", 0.333, 0.372),
    "ge_intervalo_ate":   ("gerar", "Intervalo – campo 'até'", 0.746, 0.372),
    "ge_periodo":         ("gerar", "Campo Período", 0.791, 0.742),
    "ge_sobrescrever":    ("gerar", "Caixa 'Sobrescrever'", 0.040, 0.841),
    "ge_salvar":          ("gerar", "Botão Salvar", 0.672, 0.901),
    "ge_sair":            ("gerar", "Botão Sair", 0.887, 0.901),

    "mc_codigo":          ("manutencao", "Campo Código (funcionário)", 0.0785, 0.060),
    "mc_periodo":         ("manutencao", "Campo Período", 0.065, 0.165),
    "mc_linha1_horario":  ("manutencao", "Coluna 'Horário' da 1ª linha (1º dia do cartão)", 0.604, 0.291),
    "mc_salvar":          ("manutencao", "Botão Salvar", 0.0375, 0.2125),
    "mc_sair":            ("manutencao", "Botão Sair", 0.113, 0.2125),
}

PADRAO = {
    "tempos": {
        "velocidade": 1.0,        # multiplica todas as esperas (2.0 = 2x mais devagar)
        "acao": 0.35,             # depois de cada clique/tecla
        "abrir_janela": 1.5,      # depois que uma janela abre
        "abrir_funcionario": 5,   # a tela do funcionário demora para carregar
        "salvar_funcionario": 5,  # o Salvar do funcionário trava um pouco
        "salvar": 1.5,            # depois de clicar em Salvar
        "digitar": 0.03,          # entre teclas
        "timeout_janela": 15,     # máximo esperando uma janela aparecer
        "timeout_gerar": 120,     # máximo esperando o 'Gerar escala' terminar
    },
    "opcoes": {
        "estrategia_menu": "auto",          # auto | clique_e_setas
        "menu_setas_extra": 1,              # setas a mais ao abrir o menu pelo clique
        "limpar_fixa_segunda": True,        # passos 5 e 6
        "usar_lampada_descricao": True,     # passos 1 e 8
        "sobrescrever_escala": False,       # caixa 'Sobrescrever' no Gerar escala
        "definir_periodo_manutencao": False,
        "confirmar_avisos": True,           # aperta Enter nas janelas de confirmação
        "parar_no_erro": True,
        "fechar_janelas_no_erro": True,
        "atualizar_auto": True,
        "funcionario_duplo_clique": True,
        "usar_periodo_antigo": False,
        "conferir_reabrindo": False,       # aba Horários (passos 13–14): desligado a pedido
        "quadro_pelo_funcionario": True,    # tutorial: 2 cliques na grade do funcionário, copia o quadro DELE
        "conferir_grade": True,             # lê a grade do funcionário na tela (OCR do Windows)
        "empresa_principal": "LUCAS PROBST",   # estabelecimento aberto normalmente (árvore Filtros)
        "outras_empresas": "Doces da Praia",   # onde procurar quem não está na principal (separe com ;)
        "verificar_horarios": False,        # abrir de novo funcionários que a memória diz que já foram alterados
        "funcionario_modo": "principal",    # principal = pesquisa na tela principal e 2 cliques | menu   # a lista do menu Funcionários abre a edição com 2 cliques
    },
    "teclas": {
        "carregar_codigo": "{ENTER}",                # depois de digitar um código para abrir o registro
        "es_proxima_linha": "{DOWN}",
        "es_fim_grade": "{TAB}",
        "qh_apagar_celula": "{DELETE}",
        "qh_menu_seg_a_sab": "{DOWN}{DOWN}{ENTER}",  # 2º item: 'De segunda à sábado'
        "fu_ir_para_linha_nova": "^{END}{DOWN}",     # quando a aba Horários já tem linhas
        "fu_proximo_campo": "{TAB}",
        "mc_apagar_e_descer": "{DELETE}{DOWN}",
        "mc_inicio_grade": "^{HOME}",
        "fechar_janela": "{ESC}",
        "pr_menu_cadastro": "{DOWN}{DOWN}{ENTER}",   # no menu do botão direito: Exibir, Cadastro...
    },
    "classes": {},    # classe de cada tela (aprendida), para telas sem título
    "pontos": {},     # calibrações do usuário: chave -> {"px":..,"py":..} ou {"fx":..,"fy":..}
    "menus": {k: v[2] for k, v in MENUS.items()},
}


class Config:
    def __init__(self):
        self.path = data_dir() / "config.json"
        self.data = copy.deepcopy(PADRAO)
        if self.path.exists():
            try:
                salvo = json.loads(self.path.read_text(encoding="utf-8"))
                for sec, val in salvo.items():
                    if isinstance(val, dict) and sec in self.data:
                        self.data[sec].update(val)
            except Exception:
                pass
        # 1.9.3: posições da tela do funcionário medidas numa tela real; esquece as achadas por aproximação
        if not self.data["opcoes"].get("migr_1_9_3"):
            for k in [k for k, v in self.data["pontos"].items() if k.startswith("fu_") and v.get("auto")]:
                self.data["pontos"].pop(k)
            self.data["opcoes"]["migr_1_9_3"] = True
        # 1.2.0: a tela aberta pelo menu Funcionários é a LISTA; a classe aprendida antes pode ser dela
        if not self.data["opcoes"].get("migr_1_2"):
            self.data["classes"].pop("funcionario", None)
            self.data["opcoes"]["migr_1_2"] = True

    def save(self):
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")

    # atalhos
    def t(self, k):
        return float(self.data["tempos"][k]) * (float(self.data["tempos"]["velocidade"])
                                                 if k not in ("timeout_janela", "timeout_gerar", "velocidade") else 1)

    def o(self, k):
        return self.data["opcoes"][k]

    def k(self, k):
        return self.data["teclas"][k]

    def ponto(self, chave) -> dict:
        cal = self.data["pontos"].get(chave)
        if cal:
            return cal
        _, _, fx, fy = PONTOS[chave]
        return {"fx": fx, "fy": fy}

    def calibrado(self, chave) -> bool:
        return chave in self.data["pontos"]

    def resolver(self, chave, rect) -> tuple[int, int]:
        """rect = (left, top, right, bottom) da janela -> coordenada absoluta na tela."""
        l, t, r, b = rect
        p = self.ponto(chave)
        if "px" in p:
            return int(l + p["px"]), int(t + p["py"])
        return int(l + (r - l) * p["fx"]), int(t + (b - t) * p["fy"])
