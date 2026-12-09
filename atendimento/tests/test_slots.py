from datetime import datetime, time, timedelta

import pytest
from django.utils import timezone

from atendimento.models import ConfiguracaoAgenda, Folga, HorarioSemana, Servico, Status
from atendimento.services import HorarioIndisponivel
from atendimento.slots import horarios_livres, rotulo_horario, situacao_dia
from atendimento.tests.helpers import marcar, proxima_segunda, proximo_dia, segunda_passada

pytestmark = pytest.mark.django_db


def test_segunda_tem_grade_e_domingo_nao():
    segunda = proxima_segunda()
    domingo = proximo_dia(6)
    assert time(8, 0) in horarios_livres(segunda)
    assert time(16, 0) in horarios_livres(segunda)
    assert horarios_livres(domingo) == []
    assert situacao_dia(domingo)["motivo"] == "fechado"


def test_sabado_so_de_manha():
    sabado = proximo_dia(5)
    slots = horarios_livres(sabado)
    assert time(8, 0) in slots
    assert time(10, 0) in slots
    assert time(14, 0) not in slots


def test_capacidade_e_cancelamento_liberam_vaga():
    segunda = proxima_segunda()
    ocupado = marcar(data=segunda, horario=time(8, 0))
    assert time(8, 0) not in horarios_livres(segunda)
    assert time(10, 0) in horarios_livres(segunda)

    config = ConfiguracaoAgenda.objects.get(pk=1)
    config.capacidade = 2
    config.save()
    assert time(8, 0) in horarios_livres(segunda)

    config.capacidade = 1
    config.save()
    ocupado.status = Status.CANCELADO
    ocupado.save(update_fields=["status"])
    assert time(8, 0) in horarios_livres(segunda)


def test_remarcar_nao_conta_o_proprio_horario():
    segunda = proxima_segunda()
    item = marcar(data=segunda, horario=time(8, 0))
    assert time(8, 0) not in horarios_livres(segunda)
    assert time(8, 0) in horarios_livres(segunda, excluir_id=item.pk)


def test_horarios_passados_somem_para_o_publico():
    segunda = proxima_segunda()
    agora = timezone.make_aware(datetime.combine(segunda, time(11, 0)))
    slots = horarios_livres(segunda, agora=agora)
    assert time(8, 0) not in slots
    assert time(10, 0) not in slots
    assert time(12, 0) in slots
    assert time(8, 0) in horarios_livres(segunda, agora=agora, permitir_passado=True)


def test_folga_fecha_o_dia():
    segunda = proxima_segunda()
    Folga.objects.create(data=segunda, motivo="Feriado")
    assert horarios_livres(segunda) == []
    assert situacao_dia(segunda)["motivo"] == "folga"


def test_janela_publica_nao_passa_de_90_dias():
    alvo = proxima_segunda() + timedelta(days=98)
    assert horarios_livres(alvo) == []
    assert time(8, 0) in horarios_livres(
        alvo, permitir_passado=True, janela_dias=180, janela_passado=1
    )


def test_data_passada_fica_oculta_no_publico():
    assert horarios_livres(segunda_passada()) == []
    assert time(8, 0) in horarios_livres(
        segunda_passada(), permitir_passado=True, janela_passado=30
    )


def test_grade_curta_nao_gera_horario():
    sexta = proximo_dia(4)
    HorarioSemana.objects.filter(dia_semana=4).update(inicio=time(8, 0), fim=time(9, 0))
    assert horarios_livres(sexta) == []
    assert horarios_livres(sexta, servico=Servico.MANUTENCAO) == []


FAIXAS_MANUTENCAO = [
    time(8, 0),
    time(9, 30),
    time(10, 30),
    time(13, 30),
    time(14, 30),
    time(15, 30),
    time(16, 30),
]


def test_manutencao_usa_as_faixas_novas():
    segunda = proxima_segunda()
    assert horarios_livres(segunda, servico=Servico.MANUTENCAO) == FAIXAS_MANUTENCAO
    assert rotulo_horario(time(8, 0), Servico.MANUTENCAO) == "08:00–09:30"
    assert rotulo_horario(time(9, 30), Servico.MANUTENCAO) == "09:30–10:30"
    assert rotulo_horario(time(10, 30), Servico.MANUTENCAO) == "10:30–11:30"
    assert rotulo_horario(time(13, 30), Servico.MANUTENCAO) == "13:30–14:30"
    assert rotulo_horario(time(16, 30), Servico.MANUTENCAO) == "16:30–17:30"


def test_outros_servicos_mantem_faixas_de_duas_horas():
    segunda = proxima_segunda()
    grade = [time(8, 0), time(10, 0), time(12, 0), time(14, 0), time(16, 0)]
    assert horarios_livres(segunda) == grade
    for servico in (Servico.INSTALACAO, Servico.LIMPEZA, Servico.PMOC):
        assert horarios_livres(segunda, servico=servico) == grade
        assert rotulo_horario(time(8, 0), servico) == "08:00–10:00"
        assert rotulo_horario(time(16, 0), servico) == "16:00–18:00"


def test_sabado_de_manutencao_fica_so_de_manha():
    sabado = proximo_dia(5)
    assert horarios_livres(sabado, servico=Servico.MANUTENCAO) == [
        time(8, 0),
        time(9, 30),
        time(10, 30),
    ]


