from collections import Counter
from urllib.parse import urlencode

from django.conf import settings
from django.db import models, connection
from django.db.models import Sum
from django.contrib.auth.models import User, Group
from django.urls import reverse
from django.utils.safestring import mark_safe

from core import clean_pontuation, stopwords, log_message
from core.hash_projeto import indice_valido, token_projeto
from telegram.models import Lista, DS_TELEGRAM

PROC_IMPORTACAO = 'I'   # Importação via busca regular
PROC_PREMIUM = 'A'      # Importação Premium/Básica (antiga Academic)
PROC_FULL = 'F'         # Importação Full Archive - Mais recentes
PROC_RELEVANTE = 'L'    # Importação Full Archive - Mais relevantes
PROC_COMMENTS = 'M'    # Importação Full Archive - Mais relevantes
PROC_CONTINUA = 'C'     # Captura Continuada (Quando um processo é interrompido)
PROC_YOUTUBE = 'Y'      # Importação Youtube
PROC_IMPORTUSER = 'U'   # Busca na rede tweets de um determinado usuário
PROC_RETWEET = 'R'      # Busca na rede retweets de um determinado tweet
PROC_BUSCAGLOBAL = 'G'  # Busca na própria base PostgreSQL
PROC_OPENSEARCH = 'O'   # Busca na base do OpenSearch/ElasticSearch
PROC_FILTROPROJ = 'P'   # Filtro dentro do projeto
PROC_ESTIMATE = 'E'     # Calcula estimativa de tweets
PROC_MATCH = 'H'        # Faz o match de tweets orfãos de projeto
PROC_TAGS = 'T'         # Geração de arquivo CSV com as TAGs
PROC_NETWORK = 'N'      # Geração de Grafo
PROC_BACKUP = 'B'       # Backup JSON
PROC_JSON_IMPORT = 'J'  # Importação dos JSONs pendentes
PROC_FECHAMENTO = 'X'   # Fechamento do Projeto e cálculo das estatísticas

TIPO_BUSCA = (
    (PROC_PREMIUM,     'Importação Premium'),
    (PROC_FULL,        'Importação Full Archive'),
    (PROC_IMPORTUSER,  'Importação Usuário'),
    (PROC_BUSCAGLOBAL, 'Busca Global'),
    (PROC_OPENSEARCH,  'OpenSearch'),
    (PROC_FILTROPROJ,  'Busca no Projeto'),
)

TIPO_PROCESSAMENTO = (
    (PROC_IMPORTACAO,   'Importação'),
    (PROC_PREMIUM,      'Twitter Search'),
    (PROC_FULL,         'Twitter Full'),
    (PROC_CONTINUA,     'Twitter Contínua'),
    (PROC_YOUTUBE,      'Importação Youtube'),
    (PROC_IMPORTUSER,   'Importação User'),
    (PROC_BUSCAGLOBAL,  'Busca Global'),
    (PROC_OPENSEARCH,   'OpenSearch'),
    (PROC_FILTROPROJ,   'Busca no Projeto'),
    (PROC_BACKUP,       'Backup JSON'),
    (PROC_ESTIMATE,     'Calcula Estimativa'),
    (PROC_MATCH,        'Match de Tweets orfãos'),
    (PROC_TAGS,         'Exportação Tags'),
    (PROC_JSON_IMPORT,  'Importação JSON'),
    (PROC_NETWORK,      'Montagem Rede')
)


REDE_YOUTUBE = 3  # Rede.id do YouTube (/api/redes/)


class Rede(models.Model):
    nome = models.CharField(max_length=100)
    ativa = models.BooleanField(default=True)

    def __str__(self):
        return self.nome


class Eixo(models.Model):
    nome = models.CharField(max_length=100)
    descricao = models.TextField()
    grupo = models.ForeignKey(Group, on_delete=models.PROTECT, null=True)

    def __str__(self):
        return self.nome


