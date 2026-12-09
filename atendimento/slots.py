from datetime import datetime, time, timedelta

from django.utils import timezone

from atendimento.models import (
    Atendimento,
    ConfiguracaoAgenda,
    Folga,
    HorarioSemana,
    Servico,
    Status,
)

NOMES_DIAS = [
    "Segunda-feira",
    "Terça-feira",
    "Quarta-feira",
    "Quinta-feira",
    "Sexta-feira",
    "Sábado",
    "Domingo",
]

DIAS_PADRAO = {
    0: (True, time(8, 0), time(18, 0)),
    1: (True, time(8, 0), time(18, 0)),
    2: (True, time(8, 0), time(18, 0)),
    3: (True, time(8, 0), time(18, 0)),
    4: (True, time(8, 0), time(18, 0)),
    5: (True, time(8, 0), time(12, 0)),
    6: (False, time(8, 0), time(12, 0)),
}

JANELA_PUBLICA_DIAS = 90

# Manutenção não segue a duração uniforme (slot_minutos). Instalação, limpeza
# e PMOC continuam nessa grade. Cada par é (início, duração em minutos).
SLOTS_MANUTENCAO = (
    (time(8, 0), 90),
    (time(9, 30), 60),
    (time(10, 30), 60),
    (time(13, 30), 60),
    (time(14, 30), 60),
    (time(15, 30), 60),
    (time(16, 30), 60),
)


def garantir_configuracao():
    config, _ = ConfiguracaoAgenda.objects.get_or_create(
        pk=1,
        defaults={"slot_minutos": 120, "capacidade": 1},
    )
    for dia, (aberto, inicio, fim) in DIAS_PADRAO.items():
        HorarioSemana.objects.get_or_create(
            configuracao=config,
            dia_semana=dia,
            defaults={"aberto": aberto, "inicio": inicio, "fim": fim},
        )
    return config


def adicionar_minutos(horario, minutos):
    base = datetime.combine(datetime.today().date(), horario) + timedelta(minutes=int(minutos))
    return base.time().replace(second=0, microsecond=0)


def rotulo_slot(inicio, minutos):
    fim = adicionar_minutos(inicio, minutos)
    return f"{inicio.strftime('%H:%M')}–{fim.strftime('%H:%M')}"


def _normalizar(horario):
    return horario.replace(second=0, microsecond=0)


def duracao_do_slot(servico, horario, *, config=None):
    """Minutos da faixa oferecida para este serviço e este início.

    Retorna None quando a manutenção pede um início que não está no catálogo.
    Os demais serviços usam a duração uniforme da agenda.
    """
    if horario is None:
        return None
    horario = _normalizar(horario)
    if servico == Servico.MANUTENCAO:
        for inicio, minutos in SLOTS_MANUTENCAO:
            if inicio == horario:
                return minutos
        return None
    if config is None:
        config = garantir_configuracao()
    return int(config.slot_minutos)


def rotulo_horario(inicio, servico=None, *, config=None):
    minutos = duracao_do_slot(servico, inicio, config=config)
    if minutos is None:
        if config is None:
            config = garantir_configuracao()
        minutos = int(config.slot_minutos)
    return rotulo_slot(inicio, minutos)


def _agora_local(agora):
    if agora is None:
        return timezone.localtime()
    if timezone.is_aware(agora):
        return timezone.localtime(agora)
    return agora


def dia_esta_aberto(data):
    garantir_configuracao()
    if Folga.objects.filter(data=data).exists():
        return False
    return HorarioSemana.objects.filter(dia_semana=data.weekday(), aberto=True).exists()


