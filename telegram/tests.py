import zoneinfo

from datetime import date, datetime, timezone
from html.parser import HTMLParser
from io import BytesIO
from unittest import mock
from urllib.parse import parse_qs, urlencode

from openpyxl import Workbook

from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template import Context, Template
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone as dj_timezone
from django.utils.html import escape

from core.hash_projeto import hash_projeto
from core.models import Projeto, Rede, Termo, TermoStatus
from telegram.datalake import PaginaMensagens, busca_mensagens, formata_mensagem, paginas_visiveis, periodo_canal
from telegram.forms import FiltroMensagensForm, listas_visiveis
from telegram.models import Canal, Lista, PREFIXO_TELEGRAM
from telegram.templatetags.telegram_tags import destaca, milhar
from twitsearch.test_credentials import CHAVE_HASH, SENHA_USUARIO


RESULTADO = dict(GESTAO_URL='https://gestao.exemplo.br/', PROJETO_HASH_KEY=CHAVE_HASH)


class TelegramProjectTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.rede = Rede.objects.create(nome='Telegram')
        cls.user = User.objects.create_user('ana', password=SENHA_USUARIO)
        cls.outro = User.objects.create_user('bia', password=SENHA_USUARIO)
        cls.publica = Lista.objects.create(nome='Publica', dono=cls.outro, publica=True)
        cls.propria = Lista.objects.create(nome='Propria', dono=cls.user)
        cls.alheia = Lista.objects.create(nome='Alheia', dono=cls.outro)

    def setUp(self):
        self.client.force_login(self.user)

    def dados(self, **extra):
        dados = {'nome': 'Proj', 'objetivo': 'Estudo', 'lista': self.publica.pk,
                 'dt_inicio': '2025-01-01', 'dt_final': '2025-02-01',
                 'termos': 'ecologia OR ecológico\n\n  ecologia AND ecológico  '}
        dados.update(extra)
        return dados

    def test_anonimo_redireciona_para_login(self):
        self.client.logout()
        for resposta in (self.client.get(reverse('telegram_project')), self.client.post(reverse('telegram_project'), self.dados())):
            self.assertEqual(resposta.status_code, 302)
            self.assertTrue(resposta.url.startswith('/login/'))
        self.assertEqual(Projeto.objects.count(), 0)

    def test_get_lista_publicas_e_proprias(self):
        resposta = self.client.get(reverse('telegram_project'))
        self.assertEqual(resposta.status_code, 200)
        listas = set(resposta.context['form'].fields['lista'].queryset)
        self.assertEqual(listas, {self.publica, self.propria})

    def test_post_valido_cria_projeto_termos_e_redireciona(self):
        resposta = self.client.post(reverse('telegram_project'), self.dados())
        self.assertRedirects(resposta, '/painel/', fetch_redirect_response=False)
        projeto = Projeto.objects.get()
        self.assertEqual(projeto.usuario, self.user)
        self.assertEqual(projeto.lista_canais, self.publica)
        self.assertEqual(list(projeto.redes.all()), [self.rede])
        self.assertEqual(sorted(t.busca for t in projeto.termo_set.all()),
                         ['ecologia AND ecológico', 'ecologia OR ecológico'])
        self.assertEqual(TermoStatus.objects.filter(rede=self.rede).count(), 2)
        mensagens = [str(m) for m in self.client.get('/painel/').context['messages']]
        self.assertIn(projeto.url_resumo, mensagens[0])

    def test_post_valido_grava_prefixo_telegram(self):
        # issue #40: o projeto nasce gravando no índice 'telegram-*' e o link "Resultado" leva idx=telegram
        self.client.post(reverse('telegram_project'), self.dados())
        self.assertEqual(Projeto.objects.get().prefix, PREFIXO_TELEGRAM)
        self.assertEqual(PREFIXO_TELEGRAM, 'telegram')

    @override_settings(**RESULTADO)
    def test_painel_link_resultado_do_projeto_criado_pelo_formulario(self):
        self.client.post(reverse('telegram_project'), self.dados())
        projeto = Projeto.objects.get()
        html = self.client.get('/painel/').content.decode()
        self.assertIn('<th scope="col">Resultado</th>', html)
        self.assertIn(f'href="{escape(projeto.url_resultado)}" target="_blank" rel="noopener">Ver resultado</a>', html)
        self.assertTrue(projeto.url_resultado.endswith(f'?hash={projeto.pk}-{hash_projeto(projeto.pk, "*", PREFIXO_TELEGRAM)}'
                                                       f'&idx={PREFIXO_TELEGRAM}'))
        self.assertNotIn('ds=', projeto.url_resultado)

    def test_data_final_anterior_rejeitada(self):
        resposta = self.client.post(reverse('telegram_project'), self.dados(dt_final='2024-12-31'))
        self.assertEqual(resposta.status_code, 200)
        self.assertIn('dt_final', resposta.context['form'].errors)
        self.assertEqual(Projeto.objects.count(), 0)

    def test_termos_invalidos(self):
        for termo in ('ecologia AND', 'OR x', 'a AND OR b', '\n  \n'):
            resposta = self.client.post(reverse('telegram_project'), self.dados(termos=termo))
            self.assertEqual(resposta.status_code, 200, termo)
            self.assertIn('termos', resposta.context['form'].errors, termo)
        self.assertEqual(Projeto.objects.count(), 0)

    def test_conectivo_minusculo_aceito(self):
        resposta = self.client.post(reverse('telegram_project'), self.dados(termos='ecologia and x'))
        self.assertEqual(resposta.status_code, 302)

    def test_nome_longo_rejeitado(self):
        resposta = self.client.post(reverse('telegram_project'), self.dados(nome='x' * 41))
        self.assertIn('nome', resposta.context['form'].errors)

    def test_lista_privada_de_outro_rejeitada(self):
        resposta = self.client.post(reverse('telegram_project'), self.dados(lista=self.alheia.pk))
        self.assertIn('lista', resposta.context['form'].errors)
        self.assertEqual(Projeto.objects.count(), 0)

    def test_falha_em_termo_desfaz_projeto(self):
        with mock.patch('telegram.views.Termo.objects.create', side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse('telegram_project'), self.dados())
        self.assertEqual(Projeto.objects.count(), 0)
        self.assertEqual(Termo.objects.count(), 0)

    def test_sem_rede_telegram_nao_grava(self):
        Rede.objects.all().delete()
        resposta = self.client.post(reverse('telegram_project'), self.dados())
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(Projeto.objects.count(), 0)

    def test_painel_aponta_para_a_view(self):
        self.assertContains(self.client.get('/painel/'), f'href="{reverse("telegram_project")}"')


class EditarProjetoTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.rede = Rede.objects.create(nome='Telegram')
        cls.twitter = Rede.objects.create(nome='Twitter')
        cls.user = User.objects.create_user('ana', password=SENHA_USUARIO)
        cls.outro = User.objects.create_user('bia', password=SENHA_USUARIO)
        cls.publica = Lista.objects.create(nome='Publica', dono=cls.outro, publica=True)
        cls.alheia = Lista.objects.create(nome='Alheia', dono=cls.outro)
        cls.alheia2 = Lista.objects.create(nome='Alheia 2', dono=cls.outro)

    def setUp(self):
        self.client.force_login(self.user)
        self.tz = zoneinfo.ZoneInfo('America/Sao_Paulo')
        self.inicio = datetime(2025, 1, 1, 0, 0, 0, tzinfo=self.tz)
        self.final = datetime(2025, 2, 1, 23, 59, 59, tzinfo=self.tz)
        self.projeto = self.cria_projeto()
        self.url = reverse('editar_projeto', args=[self.projeto.pk])

    def cria_projeto(self, usuario=None, rede=None, lista=None, nome='Proj'):
        projeto = Projeto.objects.create(nome=nome, objetivo='Estudo', usuario=usuario or self.user,
                                         lista_canais=lista or self.publica)
        projeto.redes.add(rede or self.rede)
        return projeto

    def cria_termo(self, busca, projeto=None, status='A', inicio=None, final='padrao', **extra):
        termo = Termo.objects.create(projeto=projeto or self.projeto, busca=busca, status=status,
                                     dtinicio=inicio or self.inicio,
                                     dtfinal=self.final if final == 'padrao' else final, **extra)
        TermoStatus.objects.create(termo=termo, rede=self.rede, status=status)
        return termo

    def dados(self, **extra):
        dados = {'nome': 'Proj editado', 'objetivo': 'Novo estudo', 'lista': self.publica.pk,
                 'dt_inicio': '2025-03-01', 'dt_final': '2025-04-01', 'termos': 'a\nb'}
        dados.update(extra)
        return dados

    def status_termo(self, termo):
        termo.refresh_from_db()
        return termo.status, set(TermoStatus.objects.filter(termo=termo, rede=self.rede)
                                 .values_list('status', flat=True))

    # acesso

    def test_anonimo_redireciona_para_login(self):
        self.client.logout()
        for resposta in (self.client.get(self.url), self.client.post(self.url, self.dados())):
            self.assertEqual(resposta.status_code, 302)
            self.assertTrue(resposta.url.startswith('/login/'))
        self.projeto.refresh_from_db()
        self.assertEqual(self.projeto.nome, 'Proj')

    def test_rota(self):
        self.assertEqual(self.url, f'/telegram/projetos/{self.projeto.pk}/editar/')

    def test_projeto_de_outro_usuario_da_404(self):
        projeto = self.cria_projeto(usuario=self.outro)
        url = reverse('editar_projeto', args=[projeto.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url, self.dados()).status_code, 404)
        projeto.refresh_from_db()
        self.assertEqual(projeto.nome, 'Proj')

    def test_projeto_sem_telegram_da_404(self):
        projeto = self.cria_projeto(rede=self.twitter)
        url = reverse('editar_projeto', args=[projeto.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url, self.dados()).status_code, 404)

    def test_projeto_inexistente_da_404(self):
        self.assertEqual(self.client.get(reverse('editar_projeto', args=[999999])).status_code, 404)

    def test_projeto_com_duas_redes_nao_duplica(self):
        self.projeto.redes.add(self.twitter)
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_rede_com_nome_em_outra_caixa(self):
        self.rede.nome = 'telegram'
        self.rede.save()
        self.assertEqual(self.client.get(self.url).status_code, 200)

    # GET

    def test_get_vem_preenchido(self):
        self.cria_termo('b OR c')
        # termo mais antigo/novo e um interrompido que não deve entrar nas datas nem na lista
        self.cria_termo('a', inicio=datetime(2024, 12, 15, 10, 0, tzinfo=self.tz),
                        final=datetime(2025, 3, 10, 12, 0, tzinfo=self.tz))
        self.cria_termo('velho', status='X', inicio=datetime(2020, 1, 1, tzinfo=self.tz),
                        final=datetime(2030, 1, 1, tzinfo=self.tz))
        resposta = self.client.get(self.url)
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.context['projeto'], self.projeto)
        initial = resposta.context['form'].initial
        self.assertEqual(initial['nome'], 'Proj')
        self.assertEqual(initial['objetivo'], 'Estudo')
        self.assertEqual(initial['lista'], self.publica.pk)
        self.assertEqual(initial['dt_inicio'], date(2024, 12, 15))
        self.assertEqual(initial['dt_final'], date(2025, 3, 10))
        self.assertEqual(initial['termos'], 'b OR c\na')

    def test_get_datas_no_fuso_local(self):
        # 02/02 01:00 UTC é 01/02 22:00 em São Paulo
        self.cria_termo('a', inicio=datetime(2025, 1, 1, 2, 0, tzinfo=timezone.utc),
                        final=datetime(2025, 2, 2, 1, 0, tzinfo=timezone.utc))
        initial = self.client.get(self.url).context['form'].initial
        self.assertEqual(initial['dt_inicio'], date(2024, 12, 31))
        self.assertEqual(initial['dt_final'], date(2025, 2, 1))

    def test_get_dtfinal_nula_fica_vazia(self):
        self.cria_termo('a', final=None)
        initial = self.client.get(self.url).context['form'].initial
        self.assertEqual(initial['dt_inicio'], date(2025, 1, 1))
        self.assertIsNone(initial['dt_final'])
        resposta = self.client.post(self.url, self.dados(dt_final=''))
        self.assertIn('dt_final', resposta.context['form'].errors)

    def test_get_sem_termos_ativos(self):
        self.cria_termo('a', status='X')
        initial = self.client.get(self.url).context['form'].initial
        self.assertIsNone(initial['dt_inicio'])
        self.assertEqual(initial['termos'], '')

    def test_get_renderiza_valores_nos_campos(self):
        self.cria_termo('a')
        self.assertContains(self.client.get(self.url), 'value="2025-01-01"')

    def test_adicionar_lista_leva_o_projeto_e_pede_confirmacao(self):
        resposta = self.client.get(self.url)
        self.assertContains(resposta, f'href="{reverse("adicionar_lista")}?projeto={self.projeto.pk}"')
        self.assertContains(resposta, 'data-confirma-saida')

    def test_criacao_adicionar_lista_sem_projeto(self):
        resposta = self.client.get(reverse('telegram_project'))
        self.assertContains(resposta, f'href="{reverse("adicionar_lista")}"')
        self.assertNotContains(resposta, 'data-confirma-saida')
        self.assertContains(resposta, 'js/telegram_project.js')

    def test_get_listas_visiveis_mais_a_atual(self):
        projeto = self.cria_projeto(lista=self.alheia)
        resposta = self.client.get(reverse('editar_projeto', args=[projeto.pk]))
        queryset = resposta.context['form'].fields['lista'].queryset
        self.assertEqual(list(queryset), [self.alheia, self.publica])

    def test_lista_na_query_substitui_a_atual(self):
        propria = Lista.objects.create(nome='Propria', dono=self.user)
        resposta = self.client.get(f'{self.url}?lista={propria.pk}')
        self.assertEqual(str(resposta.context['form']['lista'].value()), str(propria.pk))
        self.projeto.refresh_from_db()
        self.assertEqual(self.projeto.lista_canais, self.publica)  # só grava ao salvar

    def test_lista_invalida_na_query_mantem_a_atual(self):
        for valor in (self.alheia.pk, 'abc', 999999, ''):
            with self.subTest(valor=valor):
                resposta = self.client.get(f'{self.url}?lista={valor}')
                self.assertEqual(str(resposta.context['form']['lista'].value()), str(self.publica.pk))

    def test_lista_atual_invisivel_continua_valida_na_query(self):
        projeto = self.cria_projeto(lista=self.alheia)
        resposta = self.client.get(f"{reverse('editar_projeto', args=[projeto.pk])}?lista={self.alheia.pk}")
        self.assertEqual(str(resposta.context['form']['lista'].value()), str(self.alheia.pk))

    def test_criacao_nao_tem_projeto_no_contexto(self):
        resposta = self.client.get(reverse('telegram_project'))
        self.assertNotIn('projeto', resposta.context)

    # POST

    def test_post_atualiza_projeto_e_redireciona(self):
        self.cria_termo('a')
        resposta = self.client.post(self.url, self.dados())
        self.assertRedirects(resposta, '/painel/', fetch_redirect_response=False)
        self.projeto.refresh_from_db()
        self.assertEqual((self.projeto.nome, self.projeto.objetivo), ('Proj editado', 'Novo estudo'))
        self.assertEqual(self.projeto.status, 'A')
        self.assertEqual([str(m) for m in get_messages(resposta.wsgi_request)], ['Projeto atualizado.'])

    def test_post_muda_a_lista(self):
        propria = Lista.objects.create(nome='Propria', dono=self.user)
        self.cria_termo('a')
        self.client.post(self.url, self.dados(lista=propria.pk))
        self.projeto.refresh_from_db()
        self.assertEqual(self.projeto.lista_canais, propria)

    def test_post_mantem_termo_identico(self):
        termo = self.cria_termo('a', last_count=42, ult_tweet=7)
        status = TermoStatus.objects.get(termo=termo)
        status.ult_processo = 99
        status.save()
        self.client.post(self.url, self.dados(termos='  a  \nb'))
        termo2 = Termo.objects.get(pk=termo.pk)
        self.assertEqual((termo2.last_count, termo2.ult_tweet, termo2.status), (42, 7, 'A'))
        status2 = TermoStatus.objects.get(termo=termo)
        self.assertEqual((status2.pk, status2.ult_processo), (status.pk, 99))
        self.assertEqual(self.projeto.termo_set.filter(busca='a').count(), 1)

    def test_post_reordenar_nao_troca_historico(self):
        a = self.cria_termo('a', last_count=1)
        b = self.cria_termo('b', last_count=2)
        self.client.post(self.url, self.dados(termos='b\na'))
        self.assertEqual(Termo.objects.get(busca='a').pk, a.pk)
        self.assertEqual(Termo.objects.get(busca='b').last_count, 2)
        self.assertEqual(Termo.objects.count(), 2)

    def test_post_cria_termo_novo_com_termostatus(self):
        self.cria_termo('a')
        self.client.post(self.url, self.dados(termos='a\nnovo OR x'))
        novo = Termo.objects.get(busca='novo OR x')
        self.assertEqual(novo.projeto, self.projeto)
        self.assertEqual(novo.status, 'A')
        self.assertEqual(list(TermoStatus.objects.filter(termo=novo).values_list('rede', 'status')),
                         [(self.rede.pk, 'A')])
        self.assertEqual(novo.dtinicio, datetime(2025, 3, 1, 0, 0, 0, tzinfo=self.tz))
        self.assertEqual(novo.dtfinal, datetime(2025, 4, 1, 23, 59, 59, tzinfo=self.tz))

    def test_post_linhas_repetidas_criam_um_termo(self):
        self.client.post(self.url, self.dados(termos='x\nx\n  x '))
        self.assertEqual(Termo.objects.filter(busca='x').count(), 1)

    def test_post_interrompe_removidos_sem_excluir(self):
        a = self.cria_termo('a', last_count=5)
        b = self.cria_termo('b')
        self.client.post(self.url, self.dados(termos='a'))
        self.assertEqual(self.status_termo(b), ('X', {'X'}))
        self.assertEqual(self.status_termo(a), ('A', {'A'}))
        self.assertEqual(Termo.objects.count(), 2)
        self.assertEqual(TermoStatus.objects.count(), 2)

    def test_post_interrupcao_so_na_rede_telegram(self):
        b = self.cria_termo('b')
        TermoStatus.objects.create(termo=b, rede=self.twitter)
        self.client.post(self.url, self.dados(termos='a'))
        self.assertEqual(TermoStatus.objects.get(termo=b, rede=self.twitter).status, 'A')
        self.assertEqual(TermoStatus.objects.get(termo=b, rede=self.rede).status, 'X')

    def test_post_reativa_termo_interrompido(self):
        b = self.cria_termo('b', status='X', last_count=9, inicio=datetime(2020, 1, 1, tzinfo=self.tz))
        self.client.post(self.url, self.dados(termos='b'))
        self.assertEqual(self.status_termo(b), ('A', {'A'}))
        b.refresh_from_db()
        self.assertEqual(b.last_count, 9)
        self.assertEqual(b.dtinicio, datetime(2025, 3, 1, 0, 0, 0, tzinfo=self.tz))
        self.assertEqual(Termo.objects.count(), 1)

    def test_post_reativa_sem_termostatus_cria_um(self):
        b = self.cria_termo('b', status='X')
        TermoStatus.objects.all().delete()
        self.client.post(self.url, self.dados(termos='b'))
        self.assertEqual(self.status_termo(b), ('A', {'A'}))
        self.assertEqual(TermoStatus.objects.filter(termo=b).count(), 1)

    def test_post_datas_so_nos_termos_ativos(self):
        a = self.cria_termo('a')
        removido = self.cria_termo('removido')
        velho = self.cria_termo('velho', status='X')
        self.client.post(self.url, self.dados(termos='a\nnovo'))
        novo_inicio = datetime(2025, 3, 1, 0, 0, 0, tzinfo=self.tz)
        novo_final = datetime(2025, 4, 1, 23, 59, 59, tzinfo=self.tz)
        for termo in (a, Termo.objects.get(busca='novo')):
            termo.refresh_from_db()
            self.assertEqual((termo.dtinicio, termo.dtfinal), (novo_inicio, novo_final))
        # interrompidos (antes ou agora) mantêm o período que tinham
        for termo in (removido, velho):
            termo.refresh_from_db()
            self.assertEqual((termo.dtinicio, termo.dtfinal), (self.inicio, self.final))

    def test_post_nao_mexe_em_termos_de_outro_projeto(self):
        outro = self.cria_projeto(nome='Outro')
        alheio = self.cria_termo('a', projeto=outro)
        self.cria_termo('a')
        self.client.post(self.url, self.dados(termos='z'))
        self.assertEqual(self.status_termo(alheio), ('A', {'A'}))
        alheio.refresh_from_db()
        self.assertEqual(alheio.dtinicio, self.inicio)

    def test_post_termo_ativo_com_outro_status_e_mantido(self):
        a = self.cria_termo('a', status='P')
        self.client.post(self.url, self.dados(termos='a'))
        self.assertEqual(self.status_termo(a)[0], 'P')

    def test_post_aspas_normalizadas_como_no_termo_save(self):
        a = self.cria_termo("'x y'")
        self.assertEqual(a.busca, '"x y"')
        self.client.post(self.url, self.dados(termos="'x y'"))
        self.assertEqual(Termo.objects.count(), 1)

    # validação

    def test_post_invalido_nao_grava_nada(self):
        a = self.cria_termo('a')
        casos = (dict(dt_final='2024-12-31'), dict(termos='a AND'), dict(termos='\n \n'),
                 dict(nome='x' * 41), dict(lista=self.alheia.pk), dict(nome=''))
        for extra in casos:
            resposta = self.client.post(self.url, self.dados(**extra))
            self.assertEqual(resposta.status_code, 200, extra)
            self.assertTrue(resposta.context['form'].errors, extra)
            self.assertEqual(resposta.context['projeto'], self.projeto)
        self.projeto.refresh_from_db()
        self.assertEqual((self.projeto.nome, self.projeto.lista_canais), ('Proj', self.publica))
        self.assertEqual(Termo.objects.count(), 1)
        self.assertEqual(self.status_termo(a), ('A', {'A'}))
        a.refresh_from_db()
        self.assertEqual((a.dtinicio, a.dtfinal), (self.inicio, self.final))

    def test_post_invalido_reexibe_valores_digitados(self):
        resposta = self.client.post(self.url, self.dados(nome='Digitado', dt_final='2024-12-31'))
        self.assertContains(resposta, 'Digitado')

    def test_lista_atual_nao_visivel_continua_valida(self):
        projeto = self.cria_projeto(lista=self.alheia)
        url = reverse('editar_projeto', args=[projeto.pk])
        resposta = self.client.post(url, self.dados(lista=self.alheia.pk))
        self.assertRedirects(resposta, '/painel/', fetch_redirect_response=False)
        projeto.refresh_from_db()
        self.assertEqual((projeto.nome, projeto.lista_canais), ('Proj editado', self.alheia))
        # outra lista privada de terceiro continua recusada
        resposta = self.client.post(url, self.dados(lista=self.alheia2.pk))
        self.assertIn('lista', resposta.context['form'].errors)

    def test_falha_ao_sincronizar_desfaz_tudo(self):
        self.cria_termo('a')
        with mock.patch('telegram.views.Termo.objects.create', side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.client.post(self.url, self.dados(termos='a\nnovo'))
        self.projeto.refresh_from_db()
        self.assertEqual(self.projeto.nome, 'Proj')

    # prefixo

    def test_edicao_nao_altera_prefixo_ajustado_no_admin(self):
        self.projeto.prefix = 'outro-ds'
        self.projeto.save(update_fields=['prefix'])
        resposta = self.client.post(self.url, self.dados())
        self.assertRedirects(resposta, '/painel/', fetch_redirect_response=False)
        self.projeto.refresh_from_db()
        self.assertEqual((self.projeto.nome, self.projeto.prefix), ('Proj editado', 'outro-ds'))

    def test_edicao_nao_preenche_prefixo_vazio(self):
        self.client.post(self.url, self.dados())
        self.projeto.refresh_from_db()
        self.assertEqual(self.projeto.prefix, '')

    # coluna Resultado do painel

    def test_painel_sem_configuracao_nao_mostra_coluna(self):
        for config in ({}, {'GESTAO_URL': 'https://gestao.exemplo.br'}, {'PROJETO_HASH_KEY': CHAVE_HASH}):
            with self.subTest(config=config), override_settings(**{'GESTAO_URL': '', 'PROJETO_HASH_KEY': '', **config}):
                resposta = self.client.get('/painel/')
                self.assertFalse(resposta.context['mostrar_resultado'])
                self.assertNotContains(resposta, 'Resultado')
                self.assertNotContains(resposta, 'Ver resultado')

    @override_settings(**RESULTADO)
    def test_painel_coluna_com_link_e_traco(self):
        # o link depende só do prefixo válido, em qualquer rede (spec resultado-por-indice)
        self.projeto.prefix = 'vtrack-telegram-test'
        self.projeto.save(update_fields=['prefix'])
        twitter_sem = self.cria_projeto(rede=self.twitter, nome='Twitter sem')
        twitter_com = self.cria_projeto(rede=self.twitter, nome='Twitter com')
        twitter_com.prefix = 'twitter'
        twitter_com.save(update_fields=['prefix'])
        resposta = self.client.get('/painel/')
        html = resposta.content.decode()
        self.assertTrue(resposta.context['mostrar_resultado'])
        self.assertLess(html.index('>Nome<'), html.index('>Resultado<'))
        self.assertLess(html.index('>Resultado<'), html.index('>Status<'))
        link = (f'<a class="pn-resultado" href="{escape(self.projeto.url_resultado)}" '
                f'target="_blank" rel="noopener">Ver resultado</a>')
        self.assertIn(link, html)
        self.assertTrue(self.projeto.url_resultado.endswith('&idx=vtrack-telegram-test'))
        self.assertNotIn('ds=', self.projeto.url_resultado)
        self.assertIsNone(twitter_sem.url_resultado)
        self.assertTrue(twitter_com.url_resultado.endswith('&idx=twitter'))
        self.assertIn(f'href="{escape(twitter_com.url_resultado)}"', html)
        self.assertEqual(html.count('Ver resultado'), 2)
        self.assertEqual(html.count('<td>—</td>'), 1)

    @override_settings(**RESULTADO)
    def test_painel_projeto_telegram_sem_prefixo_mostra_traco(self):
        self.assertEqual(self.projeto.prefix, '')
        html = self.client.get('/painel/').content.decode()
        self.assertNotIn('Ver resultado', html)
        self.assertEqual(html.count('<td>—</td>'), 1)

    @override_settings(**RESULTADO)
    def test_painel_com_resultado_sem_n_mais_um(self):
        for i in range(5):
            self.cria_projeto(nome=f'P{i}')
        Projeto.objects.update(prefix='capitu')  # todas as linhas com link
        with self.assertNumQueries(4):  # sessão, usuário, projetos, redes
            self.client.get('/painel/')

    # painel

    def test_painel_marca_projetos_editaveis(self):
        twitter = self.cria_projeto(rede=self.twitter, nome='Twitter')
        sem_rede = Projeto.objects.create(nome='Sem rede', objetivo='x', usuario=self.user)
        outro = self.cria_projeto(usuario=self.outro, nome='Do outro')
        resposta = self.client.get('/painel/')
        projetos = {p.nome: p.editavel for p in resposta.context['projetos']}
        self.assertEqual(projetos, {'Proj': True, 'Twitter': False, 'Sem rede': False})
        self.assertNotIn(outro, resposta.context['projetos'])
        self.assertEqual([p.nome for p in resposta.context['projetos']], ['Proj', 'Sem rede', 'Twitter'])

    def test_painel_sem_n_mais_um(self):
        for i in range(5):
            self.cria_projeto(nome=f'P{i}')
        with self.assertNumQueries(4):  # sessão, usuário, projetos, redes
            self.client.get('/painel/')

    def test_painel_link_so_para_projetos_telegram(self):
        twitter = self.cria_projeto(rede=self.twitter, nome='Twitter')
        html = self.client.get('/painel/').content.decode()
        self.assertIn(reverse('editar_projeto', args=[self.projeto.pk]), html)
        self.assertNotIn(reverse('editar_projeto', args=[twitter.pk]), html)


class AdicionarListaTests(TestCase):

    @property
    def URL(self):
        return reverse('adicionar_lista')

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user('ana', password=SENHA_USUARIO)
        cls.outro = User.objects.create_user('bia', password=SENHA_USUARIO)
        cls.rede = Rede.objects.create(nome='Telegram')
        cls.twitter = Rede.objects.create(nome='Twitter')
        cls.projeto = cls.cria_projeto(cls.user, cls.rede)

    @staticmethod
    def cria_projeto(usuario, rede):
        projeto = Projeto.objects.create(nome='Proj', objetivo='Estudo', usuario=usuario)
        projeto.redes.add(rede)
        return projeto

    def setUp(self):
        self.client.force_login(self.user)

    def csv(self, conteudo, nome='canais.csv'):
        return SimpleUploadedFile(nome, conteudo.encode('utf-8'), content_type='text/csv')

    def xlsx(self, linhas, nome='canais.xlsx'):
        wb = Workbook()
        for linha in linhas:
            wb.active.append(linha)
        buffer = BytesIO()
        wb.save(buffer)
        return SimpleUploadedFile(nome, buffer.getvalue())

    def envia(self, arquivo, nome='Minha lista', publica='False', **extra):
        return self.client.post(self.URL, {'nome': nome, 'publica': publica, 'arquivo': arquivo, **extra})

    def test_anonimo_redireciona_para_login(self):
        self.client.logout()
        for resposta in (self.client.get(self.URL), self.envia(self.csv('@canal_um'))):
            self.assertEqual(resposta.status_code, 302)
            self.assertTrue(resposta.url.startswith('/login/'))
        self.assertEqual(Lista.objects.count(), 0)

    def test_get_exibe_hint(self):
        resposta = self.client.get(self.URL)
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, 'uma única coluna')
        self.assertContains(resposta, 'Sem arquivo, a lista é criada vazia.')

    def test_csv_cria_lista_canais_e_redireciona(self):
        conteudo = 'username\nhttps://t.me/Canal_Um\n@canal_dois\ncanal_tres\n\nt.me/canal_um/123\n'
        resposta = self.envia(self.csv(conteudo))
        lista = Lista.objects.get()
        self.assertRedirects(resposta, f'{reverse("telegram_project")}?lista={lista.pk}', fetch_redirect_response=False)
        self.assertEqual(lista.dono, self.user)
        self.assertFalse(lista.publica)
        self.assertEqual(sorted(c.username for c in lista.canais.all()), ['canal_dois', 'canal_tres', 'canal_um'])

    def test_csv_com_bom_e_sem_cabecalho(self):
        arquivo = SimpleUploadedFile('c.csv', '﻿@canal_um\n@canal_dois\n'.encode('utf-8'))
        self.envia(arquivo, publica='True')
        lista = Lista.objects.get()
        self.assertTrue(lista.publica)
        self.assertEqual(lista.canais.count(), 2)

    def test_xlsx(self):
        self.envia(self.xlsx([['url'], ['https://t.me/canal_um'], ['@canal_dois']]))
        self.assertEqual(Lista.objects.get().canais.count(), 2)

    def test_invalidos_ignorados_e_duplicados_reaproveitados(self):
        Canal.objects.create(username='canal_um')
        resposta = self.envia(self.csv('canal_um\nCANAL_UM\n12345678\nt.me/+abcdef\nab\ncanal_dois\n'), follow=True)
        lista = Lista.objects.get()
        self.assertEqual(Canal.objects.count(), 2)
        self.assertEqual(sorted(c.username for c in lista.canais.all()), ['canal_dois', 'canal_um'])
        mensagem = str(list(get_messages(resposta.wsgi_request))[0])
        self.assertIn('1 canais novos', mensagem)
        self.assertIn('3 ignoradas', mensagem)

    def test_sem_canal_valido_nao_cria_lista(self):
        resposta = self.envia(self.csv('12345\n+abc\n'))
        self.assertEqual(resposta.status_code, 200)
        self.assertIn('arquivo', resposta.context['form'].errors)
        self.assertEqual(Lista.objects.count(), 0)

    def test_extensao_invalida(self):
        resposta = self.envia(SimpleUploadedFile('c.txt', b'@canal_um'))
        self.assertIn('arquivo', resposta.context['form'].errors)
        self.assertEqual(Lista.objects.count(), 0)

    def test_limite_de_linhas(self):
        linhas = '\n'.join(f'canal_{i:05d}' for i in range(5001))
        resposta = self.envia(self.csv(linhas))
        self.assertIn('arquivo', resposta.context['form'].errors)
        self.assertEqual(Lista.objects.count(), 0)

    def test_nome_duplicado_do_mesmo_dono_rejeitado(self):
        Lista.objects.create(nome='Minha lista', dono=self.user)
        resposta = self.envia(self.csv('@canal_um'))
        self.assertIn('nome', resposta.context['form'].errors)
        self.assertEqual(Lista.objects.count(), 1)

    def test_nome_igual_de_outro_dono_aceito(self):
        Lista.objects.create(nome='Minha lista', dono=self.outro)
        self.envia(self.csv('@canal_um'))
        self.assertEqual(Lista.objects.filter(dono=self.user).count(), 1)

    def test_arquivo_corrompido(self):
        resposta = self.envia(SimpleUploadedFile('c.xlsx', b'nao e um xlsx'))
        self.assertEqual(resposta.status_code, 200)
        self.assertIn('arquivo', resposta.context['form'].errors)
        self.assertEqual(Lista.objects.count(), 0)

    def test_falha_ao_criar_canal_desfaz_lista(self):
        with mock.patch('telegram.importacao.Canal.objects.get_or_create', side_effect=RuntimeError):
            resposta = self.envia(self.csv('@canal_um'))
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(Lista.objects.count(), 0)

    def test_projeto_preseleciona_lista_importada(self):
        lista = Lista.objects.create(nome='Nova', dono=self.user)
        resposta = self.client.get(f'{reverse("telegram_project")}?lista={lista.pk}')
        self.assertEqual(resposta.context['form']['lista'].value(), str(lista.pk))

    def test_sem_projeto_voltar_leva_a_criacao(self):
        resposta = self.client.get(self.URL)
        self.assertEqual(resposta.context['voltar_url'], reverse('telegram_project'))
        self.assertContains(resposta, f'href="{reverse("telegram_project")}">Voltar')

    def test_com_projeto_voltar_leva_a_edicao(self):
        editar = reverse('editar_projeto', args=[self.projeto.pk])
        resposta = self.client.get(f'{self.URL}?projeto={self.projeto.pk}')
        self.assertEqual(resposta.context['voltar_url'], editar)
        self.assertContains(resposta, f'href="{editar}">Voltar')

    def test_com_projeto_redireciona_para_edicao_com_a_lista_nova(self):
        resposta = self.client.post(f'{self.URL}?projeto={self.projeto.pk}',
                                    {'nome': 'Minha lista', 'publica': 'False', 'arquivo': self.csv('@canal_um')})
        lista = Lista.objects.get()
        self.assertRedirects(resposta, f'{reverse("editar_projeto", args=[self.projeto.pk])}?lista={lista.pk}',
                             fetch_redirect_response=False)
        self.assertIn('Lista "Minha lista" criada', str(list(get_messages(resposta.wsgi_request))[0]))
        self.projeto.refresh_from_db()
        self.assertIsNone(self.projeto.lista_canais)  # só grava ao salvar a edição

    def test_projeto_invalido_e_ignorado(self):
        alheio = self.cria_projeto(self.outro, self.rede)
        outra_rede = self.cria_projeto(self.user, self.twitter)
        for valor in (alheio.pk, outra_rede.pk, 'abc', 999999, ''):
            with self.subTest(projeto=valor):
                Lista.objects.all().delete()
                url = f'{self.URL}?projeto={valor}'
                self.assertEqual(self.client.get(url).context['voltar_url'], reverse('telegram_project'))
                resposta = self.client.post(url, {'nome': 'Minha lista', 'publica': 'False',
                                                  'arquivo': self.csv('@canal_um')})
                self.assertRedirects(resposta, f'{reverse("telegram_project")}?lista={Lista.objects.get().pk}',
                                     fetch_redirect_response=False)

    def test_botao_do_projeto_aponta_para_adicionar_lista(self):
        self.assertContains(self.client.get(reverse('telegram_project')), f'href="{self.URL}"')

    def envia_sem_arquivo(self, url=None, nome='Minha lista', publica='False', **extra):
        return self.client.post(url or self.URL, {'nome': nome, 'publica': publica, **extra})

    def test_botao_de_envio_e_gravar(self):
        resposta = self.client.get(self.URL)
        self.assertContains(resposta, '<button type="submit" class="btn-start">Gravar</button>', html=True)

    def test_ordem_dos_campos_do_formulario(self):
        self.assertEqual(list(self.client.get(self.URL).context['form'].fields),
                         ['nome', 'descricao', 'publica', 'arquivo'])

    def test_sem_arquivo_cria_lista_vazia_com_descricao_e_visibilidade(self):
        resposta = self.envia_sem_arquivo(descricao='  Canais de teste.\nSegunda linha.  ', publica='True')
        lista = Lista.objects.get()
        self.assertRedirects(resposta, f'{reverse("telegram_project")}?lista={lista.pk}', fetch_redirect_response=False)
        self.assertEqual(lista.nome, 'Minha lista')
        self.assertEqual(lista.descricao, 'Canais de teste.\nSegunda linha.')
        self.assertEqual(lista.dono, self.user)
        self.assertTrue(lista.publica)
        self.assertEqual(lista.canais.count(), 0)
        self.assertEqual(Canal.objects.count(), 0)
        mensagens = [str(m) for m in get_messages(resposta.wsgi_request)]
        self.assertEqual(mensagens, ['Lista "Minha lista" criada, ainda sem canais.'])

    def test_sem_arquivo_e_sem_descricao_grava_descricao_vazia(self):
        self.envia_sem_arquivo()
        self.assertEqual(Lista.objects.get().descricao, '')

    def test_sem_arquivo_respeita_as_validacoes_do_formulario(self):
        Lista.objects.create(nome='Repetida', dono=self.user)
        casos = {
            'nome repetido': {'nome': 'Repetida', 'publica': 'False'},
            'sem nome': {'nome': '', 'publica': 'False'},
            'sem visibilidade': {'nome': 'Outra'},
        }
        for rotulo, dados in casos.items():
            with self.subTest(caso=rotulo):
                resposta = self.client.post(self.URL, dados)
                self.assertEqual(resposta.status_code, 200)
                self.assertTrue(resposta.context['form'].errors)
                self.assertEqual(Lista.objects.count(), 1)

    def test_com_arquivo_grava_a_descricao(self):
        resposta = self.envia(self.csv('@canal_um\n@canal_dois'), descricao='Lista de estudo')
        lista = Lista.objects.get()
        self.assertRedirects(resposta, f'{reverse("telegram_project")}?lista={lista.pk}', fetch_redirect_response=False)
        self.assertEqual(lista.descricao, 'Lista de estudo')
        self.assertEqual(lista.canais.count(), 2)
        self.assertIn('Lista "Minha lista" criada', str(list(get_messages(resposta.wsgi_request))[0]))

    def test_arquivo_sem_canal_valido_nao_cria_lista_mesmo_com_descricao(self):
        resposta = self.envia(self.csv('12345\n+abc\n'), descricao='Vai falhar')
        self.assertEqual(resposta.status_code, 200)
        self.assertIn('arquivo', resposta.context['form'].errors)
        self.assertEqual(Lista.objects.count(), 0)

    def test_origem_listas_volta_para_a_tela_de_listas(self):
        resposta = self.client.get(f'{self.URL}?origem=listas')
        self.assertEqual(resposta.context['voltar_url'], reverse('lista_canais'))
        self.assertEqual(resposta.context['voltar_rotulo'], 'Listas de Canais')
        self.assertContains(resposta, f'href="{reverse("lista_canais")}">Voltar')

    def test_origem_listas_redireciona_para_a_tela_de_listas_com_a_nova_lista(self):
        url = f'{self.URL}?origem=listas'
        envios = {
            'sem arquivo': lambda: self.envia_sem_arquivo(url, nome='Sem arquivo'),
            'com arquivo': lambda: self.client.post(url, {'nome': 'Com arquivo', 'publica': 'False',
                                                          'arquivo': self.csv('@canal_um')}),
        }
        for rotulo, envia in envios.items():
            with self.subTest(caso=rotulo):
                resposta = envia()
                lista = Lista.objects.latest('pk')
                self.assertRedirects(resposta, f'/telegram/listas/?lista={lista.pk}', fetch_redirect_response=False)

    def test_projeto_vence_origem(self):
        editar = reverse('editar_projeto', args=[self.projeto.pk])
        url = f'{self.URL}?projeto={self.projeto.pk}&origem=listas'
        resposta = self.client.get(url)
        self.assertEqual(resposta.context['voltar_url'], editar)
        self.assertEqual(resposta.context['voltar_rotulo'], 'Editar projeto')
        resposta = self.envia_sem_arquivo(url)
        self.assertRedirects(resposta, f'{editar}?lista={Lista.objects.get().pk}', fetch_redirect_response=False)

    def test_projeto_invalido_com_origem_listas_usa_a_origem(self):
        alheio = self.cria_projeto(self.outro, self.rede)
        resposta = self.client.get(f'{self.URL}?projeto={alheio.pk}&origem=listas')
        self.assertEqual(resposta.context['voltar_url'], reverse('lista_canais'))
        self.assertEqual(resposta.context['voltar_rotulo'], 'Listas de Canais')

    def test_origem_invalida_cai_no_padrao(self):
        for valor in ('xyz', '', 'LISTAS', 'telegram_project'):
            with self.subTest(origem=valor):
                Lista.objects.all().delete()
                url = f'{self.URL}?origem={valor}'
                resposta = self.client.get(url)
                self.assertEqual(resposta.context['voltar_url'], reverse('telegram_project'))
                self.assertEqual(resposta.context['voltar_rotulo'], 'Nova coleta Telegram')
                resposta = self.envia_sem_arquivo(url)
                self.assertRedirects(resposta, f'{reverse("telegram_project")}?lista={Lista.objects.get().pk}',
                                     fetch_redirect_response=False)

    def test_link_de_volta_do_topo_renderiza_o_rotulo(self):
        casos = {
            'padrão': (self.URL, 'Nova coleta Telegram', reverse('telegram_project')),
            'listas': (f'{self.URL}?origem=listas', 'Listas de Canais', reverse('lista_canais')),
            'projeto': (f'{self.URL}?projeto={self.projeto.pk}', 'Editar projeto',
                        reverse('editar_projeto', args=[self.projeto.pk])),
        }
        for nome, (url, rotulo, destino) in casos.items():
            with self.subTest(origem=nome):
                html = self.client.get(url).content.decode()
                topo = html.split('<nav class="tp-voltar"', 1)[1].split('</nav>', 1)[0]
                self.assertIn(f'href="{destino}"', topo)
                self.assertIn(rotulo, topo)
                self.assertEqual(topo.count('<a '), 1)

    def test_get_com_origem_listas_nao_cria_nada(self):
        self.client.get(f'{self.URL}?origem=listas')
        self.assertEqual(Lista.objects.count(), 0)