class Projeto(models.Model):

    class Status(models.TextChoices):
        ATIVO = 'A', 'Ativo'
        INTERROMPIDO = 'I', 'Interrompido'
        CONCLUIDO = 'C', 'Concluido'

    nome = models.CharField(max_length=40)
    objetivo = models.TextField('Objetivo')
    eixo = models.ForeignKey(Eixo, on_delete=models.PROTECT, null=True, blank=True)
    redes = models.ManyToManyField(Rede, blank=True)
    grupo = models.ForeignKey(Group, on_delete=models.PROTECT, null=True)
    alcance = models.BigIntegerField('Alcance Estimado', default=0)
    language = models.CharField(max_length=4, null=True, blank=True)  # Idioma default
    tot_twits = models.IntegerField('Total Lido', null=True, blank=True)
    usuario = models.ForeignKey(User, on_delete=models.PROTECT)
    lista_canais = models.ForeignKey(Lista, null=True, blank=True, on_delete=models.PROTECT)
    status = models.CharField(max_length=1, choices=Status.choices, default='A')
    prefix = models.CharField('Elastic Prefix', max_length=20, blank=True)
    stopwords = models.TextField(null=True, blank=True)

    class Meta:
        verbose_name = 'Projeto de Monitoramento'
        verbose_name_plural = 'Monitoramentos'

    def __str__(self):
        return self.nome

    @property
    def url_resumo(self):
        return reverse('core_projeto_stats', args=[self.pk])

    @property
    def url_resultado(self):
        # só projetos Telegram (redes vêm do prefetch no painel e no admin). O ds é sempre DS_TELEGRAM
        # (escolhe o DataSource/conexão no Gestão); o índice lido é o do prefixo, quando ele é válido
        gestao_url = getattr(settings, 'GESTAO_URL', '')
        if not (gestao_url and getattr(settings, 'PROJETO_HASH_KEY', '')):
            return None
        if not any(rede.nome.lower() == 'telegram' for rede in self.redes.all()):
            return None
        if indice_valido(self.prefix):
            params = urlencode({'hash': token_projeto(self.pk, DS_TELEGRAM, self.prefix),
                                'ds': DS_TELEGRAM, 'idx': self.prefix})
        else:
            # sem prefixo (ou prefixo antigo fora da regra): o Gestão usa o índice do DataSource
            params = urlencode({'hash': token_projeto(self.pk, DS_TELEGRAM), 'ds': DS_TELEGRAM})
        return f'{gestao_url.rstrip("/")}/dashboard?{params}'

    @property
    def tot_calculado(self):
        soma = 0
        for termo in self.termo_set.all():
            soma += termo.last_count
        return soma

    @property
    def tot_estimado(self):
        soma = self.termo_set.aggregate(Sum('estimativa'))['estimativa__sum']
        if soma:
            return '{:,}'.format(soma).replace(',', '.')
        else:
            return '-'
    tot_estimado.fget.short_description = 'Estimativa'

    @property
    def tot_retwits(self):
        soma = 0
        if self.termo_set.count() > 50:
            return 'Calculating...'
        else:
            for termo in self.termo_set.all():
                soma += termo.tot_retwits
            return '{:,}'.format(soma).replace(',','.')
    tot_retwits.fget.short_description = 'Retweets'

    @property
    def termos_processados(self):
        return self.termo_set.filter(status='C').count()

    @property
    def termos_ativos(self):
        return self.termo_set.filter(status='A').count()
    termos_ativos.fget.short_description = 'Termos Ativos'

    @property
    def unique_users(self):
        with connection.cursor() as cursor:
            cursor.execute("select count(distinct user_id) from" +
                           "(select distinct c.user_id from core_tweet c, core_termo e" +
                           " where e.projeto_id = %s and e.id = c.termo_id" +
                           " union " +
                           " select distinct r.user_id from core_termo e, core_tweet as t, core_retweet as r" +
                           " where e.projeto_id = %s and e.id = t.termo_id and t.twit_id = r.tweet_id) as uniao",
                           [self.id, self.id])
            soma = cursor.fetchone()[0]
        return '{:,}'.format(soma).replace(',','.')

    def most_common(self, total=100):
        result = Counter()
        excecoes = stopwords()
        for termo in self.termo_set.all():
            # adiciona os termos de busca na exceção para que eles não distorçam o grupamento
            for busca in termo.busca.split():
                excecoes.append(busca)

            for tweet in Tweet.objects.filter(tweetinput__termo__id=termo.id).only('language','text'):
                if termo.language and tweet.language and tweet.language != termo.language:
                    continue
                palavras = tweet.text.lower().split()
                for palavra in palavras:
                    if not palavra.startswith('http') and not palavra.startswith('@'):
                        palavra_limpa = clean_pontuation(palavra)
                        if palavra_limpa not in excecoes:
                            if len(palavra_limpa) > 3:
                                result[palavra_limpa] += tweet.favorites
        return result.most_common(total)

    @property
    def total_views(self):
        return Tweet.objects.filter(tweetinput__termo__projeto_id=self.pk).aggregate(soma=Sum('imprints'))['soma']


