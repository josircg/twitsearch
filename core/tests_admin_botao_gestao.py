from django.contrib.auth.models import Group, Permission, User
from django.test import TestCase, override_settings
from django.utils.html import escape

from core.models import Projeto, Rede
from twitsearch.test_credentials import CHAVE_HASH, SENHA_USUARIO

GESTAO = 'https://gestao.exemplo.br'


@override_settings(GESTAO_URL=GESTAO, PROJETO_HASH_KEY=CHAVE_HASH)
class BotaoGestaoTests(TestCase):
    """Botão "Gestão" no formulário do monitoramento (spec projeto-botao-gestao)."""

    @classmethod
    def setUpTestData(cls):
        cls.telegram = Rede.objects.create(nome='Telegram')
        cls.youtube = Rede.objects.create(nome='Youtube')
        cls.admin = User.objects.create_superuser('chefe', 'chefe@exemplo.br', SENHA_USUARIO)
        cls.dono = User.objects.create_user('dono', password=SENHA_USUARIO)

    def setUp(self):
        self.client.force_login(self.admin)

    def projeto(self, *redes, prefix=''):
        projeto = Projeto.objects.create(nome='P', objetivo='x', usuario=self.dono, prefix=prefix)
        projeto.redes.set(redes or [self.telegram])
        return projeto

    def formulario(self, projeto):
        resposta = self.client.get(f'/admin/core/projeto/{projeto.pk}/change/')
        self.assertEqual(resposta.status_code, 200)
        return resposta

    def assertBotao(self, resposta, projeto):
        url = Projeto.objects.get(pk=projeto.pk).url_resultado
        self.assertTrue(url)
        self.assertContains(resposta, f'href="{escape(url)}"')
        self.assertContains(resposta, '>Gestão</a>')
        self.assertContains(resposta, 'target="_blank"')

    def test_projeto_telegram_com_prefixo_tem_o_botao(self):
        projeto = self.projeto(prefix='telegram')
        self.assertBotao(self.formulario(projeto), projeto)

    def test_projeto_com_prefixo_leva_o_idx_sem_ds(self):
        projeto = self.projeto(prefix='capitu')
        resposta = self.formulario(projeto)
        self.assertBotao(resposta, projeto)
        self.assertContains(resposta, 'idx=capitu')
        self.assertNotContains(resposta, 'ds=telegram')

    def test_projeto_de_outra_rede_com_prefixo_tem_o_botao(self):
        projeto = self.projeto(self.youtube, prefix='youtube')
        self.assertBotao(self.formulario(projeto), projeto)

    def test_projeto_sem_prefixo_nao_tem_o_botao(self):
        for redes in ((self.telegram,), (self.youtube,)):
            with self.subTest(redes=redes):
                self.assertNotContains(self.formulario(self.projeto(*redes)), '>Gestão</a>')

    @override_settings(GESTAO_URL='')
    def test_sem_gestao_url_nao_tem_o_botao(self):
        self.assertNotContains(self.formulario(self.projeto(prefix='capitu')), '>Gestão</a>')

    @override_settings(PROJETO_HASH_KEY='')
    def test_sem_chave_nao_tem_o_botao(self):
        self.assertNotContains(self.formulario(self.projeto(prefix='capitu')), '>Gestão</a>')

    def staff(self, username, *grupos):
        usuario = User.objects.create_user(username, password=SENHA_USUARIO, is_staff=True)
        usuario.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='core', codename__in=['view_projeto', 'change_projeto']))
        usuario.groups.set(grupos)
        return usuario

    def test_staff_fora_do_grupo_ve_o_botao(self):
        # formulário só de leitura (projeto_readonly): antes dava KeyError 'objetivo' no get_form
        projeto = self.projeto(prefix='capitu')
        self.client.force_login(self.staff('equipe'))
        self.assertBotao(self.formulario(projeto), projeto)

    def test_staff_do_grupo_ve_o_botao(self):
        grupo = Group.objects.create(name='Equipe')
        projeto = self.projeto(prefix='capitu')
        projeto.grupo = grupo
        projeto.save(update_fields=['grupo'])
        self.client.force_login(self.staff('equipe2', grupo))
        self.assertBotao(self.formulario(projeto), projeto)

    def test_tela_de_inclusao_nao_tem_o_botao(self):
        resposta = self.client.get('/admin/core/projeto/add/')
        self.assertEqual(resposta.status_code, 200)
        self.assertNotContains(resposta, '>Gestão</a>')