class TituloTipografiaTests(TestCase):
    """Criação, edição e importação têm um único h1.tp-titulo e nenhum h4 (req. 11.2)."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user('ana', password=SENHA_USUARIO)
        cls.rede = Rede.objects.create(nome='Telegram')
        cls.projeto = Projeto.objects.create(nome='Proj', objetivo='Estudo', usuario=cls.user)
        cls.projeto.redes.add(cls.rede)

    def setUp(self):
        self.client.force_login(self.user)

    def test_um_unico_h1_tp_titulo_e_nenhum_h4(self):
        telas = {
            'criação': (reverse('telegram_project'), 'Nova coleta Telegram'),
            'edição': (reverse('editar_projeto', args=[self.projeto.pk]), 'Editar projeto'),
            'adição': (reverse('adicionar_lista'), 'Adicionar lista de canais'),
        }
        for nome, (url, titulo) in telas.items():
            with self.subTest(tela=nome):
                html = self.client.get(url).content.decode()
                self.assertEqual(html.count('<h1'), 1)
                self.assertContains(self.client.get(url), f'<h1 class="tp-titulo">{titulo}</h1>', html=True)
                self.assertNotIn('<h4', html)

    def test_botao_de_envio_da_adicao_e_gravar(self):
        resposta = self.client.get(reverse('adicionar_lista'))
        self.assertContains(resposta, '<button type="submit" class="btn-start">Gravar</button>', html=True)
        self.assertNotContains(resposta, 'Importar lista')

    def test_erro_de_publica_usa_tp_erro(self):
        arquivo = SimpleUploadedFile('canais.csv', b'@canal_um', content_type='text/csv')
        resposta = self.client.post(reverse('adicionar_lista'), {'nome': 'Minha lista', 'arquivo': arquivo})
        self.assertEqual(resposta.status_code, 200)
        self.assertTrue(resposta.context['form'].errors['publica'])
        self.assertContains(resposta, '<div class="text-danger tp-erro">')



def mensagem_pg(message_id=1, texto='olá', **extra):
    # documento como gravado por serializa_mensagem
    doc = {'id': f'1_{message_id}', 'message_id': message_id, 'channel_id': 1001, 'username': 'canal',
           'message': texto, 'timestamp': '2025-03-10T15:30:00+00:00', 'views': 10, 'forwards': 2,
           'media_type': None}
    doc.update(extra)
    return (doc,)


def conexao_falsa(total=0, linhas=()):
    conn = mock.MagicMock()
    cur = conn.cursor.return_value.__enter__.return_value
    cur.fetchone.return_value = (total,)
    cur.fetchall.return_value = list(linhas)
    return conn, cur


class RotasAntigasTests(TestCase):
    """Caminhos antigos redirecionam (301) para os novos, preservando parâmetros e query string."""

    ROTAS = [
        ('/telegram_project/', 'telegram_project', [], '/telegram/projetos/novo/'),
        ('/telegram_project/5/', 'editar_projeto', [5], '/telegram/projetos/5/editar/'),
        ('/telegram_project/importar_lista/', 'adicionar_lista', [], '/telegram/listas/adicionar/'),
        ('/telegram/listas/importar/', 'adicionar_lista', [], '/telegram/listas/adicionar/'),
        ('/telegram/lista_canais/', 'lista_canais', [], '/telegram/listas/'),
        ('/telegram/canal/37/', 'canal_mensagens', [37], '/telegram/canais/37/'),
        ('/telegram/importacao_canais/', 'importacao_canais', [], '/telegram/canais/importar/'),
        ('/importacao_arquivo/', 'importacao_arquivo', [], '/tweets/importar/'),
        ('/termo_stat/9', 'status_coleta', [9], '/termos/9/status/'),
    ]

    def test_nomes_resolvem_para_os_caminhos_novos(self):
        for antigo, nome, args, novo in self.ROTAS:
            with self.subTest(nome=nome):
                self.assertEqual(reverse(nome, args=args), novo)

    def test_antigas_redirecionam_permanentemente(self):
        for antigo, nome, args, novo in self.ROTAS:
            with self.subTest(antigo=antigo):
                resposta = self.client.get(antigo)
                self.assertEqual(resposta.status_code, 301)
                self.assertEqual(resposta.url, novo)

    def test_antigas_preservam_query_string(self):
        for antigo, nome, args, novo in self.ROTAS:
            with self.subTest(antigo=antigo):
                resposta = self.client.get(f'{antigo}?voltar=lista%3D2&projeto=3')
                self.assertEqual(resposta.status_code, 301)
                self.assertEqual(resposta.url, f'{novo}?voltar=lista%3D2&projeto=3')

    def test_exemplo_do_canal(self):
        resposta = self.client.get('/telegram/canal/37/?voltar=lista%3D2')
        self.assertRedirects(resposta, '/telegram/canais/37/?voltar=lista%3D2', status_code=301,
                             fetch_redirect_response=False)

    def test_importar_nao_e_confundida_com_pk(self):
        # /telegram/listas/adicionar/ e /telegram/canais/importar/ têm rota própria (login, não 404)
        for nome in ('importacao_canais', 'adicionar_lista'):
            self.assertIn(self.client.get(reverse(nome)).status_code, (200, 302))

    def test_status_do_termo_mantem_o_kwarg(self):
        self.assertEqual(reverse('status_coleta', kwargs={'termo_id': 9}), '/termos/9/status/')

    def test_api_nao_muda(self):
        self.assertEqual(reverse('redes'), '/api/redes/')
        self.assertEqual(reverse('termos', args=[1]), '/api/termos/1/detail')


class ListasVisiveisTests(TestCase):

    def test_publicas_e_proprias_ordenadas_por_nome(self):
        ana, bia = User.objects.create_user('ana'), User.objects.create_user('bia')
        Lista.objects.create(nome='B publica', dono=bia, publica=True)
        Lista.objects.create(nome='A propria', dono=ana)
        Lista.objects.create(nome='C alheia', dono=bia)
        self.assertEqual([lista.nome for lista in listas_visiveis(ana)], ['A propria', 'B publica'])


class ListaDescricaoTests(TestCase):

    def test_descricao_padrao_e_vazia(self):
        dono = User.objects.create_user('ana', password=SENHA_USUARIO)
        lista = Lista.objects.create(nome='Sem descricao', dono=dono)
        lista.refresh_from_db()
        self.assertEqual(lista.descricao, '')
        campo = Lista._meta.get_field('descricao')
        self.assertTrue(campo.blank)
        self.assertEqual(campo.verbose_name, 'Descrição')

    def test_admin_expoe_descricao_depois_de_nome_e_publica(self):
        from telegram.admin import ListaAdmin
        self.assertIn('descricao', ListaAdmin.fields)
        self.assertEqual(tuple(ListaAdmin.fields), ('nome', 'publica', 'descricao'))


class ListaCanaisViewTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user('ana', password=SENHA_USUARIO)
        cls.outro = User.objects.create_user('bia', password=SENHA_USUARIO)
        cls.publica = Lista.objects.create(nome='Publica', dono=cls.outro, publica=True)
        cls.propria = Lista.objects.create(nome='Propria', dono=cls.user)
        cls.alheia = Lista.objects.create(nome='Alheia', dono=cls.outro)
        cls.c1 = Canal.objects.create(username='c1', num_participantes=10, num_mensagens=500)
        cls.c2 = Canal.objects.create(username='c2', num_participantes=30, num_mensagens=100)
        cls.c3 = Canal.objects.create(username='c3', num_participantes=30, num_mensagens=100)
        cls.secreto = Canal.objects.create(username='secreto', num_participantes=99)
        cls.publica.canais.add(cls.c1, cls.c2)
        cls.propria.canais.add(cls.c2, cls.c3)
        cls.alheia.canais.add(cls.secreto)

    def setUp(self):
        self.client.force_login(self.user)

    def test_anonimo_redireciona_para_login(self):
        self.client.logout()
        for url in (reverse('lista_canais'), reverse('canal_mensagens', args=[1])):
            resposta = self.client.get(url)
            self.assertEqual(resposta.status_code, 302)
            self.assertTrue(resposta.url.startswith('/login/'))

    def test_rotas(self):
        self.assertEqual(reverse('lista_canais'), '/telegram/listas/')
        self.assertEqual(reverse('canal_mensagens', args=[7]), '/telegram/canais/7/')

    def test_tags_publicas_e_proprias_com_total(self):
        resposta = self.client.get(reverse('lista_canais'))
        self.assertEqual(resposta.status_code, 200)
        listas = {item['nome']: item for item in resposta.context['listas']}
        self.assertEqual(set(listas), {'Publica', 'Propria'})
        self.assertEqual(listas['Publica']['total'], 2)
        self.assertTrue(listas['Publica']['publica'])
        self.assertTrue(resposta.context['tem_listas'])
        self.assertEqual(resposta.context['adicionar_url'], reverse('adicionar_lista') + '?origem=listas')
        self.assertEqual(resposta.context['limpar_url'], reverse('lista_canais'))

    def test_sem_selecao_nao_ha_grid(self):
        resposta = self.client.get(reverse('lista_canais'))
        self.assertIsNone(resposta.context['page_obj'])
        self.assertEqual(resposta.context['total_canais'], 0)
        self.assertEqual(resposta.context['paginas'], [])
        self.assertEqual(resposta.context['voltar_qs'], '')
        self.assertEqual(resposta.context['selecionadas'], [])

    def test_sem_listas_visiveis(self):
        self.client.force_login(User.objects.create_user('nova', password=SENHA_USUARIO))
        Lista.objects.filter(publica=True).update(publica=False)
        resposta = self.client.get(reverse('lista_canais'))
        self.assertEqual(resposta.status_code, 200)
        self.assertFalse(resposta.context['tem_listas'])

    def test_lista_privada_alheia_e_ignorada(self):
        resposta = self.client.get(f'{reverse("lista_canais")}?lista={self.alheia.pk}&lista=abc&lista=99999')
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.context['selecionadas'], [])
        self.assertIsNone(resposta.context['page_obj'])
        self.assertEqual(resposta.context['total_canais'], 0)

    def test_canal_em_duas_listas_aparece_uma_vez(self):
        resposta = self.client.get(f'{reverse("lista_canais")}?lista={self.publica.pk}&lista={self.propria.pk}')
        usernames = [c.username for c in resposta.context['page_obj']]
        # mensagens desc (c1 vence mesmo com menos participantes); empate total cai no username
        self.assertEqual(usernames, ['c1', 'c2', 'c3'])
        self.assertEqual(resposta.context['total_canais'], 3)
        self.assertEqual(len(resposta.context['selecionadas']), 2)

    def test_empate_de_mensagens_desempata_por_participantes_e_depois_username(self):
        self.publica.canais.add(Canal.objects.create(username='d1', num_participantes=50, num_mensagens=100),
                                Canal.objects.create(username='d0', num_participantes=30, num_mensagens=100))
        resposta = self.client.get(f'{reverse("lista_canais")}?lista={self.publica.pk}&lista={self.propria.pk}')
        usernames = [c.username for c in resposta.context['page_obj']]
        self.assertEqual(usernames, ['c1', 'd1', 'c2', 'c3', 'd0'])

    def test_toggle_urls(self):
        resposta = self.client.get(f'{reverse("lista_canais")}?lista={self.publica.pk}')
        itens = {i['id']: i for i in resposta.context['listas']}
        self.assertTrue(itens[self.publica.pk]['selecionada'])
        self.assertFalse(itens[self.propria.pk]['selecionada'])
        self.assertEqual(itens[self.publica.pk]['url'], reverse('lista_canais'))
        self.assertEqual(itens[self.propria.pk]['url'],
                         f'{reverse("lista_canais")}?lista={self.publica.pk}&lista={self.propria.pk}')

    def test_voltar_qs(self):
        resposta = self.client.get(f'{reverse("lista_canais")}?lista={self.publica.pk}&lista={self.propria.pk}')
        voltar = parse_qs(resposta.context['voltar_qs'])['voltar'][0]
        self.assertEqual(voltar, f'lista={self.publica.pk}&lista={self.propria.pk}')

    def test_paginacao_de_50_preserva_selecao(self):
        Canal.objects.bulk_create([Canal(username=f'x{i:03d}') for i in range(60)])
        self.publica.canais.add(*Canal.objects.filter(username__startswith='x'))
        base = f'{reverse("lista_canais")}?lista={self.publica.pk}'
        resposta = self.client.get(base + '&page=2')
        self.assertEqual(resposta.context['total_canais'], 62)
        self.assertEqual(resposta.context['page_obj'].number, 2)
        self.assertEqual(len(resposta.context['page_obj']), 12)
        self.assertEqual(resposta.context['query_sem_page'], f'lista={self.publica.pk}')
        self.assertEqual(resposta.context['paginas'], [1, 2])
        # página inválida cai na primeira/última sem erro
        self.assertEqual(self.client.get(base + '&page=abc').context['page_obj'].number, 1)
        self.assertEqual(self.client.get(base + '&page=99').context['page_obj'].number, 2)
        # o rodapé usa paginator.num_pages da Page do Django (regressão: não era renderizado)
        self.assertContains(resposta, 'Mostrando <strong>51–62</strong> de 62', html=False)
        self.assertContains(resposta, f'href="?lista={self.publica.pk}&amp;page=1"')
        self.assertContains(resposta, 'Ir para a página')

    def test_pagina_unica_mostra_rodape_sem_ir_para(self):
        resposta = self.client.get(f'{reverse("lista_canais")}?lista={self.publica.pk}')
        self.assertContains(resposta, 'Mostrando <strong>1–2</strong> de 2', html=False)
        self.assertNotContains(resposta, 'Ir para a página')

    def test_botao_adicionar_lista_com_origem(self):
        resposta = self.client.get(reverse('lista_canais'))
        self.assertContains(resposta, f'href="{reverse("adicionar_lista")}?origem=listas"')
        self.assertContains(resposta, 'Adicionar lista')
        self.assertNotContains(resposta, 'Importar lista')

    def test_sem_listas_oferece_adicionar_uma_lista(self):
        self.client.force_login(User.objects.create_user('nova', password=SENHA_USUARIO))
        Lista.objects.filter(publica=True).update(publica=False)
        resposta = self.client.get(reverse('lista_canais'))
        self.assertContains(resposta, f'<a href="{reverse("adicionar_lista")}?origem=listas">Adicionar uma lista</a>',
                            html=True)

    def test_lista_sem_canais_nao_sugere_importar_arquivo(self):
        vazia = Lista.objects.create(nome='Vazia', dono=self.user)
        resposta = self.client.get(f'{reverse("lista_canais")}?lista={vazia.pk}')
        self.assertContains(resposta, 'As listas selecionadas ainda não têm canais. Fale com o administrador')
        self.assertNotContains(resposta, 'importe um arquivo')

    def test_dica_da_lista_com_descricao(self):
        Lista.objects.filter(pk=self.propria.pk).update(descricao='Canais de política')
        html = self.client.get(reverse('lista_canais')).content.decode()
        dica = f'dica-lista-{self.propria.pk}'
        self.assertIn(f'aria-describedby="{dica}"', html)
        self.assertIn(f'<span class="tc-dica" role="tooltip" id="{dica}">Canais de política</span>', html)

    def test_dica_fica_fora_do_link_da_tag(self):
        Lista.objects.filter(pk=self.propria.pk).update(descricao='Canais de política')
        html = self.client.get(reverse('lista_canais')).content.decode()
        link = html.split(f'aria-describedby="dica-lista-{self.propria.pk}"', 1)[1].split('</a>', 1)[0]
        self.assertNotIn('tc-dica', link)

    def test_tag_sem_descricao_nao_tem_dica_nem_aria_describedby(self):
        Lista.objects.filter(pk=self.propria.pk).update(descricao='Canais de política')
        html = self.client.get(reverse('lista_canais')).content.decode()
        self.assertNotIn(f'dica-lista-{self.publica.pk}', html)
        self.assertEqual(html.count('aria-describedby'), 1)
        self.assertEqual(html.count('role="tooltip"'), 1)

    def test_sem_nenhuma_descricao_nao_ha_dica(self):
        html = self.client.get(reverse('lista_canais')).content.decode()
        for trecho in ('aria-describedby', 'role="tooltip"', 'class="tc-dica"', 'dica-lista-'):
            with self.subTest(trecho=trecho):
                self.assertNotIn(trecho, html)

    def test_descricao_so_com_espacos_conta_como_sem_descricao(self):
        Lista.objects.filter(pk=self.publica.pk).update(descricao='   \n\t ')
        resposta = self.client.get(reverse('lista_canais'))
        itens = {i['id']: i for i in resposta.context['listas']}
        self.assertEqual(itens[self.publica.pk]['descricao'], '')
        html = resposta.content.decode()
        self.assertNotIn(f'dica-lista-{self.publica.pk}', html)
        self.assertNotIn('aria-describedby', html)
        self.assertNotIn('role="tooltip"', html)

    def test_descricao_aparece_somente_dentro_da_dica(self):
        texto = 'Descricao-unica-9f3a'
        Lista.objects.filter(pk=self.propria.pk).update(descricao=texto)
        for url in (reverse('lista_canais'), f'{reverse("lista_canais")}?lista={self.propria.pk}'):
            with self.subTest(url=url):
                html = self.client.get(url).content.decode()
                self.assertEqual(html.count(texto), 1)
                self.assertIn(f'role="tooltip" id="dica-lista-{self.propria.pk}">{texto}</span>', html)

    def test_descricao_e_escapada_na_dica(self):
        Lista.objects.filter(pk=self.propria.pk).update(descricao='<b>negrito</b>')
        html = self.client.get(reverse('lista_canais')).content.decode()
        self.assertNotIn('<b>negrito</b>', html)
        self.assertIn('&lt;b&gt;negrito&lt;/b&gt;', html)

    def test_limpar_selecao_fica_na_legenda_e_nao_ha_linha_de_topo(self):
        url = f'{reverse("lista_canais")}?lista={self.publica.pk}'
        html = self.client.get(url).content.decode()
        self.assertNotIn('tc-listas-topo', html)
        legenda = html.split('<div class="tc-legenda">', 1)[1].split('</div>', 1)[0]
        self.assertIn(f'<a class="tc-link" href="{reverse("lista_canais")}">Limpar seleção</a>', legenda)
        self.assertEqual(html.count('Limpar seleção'), 1)
        self.assertIn('role="group" aria-label="Listas de canais"', html)

    def test_sem_selecao_nao_ha_limpar_selecao_nem_linha_de_topo(self):
        html = self.client.get(reverse('lista_canais')).content.decode()
        self.assertNotIn('tc-listas-topo', html)
        self.assertNotIn('Limpar seleção', html)

    def test_texto_e_caption_dizem_ordenados_por_mensagens(self):
        html = self.client.get(f'{reverse("lista_canais")}?lista={self.publica.pk}').content.decode()
        self.assertEqual(html.count('ordenados por mensagens coletadas'), 2)  # texto do total e <caption>
        self.assertNotIn('ordenados por participantes', html)


@mock.patch('telegram.views.busca_mensagens')
class CanalMensagensViewTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user('ana', password=SENHA_USUARIO)
        cls.outro = User.objects.create_user('bia', password=SENHA_USUARIO)
        cls.publica = Lista.objects.create(nome='Publica', dono=cls.outro, publica=True)
        cls.alheia = Lista.objects.create(nome='Alheia', dono=cls.outro)
        cls.canal = Canal.objects.create(username='canal', id_numerico=1001)
        cls.sem_id = Canal.objects.create(username='novo')
        cls.privado = Canal.objects.create(username='privado', id_numerico=2002)
        cls.orfao = Canal.objects.create(username='orfao', id_numerico=3003)
        cls.publica.canais.add(cls.canal, cls.sem_id)
        cls.alheia.canais.add(cls.privado)

    def setUp(self):
        self.client.force_login(self.user)
        self.periodo = mock.patch('telegram.views.periodo_canal', return_value=()).start()
        self.addCleanup(mock.patch.stopall)

    def url(self, pk=None, **params):
        base = reverse('canal_mensagens', args=[pk or self.canal.pk])
        return f'{base}?{urlencode(params)}' if params else base

    def amostra(self):
        return [{'message_id': 1, 'texto': 'olá', 'data': None, 'views': 1, 'forwards': 0, 'midia': None,
                 'url': 'https://t.me/canal/1'}]

    def test_paginacao_renderizada(self, busca):
        busca.return_value = (60, self.amostra())
        resposta = self.client.get(self.url(termo='olá', page=2))
        self.assertContains(resposta, 'Mostrando <strong>26–50</strong> de 60', html=False)
        self.assertContains(resposta, 'Página <strong>2</strong> de 3', html=False)
        self.assertContains(resposta, 'page=3"')
        self.assertContains(resposta, 'Ir para a página')
        # página única: só a contagem, sem navegação compacta nem "Ir para"
        busca.return_value = (1, self.amostra())
        resposta = self.client.get(self.url())
        self.assertContains(resposta, 'Mostrando <strong>1–1</strong> de 1', html=False)
        self.assertNotContains(resposta, 'Ir para a página')
        self.assertNotContains(resposta, 'class="tc-mini"')

    def test_filtro_de_data_vazio_mostra_periodo_coletado(self, busca):
        busca.return_value = (0, [])
        tz = dj_timezone.get_current_timezone()
        self.periodo.return_value = (datetime(2025, 1, 1, 9, 0, tzinfo=tz), datetime(2025, 2, 20, 15, 5, tzinfo=tz))
        resposta = self.client.get(self.url(dt_inicio='2025-03-20', dt_final='2025-03-21'))
        self.periodo.assert_called_once_with(1001)
        self.assertContains(resposta, 'vão de <strong>01/01/2025</strong> a <strong>20/02/2025</strong>', html=False)
        # canal sem nenhuma mensagem coletada
        self.periodo.return_value = ()
        resposta = self.client.get(self.url(dt_inicio='2025-03-20'))
        self.assertContains(resposta, 'Ainda não há mensagens coletadas deste canal.')

    def test_periodo_so_e_consultado_com_filtro_de_data_sem_resultado(self, busca):
        busca.return_value = (0, [])
        self.client.get(self.url(termo='nada'))
        busca.return_value = (5, self.amostra())
        self.client.get(self.url(dt_inicio='2025-01-01'))
        self.periodo.assert_not_called()

    def test_canal_fora_das_listas_visiveis_da_404(self, busca):
        for canal in (self.privado, self.orfao):
            self.assertEqual(self.client.get(self.url(canal.pk)).status_code, 404)
        self.assertEqual(self.client.get(self.url(99999)).status_code, 404)
        busca.assert_not_called()

    def test_canal_sem_id_numerico_nao_consulta_datalake(self, busca):
        resposta = self.client.get(self.url(self.sem_id.pk))
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.context['estado'], 'nao_sincronizado')
        busca.assert_not_called()

    def test_data_final_anterior_a_inicial_nao_consulta_datalake(self, busca):
        resposta = self.client.get(self.url(dt_inicio='2025-02-01', dt_final='2025-01-01'))
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.context['estado'], 'form_invalido')
        self.assertEqual(resposta.context['form'].errors['dt_final'],
                         ['A data final deve ser igual ou posterior à data inicial.'])
        busca.assert_not_called()

    def test_data_invalida_nao_consulta_datalake(self, busca):
        resposta = self.client.get(self.url(dt_inicio='01/02/2025'))
        self.assertEqual(resposta.context['estado'], 'form_invalido')
        busca.assert_not_called()

    def test_sem_filtros_usa_padroes(self, busca):
        busca.return_value = (1, self.amostra())
        resposta = self.client.get(self.url())
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.context['estado'], 'ok')
        busca.assert_called_once_with(1001, dt_inicio=None, dt_final=None, termo=None, limit=25, offset=0)
        self.assertEqual(resposta.context['mensagens'], self.amostra())
        self.assertEqual(resposta.context['pagina'].count, 1)
        self.assertEqual(resposta.context['termo'], '')
        self.assertEqual(resposta.context['voltar_url'], reverse('lista_canais'))

    def test_filtros_repassados_no_fuso_local(self, busca):
        busca.return_value = (0, [])
        resposta = self.client.get(self.url(dt_inicio='2025-03-01', dt_final='2025-03-31', termo='  100%_x  '))
        tz = zoneinfo.ZoneInfo('America/Sao_Paulo')
        kwargs = busca.call_args.kwargs
        self.assertEqual(busca.call_args.args, (1001,))
        self.assertEqual(kwargs['dt_inicio'], datetime(2025, 3, 1, 0, 0, tzinfo=tz))
        self.assertEqual(kwargs['dt_final'], datetime(2025, 3, 31, 23, 59, 59, 999999, tzinfo=tz))
        self.assertEqual(kwargs['termo'], '100%_x')
        self.assertEqual(resposta.context['termo'], '100%_x')
        self.assertEqual(resposta.context['pagina'].count, 0)

    def test_paginacao_repassa_limit_e_offset(self, busca):
        busca.return_value = (120, self.amostra())
        resposta = self.client.get(self.url(page=3, por_pagina=25, termo='a'))
        self.assertEqual(busca.call_args.kwargs['limit'], 25)
        self.assertEqual(busca.call_args.kwargs['offset'], 50)
        self.assertEqual(resposta.context['pagina'].number, 3)
        self.assertEqual(resposta.context['pagina'].num_pages, 5)
        self.assertEqual(resposta.context['paginas'], [1, 2, 3, 4, 5])
        self.assertEqual(resposta.context['query_sem_page'], 'por_pagina=25&termo=a')

    def test_por_pagina_invalido_cai_para_25(self, busca):
        busca.return_value = (10, self.amostra())
        for valor in ('500', 'abc', '0', '-5', ''):
            resposta = self.client.get(self.url(por_pagina=valor))
            self.assertEqual(resposta.context['estado'], 'ok', valor)
            self.assertEqual(busca.call_args.kwargs['limit'], 25, valor)
        busca.return_value = (500, self.amostra())
        self.client.get(self.url(por_pagina=100, page=2))
        self.assertEqual((busca.call_args.kwargs['limit'], busca.call_args.kwargs['offset']), (100, 100))

    def test_page_invalida_vira_primeira(self, busca):
        busca.return_value = (100, self.amostra())
        for valor in ('abc', '0', '-3', ''):
            resposta = self.client.get(self.url(page=valor))
            self.assertEqual(resposta.context['pagina'].number, 1, valor)
            self.assertEqual(busca.call_args.kwargs['offset'], 0, valor)

    def test_page_acima_da_ultima_refaz_busca_na_ultima(self, busca):
        busca.side_effect = [(60, []), (60, self.amostra())]
        resposta = self.client.get(self.url(page=99))
        self.assertEqual(busca.call_count, 2)
        self.assertEqual(busca.call_args.kwargs['offset'], 50)
        self.assertEqual(resposta.context['pagina'].number, 3)
        self.assertEqual(resposta.context['mensagens'], self.amostra())

    def test_erro_no_datalake_mostra_estado_amigavel(self, busca):
        busca.side_effect = RuntimeError('conexão recusada')
        with self.assertLogs('telegram.views', level='ERROR'):
            resposta = self.client.get(self.url())
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.context['estado'], 'erro_datalake')
        self.assertEqual(resposta.context['mensagens'], [])
        self.assertIsNone(resposta.context['pagina'])

    def test_voltar_so_aceita_lista(self, busca):
        busca.return_value = (0, [])
        resposta = self.client.get(self.url(voltar='lista=1&lista=3'))
        self.assertEqual(resposta.context['voltar_url'], f'{reverse("lista_canais")}?lista=1&lista=3')
        self.assertEqual(resposta.context['voltar'], 'lista=1&lista=3')
        resposta = self.client.get(self.url(voltar='https://evil.example/'))
        self.assertEqual(resposta.context['voltar_url'], reverse('lista_canais'))
        self.assertEqual(resposta.context['voltar'], '')

    def test_mensagem_sem_texto_chega_ao_contexto(self, busca):
        busca.return_value = (1, [dict(self.amostra()[0], texto=None, midia='Foto')])
        resposta = self.client.get(self.url())
        self.assertIsNone(resposta.context['mensagens'][0]['texto'])


class FiltroMensagensFormTests(SimpleTestCase):

    def test_vazio_e_valido_com_padrao(self):
        form = FiltroMensagensForm({})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data['por_pagina'], 25)
        self.assertIsNone(form.cleaned_data['dt_inicio'])
        self.assertEqual(form.cleaned_data['termo'], '')

    def test_por_pagina(self):
        for bruto, esperado in (('25', 25), ('50', 50), ('100', 100), ('500', 25), ('x', 25), ('', 25)):
            form = FiltroMensagensForm({'por_pagina': bruto})
            self.assertTrue(form.is_valid(), bruto)
            self.assertEqual(form.cleaned_data['por_pagina'], esperado, bruto)

    def test_termo_strip_e_limite(self):
        form = FiltroMensagensForm({'termo': '  vacina '})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data['termo'], 'vacina')
        self.assertFalse(FiltroMensagensForm({'termo': 'a' * 201}).is_valid())

    def test_datas(self):
        self.assertTrue(FiltroMensagensForm({'dt_inicio': '2025-01-01', 'dt_final': '2025-01-01'}).is_valid())
        form = FiltroMensagensForm({'dt_inicio': '2025-01-02', 'dt_final': '2025-01-01'})
        self.assertFalse(form.is_valid())
        self.assertIn('dt_final', form.errors)
        self.assertFalse(FiltroMensagensForm({'dt_inicio': '02/01/2025'}).is_valid())

    def test_widgets(self):
        form = FiltroMensagensForm()
        self.assertEqual(form.fields['dt_inicio'].widget.input_type, 'date')
        self.assertEqual(form.fields['termo'].widget.input_type, 'search')
        self.assertEqual(form.fields['por_pagina'].widget.attrs['class'], 'form-select')
        self.assertEqual(form.fields['termo'].widget.attrs['class'], 'form-control')


class PaginacaoTests(SimpleTestCase):

    def test_paginas_visiveis(self):
        self.assertEqual(paginas_visiveis(50, 195), [1, None, 49, 50, 51, None, 195])
        self.assertEqual(paginas_visiveis(1, 195), [1, 2, 3, 4, 5, None, 195])
        self.assertEqual(paginas_visiveis(4, 195), [1, 2, 3, 4, 5, None, 195])
        self.assertEqual(paginas_visiveis(195, 195), [1, None, 191, 192, 193, 194, 195])
        self.assertEqual(paginas_visiveis(192, 195), [1, None, 191, 192, 193, 194, 195])
        self.assertEqual(paginas_visiveis(1, 1), [1])
        self.assertEqual(paginas_visiveis(2, 3), [1, 2, 3])
        self.assertEqual(paginas_visiveis(3, 7), [1, 2, 3, 4, 5, None, 7])

    def test_pagina_mensagens(self):
        pagina = PaginaMensagens(3, 25, 120)
        self.assertEqual((pagina.number, pagina.per_page, pagina.count, pagina.num_pages), (3, 25, 120, 5))
        self.assertTrue(pagina.has_previous() and pagina.has_next())
        self.assertEqual((pagina.previous_page_number(), pagina.next_page_number()), (2, 4))
        self.assertEqual((pagina.start_index(), pagina.end_index()), (51, 75))
        self.assertEqual(pagina.paginas_visiveis, [1, 2, 3, 4, 5])

    def test_ultima_pagina_e_limites(self):
        pagina = PaginaMensagens(5, 25, 120)
        self.assertFalse(pagina.has_next())
        self.assertEqual((pagina.start_index(), pagina.end_index()), (101, 120))
        self.assertFalse(PaginaMensagens(1, 25, 120).has_previous())

    def test_normaliza_pagina(self):
        self.assertEqual(PaginaMensagens('abc', 25, 100).number, 1)
        self.assertEqual(PaginaMensagens(None, 25, 100).number, 1)
        self.assertEqual(PaginaMensagens(0, 25, 100).number, 1)
        self.assertEqual(PaginaMensagens(-2, 25, 100).number, 1)
        self.assertEqual(PaginaMensagens(99, 25, 100).number, 4)
        self.assertEqual(PaginaMensagens('2', 25, 100).number, 2)

    def test_sem_mensagens(self):
        pagina = PaginaMensagens(1, 25, 0)
        self.assertEqual(pagina.num_pages, 1)
        self.assertEqual((pagina.start_index(), pagina.end_index()), (0, 0))
        self.assertFalse(pagina.has_next() or pagina.has_previous())


class BuscaMensagensTests(SimpleTestCase):

    def test_sql_parametrizado_e_conexao_fechada(self):
        conn, cur = conexao_falsa(total=2, linhas=[mensagem_pg(2, 'dois'), mensagem_pg(1, None, media_type='photo')])
        ini = datetime(2025, 3, 1, tzinfo=timezone.utc)
        perigoso = "50%_off\\' OR 1=1 --"
        with mock.patch('telegram.datalake.connect_postgresql', return_value=conn) as conecta:
            total, mensagens = busca_mensagens(1001, ini, None, perigoso, limit=50, offset=100)
        conecta.assert_called_once_with('pg_baoba')
        conn.close.assert_called_once()
        self.assertEqual(total, 2)
        self.assertEqual(cur.execute.call_count, 2)
        (sql_total, p_total), (sql_pagina, p_pagina) = [c.args for c in cur.execute.call_args_list]
        self.assertIn('count(*)', sql_total)
        self.assertIn('LIMIT %(limit)s OFFSET %(offset)s', sql_pagina)
        self.assertIn("ORDER BY telegram_ts(source->>'timestamp') DESC", sql_pagina)
        for sql in (sql_total, sql_pagina):
            self.assertIn("telegram_ts(source->>'timestamp') >= %(ini)s", sql)
            self.assertIn("ILIKE %(termo)s ESCAPE '\\'", sql)
            self.assertNotIn('1001', sql)
            self.assertNotIn('OR 1=1', sql)
            self.assertNotIn('50%', sql)
        self.assertEqual(p_total, {'canal': 1001, 'ini': ini, 'fim': None,
                                   'termo': "%50\\%\\_off\\\\' OR 1=1 --%"})
        self.assertEqual(p_pagina, {**p_total, 'limit': 50, 'offset': 100})
        self.assertEqual([m['message_id'] for m in mensagens], [2, 1])
        self.assertEqual(mensagens[1]['midia'], 'Foto')
        self.assertIsNone(mensagens[1]['texto'])

    def test_sem_termo_envia_none(self):
        conn, cur = conexao_falsa()
        with mock.patch('telegram.datalake.connect_postgresql', return_value=conn):
            self.assertEqual(busca_mensagens(1), (0, []))
        self.assertIsNone(cur.execute.call_args_list[0].args[1]['termo'])
        self.assertEqual(cur.execute.call_args_list[1].args[1]['limit'], 25)

    def test_conexao_fechada_mesmo_com_erro(self):
        conn, cur = conexao_falsa()
        cur.execute.side_effect = RuntimeError('falhou')
        with mock.patch('telegram.datalake.connect_postgresql', return_value=conn):
            with self.assertRaises(RuntimeError):
                busca_mensagens(1)
        conn.close.assert_called_once()

    def test_erro_de_conexao_propaga(self):
        with mock.patch('telegram.datalake.connect_postgresql', side_effect=RuntimeError('sem rede')):
            with self.assertRaises(RuntimeError):
                busca_mensagens(1)

    def test_periodo_canal(self):
        conn, cur = conexao_falsa(total=0, linhas=[])
        cur.fetchone.return_value = (datetime(2025, 1, 1, 3, 0, tzinfo=timezone.utc),
                                     datetime(2025, 2, 20, 18, 5, tzinfo=timezone.utc))
        with mock.patch('telegram.datalake.connect_postgresql', return_value=conn):
            inicio, fim = periodo_canal(1001)
        self.assertEqual((inicio.day, inicio.hour, fim.day, fim.hour), (1, 0, 20, 15))
        self.assertEqual(cur.execute.call_args[0][1], {'canal': 1001})
        conn.close.assert_called_once()
        cur.fetchone.return_value = (None, None)
        with mock.patch('telegram.datalake.connect_postgresql', return_value=conn):
            self.assertEqual(periodo_canal(1001), ())

    def test_formata_mensagem(self):
        doc = mensagem_pg(7, 'texto', username='meucanal', views=None, forwards='3',
                          timestamp='2025-03-10T23:30:00+00:00')[0]
        msg = formata_mensagem(doc)
        self.assertEqual(msg['url'], 'https://t.me/meucanal/7')
        self.assertEqual((msg['views'], msg['forwards']), (0, 3))
        self.assertTrue(dj_timezone.is_aware(msg['data']))
        self.assertEqual(msg['data'].isoformat(), '2025-03-10T20:30:00-03:00')  # America/Sao_Paulo

    def test_midia(self):
        for bruto, rotulo in (('photo', 'Foto'), ('document', 'Documento'), ('MessageMediaWebPage', 'Link'),
                              ('MessageMediaPoll', 'Mídia'), (None, None), ('', None)):
            self.assertEqual(formata_mensagem(mensagem_pg(media_type=bruto)[0])['midia'], rotulo, bruto)
        self.assertIsNone(formata_mensagem(mensagem_pg(texto='')[0])['texto'])


class TemplateTagsTests(SimpleTestCase):

    def test_milhar(self):
        self.assertEqual(milhar(4870), '4.870')
        self.assertEqual(milhar(1234567), '1.234.567')
        self.assertEqual(milhar(999), '999')
        self.assertEqual(milhar(0), '0')
        self.assertEqual(milhar(None), '0')

    def test_destaca(self):
        self.assertEqual(destaca('A vacina chegou. VACINA!', 'vacina'),
                         'A <mark>vacina</mark> chegou. <mark>VACINA</mark>!')
        self.assertEqual(destaca('texto', ''), 'texto')
        self.assertEqual(destaca('texto', None), 'texto')

    def test_destaca_nao_permite_injecao(self):
        resultado = destaca('<script>alert(1)</script> ok', 'ok')
        self.assertEqual(resultado, '&lt;script&gt;alert(1)&lt;/script&gt; <mark>ok</mark>')
        self.assertEqual(destaca('texto', '<b>'), 'texto')
        self.assertEqual(destaca('a <b> c', '<b>'), 'a <mark>&lt;b&gt;</mark> c')
        self.assertEqual(destaca('a & b', 'amp'), 'a &amp; b')
        self.assertEqual(destaca('a.b', '.'), 'a<mark>.</mark>b')

    def test_destaca_em_template(self):
        saida = Template('{% load telegram_tags %}{{ t|destaca:q }}|{{ n|milhar }}').render(
            Context({'t': '<i>x</i> vacina', 'q': 'vacina', 'n': 12345}))
        self.assertEqual(saida, '&lt;i&gt;x&lt;/i&gt; <mark>vacina</mark>|12.345')


class _ColetaLinks(HTMLParser):
    """Coleta os <a> (atributos, texto, tags internas, se estão aninhados e se estão dentro de <nav>)."""

    def __init__(self):
        super().__init__()
        self.links = []
        self._abertos = []
        self._nav = 0

    def handle_starttag(self, tag, attrs):
        if tag == 'nav':
            self._nav += 1
        if tag == 'a':
            link = {'attrs': dict(attrs), 'texto': [], 'tags': [], 'aninhado': bool(self._abertos),
                    'em_nav': self._nav > 0}
            self.links.append(link)
            self._abertos.append(link)
        elif self._abertos:
            self._abertos[-1]['tags'].append(tag)

    def handle_endtag(self, tag):
        if tag == 'nav':
            self._nav -= 1
        if tag == 'a' and self._abertos:
            self._abertos.pop()

    def handle_data(self, data):
        for link in self._abertos:
            link['texto'].append(data)


def coleta_links(html):
    parser = _ColetaLinks()
    parser.feed(html)
    for link in parser.links:
        link['texto'] = ' '.join(''.join(link['texto']).split())
    return parser.links


class MenuSuperiorTests(TestCase):
    """Req. 1 de telegram-lista-canais-ajustes: o menu leva à página inicial em qualquer tela."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user('ana', password=SENHA_USUARIO)

    def setUp(self):
        self.client.force_login(self.user)

    def links_do_nav(self, url):
        resposta = self.client.get(url)
        self.assertEqual(resposta.status_code, 200)
        return [l for l in coleta_links(resposta.content.decode()) if l['em_nav']]

    def test_rota_index_nomeada(self):
        self.assertEqual(reverse('index'), '/')

    def test_links_do_menu_fora_da_home(self):
        for url in ('/painel/', reverse('lista_canais')):
            with self.subTest(url=url):
                links = self.links_do_nav(url)
                hrefs = {l['texto'] or 'logo': l['attrs'].get('href') for l in links}
                self.assertEqual(hrefs['logo'], '/')
                self.assertEqual(hrefs['Início'], '/')
                self.assertEqual(hrefs['Como funciona'], '/#como-funciona')
                self.assertEqual(hrefs['Como ter acesso'], '/#acesso')
                self.assertEqual(hrefs['Institucional'], '/#institucional')
                self.assertEqual(hrefs['Acessar Sistema'], reverse('login'))
                self.assertFalse([l for l in links if l['attrs'].get('href', '').startswith('#')])

    def test_links_do_menu_na_home(self):
        links = self.links_do_nav('/')
        self.assertIn('/#como-funciona', [l['attrs'].get('href') for l in links])
        self.assertFalse([l for l in links if l['attrs'].get('href', '').startswith('#')])

    def test_main_continua_no_base(self):
        self.assertContains(self.client.get('/painel/'), 'id="main"')