# Indica que está pronto para ser processado
# Em fila, indica que ele está em fila para ser processado (pois retornou muitos registros)
# Processando indica que o termo está sendo processado neste instante
# Interrompido indica que o usuário interrompeu o processo manualmente
# Concluído indica que a busca foi concluída pelo usuário porque atingiu a data final programada
STATUS_TERMO = (('A', 'Ativo'), ('P', 'Processando'), ('E', 'Erro'),
                ('I', 'Fila'), ('X', 'Interrompido'), ('C', 'Concluido'))


class Termo(models.Model):
    descritivo = models.CharField(max_length=100, blank=True, null=True)
    busca = models.CharField(max_length=2000)
    busca_complementar = models.CharField('Busca Complementar', max_length=2000, blank=True, null=True)
    projeto = models.ForeignKey(Projeto, on_delete=models.PROTECT)
    dtinicio = models.DateTimeField('Início da Busca')
    dtfinal = models.DateTimeField('Fim da Busca', null=True, blank=True)
    language = models.CharField(max_length=2, null=True, blank=True)
    retweets = models.BooleanField('Incluir retweets', default=False)
    tipo_busca = models.CharField('Tipo da Busca', max_length=1, choices=TIPO_BUSCA, default=PROC_FULL)
    status = models.CharField('Status Twitter', max_length=1, choices=STATUS_TERMO, default='A')
    prim_tweet = models.BigIntegerField(null=True, blank=True)       # Utilizado para a estratégia de correção
    ult_tweet = models.BigIntegerField(null=True, blank=True)        # Utilizado para a estratégia contínua
    ult_processamento = models.DateTimeField(null=True, blank=True)  # Última vez que o crawler foi executado
    last_count = models.IntegerField('Total de Tweets', default=0)
    estimativa = models.IntegerField('Total Estimado', default=0)
    obs = models.TextField('Observação sobre a coleta', null=True, blank=True)

    def __str__(self):
        return self.descritivo or self.busca

    @property
    def tot_twits(self):
        if self.last_count:
            return self.last_count
        else:
            return self.tweetinput_set.count() or 0

    @property
    def tot_retwits(self):
        with connection.cursor() as cursor:
            cursor.execute(
            'select sum(retweets) from core_tweet as t, core_tweetinput as ti'
            ' where ti.tweet_id = t.twit_id and ti.termo_id = %s', [self.id ])
            total = cursor.fetchone()[0]
        return total or 0

    def id_link(self):
        return mark_safe(f'<a href="/admin/core/termo/{self.id}">{self.id}</a>')
    id_link.allow_tags = True
    id_link.short_description = 'ID'

    @property
    def tot_favorites(self):
        with connection.cursor() as cursor:
            cursor.execute(
            'select sum(favorites) from core_tweet as t, core_tweetinput as ti'
            ' where ti.tweet_id = t.twit_id and ti.termo_id = %s', [self.id ])
            total = cursor.fetchone()[0]
        return total or 0

    @property
    def unique_users(self):
        with connection.cursor() as cursor:
            cursor.execute("select count(distinct user_id) from" +
                           "(select distinct t.user_id from core_tweet t, core_tweetinput i"
                           " where i.termo_id = %s and t.twit_id = i.tweet_id" +
                           " union " +
                           " select distinct r.user_id from core_tweetinput i, core_retweet as r" +
                           " where i.termo_id = %s and i.tweet_id = r.parent_id) as uniao",
                           [self.id, self.id])
            total = cursor.fetchone()[0]
        return total or 0

    def last_tweet(self):
        last = self.tweet_set.last()
        if last:
            return last.twit_id
        else:
            return None

    def save(self, *args, **kwargs):
        adicionado = not self.id
        self.busca = self.busca.replace('“','"').replace('”','"').replace("'",'"')
        super().save(*args, **kwargs)
        if adicionado:
            log_message(self, f'Termo adicionado')

    class Meta:
        verbose_name = 'Termo de Busca'
        verbose_name_plural = 'Termos de Busca'