def test_mudar_duracao_da_grade_nao_mexe_na_manutencao():
    config = ConfiguracaoAgenda.objects.get(pk=1)
    config.slot_minutos = 60
    config.save(update_fields=["slot_minutos"])
    segunda = proxima_segunda()
    assert horarios_livres(segunda, servico=Servico.MANUTENCAO) == FAIXAS_MANUTENCAO
    limpeza = horarios_livres(segunda, servico=Servico.LIMPEZA)
    assert limpeza[1] == time(9, 0)
    assert time(9, 0) in horarios_livres(segunda, servico=Servico.INSTALACAO)
    assert time(9, 0) not in FAIXAS_MANUTENCAO


def test_manutencao_respeita_o_fim_do_expediente():
    HorarioSemana.objects.filter(dia_semana=0).update(fim=time(17, 0))
    slots = horarios_livres(proxima_segunda(), servico=Servico.MANUTENCAO)
    assert time(15, 30) in slots
    assert time(16, 30) not in slots


def test_faixas_encostadas_de_manutencao_nao_se_bloqueiam():
    segunda = proxima_segunda()
    item = marcar(data=segunda, horario=time(8, 0), servico=Servico.MANUTENCAO)
    assert item.duracao_minutos == 90
    assert item.fim == time(9, 30)
    livres = horarios_livres(segunda, servico=Servico.MANUTENCAO)
    assert time(8, 0) not in livres
    assert time(9, 30) in livres
    marcar(
        data=segunda,
        horario=time(9, 30),
        servico=Servico.MANUTENCAO,
        telefone="83990001122",
        nome="Paulo Lima",
    )
    assert time(10, 30) in horarios_livres(segunda, servico=Servico.MANUTENCAO)


def test_instalacao_bloqueia_manutencao_que_cruza_a_faixa():
    segunda = proxima_segunda()
    marcar(data=segunda, horario=time(8, 0), servico=Servico.INSTALACAO)
    livres = horarios_livres(segunda, servico=Servico.MANUTENCAO)
    assert time(8, 0) not in livres
    assert time(9, 30) not in livres
    assert time(10, 30) in livres


def test_manutencao_bloqueia_instalacao_que_cruza_a_faixa():
    segunda = proxima_segunda()
    visita = marcar(data=segunda, horario=time(9, 30), servico=Servico.MANUTENCAO)
    assert visita.duracao_minutos == 60
    assert visita.fim == time(10, 30)
    livres = horarios_livres(segunda, servico=Servico.INSTALACAO)
    assert time(8, 0) not in livres
    assert time(10, 0) not in livres
    assert time(12, 0) in livres


def test_capacidade_maior_permite_visitas_no_mesmo_intervalo():
    config = ConfiguracaoAgenda.objects.get(pk=1)
    config.capacidade = 2
    config.save(update_fields=["capacidade"])
    segunda = proxima_segunda()
    marcar(data=segunda, horario=time(8, 0), servico=Servico.INSTALACAO)
    assert time(9, 30) in horarios_livres(segunda, servico=Servico.MANUTENCAO)


def test_manutencao_recusa_a_faixa_antiga_de_duas_horas():
    with pytest.raises(HorarioIndisponivel):
        marcar(
            data=proxima_segunda(),
            horario=time(10, 0),
            servico=Servico.MANUTENCAO,
        )


def test_pedido_antigo_guarda_a_duracao_que_foi_gravada():
    segunda = proxima_segunda()
    item = marcar(data=segunda, horario=time(13, 30), servico=Servico.MANUTENCAO)
    item.horario = time(8, 0)
    item.duracao_minutos = 120
    item.save(update_fields=["horario", "duracao_minutos"])
    item.refresh_from_db()
    assert item.fim == time(10, 0)
    livres = horarios_livres(segunda, servico=Servico.MANUTENCAO)
    assert time(8, 0) not in livres
    assert time(9, 30) not in livres
    assert time(10, 30) in livres
    assert time(13, 30) in livres


def test_faixa_gravada_continua_ocupando_depois_que_a_grade_muda():
    segunda = proxima_segunda()
    item = marcar(data=segunda, horario=time(8, 0), servico=Servico.LIMPEZA)
    assert item.duracao_minutos == 120
    config = ConfiguracaoAgenda.objects.get(pk=1)
    config.slot_minutos = 60
    config.save(update_fields=["slot_minutos"])
    item.refresh_from_db()
    assert item.fim == time(10, 0)
    livres = horarios_livres(segunda, servico=Servico.INSTALACAO)
    assert time(8, 0) not in livres
    assert time(9, 0) not in livres
    assert time(10, 0) in livres


def test_migracao_grava_a_duracao_exibida_sem_apagar_o_horario():
    import importlib

    from django.apps import apps

    copiar_duracao_da_grade = importlib.import_module(
        "atendimento.migrations.0003_duracao_minutos"
    ).copiar_duracao_da_grade

    item = marcar()
    assert item.horario == time(8, 0)
    assert item.duracao_minutos == 120
    config = ConfiguracaoAgenda.objects.get(pk=1)
    config.slot_minutos = 90
    config.save(update_fields=["slot_minutos"])
    item.duracao_minutos = 30
    item.save(update_fields=["duracao_minutos"])

    copiar_duracao_da_grade(apps, None)

    item.refresh_from_db()
    assert item.horario == time(8, 0)
    assert item.servico == Servico.LIMPEZA
    assert item.duracao_minutos == 90
    assert item.fim == time(9, 30)


def test_manutencao_esconde_faixa_que_ja_comecou():
    segunda = proxima_segunda()
    agora = timezone.make_aware(datetime.combine(segunda, time(9, 45)))
    slots = horarios_livres(segunda, servico=Servico.MANUTENCAO, agora=agora)
    assert time(8, 0) not in slots
    assert time(9, 30) not in slots
    assert time(10, 30) in slots
    assert time(13, 30) in slots
