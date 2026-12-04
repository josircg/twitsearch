from datetime import datetime, timezone as dt_timezone

from django.contrib.auth.models import User
from django.test import TestCase

from core.models import Projeto, Rede, REDE_YOUTUBE, Termo, TermoStatus
from twitsearch.test_credentials import SENHA_USUARIO

REDE_TELEGRAM = 4
URL = '/admin/core/termostatus/'


def utc(*args):
    return datetime(*args, tzinfo=dt_timezone.utc)


class TermoStatusAdminTests(TestCase):
    """O admin do TermoStatus lista as duas redes (antes filtrava só o Telegram)."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('chefe', 'chefe@exemplo.br', SENHA_USUARIO)
        youtube = Rede.objects.create(id=REDE_YOUTUBE, nome='Youtube')
        telegram = Rede.objects.create(id=REDE_TELEGRAM, nome='Telegram')
        projeto = Projeto.objects.create(nome='Projeto teste', objetivo='x', usuario=cls.admin)
        projeto.redes.set([youtube, telegram])
        cls.termo_yt = Termo.objects.create(descritivo='Termo YouTube', busca='a', projeto=projeto,
                                            dtinicio=utc(2025, 1, 1))
        cls.termo_tg = Termo.objects.create(descritivo='Termo Telegram', busca='b', projeto=projeto,
                                            dtinicio=utc(2025, 1, 1))
        cls.status_yt = TermoStatus.objects.create(
            termo=cls.termo_yt, rede=youtube, status='I', ult_data=utc(2025, 6, 16, 1, 51),
            inicio_pendente=utc(2025, 6, 1), topo=utc(2025, 7, 1))
        cls.status_tg = TermoStatus.objects.create(
            termo=cls.termo_tg, rede=telegram, status='A', ult_processo=12345)

    def setUp(self):
        self.client.force_login(self.admin)

    def test_lista_as_duas_redes(self):
        resposta = self.client.get(URL)
        self.assertEqual(resposta.status_code, 200)
        ids = {obj.pk for obj in resposta.context['cl'].result_list}
        self.assertEqual(ids, {self.status_yt.pk, self.status_tg.pk})

    def test_filtra_pela_rede(self):
        resposta = self.client.get(URL, {'rede__id__exact': REDE_YOUTUBE})
        self.assertEqual([obj.pk for obj in resposta.context['cl'].result_list], [self.status_yt.pk])
        resposta = self.client.get(URL, {'rede__id__exact': REDE_TELEGRAM})
        self.assertEqual([obj.pk for obj in resposta.context['cl'].result_list], [self.status_tg.pk])

    def test_colunas_do_youtube_na_lista(self):
        resposta = self.client.get(URL)
        lista = resposta.context['cl'].list_display
        for campo in ('rede', 'ult_data', 'inicio_pendente', 'topo', 'ult_processo'):
            self.assertIn(campo, lista)

    def test_busca_pelo_termo(self):
        resposta = self.client.get(URL, {'q': 'YouTube'})
        self.assertEqual([obj.pk for obj in resposta.context['cl'].result_list], [self.status_yt.pk])

    def test_detalhe_somente_leitura_abre(self):
        resposta = self.client.get(f'{URL}{self.status_yt.pk}/change/')
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, 'Topo da coleta')
        self.assertContains(resposta, 'Início pendente')