# Com a entrada de novas redes, será necessário controlar o status de cada carga
# Por enquanto, só irá registrar o do Telegram, até que todas as rotinas do twitter sejam alteradas
class TermoStatus(models.Model):
    termo = models.ForeignKey(Termo, on_delete=models.CASCADE)
    rede = models.ForeignKey(Rede, on_delete=models.CASCADE)
    status = models.CharField(max_length=1, choices=STATUS_TERMO, default='A')
    # ult_processo contém o ponteiro do último registro processado no datalake correspondente
    ult_processo = models.BigIntegerField('Processo Externo', null=True, blank=True)
    # data do último registro importado. utilizado pelo youtube por enquanto
    ult_data = models.DateTimeField('Última Data', null=True, blank=True)
    # youtube, status 'I' (a última busca estourou o limite de registros; Decisão 10 da spec youtube-coleta):
    # inicio_pendente é onde começa o trecho que ficou faltando (ult_data vai recuando até ele) e topo é o
    # fim da busca que estourou, para onde ult_data pula quando o trecho pendente termina. Limpos ao terminar.
    inicio_pendente = models.DateTimeField('Início pendente', null=True, blank=True)
    topo = models.DateTimeField('Topo da coleta', null=True, blank=True)

    class Meta:
        verbose_name = 'Status da Busca'
        verbose_name_plural = 'Status da Busca'


class Processamento(models.Model):

    class Status(models.TextChoices):
        AGENDADO = 'A', 'Agendado'
        PROCESSANDO = 'P', 'Procesando'
        CONCLUIDO = 'C', 'Concluido'
        ERRO = 'E', 'Finalizado com erro'

    dt = models.DateTimeField()
    tipo = models.CharField(max_length=1, choices=TIPO_PROCESSAMENTO, default=PROC_IMPORTACAO)
    termo = models.ForeignKey(Termo, on_delete=models.CASCADE, null=True)
    twit_id = models.CharField('Último Tweet associado', max_length=21, blank=True, null=True)
    status = models.CharField(max_length=1, choices=Status.choices, default=Status.AGENDADO, db_index=True)
    tot_registros = models.IntegerField(blank=True, null=True)

    def __str__(self):
        return '%s: %s' % (self.dt, self.termo if self.termo else self.tipo)

    @property
    def tot_twits(self):
        if self.tot_registros:
            return self.tot_registros
        else:
            return self.tweetinput_set.count() or 0


class Agendamento(models.Model):

    class Tipo(models.TextChoices):
        FULL = PROC_FULL, 'Mais Recentes'
        RELEVANTES = PROC_RELEVANTE, 'Mais Relevantes'
        RETWEETS = PROC_RETWEET, 'Retweets'
        COMMENTS = PROC_COMMENTS, 'Comentários'

    class Status(models.TextChoices):
        AGENDADO = 'A', 'Agendado'
        PROCESSANDO = 'P', 'Processando'
        CONCLUIDO = 'C', 'Concluído'
        ERRO = 'E', 'Erro na Captura'

    tipo = models.CharField(max_length=1, choices=Tipo.choices, default=Tipo.FULL)
    status = models.CharField(max_length=1, choices=Status.choices, default=Status.AGENDADO)
    termo = models.ForeignKey(Termo, on_delete=models.CASCADE, blank=True, null=True)
    twit_id = models.CharField(max_length=21, blank=True, null=True)
    dt_inicial = models.DateTimeField('Dt.Inicial', blank=True, null=True)
    dt_final = models.DateTimeField('Dt.Final', blank=True, null=True)
    since_id = models.CharField(max_length=21, blank=True, null=True)
    until_id = models.CharField(max_length=21, blank=True, null=True)
    limite = models.IntegerField(default=10000)
    dt_corte = models.DateTimeField('Dt.Corte', blank=True, null=True, help_text='Data da menor data obtida')

    def __str__(self):
        return f'{self.tipo}: {self.termo} ({self.dt_inicial})'

    class Meta:
        verbose_name = 'Agendamento'
        verbose_name_plural = 'Agendamentos Especiais'