class LinkDoCanalGridTests(TestCase):
    """Req. 2 (grid): o título leva às mensagens e o logo leva ao Telegram."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user('ana', password=SENHA_USUARIO)
        cls.lista = Lista.objects.create(nome='Minha', dono=cls.user)
        cls.outra = Lista.objects.create(nome='Outra', dono=cls.user)
        cls.canal = Canal.objects.create(username='meucanal', titulo='Notícias do Brasil', num_mensagens=7)
        cls.inativo = Canal.objects.create(username='parado', titulo='Canal parado', status='I')
        cls.lista.canais.add(cls.canal, cls.inativo)

    def setUp(self):
        self.client.force_login(self.user)
        self.url = f'{reverse("lista_canais")}?lista={self.lista.pk}&lista={self.outra.pk}'
        resposta = self.client.get(self.url)
        self.assertEqual(resposta.status_code, 200)
        self.voltar_qs = resposta.context['voltar_qs']
        self.html = resposta.content.decode()
        self.links = coleta_links(self.html)
        self.href_msgs = f'{reverse("canal_mensagens", args=[self.canal.pk])}?{self.voltar_qs}'

    def link_msgs(self, links=None):
        return [l for l in (links or self.links)
                if '@meucanal' in l['texto'] and 'tc-canal-msgs' in l['attrs'].get('class', '')]

    def test_usuario_e_titulo_formam_um_link_para_as_mensagens(self):
        msgs = self.link_msgs()
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]['attrs']['href'], self.href_msgs)
        self.assertNotIn('target', msgs[0]['attrs'])
        self.assertEqual(msgs[0]['texto'], '@meucanal Notícias do Brasil')

    def test_numero_de_mensagens_usa_o_mesmo_voltar(self):
        numero = [l for l in self.links if 'tc-msgs-link' in l['attrs'].get('class', '')
                  and l['attrs']['href'] == self.href_msgs]
        self.assertEqual(len(numero), 1)

    def test_link_do_telegram_so_com_icone(self):
        tg = [l for l in self.links if l['attrs'].get('href') == 'https://t.me/meucanal']
        self.assertEqual(len(tg), 1)
        attrs = tg[0]['attrs']
        self.assertEqual(attrs['target'], '_blank')
        self.assertEqual(attrs['rel'], 'noopener')
        self.assertEqual(attrs['aria-label'], 'Abrir @meucanal no Telegram (nova aba)')
        self.assertEqual(attrs['title'], 'Abrir no Telegram')
        self.assertEqual(attrs['class'], 'tc-tg')
        self.assertEqual(tg[0]['texto'], '')
        self.assertIn('svg', tg[0]['tags'])

    def test_nenhum_link_do_telegram_contem_o_usuario_como_texto(self):
        links_tg = [l for l in self.links if l['attrs'].get('href', '').startswith('https://t.me/')]
        self.assertTrue(links_tg)
        for link in links_tg:
            self.assertNotIn('@', link['texto'])

    def test_links_nao_sao_aninhados(self):
        self.assertFalse([l for l in self.links if l['aninhado']])

    def test_icone_generico_saiu_e_logo_do_telegram_entrou(self):
        self.assertNotIn('M14 4h6v6M20 4l-9 9', self.html)
        self.assertNotIn('tc-canal-link', self.html)
        self.assertIn('class="ico ico-tg" width="16" height="16"', self.html)

    def test_selo_de_status_continua_abaixo_do_link(self):
        self.assertEqual(self.html.count('class="tc-status"'), 1)
        self.assertLess(self.html.index('@parado'), self.html.index('class="tc-status"'))

    def test_canal_sem_titulo_so_tem_usuario(self):
        Canal.objects.filter(pk=self.canal.pk).update(titulo='')
        resposta = self.client.get(self.url)
        msgs = self.link_msgs(coleta_links(resposta.content.decode()))
        self.assertEqual(msgs[0]['texto'], '@meucanal')


@mock.patch('telegram.views.busca_mensagens')
class IconeTelegramPaginaDoCanalTests(TestCase):
    """Req. 2.7: o cabeçalho e as mensagens do canal usam o logo do Telegram."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user('ana', password=SENHA_USUARIO)
        cls.lista = Lista.objects.create(nome='Minha', dono=cls.user)
        cls.canal = Canal.objects.create(username='canal', id_numerico=1001)
        cls.lista.canais.add(cls.canal)

    def setUp(self):
        self.client.force_login(self.user)
        mock.patch('telegram.views.periodo_canal', return_value=()).start()
        self.addCleanup(mock.patch.stopall)

    def pagina(self, busca):
        busca.return_value = (2, [{'message_id': i, 'texto': f'msg {i}', 'data': None, 'views': 1, 'forwards': 0,
                                   'midia': None, 'url': f'https://t.me/canal/{i}'} for i in (1, 2)])
        resposta = self.client.get(reverse('canal_mensagens', args=[self.canal.pk]))
        self.assertEqual(resposta.status_code, 200)
        return resposta.content.decode()

    def test_cabecalho_continua_para_o_telegram_com_o_logo(self, busca):
        html = self.pagina(busca)
        cab = [l for l in coleta_links(html) if 'tc-canal-link' in l['attrs'].get('class', '')]
        self.assertEqual(len(cab), 1)
        self.assertEqual(cab[0]['attrs']['href'], 'https://t.me/canal')
        self.assertEqual(cab[0]['attrs']['target'], '_blank')
        self.assertEqual(cab[0]['texto'], '@canal')
        self.assertIn('svg', cab[0]['tags'])
        self.assertIn('class="ico ico-tg" width="13" height="13"', html)

    def test_cada_mensagem_tem_o_logo(self, busca):
        html = self.pagina(busca)
        por_msg = [l for l in coleta_links(html) if 'tc-m-link' in l['attrs'].get('class', '')]
        self.assertEqual([l['attrs']['href'] for l in por_msg], ['https://t.me/canal/1', 'https://t.me/canal/2'])
        for link in por_msg:
            self.assertEqual(link['attrs']['aria-label'], 'Abrir no Telegram')
            self.assertIn('svg', link['tags'])
        self.assertEqual(html.count('class="ico ico-tg tc-m-ico" width="12" height="12"'), 2)

    def test_icone_generico_saiu_da_pagina_do_canal(self, busca):
        self.assertNotIn('M14 4h6v6M20 4l-9 9', self.pagina(busca))
