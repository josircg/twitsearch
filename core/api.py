import json
import logging
from datetime import timezone as dt_timezone

from django.db import transaction
from django.db.models import F, Max, Q
from django.http import (HttpResponse, HttpResponseForbidden, HttpResponseBadRequest, HttpRequest,
                         JsonResponse)
from django.conf import settings
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from .models import Eixo, Projeto, Termo, Rede, Processamento, TermoStatus, PROC_YOUTUBE, REDE_YOUTUBE
from telegram.models import Canal

logger = logging.getLogger(__name__)


def iso_utc(dt):
    """Formata a data em RFC 3339 UTC (YYYY-MM-DDTHH:MM:SSZ), o formato trocado com o Mage."""
    return dt.astimezone(dt_timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def fim_busca_youtube(termo, agora):
    """Fim padrão da busca do YouTube: termo.dtfinal se já passou; senão (inclusive vazia) agora."""
    return termo.dtfinal if termo.dtfinal and termo.dtfinal < agora else agora


def datas_busca_youtube(termo, status_record, agora):
    """Intervalo que falta coletar do termo no YouTube: (busca_inicio, busca_fim).

    Status 'I' (a última busca estourou o limite): falta o trecho mais antigo, de inicio_pendente (ou
    termo.dtinicio, em registros sem ele) até ult_data (o vídeo mais antigo gravado). Nos outros casos:
    de ult_data (ou dtinicio) até o fim.
    """
    fim = fim_busca_youtube(termo, agora)
    if status_record and status_record.ult_data:
        if status_record.status == 'I':
            return status_record.inicio_pendente or termo.dtinicio, status_record.ult_data
        return status_record.ult_data, fim
    return termo.dtinicio, fim


def redes(request):
    result = Rede.objects.all().values('id', 'nome', 'ativa')
    return HttpResponse(json.dumps(list(result)), content_type='application/json')


def eixos(request):
    auth = request.headers.get('auth','')
    if not settings.AUTH_KEYS.get(auth):
        return HttpResponseForbidden()

    result = Eixo.objects.all().values('id', 'nome', 'descricao')
    return HttpResponse(json.dumps(list(result)), content_type='application/json')


def projetos(request, status=None):

    auth = request.headers.get('auth','')
    if not settings.AUTH_KEYS.get(auth):
        return HttpResponseForbidden()

    result = []
    if status:
        dataset = Projeto.objects.filter(status=status)
    else:
        dataset = Projeto.objects.all()
    for projeto in dataset.order_by('id'):
        result.append({'id': projeto.id,
                       'nome': projeto.nome,
                       'redes': list(projeto.redes.all().values('id')),
                       'eixo': projeto.eixo.nome,
                       'status': projeto.get_status_display(),
                       })

    return HttpResponse(json.dumps(result), content_type='application/json')


def termos(request, rede_id):
    auth = request.headers.get('auth', '')
    if not settings.AUTH_KEYS.get(auth):
        return HttpResponseForbidden()

    lista = []
    queryset = Termo.objects.filter(projeto__redes=rede_id).exclude(projeto__status='C')
    if rede_id == REDE_YOUTUBE:
        return termos_youtube(queryset)

    for termo in queryset.order_by('projeto'):
        # se for telegram, gerar a lista de canais
        if rede_id == 4:
            if termo.projeto.lista_canais:
                canais = list(termo.projeto.lista_canais.canais.filter(
                    id_numerico__isnull=False, status='A').values_list('username', flat=True))
                status_record = TermoStatus.objects.filter(termo=termo, rede_id=rede_id).first()
                if status_record:
                    ult_processo = status_record.ult_processo
                    status = status_record.status
                else:
                    ult_processo = None
                    status = 'I'
            else:
                # se não tem canais, não realiza o procesamento do Telegram
                status = 'X'
        else:
            canais = None
            ult_processo = None
            status = termo.status if termo.projeto.status == 'A' else termo.projeto.status

        dtinicio = termo.dtinicio.strftime('%Y-%m-%d')
        dtfinal = termo.dtfinal.strftime('%Y-%m-%d') if termo.dtfinal else None

        if status != 'X':
            lista.append({
                'projeto_id': termo.projeto.id,
                'projeto_nome': termo.projeto.nome,
                'projeto_index': termo.projeto.prefix,
                'id': termo.id,
                'nome': termo.descritivo,
                'busca': termo.busca,
                'busca_complementar': termo.busca_complementar,
                'idioma': termo.language,
                'dtinicio': dtinicio,
                'dtfinal': dtfinal,
                'canais': canais,
                'status': status,
                'ult_processo': ult_processo
            })

    return HttpResponse(json.dumps(lista), content_type='application/json')


def termos_youtube(queryset):
    """Lista de termos do YouTube, com a janela (busca_inicio/busca_fim) que falta coletar.

    Só entram termos de projetos ativos e com janela aberta. A ordem é um rodízio: pelo último
    Processamento do YouTube, do mais antigo para o mais recente, com os nunca processados primeiro.
    """
    agora = timezone.now()
    # o status do YouTube vem do TermoStatus (lido de uma vez), não de termo.status, que é o do Twitter
    status_por_termo = {s.termo_id: s for s in TermoStatus.objects.filter(rede_id=REDE_YOUTUBE)}
    queryset = (queryset.select_related('projeto')
                .annotate(ult_proc=Max('processamento__dt', filter=Q(processamento__tipo=PROC_YOUTUBE)))
                .order_by(F('ult_proc').asc(nulls_first=True), 'id'))

    lista = []
    for termo in queryset:
        if termo.projeto.status != Projeto.Status.ATIVO:
            continue
        status_record = status_por_termo.get(termo.id)
        inicio, fim = datas_busca_youtube(termo, status_record, agora)
        if inicio >= fim:
            continue
        status = status_record.status if status_record else 'A'
        if status == 'C':
            # o termo só está na lista se tem janela: a dtfinal foi aumentada depois de concluído
            status = 'A'

        lista.append({
            'projeto_id': termo.projeto.id,
            'projeto_nome': termo.projeto.nome,
            'projeto_index': termo.projeto.prefix,
            'id': termo.id,
            'nome': termo.descritivo,
            'busca': termo.busca,
            'busca_complementar': termo.busca_complementar,
            'idioma': termo.language,
            'dtinicio': termo.dtinicio.strftime('%Y-%m-%d'),
            'dtfinal': termo.dtfinal.strftime('%Y-%m-%d') if termo.dtfinal else None,
            'busca_inicio': iso_utc(inicio),
            'busca_fim': iso_utc(fim),
            'canais': None,
            'status': status,
            'ult_processo': None,
        })

    return HttpResponse(json.dumps(lista), content_type='application/json')


def termos_by_id(request, termo_id):
    auth = request.headers.get('auth','')
    if not settings.AUTH_KEYS.get(auth):
        return HttpResponseForbidden()
    
    termo = get_object_or_404(Termo, id=termo_id)
    termo_data = {
        'projeto_id': termo.projeto.id,
        'projeto_nome': termo.projeto.nome,
        'projeto_index': termo.projeto.prefix,
        'id': termo.id,
        'nome': termo.descritivo,
        'busca': termo.busca,
        'busca_complementar': termo.busca_complementar,
        'idioma': termo.language,
        'status': termo.status if termo.projeto.status == 'A' else termo.projeto.status
    }
    
    return HttpResponse(json.dumps(termo_data), content_type='application/json')


def processo(request, processo_id):
    auth = request.headers.get('auth','')
    if not settings.AUTH_KEYS.get(auth):
        return HttpResponseForbidden()
    objeto = get_object_or_404(Processamento, id=processo_id)
    record = {'dt': str(objeto.dt), 'count': objeto.tot_registros,
              'tipo': objeto.get_tipo_display(),
              'status': objeto.get_status_display()}
    return HttpResponse(json.dumps(record), content_type='application/json')


def canais_telegram(request: HttpRequest):
    lista = []
    for canal in Canal.objects.filter(status=Canal.Status.ATIVO):
        record = {'channel': canal.username, 'id': canal.id_numerico, 'access_hash': canal.access_hash}
        lista.append(record)
    return HttpResponse(json.dumps(lista), content_type='application/json')


def processo_rede_get(request: HttpRequest, termo_id: int, rede_id: int):
    record = TermoStatus.objects.filter(termo_id=termo_id, rede_id=rede_id).first()
    if record:
        result = record.ult_processo or 0
    else:
        result = 0
    return HttpResponse(json.dumps(result), content_type='application/json')


# atualiza o ult_processo a partir do último registro processado no datalake
# quando processo for 'E', deve-se registrar que o processamento não foi bem sucedido
# A API retorna o status do Termo para a rede indicada.
@csrf_exempt
def processo_rede_set(request: HttpRequest, termo_id: int, rede_id: int, processo: str):
    # auth = request.headers.get('auth', '')
    # if not settings.AUTH_KEYS.get(auth):
    #     return HttpResponseForbidden()
    record, _ = TermoStatus.objects.get_or_create(termo_id=termo_id, rede_id=rede_id, defaults={'ult_processo': 0})
    if processo == 'E':
        record.status = 'E'
    else:
        record.ult_processo = int(processo)
        record.status = 'A'
    record.save()
    return HttpResponse(json.dumps(record.status), content_type='application/json')


# Checkpoint do Mage ao terminar um termo do YouTube: grava até onde a coleta chegou (dt_final) e
# registra um Processamento. "limite" (a busca estourou o máximo de registros) leva o termo a 'I'; enquanto
# estiver em 'I', ult_data só recua e, ao terminar, pula para o topo da busca que estourou (Decisão 10).
@csrf_exempt
@require_POST
def youtube_proc(request: HttpRequest, termo_id: int):
    auth = request.headers.get('auth', '')
    if not settings.AUTH_KEYS.get(auth):
        return HttpResponseForbidden()
    termo = get_object_or_404(Termo, id=termo_id)
    try:
        payload = json.loads(request.body)
        tot = payload['tot_registros']
        dt_final = parse_datetime(payload['dt_final'])
        limite = payload.get('limite', False)
        busca_fim = None
        if payload.get('busca_fim') is not None:
            busca_fim = parse_datetime(payload['busca_fim'])
            if busca_fim is None or timezone.is_naive(busca_fim):
                raise ValueError
        if (not isinstance(tot, int) or isinstance(tot, bool) or tot < 0
                or dt_final is None or timezone.is_naive(dt_final) or not isinstance(limite, bool)):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return HttpResponseBadRequest('payload inválido')

    with transaction.atomic():
        status, _ = TermoStatus.objects.select_for_update().get_or_create(termo=termo, rede_id=REDE_YOUTUBE)
        em_atraso = status.status == 'I'
        if limite and not em_atraso:
            # 1º estouro: guarda o início da faixa buscada (o ult_data de antes deste POST) e o topo
            status.inicio_pendente = status.ult_data or termo.dtinicio
            status.topo = busca_fim or fim_busca_youtube(termo, timezone.now())
            status.ult_data = dt_final
        elif limite:
            # novo estouro dentro do atraso: só recua
            status.ult_data = dt_final
        elif em_atraso:
            # o atraso terminou: pula para o topo já coletado (registros antigos, sem topo, usam dt_final)
            status.ult_data = status.topo or dt_final
            status.inicio_pendente = status.topo = None
        else:
            status.ult_data = dt_final
        if limite:
            status.status = 'I'
        elif termo.dtfinal and status.ult_data >= termo.dtfinal:
            status.status = 'C'
        else:
            status.status = 'A'
        status.save()
        Processamento.objects.create(dt=timezone.now(), tipo=PROC_YOUTUBE, termo=termo,
                                     status=Processamento.Status.CONCLUIDO, tot_registros=tot)
    if limite:
        logger.warning('youtube_proc: termo %s atingiu o limite em %s (%s registros)',
                       termo_id, iso_utc(dt_final), tot)
    return JsonResponse({'status': status.status, 'ult_data': iso_utc(status.ult_data)})
