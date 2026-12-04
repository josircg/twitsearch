"""Testes da API da coleta do YouTube: GET /api/termos/3 e POST /api/youtube_proc/<id> (issue #49)."""
import json
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core.models import (PROC_YOUTUBE, REDE_YOUTUBE, Processamento, Projeto, Rede, Termo, TermoStatus)
from telegram.models import Canal, Lista
from twitsearch.test_credentials import CHAVE_API, SENHA_USUARIO

UTC = dt_timezone.utc
BRASILIA = ZoneInfo('America/Sao_Paulo')
# "agora" fixo, para que as janelas sejam determinísticas
AGORA = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)


def iso(dt):
    return dt.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')


@override_settings(AUTH_KEYS={CHAVE_API: True})
class BaseYoutubeApi(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.rede_twitter = Rede.objects.create(id=2, nome='Twitter')
        cls.rede_youtube = Rede.objects.create(id=REDE_YOUTUBE, nome='YouTube')
        cls.rede_telegram = Rede.objects.create(id=4, nome='Telegram')
        cls.user = User.objects.create_user('ana', password=SENHA_USUARIO)

    def cria_projeto(self, nome='P', status='A', redes=None, prefix=''):
        projeto = Projeto.objects.create(nome=nome, objetivo='obj', usuario=self.user, status=status, prefix=prefix)
        projeto.redes.set(redes or [self.rede_youtube])
        return projeto

    def cria_termo(self, projeto, dtinicio=None, dtfinal=None, **kwargs):
        return Termo.objects.create(projeto=projeto, busca=kwargs.pop('busca', 'busca'),
                                    dtinicio=dtinicio or AGORA - timedelta(days=10), dtfinal=dtfinal, **kwargs)

    def get_termos(self, rede_id=REDE_YOUTUBE, auth=CHAVE_API):
        with patch('django.utils.timezone.now', return_value=AGORA):
            resposta = self.client.get(f'/api/termos/{rede_id}', HTTP_AUTH=auth)
        self.assertEqual(resposta.status_code, 200)
        return json.loads(resposta.content)


class TermosYoutubeTests(BaseYoutubeApi):

    def setUp(self):
        self.projeto = self.cria_projeto()

    def test_sem_auth_retorna_403(self):
        resposta = self.client.get(f'/api/termos/{REDE_YOUTUBE}')
        self.assertEqual(resposta.status_code, 403)

    def test_sem_termostatus_usa_dtinicio_e_status_ativo(self):
        inicio = AGORA - timedelta(days=5)
        termo = self.cria_termo(self.projeto, dtinicio=inicio)
        lista = self.get_termos()
        self.assertEqual(len(lista), 1)
        item = lista[0]
        self.assertEqual(item['id'], termo.id)
        self.assertEqual(item['busca_inicio'], iso(inicio))
        self.assertEqual(item['busca_fim'], iso(AGORA))
        self.assertEqual(item['status'], 'A')

    def test_termostatus_com_ult_data_define_o_inicio(self):
        termo = self.cria_termo(self.projeto, dtinicio=AGORA - timedelta(days=30))
        ult_data = AGORA - timedelta(days=2, hours=3)
        TermoStatus.objects.create(termo=termo, rede=self.rede_youtube, status='A', ult_data=ult_data)
        item = self.get_termos()[0]
        self.assertEqual(item['busca_inicio'], iso(ult_data))
        self.assertEqual(item['status'], 'A')

    def test_termostatus_sem_ult_data_usa_dtinicio(self):
        inicio = AGORA - timedelta(days=7)
        termo = self.cria_termo(self.projeto, dtinicio=inicio)
        TermoStatus.objects.create(termo=termo, rede=self.rede_youtube, status='A', ult_data=None)
        item = self.get_termos()[0]
        self.assertEqual(item['busca_inicio'], iso(inicio))
        self.assertEqual(item['status'], 'A')

    def test_termostatus_interrompido_busca_do_dtinicio_ate_ult_data(self):
        inicio = AGORA - timedelta(days=30)
        ult_data = AGORA - timedelta(days=4, hours=2)
        termo = self.cria_termo(self.projeto, dtinicio=inicio)
        TermoStatus.objects.create(termo=termo, rede=self.rede_youtube, status='I', ult_data=ult_data)
        item = self.get_termos()[0]
        self.assertEqual(item['busca_inicio'], iso(inicio))
        self.assertEqual(item['busca_fim'], iso(ult_data))
        self.assertEqual(item['status'], 'I')

    def test_termostatus_interrompido_com_inicio_pendente_busca_dele_ate_ult_data(self):
        inicio = AGORA - timedelta(days=30)
        pendente = AGORA - timedelta(days=12)
        ult_data = AGORA - timedelta(days=4, hours=2)
        termo = self.cria_termo(self.projeto, dtinicio=inicio)
        TermoStatus.objects.create(termo=termo, rede=self.rede_youtube, status='I', ult_data=ult_data,
                                   inicio_pendente=pendente, topo=AGORA - timedelta(days=1))
        item = self.get_termos()[0]
        self.assertEqual(item['busca_inicio'], iso(pendente))
        self.assertEqual(item['busca_fim'], iso(ult_data))
        self.assertEqual(item['status'], 'I')

    def test_termostatus_interrompido_com_ult_data_ate_inicio_pendente_fica_fora(self):
        pendente = AGORA - timedelta(days=12)
        termo = self.cria_termo(self.projeto, dtinicio=AGORA - timedelta(days=30))
        TermoStatus.objects.create(termo=termo, rede=self.rede_youtube, status='I', ult_data=pendente,
                                   inicio_pendente=pendente)
        self.assertEqual(self.get_termos(), [])

    def test_inicio_pendente_e_ignorado_fora_do_status_interrompido(self):
        termo = self.cria_termo(self.projeto, dtinicio=AGORA - timedelta(days=30))
        ult_data = AGORA - timedelta(days=2)
        TermoStatus.objects.create(termo=termo, rede=self.rede_youtube, status='A', ult_data=ult_data,
                                   inicio_pendente=AGORA - timedelta(days=12))
        item = self.get_termos()[0]
        self.assertEqual(item['busca_inicio'], iso(ult_data))
        self.assertEqual(item['busca_fim'], iso(AGORA))

    def test_termostatus_interrompido_ignora_a_dtfinal_do_termo(self):
        inicio = AGORA - timedelta(days=30)
        ult_data = AGORA - timedelta(days=4)
        termo = self.cria_termo(self.projeto, dtinicio=inicio, dtfinal=AGORA - timedelta(days=1))
        TermoStatus.objects.create(termo=termo, rede=self.rede_youtube, status='I', ult_data=ult_data)
        item = self.get_termos()[0]
        self.assertEqual(item['busca_inicio'], iso(inicio))
        self.assertEqual(item['busca_fim'], iso(ult_data))

    def test_termostatus_interrompido_com_ult_data_ate_dtinicio_fica_fora(self):
        inicio = AGORA - timedelta(days=10)
        t1 = self.cria_termo(self.projeto, dtinicio=inicio)
        t2 = self.cria_termo(self.projeto, dtinicio=inicio)
        TermoStatus.objects.create(termo=t1, rede=self.rede_youtube, status='I', ult_data=inicio)
        TermoStatus.objects.create(termo=t2, rede=self.rede_youtube, status='I',
                                   ult_data=inicio - timedelta(hours=1))
        self.assertEqual(self.get_termos(), [])

    def test_termostatus_interrompido_sem_ult_data_cai_no_caso_normal(self):
        inicio = AGORA - timedelta(days=7)
        termo = self.cria_termo(self.projeto, dtinicio=inicio)
        TermoStatus.objects.create(termo=termo, rede=self.rede_youtube, status='I', ult_data=None)
        item = self.get_termos()[0]
        self.assertEqual(item['busca_inicio'], iso(inicio))
        self.assertEqual(item['busca_fim'], iso(AGORA))
        self.assertEqual(item['status'], 'I')

    def test_busca_fim_sem_dtfinal_e_agora(self):
        self.cria_termo(self.projeto)
        self.assertEqual(self.get_termos()[0]['busca_fim'], iso(AGORA))

    def test_busca_fim_com_dtfinal_no_futuro_e_agora(self):
        self.cria_termo(self.projeto, dtfinal=AGORA + timedelta(days=3))
        self.assertEqual(self.get_termos()[0]['busca_fim'], iso(AGORA))

    def test_busca_fim_com_dtfinal_no_passado_e_a_dtfinal(self):
        final = AGORA - timedelta(days=2)
        self.cria_termo(self.projeto, dtinicio=AGORA - timedelta(days=10), dtfinal=final)
        self.assertEqual(self.get_termos()[0]['busca_fim'], iso(final))

    def test_formato_rfc3339_utc_converte_o_fuso(self):
        # 22h de Brasília (UTC-3) viram 01h do dia seguinte em UTC
        inicio = datetime(2026, 11, 20, 22, 0, 0, tzinfo=BRASILIA)
        self.cria_termo(self.projeto, dtinicio=inicio)
        item = self.get_termos()[0]
        self.assertEqual(item['busca_inicio'], '2026-11-21T01:00:00Z')
        self.assertRegex(item['busca_fim'], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')

    def test_dtinicio_e_dtfinal_antigos_continuam_no_formato_de_data(self):
        inicio = datetime(2026, 11, 20, 10, 0, 0, tzinfo=BRASILIA)
        final = datetime(2026, 11, 25, 10, 0, 0, tzinfo=BRASILIA)
        com_final = self.cria_termo(self.projeto, dtinicio=inicio, dtfinal=final)
        sem_final = self.cria_termo(self.projeto, dtinicio=inicio)
        por_id = {item['id']: item for item in self.get_termos()}
        self.assertEqual(por_id[com_final.id]['dtinicio'], '2026-11-20')
        self.assertEqual(por_id[com_final.id]['dtfinal'], '2026-11-25')
        self.assertEqual(por_id[sem_final.id]['dtinicio'], '2026-11-20')
        self.assertIsNone(por_id[sem_final.id]['dtfinal'])

    def test_termo_com_ult_data_igual_ou_maior_que_dtfinal_fica_fora(self):
        final = AGORA - timedelta(days=2)
        t1 = self.cria_termo(self.projeto, dtinicio=AGORA - timedelta(days=10), dtfinal=final)
        t2 = self.cria_termo(self.projeto, dtinicio=AGORA - timedelta(days=10), dtfinal=final)
        TermoStatus.objects.create(termo=t1, rede=self.rede_youtube, status='C', ult_data=final)
        TermoStatus.objects.create(termo=t2, rede=self.rede_youtube, status='C', ult_data=final + timedelta(hours=1))
        self.assertEqual(self.get_termos(), [])

    def test_termo_com_dtfinal_antes_do_dtinicio_fica_fora(self):
        self.cria_termo(self.projeto, dtinicio=AGORA - timedelta(days=1), dtfinal=AGORA - timedelta(days=5))
        self.assertEqual(self.get_termos(), [])

    def test_termo_com_dtinicio_no_futuro_fica_fora(self):
        self.cria_termo(self.projeto, dtinicio=AGORA + timedelta(days=1))
        self.assertEqual(self.get_termos(), [])

    def test_termo_concluido_com_dtfinal_aumentada_volta_como_ativo(self):
        final_antiga = AGORA - timedelta(days=5)
        termo = self.cria_termo(self.projeto, dtinicio=AGORA - timedelta(days=20), dtfinal=final_antiga)
        TermoStatus.objects.create(termo=termo, rede=self.rede_youtube, status='C', ult_data=final_antiga)
        self.assertEqual(self.get_termos(), [])

        termo.dtfinal = AGORA - timedelta(days=1)
        termo.save()
        lista = self.get_termos()
        self.assertEqual(len(lista), 1)
        self.assertEqual(lista[0]['status'], 'A')
        self.assertEqual(lista[0]['busca_inicio'], iso(final_antiga))
        self.assertEqual(lista[0]['busca_fim'], iso(termo.dtfinal))

    def test_projeto_concluido_ou_interrompido_fica_fora(self):
        for status in ('C', 'I'):
            projeto = self.cria_projeto(nome=f'P{status}', status=status)
            self.cria_termo(projeto)
        self.assertEqual(self.get_termos(), [])

    def test_status_nao_usa_o_status_do_twitter(self):
        for status_twitter in ('C', 'E', 'X'):
            self.cria_termo(self.projeto, status=status_twitter)
        lista = self.get_termos()
        self.assertEqual(len(lista), 3)
        self.assertEqual({item['status'] for item in lista}, {'A'})

    def test_chaves_do_item(self):
        self.cria_termo(self.projeto, descritivo='desc', busca='a OR b', busca_complementar='c', language='pt')
        item = self.get_termos()[0]
        self.assertEqual(set(item), {
            'projeto_id', 'projeto_nome', 'projeto_index', 'id', 'nome', 'busca', 'busca_complementar',
            'idioma', 'dtinicio', 'dtfinal', 'busca_inicio', 'busca_fim', 'canais', 'status', 'ult_processo'})
        self.assertEqual(item['busca'], 'a OR b')
        self.assertEqual(item['idioma'], 'pt')

    def test_status_de_outra_rede_nao_vale_no_youtube(self):
        termo = self.cria_termo(self.projeto)
        TermoStatus.objects.create(termo=termo, rede=self.rede_telegram, status='E', ult_data=AGORA)
        item = self.get_termos()[0]
        self.assertEqual(item['status'], 'A')
        self.assertEqual(item['busca_inicio'], iso(termo.dtinicio))

    def test_numero_de_consultas_nao_cresce_com_os_termos(self):
        for _ in range(3):
            self.cria_termo(self.projeto)
        with self.assertNumQueries(2):
            self.get_termos()
        for _ in range(5):
            self.cria_termo(self.projeto)
        with self.assertNumQueries(2):
            self.get_termos()


class OrdemTermosYoutubeTests(BaseYoutubeApi):

    def setUp(self):
        self.projeto = self.cria_projeto()

    def processa(self, termo, dt, tipo=PROC_YOUTUBE):
        return Processamento.objects.create(dt=dt, tipo=tipo, termo=termo, status=Processamento.Status.CONCLUIDO)

    def test_ordena_pelo_ultimo_processamento_do_mais_antigo_ao_mais_novo(self):
        t1, t2, t3, t4 = [self.cria_termo(self.projeto) for _ in range(4)]
        # t1: processado há muito tempo e de novo agora (vale o último); t2: mais antigo;
        # t3: nunca processado; t4: intermediário
        self.processa(t1, AGORA - timedelta(days=5))
        self.processa(t1, AGORA - timedelta(hours=1))
        self.processa(t2, AGORA - timedelta(days=3))
        self.processa(t4, AGORA - timedelta(days=2))
        ids = [item['id'] for item in self.get_termos()]
        self.assertEqual(ids, [t3.id, t2.id, t4.id, t1.id])

    def test_nunca_processados_ordenam_por_id(self):
        t1, t2, t3 = [self.cria_termo(self.projeto) for _ in range(3)]
        self.processa(t2, AGORA - timedelta(days=1))
        self.assertEqual([item['id'] for item in self.get_termos()], [t1.id, t3.id, t2.id])

    def test_processamento_de_outro_tipo_nao_conta(self):
        t1, t2 = self.cria_termo(self.projeto), self.cria_termo(self.projeto)
        self.processa(t1, AGORA - timedelta(days=1), tipo='T')
        self.processa(t2, AGORA - timedelta(days=2))
        # t1 nunca foi processado no YouTube, então vem primeiro
        self.assertEqual([item['id'] for item in self.get_termos()], [t1.id, t2.id])

    def test_ordem_nao_depende_do_projeto(self):
        outro = self.cria_projeto(nome='Outro')
        t1 = self.cria_termo(self.projeto)
        t2 = self.cria_termo(outro)
        t3 = self.cria_termo(self.projeto)
        self.processa(t1, AGORA - timedelta(hours=1))
        self.processa(t3, AGORA - timedelta(hours=2))
        self.assertEqual([item['id'] for item in self.get_termos()], [t2.id, t3.id, t1.id])


class OutrasRedesInalteradasTests(BaseYoutubeApi):

    def test_twitter_nao_traz_as_chaves_novas(self):
        projeto = self.cria_projeto(redes=[self.rede_twitter, self.rede_youtube])
        termo = self.cria_termo(projeto, status='E')
        lista = self.get_termos(rede_id=2)
        self.assertEqual(len(lista), 1)
        self.assertNotIn('busca_inicio', lista[0])
        self.assertNotIn('busca_fim', lista[0])
        self.assertEqual(lista[0]['id'], termo.id)
        self.assertEqual(lista[0]['status'], 'E')
        self.assertIsNone(lista[0]['ult_processo'])
        self.assertIsNone(lista[0]['canais'])

    def test_twitter_nao_filtra_por_janela_e_so_exclui_projetos_concluidos(self):
        projeto = self.cria_projeto(redes=[self.rede_twitter], status='I')
        concluido = self.cria_projeto(nome='C', redes=[self.rede_twitter], status='C')
        self.cria_termo(projeto, dtinicio=AGORA + timedelta(days=1))
        self.cria_termo(concluido)
        lista = self.get_termos(rede_id=2)
        self.assertEqual(len(lista), 1)
        self.assertEqual(lista[0]['status'], 'I')  # status do projeto interrompido, como hoje

    def test_telegram_sem_lista_de_canais_continua_ignorado(self):
        projeto = self.cria_projeto(redes=[self.rede_telegram])
        self.cria_termo(projeto)
        self.assertEqual(self.get_termos(rede_id=4), [])

    def test_telegram_com_lista_de_canais_nao_traz_as_chaves_novas(self):
        lista_canais = Lista.objects.create(nome='L', dono=self.user)
        canal = Canal.objects.create(username='canal_a', id_numerico=123, status='A')
        lista_canais.canais.add(canal)
        projeto = self.cria_projeto(redes=[self.rede_telegram])
        projeto.lista_canais = lista_canais
        projeto.save()
        termo = self.cria_termo(projeto)
        TermoStatus.objects.create(termo=termo, rede=self.rede_telegram, status='A', ult_processo=10)
        lista = self.get_termos(rede_id=4)
        self.assertEqual(len(lista), 1)
        self.assertNotIn('busca_inicio', lista[0])
        self.assertNotIn('busca_fim', lista[0])
        self.assertEqual(lista[0]['canais'], ['canal_a'])
        self.assertEqual(lista[0]['ult_processo'], 10)
        self.assertEqual(lista[0]['status'], 'A')


class YoutubeProcTests(BaseYoutubeApi):

    def setUp(self):
        self.projeto = self.cria_projeto()
        self.termo = self.cria_termo(self.projeto, dtinicio=AGORA - timedelta(days=30))
        self.url = reverse('youtube_proc', args=[self.termo.id])

    def post(self, dados, url=None, auth=CHAVE_API, bruto=False):
        corpo = dados if bruto else json.dumps(dados)
        extras = {'HTTP_AUTH': auth} if auth is not None else {}
        with patch('django.utils.timezone.now', return_value=AGORA):
            return self.client.post(url or self.url, data=corpo, content_type='application/json', **extras)

    def status_youtube(self):
        return TermoStatus.objects.get(termo=self.termo, rede_id=REDE_YOUTUBE)

    # --- método e autenticação ---

    def test_get_retorna_405(self):
        resposta = self.client.get(self.url, HTTP_AUTH=CHAVE_API)
        self.assertEqual(resposta.status_code, 405)

    def test_get_sem_auth_retorna_405_antes_da_checagem_de_auth(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_sem_auth_retorna_403(self):
        resposta = self.post({'tot_registros': 1, 'dt_final': '2026-11-20T00:00:00Z'}, auth=None)
        self.assertEqual(resposta.status_code, 403)
        self.assertFalse(TermoStatus.objects.exists())

    def test_auth_invalida_retorna_403(self):
        resposta = self.post({'tot_registros': 1, 'dt_final': '2026-11-20T00:00:00Z'}, auth=CHAVE_API + 'x')
        self.assertEqual(resposta.status_code, 403)
        self.assertFalse(Processamento.objects.exists())

    def test_nao_exige_csrf(self):
        cliente = Client(enforce_csrf_checks=True)
        resposta = cliente.post(self.url, data=json.dumps({'tot_registros': 0, 'dt_final': '2026-11-20T00:00:00Z'}),
                                content_type='application/json', HTTP_AUTH=CHAVE_API)
        self.assertEqual(resposta.status_code, 200)

    # --- payload inválido ---

    def test_payload_invalido_retorna_400(self):
        validos = {'tot_registros': 3, 'dt_final': '2026-11-20T00:00:00Z'}
        invalidos = [
            ('{nao e json', True),
            ('', True),
            ('[1, 2]', True),
            ('null', True),
            ({'dt_final': validos['dt_final']}, False),            # sem tot_registros
            ({'tot_registros': 3}, False),                          # sem dt_final
            ({**validos, 'tot_registros': -1}, False),
            ({**validos, 'tot_registros': 'abc'}, False),
            ({**validos, 'tot_registros': '3'}, False),
            ({**validos, 'tot_registros': 1.5}, False),
            ({**validos, 'tot_registros': True}, False),
            ({**validos, 'tot_registros': None}, False),
            ({**validos, 'dt_final': '2026-11-20T00:00:00'}, False),   # sem fuso
            ({**validos, 'dt_final': '2026-11-20'}, False),
            ({**validos, 'dt_final': 'ontem'}, False),
            ({**validos, 'dt_final': 20261120}, False),
            ({**validos, 'dt_final': None}, False),
            ({**validos, 'dt_final': '2026-13-45T00:00:00Z'}, False),
            ({**validos, 'limite': 'true'}, False),
            ({**validos, 'limite': 1}, False),
            ({**validos, 'limite': 0}, False),
            ({**validos, 'limite': None}, False),
            ({**validos, 'limite': []}, False),
            ({**validos, 'busca_fim': '2026-11-20T00:00:00'}, False),  # sem fuso
            ({**validos, 'busca_fim': '2026-11-20'}, False),
            ({**validos, 'busca_fim': 'ontem'}, False),
            ({**validos, 'busca_fim': 20261120}, False),
            ({**validos, 'busca_fim': ''}, False),
            ({**validos, 'busca_fim': '2026-13-45T00:00:00Z'}, False),
        ]
        for dados, bruto in invalidos:
            with self.subTest(dados=dados):
                resposta = self.post(dados, bruto=bruto)
                self.assertEqual(resposta.status_code, 400)
        self.assertFalse(TermoStatus.objects.exists())
        self.assertFalse(Processamento.objects.exists())

    def test_termo_inexistente_retorna_404(self):
        url = reverse('youtube_proc', args=[self.termo.id + 999])
        resposta = self.post({'tot_registros': 1, 'dt_final': '2026-11-20T00:00:00Z'}, url=url)
        self.assertEqual(resposta.status_code, 404)

    def test_tot_registros_zero_e_valido(self):
        resposta = self.post({'tot_registros': 0, 'dt_final': '2026-11-20T00:00:00Z'})
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(Processamento.objects.get().tot_registros, 0)

    # --- efeito ---

    def test_primeiro_post_cria_termostatus_e_processamento(self):
        resposta = self.post({'tot_registros': 42, 'dt_final': '2026-11-20T03:00:00Z'})
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(json.loads(resposta.content), {'status': 'A', 'ult_data': '2026-11-20T03:00:00Z'})

        status = self.status_youtube()
        self.assertEqual(status.status, 'A')
        self.assertEqual(status.ult_data, datetime(2026, 11, 20, 3, 0, 0, tzinfo=UTC))

        proc = Processamento.objects.get()
        self.assertEqual(proc.tipo, PROC_YOUTUBE)
        self.assertEqual(proc.tipo, 'Y')
        self.assertEqual(proc.status, Processamento.Status.CONCLUIDO)
        self.assertEqual(proc.tot_registros, 42)
        self.assertEqual(proc.termo, self.termo)
        self.assertEqual(proc.dt, AGORA)

    def test_dt_final_com_offset_e_normalizada_para_utc(self):
        resposta = self.post({'tot_registros': 1, 'dt_final': '2026-11-20T00:00:00-03:00'})
        self.assertEqual(json.loads(resposta.content)['ult_data'], '2026-11-20T03:00:00Z')

    def test_reutiliza_termostatus_existente_sem_duplicar(self):
        TermoStatus.objects.create(termo=self.termo, rede=self.rede_youtube, status='A', ult_data=None)
        self.post({'tot_registros': 1, 'dt_final': '2026-11-20T00:00:00Z'})
        self.assertEqual(TermoStatus.objects.filter(termo=self.termo, rede_id=REDE_YOUTUBE).count(), 1)
        self.assertEqual(self.status_youtube().ult_data, datetime(2026, 11, 20, tzinfo=UTC))

    def test_nao_mexe_no_termostatus_de_outras_redes(self):
        outro = TermoStatus.objects.create(termo=self.termo, rede=self.rede_telegram, status='A', ult_processo=7)
        self.post({'tot_registros': 1, 'dt_final': '2026-11-20T00:00:00Z'})
        outro.refresh_from_db()
        self.assertIsNone(outro.ult_data)
        self.assertEqual(outro.ult_processo, 7)

    def test_dt_final_maior_avanca_a_data(self):
        self.post({'tot_registros': 1, 'dt_final': '2026-11-20T00:00:00Z'})
        resposta = self.post({'tot_registros': 1, 'dt_final': '2026-11-27T00:00:00Z'})
        self.assertEqual(json.loads(resposta.content)['ult_data'], '2026-11-27T00:00:00Z')
        self.assertEqual(self.status_youtube().ult_data, datetime(2026, 11, 27, tzinfo=UTC))

    def test_dt_final_anterior_recua_a_data_e_cria_processamento(self):
        self.post({'tot_registros': 5, 'dt_final': '2026-11-27T00:00:00Z'})
        resposta = self.post({'tot_registros': 9, 'dt_final': '2026-11-20T00:00:00Z'})
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(json.loads(resposta.content)['ult_data'], '2026-11-20T00:00:00Z')
        self.assertEqual(self.status_youtube().ult_data, datetime(2026, 11, 20, tzinfo=UTC))
        self.assertEqual(Processamento.objects.filter(termo=self.termo).count(), 2)
        self.assertEqual(sorted(Processamento.objects.values_list('tot_registros', flat=True)), [5, 9])

    def test_reenvio_do_mesmo_dt_final_mantem_a_data(self):
        self.post({'tot_registros': 5, 'dt_final': '2026-11-27T00:00:00Z'})
        self.post({'tot_registros': 5, 'dt_final': '2026-11-27T00:00:00Z'})
        self.assertEqual(self.status_youtube().ult_data, datetime(2026, 11, 27, tzinfo=UTC))

    # --- status A / C ---

    def test_dtfinal_nula_fica_sempre_ativo(self):
        resposta = self.post({'tot_registros': 1, 'dt_final': '2030-01-01T00:00:00Z'})
        self.assertEqual(json.loads(resposta.content)['status'], 'A')
        self.assertEqual(self.status_youtube().status, 'A')

    def test_dt_final_antes_da_dtfinal_do_termo_fica_ativo(self):
        self.termo.dtfinal = datetime(2026, 11, 25, tzinfo=UTC)
        self.termo.save()
        resposta = self.post({'tot_registros': 1, 'dt_final': '2026-11-24T23:59:59Z'})
        self.assertEqual(json.loads(resposta.content)['status'], 'A')

    def test_dt_final_igual_a_dtfinal_conclui(self):
        self.termo.dtfinal = datetime(2026, 11, 25, tzinfo=UTC)
        self.termo.save()
        resposta = self.post({'tot_registros': 1, 'dt_final': '2026-11-25T00:00:00Z'})
        self.assertEqual(json.loads(resposta.content)['status'], 'C')
        self.assertEqual(self.status_youtube().status, 'C')

    def test_dt_final_depois_da_dtfinal_conclui(self):
        self.termo.dtfinal = datetime(2026, 11, 25, tzinfo=UTC)
        self.termo.save()
        resposta = self.post({'tot_registros': 1, 'dt_final': '2026-11-28T00:00:00Z'})
        self.assertEqual(json.loads(resposta.content)['status'], 'C')

    def test_dt_final_anterior_reabre_termo_concluido(self):
        self.termo.dtfinal = datetime(2026, 11, 25, tzinfo=UTC)
        self.termo.save()
        self.post({'tot_registros': 1, 'dt_final': '2026-11-26T00:00:00Z'})
        self.assertEqual(self.status_youtube().status, 'C')
        resposta = self.post({'tot_registros': 1, 'dt_final': '2026-11-20T00:00:00Z'})
        self.assertEqual(json.loads(resposta.content)['status'], 'A')

    def test_termo_concluido_sai_do_get_termos(self):
        self.termo.dtinicio = AGORA - timedelta(days=10)
        self.termo.dtfinal = AGORA - timedelta(days=3)
        self.termo.save()
        self.assertEqual([item['id'] for item in self.get_termos()], [self.termo.id])

        resposta = self.post({'tot_registros': 10, 'dt_final': iso(self.termo.dtfinal)})
        self.assertEqual(json.loads(resposta.content)['status'], 'C')
        self.assertEqual(self.get_termos(), [])

    def test_avanco_do_checkpoint_muda_o_busca_inicio_do_get_termos(self):
        self.post({'tot_registros': 10, 'dt_final': '2026-11-22T00:00:00Z'})
        item = self.get_termos()[0]
        self.assertEqual(item['busca_inicio'], '2026-11-22T00:00:00Z')
        self.assertEqual(item['status'], 'A')

    # --- limite (status 'I') ---

    def test_limite_verdadeiro_leva_o_termo_a_interrompido(self):
        resposta = self.post({'tot_registros': 500, 'dt_final': '2026-11-20T00:00:00Z', 'limite': True})
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(json.loads(resposta.content), {'status': 'I', 'ult_data': '2026-11-20T00:00:00Z'})
        self.assertEqual(self.status_youtube().status, 'I')

    def test_limite_verdadeiro_vale_mesmo_com_dt_final_maior_ou_igual_a_dtfinal(self):
        self.termo.dtfinal = datetime(2026, 11, 25, tzinfo=UTC)
        self.termo.save()
        for dt_final in ('2026-11-25T00:00:00Z', '2026-11-28T00:00:00Z'):
            with self.subTest(dt_final=dt_final):
                resposta = self.post({'tot_registros': 500, 'dt_final': dt_final, 'limite': True})
                self.assertEqual(json.loads(resposta.content)['status'], 'I')
                self.assertEqual(self.status_youtube().status, 'I')

    def test_limite_falso_ou_ausente_mantem_o_comportamento_normal(self):
        self.termo.dtfinal = datetime(2026, 11, 25, tzinfo=UTC)
        self.termo.save()
        resposta = self.post({'tot_registros': 1, 'dt_final': '2026-11-24T00:00:00Z', 'limite': False})
        self.assertEqual(json.loads(resposta.content)['status'], 'A')
        resposta = self.post({'tot_registros': 1, 'dt_final': '2026-11-25T00:00:00Z'})
        self.assertEqual(json.loads(resposta.content)['status'], 'C')

    def test_post_sem_limite_tira_o_termo_de_interrompido(self):
        TermoStatus.objects.create(termo=self.termo, rede=self.rede_youtube, status='I',
                                   ult_data=datetime(2026, 11, 20, tzinfo=UTC))
        resposta = self.post({'tot_registros': 3, 'dt_final': '2026-11-20T00:00:00Z'})
        self.assertEqual(json.loads(resposta.content)['status'], 'A')

    def test_campo_truncado_e_ignorado(self):
        resposta = self.post({'tot_registros': 1, 'dt_final': '2026-11-20T00:00:00Z', 'truncado': True})
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(json.loads(resposta.content)['status'], 'A')

    def test_sequencia_do_exemplo_da_issue(self):
        self.termo.dtinicio = datetime(2026, 11, 28, tzinfo=UTC)
        self.termo.save()
        inicio = iso(self.termo.dtinicio)
        topo = '2026-11-30T00:00:00Z'

        # 1ª execução: busca 28/11 -> 30/11, estoura o limite em 29/11 10:00
        item = self.get_termos()[0]
        self.assertEqual((item['busca_inicio'], item['busca_fim'], item['status']), (inicio, iso(AGORA), 'A'))
        self.post({'tot_registros': 500, 'dt_final': '2026-11-29T10:00:00Z', 'limite': True, 'busca_fim': topo})

        # 2ª execução: falta o trecho mais antigo, de dtinicio até 29/11 10:00
        item = self.get_termos()[0]
        self.assertEqual(item['busca_inicio'], inicio)
        self.assertEqual(item['busca_fim'], '2026-11-29T10:00:00Z')
        self.assertEqual(item['status'], 'I')
        resposta = self.post({'tot_registros': 120, 'dt_final': '2026-11-29T10:00:00Z', 'limite': False,
                              'busca_fim': '2026-11-29T10:00:00Z'})
        # o termo pula para o topo da busca que estourou
        self.assertEqual(json.loads(resposta.content), {'status': 'A', 'ult_data': topo})

        # 3ª execução: só do topo até agora
        item = self.get_termos()[0]
        self.assertEqual(item['busca_inicio'], topo)
        self.assertEqual(item['busca_fim'], iso(AGORA))
        self.assertEqual(item['status'], 'A')

    def test_sequencia_completa_ate_concluir(self):
        # termo de 01/06 a 01/07 (passado), sem TermoStatus
        self.termo.dtinicio = datetime(2026, 6, 1, tzinfo=UTC)
        self.termo.dtfinal = datetime(2026, 7, 1, tzinfo=UTC)
        self.termo.save()
        self.assertFalse(TermoStatus.objects.exists())

        item = self.get_termos()[0]
        self.assertEqual((item['busca_inicio'], item['busca_fim'], item['status']),
                         ('2026-06-01T00:00:00Z', '2026-07-01T00:00:00Z', 'A'))

        # 1º estouro: a busca foi de 01/06 a 01/07 e parou em 16/06
        resposta = self.post({'tot_registros': 500, 'dt_final': '2026-06-16T00:00:00Z', 'limite': True,
                              'busca_fim': '2026-07-01T00:00:00Z'})
        self.assertEqual(json.loads(resposta.content), {'status': 'I', 'ult_data': '2026-06-16T00:00:00Z'})
        item = self.get_termos()[0]
        self.assertEqual((item['busca_inicio'], item['busca_fim'], item['status']),
                         ('2026-06-01T00:00:00Z', '2026-06-16T00:00:00Z', 'I'))

        # a faixa 'I' estoura de novo: só recua
        self.post({'tot_registros': 500, 'dt_final': '2026-06-10T00:00:00Z', 'limite': True,
                   'busca_fim': '2026-06-16T00:00:00Z'})
        item = self.get_termos()[0]
        self.assertEqual((item['busca_inicio'], item['busca_fim'], item['status']),
                         ('2026-06-01T00:00:00Z', '2026-06-10T00:00:00Z', 'I'))
        status = self.status_youtube()
        self.assertEqual(status.inicio_pendente, datetime(2026, 6, 1, tzinfo=UTC))
        self.assertEqual(status.topo, datetime(2026, 7, 1, tzinfo=UTC))

        # a faixa 'I' termina sem estourar: ult_data = topo = dtfinal, e o termo conclui
        resposta = self.post({'tot_registros': 80, 'dt_final': '2026-06-10T00:00:00Z', 'limite': False,
                              'busca_fim': '2026-06-10T00:00:00Z'})
        self.assertEqual(json.loads(resposta.content), {'status': 'C', 'ult_data': '2026-07-01T00:00:00Z'})
        status = self.status_youtube()
        self.assertEqual(status.ult_data, datetime(2026, 7, 1, tzinfo=UTC))
        self.assertEqual(status.status, 'C')
        self.assertIsNone(status.inicio_pendente)
        self.assertIsNone(status.topo)
        self.assertEqual(self.get_termos(), [])

    def test_sequencia_com_ult_data_previo_usa_o_ult_data_como_inicio_pendente(self):
        # termo já em dia até 20/06: o estouro numa busca recente não pode refazer o histórico desde dtinicio
        self.termo.dtinicio = datetime(2026, 6, 1, tzinfo=UTC)
        self.termo.save()
        TermoStatus.objects.create(termo=self.termo, rede=self.rede_youtube, status='A',
                                   ult_data=datetime(2026, 6, 20, tzinfo=UTC))

        item = self.get_termos()[0]
        self.assertEqual((item['busca_inicio'], item['busca_fim']), ('2026-06-20T00:00:00Z', iso(AGORA)))
        self.post({'tot_registros': 500, 'dt_final': '2026-11-10T00:00:00Z', 'limite': True, 'busca_fim': iso(AGORA)})
        self.assertEqual(self.status_youtube().inicio_pendente, datetime(2026, 6, 20, tzinfo=UTC))

        item = self.get_termos()[0]
        self.assertEqual((item['busca_inicio'], item['busca_fim'], item['status']),
                         ('2026-06-20T00:00:00Z', '2026-11-10T00:00:00Z', 'I'))

        resposta = self.post({'tot_registros': 200, 'dt_final': '2026-11-10T00:00:00Z', 'busca_fim': iso(AGORA)})
        self.assertEqual(json.loads(resposta.content), {'status': 'A', 'ult_data': iso(AGORA)})
        # em dia: nada mais a buscar
        self.assertEqual(self.get_termos(), [])

    # --- transições do status 'I' (Decisão 10) ---

    def test_primeiro_estouro_grava_inicio_pendente_com_o_ult_data_anterior(self):
        anterior = datetime(2026, 11, 15, tzinfo=UTC)
        TermoStatus.objects.create(termo=self.termo, rede=self.rede_youtube, status='A', ult_data=anterior)
        self.post({'tot_registros': 500, 'dt_final': '2026-11-22T00:00:00Z', 'limite': True,
                   'busca_fim': '2026-11-29T00:00:00Z'})
        status = self.status_youtube()
        self.assertEqual(status.inicio_pendente, anterior)
        self.assertEqual(status.topo, datetime(2026, 11, 29, tzinfo=UTC))
        self.assertEqual(status.ult_data, datetime(2026, 11, 22, tzinfo=UTC))
        self.assertEqual(status.status, 'I')

    def test_primeiro_estouro_sem_ult_data_usa_dtinicio_como_inicio_pendente(self):
        self.post({'tot_registros': 500, 'dt_final': '2026-11-22T00:00:00Z', 'limite': True,
                   'busca_fim': '2026-11-29T00:00:00Z'})
        self.assertEqual(self.status_youtube().inicio_pendente, self.termo.dtinicio)

    def test_primeiro_estouro_com_termostatus_sem_ult_data_usa_dtinicio(self):
        TermoStatus.objects.create(termo=self.termo, rede=self.rede_youtube, status='A', ult_data=None)
        self.post({'tot_registros': 500, 'dt_final': '2026-11-22T00:00:00Z', 'limite': True})
        self.assertEqual(self.status_youtube().inicio_pendente, self.termo.dtinicio)

    def test_primeiro_estouro_sem_busca_fim_usa_agora_como_topo(self):
        self.post({'tot_registros': 500, 'dt_final': '2026-11-22T00:00:00Z', 'limite': True})
        self.assertEqual(self.status_youtube().topo, AGORA)

    def test_primeiro_estouro_sem_busca_fim_usa_a_dtfinal_passada_como_topo(self):
        self.termo.dtfinal = datetime(2026, 11, 25, tzinfo=UTC)
        self.termo.save()
        self.post({'tot_registros': 500, 'dt_final': '2026-11-22T00:00:00Z', 'limite': True})
        self.assertEqual(self.status_youtube().topo, datetime(2026, 11, 25, tzinfo=UTC))

    def test_primeiro_estouro_sem_busca_fim_com_dtfinal_futura_usa_agora(self):
        self.termo.dtfinal = AGORA + timedelta(days=5)
        self.termo.save()
        self.post({'tot_registros': 500, 'dt_final': '2026-11-22T00:00:00Z', 'limite': True})
        self.assertEqual(self.status_youtube().topo, AGORA)

    def test_busca_fim_nulo_e_ignorado(self):
        resposta = self.post({'tot_registros': 500, 'dt_final': '2026-11-22T00:00:00Z', 'limite': True,
                              'busca_fim': None})
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(self.status_youtube().topo, AGORA)

    def test_busca_fim_com_offset_e_normalizado_para_utc(self):
        self.post({'tot_registros': 500, 'dt_final': '2026-11-22T00:00:00Z', 'limite': True,
                   'busca_fim': '2026-11-29T00:00:00-03:00'})
        self.assertEqual(self.status_youtube().topo, datetime(2026, 11, 29, 3, tzinfo=UTC))

    def test_estouro_dentro_do_atraso_so_recua_ult_data(self):
        pendente = datetime(2026, 11, 1, tzinfo=UTC)
        topo = datetime(2026, 11, 29, tzinfo=UTC)
        TermoStatus.objects.create(termo=self.termo, rede=self.rede_youtube, status='I',
                                   ult_data=datetime(2026, 11, 20, tzinfo=UTC), inicio_pendente=pendente, topo=topo)
        resposta = self.post({'tot_registros': 500, 'dt_final': '2026-11-12T00:00:00Z', 'limite': True,
                              'busca_fim': '2026-11-20T00:00:00Z'})
        self.assertEqual(json.loads(resposta.content), {'status': 'I', 'ult_data': '2026-11-12T00:00:00Z'})
        status = self.status_youtube()
        self.assertEqual(status.inicio_pendente, pendente)
        self.assertEqual(status.topo, topo)

    def test_fim_do_atraso_pula_para_o_topo_e_limpa_os_campos(self):
        TermoStatus.objects.create(termo=self.termo, rede=self.rede_youtube, status='I',
                                   ult_data=datetime(2026, 11, 20, tzinfo=UTC),
                                   inicio_pendente=datetime(2026, 11, 1, tzinfo=UTC),
                                   topo=datetime(2026, 11, 29, tzinfo=UTC))
        resposta = self.post({'tot_registros': 30, 'dt_final': '2026-11-20T00:00:00Z'})
        self.assertEqual(json.loads(resposta.content), {'status': 'A', 'ult_data': '2026-11-29T00:00:00Z'})
        status = self.status_youtube()
        self.assertEqual(status.ult_data, datetime(2026, 11, 29, tzinfo=UTC))
        self.assertIsNone(status.inicio_pendente)
        self.assertIsNone(status.topo)

    def test_fim_do_atraso_conclui_quando_o_topo_alcanca_a_dtfinal(self):
        self.termo.dtfinal = datetime(2026, 11, 29, tzinfo=UTC)
        self.termo.save()
        TermoStatus.objects.create(termo=self.termo, rede=self.rede_youtube, status='I',
                                   ult_data=datetime(2026, 11, 20, tzinfo=UTC),
                                   inicio_pendente=datetime(2026, 11, 1, tzinfo=UTC),
                                   topo=datetime(2026, 11, 29, tzinfo=UTC))
        resposta = self.post({'tot_registros': 30, 'dt_final': '2026-11-20T00:00:00Z'})
        self.assertEqual(json.loads(resposta.content)['status'], 'C')

    def test_fim_do_atraso_sem_topo_registro_antigo_usa_dt_final(self):
        TermoStatus.objects.create(termo=self.termo, rede=self.rede_youtube, status='I',
                                   ult_data=datetime(2026, 11, 20, tzinfo=UTC))
        resposta = self.post({'tot_registros': 30, 'dt_final': '2026-11-20T00:00:00Z'})
        self.assertEqual(json.loads(resposta.content), {'status': 'A', 'ult_data': '2026-11-20T00:00:00Z'})
        status = self.status_youtube()
        self.assertIsNone(status.inicio_pendente)
        self.assertIsNone(status.topo)

    def test_sem_limite_fora_do_atraso_nao_mexe_nos_campos_novos(self):
        TermoStatus.objects.create(termo=self.termo, rede=self.rede_youtube, status='A',
                                   ult_data=datetime(2026, 11, 20, tzinfo=UTC))
        self.post({'tot_registros': 5, 'dt_final': '2026-11-25T00:00:00Z', 'busca_fim': '2026-11-25T00:00:00Z'})
        status = self.status_youtube()
        self.assertEqual(status.ult_data, datetime(2026, 11, 25, tzinfo=UTC))
        self.assertIsNone(status.inicio_pendente)
        self.assertIsNone(status.topo)

    # --- log do limite ---

    def test_limite_registra_aviso_no_log(self):
        with self.assertLogs('core.api', level='WARNING') as logs:
            self.post({'tot_registros': 500, 'dt_final': '2026-11-20T00:00:00Z', 'limite': True})
        saida = '\n'.join(logs.output)
        self.assertIn(str(self.termo.id), saida)
        self.assertIn('2026-11-20T00:00:00Z', saida)
        self.assertIn('500', saida)

    def test_sem_limite_nao_registra_aviso(self):
        with self.assertNoLogs('core.api', level='WARNING'):
            self.post({'tot_registros': 10, 'dt_final': '2026-11-20T00:00:00Z'})
            self.post({'tot_registros': 10, 'dt_final': '2026-11-21T00:00:00Z', 'limite': False})