def situacao_dia(
    data,
    *,
    agora=None,
    excluir_id=None,
    permitir_passado=False,
    janela_dias=JANELA_PUBLICA_DIAS,
    janela_passado=0,
    servico=None,
):
    if data is None:
        return _vazio("invalida", "Informe uma data válida.")

    agora = _agora_local(agora)
    hoje = agora.date()

    if not permitir_passado and data < hoje:
        return _vazio("passado", "Escolha hoje ou uma data futura.")
    if permitir_passado and data < hoje - timedelta(days=janela_passado):
        return _vazio("fora", "Essa data está fora da janela da agenda.")
    if data > hoje + timedelta(days=janela_dias):
        return _vazio("fora", "Só mostramos horários dentro da janela de agendamento.")

    config = garantir_configuracao()
    if Folga.objects.filter(data=data).exists():
        return _vazio("folga", "Essa data está fechada na agenda.")

    grade = config.dias.filter(dia_semana=data.weekday()).first()
    if grade is None or not grade.aberto:
        return _vazio("fechado", "Não atendemos nesse dia da semana.")

    slots = _slots_livres(
        data,
        grade,
        config,
        agora=agora,
        excluir_id=excluir_id,
        permitir_passado=permitir_passado,
        servico=servico,
    )
    if not slots:
        return _vazio("lotado", "Não há horários livres nessa data.")
    return {"slots": slots, "motivo": "ok", "mensagem": ""}


def horarios_livres(data, **kwargs):
    return situacao_dia(data, **kwargs)["slots"]


def slot_disponivel(data, horario, **kwargs):
    if horario is None or data is None:
        return False
    horario = horario.replace(second=0, microsecond=0)
    return any(slot.replace(second=0, microsecond=0) == horario for slot in horarios_livres(data, **kwargs))


def _vazio(motivo, mensagem):
    return {"slots": [], "motivo": motivo, "mensagem": mensagem}


def _minutos(horario):
    horario = _normalizar(horario)
    return horario.hour * 60 + horario.minute


def _intervalos_ocupados(data, excluir_id):
    consulta = Atendimento.objects.filter(data=data).exclude(status=Status.CANCELADO)
    if excluir_id:
        consulta = consulta.exclude(pk=excluir_id)
    ocupados = []
    for horario, duracao in consulta.values_list("horario", "duracao_minutos"):
        inicio = _minutos(horario)
        ocupados.append((inicio, inicio + int(duracao)))
    return ocupados


def _cruza(inicio, fim, ocupados):
    return sum(1 for aberto, fechado in ocupados if inicio < fechado and aberto < fim)


def _faixas_uniformes(data, grade, config):
    passo = timedelta(minutes=int(config.slot_minutos))
    cursor = datetime.combine(data, grade.inicio)
    limite = datetime.combine(data, grade.fim)
    faixas = []
    while cursor + passo <= limite:
        faixas.append((cursor.time().replace(second=0, microsecond=0), int(config.slot_minutos)))
        cursor += passo
    return faixas


def _faixas_manutencao(data, grade):
    abertura = datetime.combine(data, grade.inicio)
    limite = datetime.combine(data, grade.fim)
    faixas = []
    for inicio, minutos in SLOTS_MANUTENCAO:
        comeco = datetime.combine(data, inicio)
        if comeco >= abertura and comeco + timedelta(minutes=minutos) <= limite:
            faixas.append((inicio, minutos))
    return faixas


def _faixas_do_servico(data, grade, config, servico):
    if servico == Servico.MANUTENCAO:
        return _faixas_manutencao(data, grade)
    return _faixas_uniformes(data, grade, config)


def _slots_livres(data, grade, config, *, agora, excluir_id, permitir_passado, servico=None):
    ocupados = _intervalos_ocupados(data, excluir_id)
    agora_min = agora.time().replace(second=0, microsecond=0)
    livres = []
    for inicio, minutos in _faixas_do_servico(data, grade, config, servico):
        passou = not permitir_passado and data == agora.date() and inicio <= agora_min
        if passou:
            continue
        ini = _minutos(inicio)
        if _cruza(ini, ini + minutos, ocupados) < config.capacidade:
            livres.append(inicio)
    return livres