class TweetUser(models.Model):
    twit_id = models.BigIntegerField(primary_key=True)
    username = models.CharField(max_length=100, null=True, db_index=True)
    name = models.CharField(max_length=200, null=True)
    location = models.CharField(max_length=200, null=True)
    verified = models.BooleanField(default=False)
    created_at = models.DateField(null=True, blank=True)
    followers = models.BigIntegerField(default=0)

    def __str__(self):
        if self.username:
            return self.username
        else:
            return f'ID {self.twit_id}'

    class Meta:
        verbose_name = 'Usuário do Twitter'
        verbose_name_plural = 'Usuários do Twitter'
        ordering = ['twit_id', ]


class FollowersHistory(models.Model):
    user = models.ForeignKey(TweetUser, on_delete=models.CASCADE)
    followers = models.BigIntegerField(null=True)
    following = models.BigIntegerField(null=True)
    favourites = models.BigIntegerField(null=True)
    dt = models.DateField()

    def __str__(self):
        return u'%s em %s' % (self.user, self.dt)

    class Meta:
        ordering = ('dt', )
        verbose_name = 'Histórico de Seguidores'
        verbose_name_plural = 'Históricos de Seguidores'


class Tweet(models.Model):
    twit_id = models.CharField(max_length=21, primary_key=True)
    text = models.TextField()
    created_time = models.DateTimeField()
    retweets = models.IntegerField(null=True)
    favorites = models.IntegerField(null=True)
    quotes = models.IntegerField(null=True)
    imprints = models.IntegerField(null=True)
    user = models.ForeignKey(TweetUser, on_delete=models.CASCADE)
    termo = models.ForeignKey(Termo, on_delete=models.SET_NULL, null=True) # Termo que trouxe o tweet
    language = models.CharField(max_length=5, null=True)
    location = models.TextField(null=True, blank=True)
    geo = models.CharField(max_length=150, null=True, blank=True)

    def __str__(self):
        return self.twit_id

    @property
    def url(self):
        return mark_safe("<a href='https://twitter.com/i/web/status/%s' target='_blank'>Link</a>" % self.twit_id)


# Aqui estão os retweet, reply_to (comentários) ou quote (retweet com comentário)
# O tweet original pode ser importado após o retweet. Dessa forma, nem todo retweet tem associação com o Tweet
# Desta forma, uma rotina pós-exportação deve regularmente verificar se já é possível realizar a associação
class Retweet(models.Model):
    REPLY = 'C'    # Comentário
    QUOTE = 'Q'    # Retweet com comentário
    RETWEET = 'R'  # Retweet sem comentário
    retweet_id = models.CharField(max_length=21, null=True, blank=True, db_index=True)    # id do retweet
    parent_id = models.CharField(max_length=21, null=True, blank=True, db_index=True)     # parent id
    user = models.ForeignKey(TweetUser, on_delete=models.PROTECT)                         # user do retweet
    related_user = models.ForeignKey(TweetUser, related_name='related_user',
                                     on_delete=models.SET_NULL, null=True, blank=True)
    tweet = models.ForeignKey(Tweet, on_delete=models.SET_NULL, null=True) # Tweet original que gerou o retweet
    created_time = models.DateTimeField(null=True)
    type = models.CharField(max_length=1,
                            choices=((REPLY, 'Reply'), (QUOTE, 'Quote'), (RETWEET, 'Retweet')),
                            null=True, blank=True)

    def __str__(self):
        return self.retweet_id

    # Intervalo de tempo entre a postagem original e o retweet (em minutos)
    def tweet_dif(self):
        if self.tweet:
            dif = self.created_time - self.tweet.created_time
            if dif.days > 1:
                return '%d dias' % dif.days
            else:
                if dif.total_seconds() < 60:
                    return 'primeiro minuto'
                else:
                    duration_in_s = dif.total_seconds()
                    return '%d minutos' % divmod(duration_in_s, 60)[0]


# Quais os tweets que foram recuperados a partir de uma busca
class TweetInput(models.Model):
    tweet = models.ForeignKey(Tweet, on_delete=models.CASCADE)
    termo = models.ForeignKey(Termo, on_delete=models.CASCADE, blank=True, null=True)
    processamento = models.ForeignKey(Processamento, on_delete=models.CASCADE)
    exported = models.BooleanField(default=False)

    class Meta:
        unique_together = ["tweet", "termo"]