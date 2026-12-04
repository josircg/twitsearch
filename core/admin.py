from datetime import datetime
from urllib.parse import urlencode

from django import forms

from django.contrib import admin, messages
from django.conf import settings
from django.shortcuts import render, get_object_or_404
from django.urls import re_path, reverse
from django.utils.html import format_html

from core.forms import ProjetoAdminForm
from core.models import *

from core.actions import export_tags_action, export_extra_action, detach_action, \
    update_stats_action, stop_process_action, reativar_projeto_action, finalizar_projeto_action, reativar_termo_action, \
    finalizar_termo_action

from poweradmin.admin import PowerModelAdmin, PowerButton, PowerTabularInline, PowerInlineModelAdmin


def get_object_from_path(request, model):
    object_id = request.META['PATH_INFO'].strip('/').split('/')[-2]
    try:
        object_id = int(object_id)
    except ValueError:
        return None
    return model.objects.get(pk=object_id)


def projeto_readonly(usuario, projeto):
    if usuario.is_superuser:
        readonly = False
    else:
        grupos = usuario.groups
        if projeto and grupos and projeto.grupo:
            readonly = not grupos.filter(id=projeto.grupo.id).exists()
        else:
            readonly = True
    return readonly


class TermoInlineForm(forms.ModelForm):
    class Meta:
        model = Termo
        fields = '__all__'
        widgets = {
            'busca': forms.TextInput(attrs={'size': 120}),
            'busca_complementar': forms.TextInput(attrs={'size': 120}),
        }


class TermoInline(PowerTabularInline):
    model = Termo
    form = TermoInlineForm
    extra = 0
    fields = (( 'id_link','descritivo',), 'busca', 'busca_complementar', ('tipo_busca', 'dtinicio', 'dtfinal', 'language'), ('status', 'estimativa', 'last_count'),)
    can_delete = False
    
    def get_readonly_fields(self, request, obj=None):
        if obj:
            readonly = projeto_readonly(request.user, obj)
        else:
            readonly = False

        if not readonly:
            return 'estimativa', 'last_count', 'id_link',
        else:
            return 'busca', 'tipo_busca', 'busca_complementar', 'dtinicio', 'dtfinal', 'language', 'status', 'estimativa', 'last_count', 'id_link'

    def has_add_permission(self, request, obj):
        return False
    
    def has_change_permission(self, request, obj = None):
        return False


@admin.register(Rede)
class RedeAdmin(PowerModelAdmin):
    list_display = ('nome', 'ativa',)


@admin.register(Eixo)
class EixoAdmin(PowerModelAdmin):
    list_display = ('nome', 'num_projetos',)

    @admin.display(ordering='num_projetos')
    def num_projetos(self, obj):
        return obj.projeto_set.count()


@admin.register(Projeto)
class ProjetoAdmin(PowerModelAdmin):
    list_display = ('nome', 'usuario', 'status', 'tot_estimado', 'tot_twits', 'link_resultado')
    search_fields = ('nome', )
    list_filter = ('status', 'grupo')
    fields = ('nome', 'objetivo', 'eixo', 'status', 'redes', 'prefix', 'lista_canais',
              'tot_estimado', 'tot_twits', 'tot_retwits', 'tot_favorites', 'stopwords')
    list_per_page = 25
    inlines = [TermoInline]
    form = ProjetoAdminForm

    def get_queryset(self, request):
        # link_resultado consulta as redes de cada projeto
        return super().get_queryset(request).prefetch_related('redes')

    def link_resultado(self, obj):
        url = obj.url_resultado
        if not url:
            return '—'
        return format_html('<a href="{}" target="_blank" rel="noopener">Ver resultado</a>', url)
    link_resultado.short_description = 'Resultado'

    def get_form(self, request, obj=None, **kwargs):
        form = super(ProjetoAdmin, self).get_form(request, obj, **kwargs)
        # no formulário só de leitura (usuário fora do grupo do projeto) o campo não está no form
        if form.base_fields.get('objetivo'):
            form.base_fields['objetivo'].widget.attrs['style'] = 'height: 4em; width: 60em;'
        if form.base_fields.get('stopwords'):
            form.base_fields['stopwords'].widget.attrs['style'] = 'height: 3em; width: 60em;'
        return form

    def get_inline_instances(self, request, obj=None):
        inline_instances = []

        if obj and obj.termo_set.count() < 50:
            inlines = self.inlines
        else:
            inlines = []

        for inline_class in inlines:
            inline = inline_class(self.model, self.admin_site)
            if request:
                if not (inline.has_add_permission(request, obj) or
                        inline.has_change_permission(request, obj) or
                        inline.has_delete_permission(request, obj)):
                    continue
                if not inline.has_add_permission(request, obj):
                    inline.max_num = 0
            inline_instances.append(inline)
        return inline_instances

    def get_formsets(self, request, obj=None):
        for inline in self.get_inline_instances(request, obj):
            yield inline.get_formset(request, obj)

    def get_actions(self, request):
        actions = super(ProjetoAdmin, self).get_actions(request)
        if not request.user.is_superuser:
            if 'delete_selected' in actions:
                del actions['delete_selected']

        action = update_stats_action()
        actions['update_stats'] = (action, 'update_stats', action.short_description)

        action = reativar_projeto_action()
        actions['reativar_projeto'] = (action, 'reativar_projeto', action.short_description)

        action = finalizar_projeto_action()
        actions['finalizar_projeto'] = (action, 'finalizar_projeto', action.short_description)

        return actions

    def get_fields(self, request, obj=None):
        if obj:
            if request.user.is_superuser:
                return ('nome', 'eixo', ('objetivo', 'redes'), 'lista_canais', ('tot_twits', 'tot_retwits'),
                        'prefix', 'language', 'alcance',
                        ('termos_ativos', 'termos_processados'), ('usuario', 'grupo'), 'status', 'stopwords')
            else:
                return ('nome', 'eixo', ('objetivo', 'redes'), 'lista_canais', 'language', 'status', 'stopwords',
                        ('tot_twits', 'tot_retwits', 'alcance'))
        else:
            return 'nome', 'eixo', 'objetivo',

    def save_model(self, request, obj, form, change):
        if not change:
            obj.usuario = request.user

        if not obj.grupo:
            if obj.eixo and obj.eixo.grupo:
                obj.grupo = obj.eixo.grupo
            else:
                obj.grupo = request.user.groups.first()

        super(ProjetoAdmin, self).save_model(request, obj, form, change)

        if 4 in list(obj.redes.values_list('id', flat=True)) and not obj.lista_canais:
            messages.warning(request,
                             'Sem uma lista de canais definida, a busca pelo Telegram não pode ser realizada')

        # if os.path.exists('/var/webapp/twitsearch/twitsearch/crawler.sh'):
        #    OSRun('/var/webapp/twitsearch/twitsearch/crawler.sh')

    def get_urls(self):
        return [
            re_path(r'^visao/(?P<project_id>.*)/$', self.admin_site.admin_view(self.visao), name='core_projeto_visao'),
            ] + super(ProjetoAdmin, self).get_urls()

    def get_buttons(self, request, object_id=None):
        buttons = super(ProjetoAdmin, self).get_buttons(request, object_id)
        if object_id:            
            object = self.get_object(request, object_id)
            
            buttons.append(
                PowerButton(url=reverse('core_projeto_stats', kwargs={'project_id': object_id, }),
                            label=u'Estatísticas'))
            buttons.append(
                PowerButton(url=reverse('core_projeto_nuvem', kwargs={'project_id': object_id, }),
                            label=u'Nuvem de Palavras'))
            buttons.append(
                PowerButton(url=reverse('admin:core_projeto_visao', kwargs={'project_id': object_id, }),
                            label=u'Visão'))
            if settings.AWS_PROFILE:
                buttons.append(
                    PowerButton(url=reverse('backup_json', kwargs={'project_id': object_id, }),
                                label=u'Backup'))
            buttons.append(
                PowerButton(url=reverse('exclui_json', kwargs={'project_id': object_id, }),
                            label=u'Exclui JSON'))
            buttons.append(
                PowerButton(url='https://developer.twitter.com/en/docs/twitter-api/tweets/search/integrate/build-a-query', label=u'Como utilizar a busca', attrs={'target': '_blank'})
            )
            
            buttons.append(
                PowerButton(url=reverse('graph', kwargs={'project_id': object_id}), label='Grafo')
            )
            
            termo = object.termo_set.last()
            url = f"{reverse('admin:core_termo_add')}?projeto={object_id}"
            if termo and termo.dtinicio:
                url += f"&dtinicio={termo.dtinicio.strftime('%Y-%m-%dT%H:%M:%S')}"
            if object.language:
                url += f"&language={object.language}"
            
            buttons.append(
                PowerButton(
                    url=url,
                    label='Adicionar termo'
                )
            )

            # resultado do projeto no Gestão, pelo mesmo link da coluna "Resultado" (hash, sem login)
            url_gestao = object.url_resultado
            if url_gestao:
                buttons.append(
                    PowerButton(url=url_gestao, label='Gestão',
                                attrs={'class': 'historylink', 'target': '_blank', 'rel': 'noopener'})
                )

        return buttons

    def get_readonly_fields(self, request, obj=None):
        if obj:
            readonly = projeto_readonly(request.user, obj)
        else:
            return 'usuario', 'tot_twits', 'tot_retwits'

        if not readonly:
            if request.user.is_superuser:
                return 'usuario', 'tot_twits', 'tot_retwits', 'alcance', 'termos_ativos', 'termos_processados',
            else:
                return 'usuario', 'tot_twits', 'tot_retwits', 'alcance', 'grupo'
        else:
            return 'nome', 'objetivo', 'usuario', 'grupo', 'language', 'tot_twits', 'tot_retwits', 'alcance', \
                'termos_ativos', 'termos_processados', 'stopwords'

    def visao(self, request, project_id):
        projeto = get_object_or_404(Projeto, pk=project_id)
        return render(request, 'core/visao.html', {
            'title': u'Envio de Dados para o Visão',
            'projeto': projeto,
        })


class HistoryInline(admin.TabularInline):
    model = FollowersHistory
    extra = 0
    fields = ('dt', 'followers', 'favourites')
    readonly_fields = fields

    def has_add_permission(self, request, obj):
        return False


class TwitInline(admin.TabularInline):
    model = Tweet
    extra = 0
    fields = ('url_str', 'text', 'created_time', 'retweets', 'favorites')
    readonly_fields = fields

    def has_add_permission(self, request, obj):
        return False

    def url_str(self, obj):
        return obj.url
    url_str.short_description = 'Link'


class RetweetInline(admin.TabularInline):
    model = Retweet
    extra = 0
    fields = ('id', 'tweet', 'created_time',)
    readonly_fields = ('tweet', 'created_time',)
    fk_name = 'user'

    def has_add_permission(self, request, obj):
        return False


@admin.register(TweetUser)
class TweetUserAdmin(PowerModelAdmin):
    search_fields = ('username', 'name')
    list_filter = ('verified', )
    list_display = ('username', 'name', 'location', 'verified', 'followers_str', )
    fields = list_display
    readonly_fields = fields
    localized_fields = ('followers',)
    inlines = [HistoryInline, TwitInline, RetweetInline]

    # Localização não funcionou
    def followers_str(self, obj):
        return '{:,}'.format(obj.followers).replace(',','.')
    followers_str.short_description = 'Followers'
    followers_str.admin_order_field = 'followers'


class InputInline(PowerTabularInline):
    model = TweetInput
    extra = 0
    fields = ('termo', 'processamento', )
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj):
        return False


@admin.register(Tweet)
class TweetAdmin(PowerModelAdmin):
    multi_search = (
        ('q1', 'Texto', ['text']),
        ('q2', 'Usuário', ['user__username']),
        ('q3', 'ID', ['twit_id']),
        ('q4', 'Termo', ['termo']),
    )

    list_filter = ('tweetinput__termo__projeto', 'language',)
    list_display = ('text', 'user', 'imprints', 'favorites', 'retweets', 'created_time')
    list_csv = ('text', 'user', 'retweets', 'favorites', 'created_time',)
    fields = ('text', 'imprints', 'quotes','retweets', 'favorites', 'user_link', 'termo',
              'created_time', 'language', 'url')
    readonly_fields = fields
    inlines = [ InputInline, ]
    list_per_page = 30

    def lookup_allowed(self, lookup, value):
        if lookup in ('tweetinput__processamento__id', 'tweetinput__termo__projeto__id'):
            return True
        return super(TweetAdmin, self).lookup_allowed(lookup, value)

    def user_link(self, instance):
        return mark_safe("<a href='%s'>%s</a>" %
                         (reverse('admin:core_tweetuser_change', args=[instance.user.twit_id]), instance.user.username))
    user_link.short_description = 'User Link'

    def source(self, instance):
        return mark_safe(instance.tweet_url)
    source.short_description = 'Twitter Link'

    def get_actions(self, request):
        actions = super(TweetAdmin, self).get_actions(request)

        detach = detach_action()
        actions['detach'] = (detach, 'detach', detach.short_description)

        export = export_tags_action()
        actions['export_tags'] = (export, 'export_tags', export.short_description)

        extra = export_extra_action()
        actions['export_extra'] = (extra, 'export_extra', extra.short_description)

        return actions

    def get_buttons(self, request, object_id=None):
        buttons = super(TweetAdmin, self).get_buttons(request, object_id)
        if object_id:
            buttons.append(
               PowerButton(url='%s?%s' % (reverse('admin:core_retweet_changelist'), urlencode({'q1': object_id})),
                           label=u'Retweets'))
        return buttons

#    def get_urls(self):
#        return [
#            url(r'^retweet/(?P<id>.*)/$', self.admin_site.admin_view(self.r),
#                name='core_retweet'),
#            ] + super(TweetAdmin, self).get_urls()


class RetweetAdmin(PowerModelAdmin):
    multi_search = (
        ('q1', 'Tweet Original', ['parent_id']),
        ('q2', 'Twitter User', ['user__username']),
        ('q3', 'Retweet ID', ['retweet_id']),
    )
    list_display = ('retweet_id', 'user', 'created_time', 'tweet', 'type', 'tweet_dif')
    list_per_page = 30

    raw_id_fields = ('user', 'related_user', 'tweet')


@admin.register(Termo)
class TermoAdmin(PowerModelAdmin):
    search_fields = ('busca', 'projeto__nome', 'descritivo')
    list_filter = ('status','projeto__redes__nome', 'projeto__eixo',)
    list_display = ('busca', 'projeto', 'dtinicio', 'ult_processamento', 'status', 'last_count',)
    list_select_related = ('projeto', )
    list_per_page = 30

    def get_changeform_initial_data(self, request):
        initial = super().get_changeform_initial_data(request)
        
        if request.GET.get("dtinicio"):
            try:
                initial["dtinicio"] = datetime.strptime(request.GET["dtinicio"], "%Y-%m-%dT%H:%M:%S")
            except ValueError:
                pass  # caso venha inválido, ignora
        
        return initial
    
    def get_form(self, request, obj=None, **kwargs):
        form = super(TermoAdmin, self).get_form(request, obj, **kwargs)
        form.base_fields['busca'].widget.attrs['style'] = 'width: 80em;'
        form.base_fields['busca_complementar'].widget.attrs['style'] = 'width: 80em;'
        return form

    def get_buttons(self, request, object_id=None):
        buttons = super(TermoAdmin, self).get_buttons(request, object_id)
        if object_id:
            object = self.get_object(request, object_id)
            buttons.append(
                PowerButton(url='/admin/core/tweetinput/?termo__id=%d' % object_id,
                            label="Tweets", attrs={'target': '_blank'})
            )
            buttons.append(
                PowerButton(url=reverse('status_coleta', args=[object_id]),
                            label="Status Coleta")
            )
            buttons.append(
                PowerButton(url=reverse('admin:core_projeto_change', args=(object.projeto_id,)), label="Projeto")
            )
            buttons.append(
                PowerButton(
                    url=reverse('admin:core_agendamento_add') + f'?termo={object_id}',
                    label="Agendamento Especial"
                )
            )
            #buttons.append(
            #    PowerButton(url=reverse('teste_termo', kwargs={'id': object_id, }),
            #                label=u'Testar'))
        return buttons

    def get_actions(self, request):
        actions = super(TermoAdmin, self).get_actions(request)
        reativar = reativar_termo_action()
        actions['reativar_termo'] = (reativar, 'reativar_termo', reativar.short_description)
        finalizar = finalizar_termo_action()
        actions['finalizar_termo'] = (finalizar, 'finalizar_termo', finalizar.short_description)
        if request.user.is_superuser:
            stop_process = stop_process_action()
            actions['stop_process'] = (stop_process, 'stop_process', stop_process.short_description)
            if 'delete_selected' in actions:
                del actions['delete_selected']
        return actions


@admin.register(Processamento)
class ProcessamentoAdmin(PowerModelAdmin):
    list_display = ('tipo', 'dt', 'termo', 'twit_id', 'tot_twits', 'tot_registros', 'status')
    raw_id_fields = ('termo', )
    list_filter = ('tipo', 'dt', 'status')

    def get_buttons(self, request, object_id=None):
        buttons = super(ProcessamentoAdmin, self).get_buttons(request, object_id)
        if object_id:
            buttons.append(
                PowerButton(url='/admin/core/tweetinput/?processamento__id=%d' % object_id,
                            label="Tweets", attrs={'target': '_blank'})
            )
        return buttons


@admin.register(TermoStatus)
class TermoStatusAdmin(PowerModelAdmin):
    """Andamento da coleta de cada termo por rede (Telegram e YouTube).

    Telegram: ult_processo (último registro do datalake). YouTube: ult_data e, quando a busca
    estoura o limite (status 'I'), inicio_pendente e topo (issue #49).
    """
    list_display = ('projeto', 'termo', 'rede', 'status', 'ult_data', 'inicio_pendente', 'topo', 'ult_processo')
    list_filter = ('rede', 'status')
    search_fields = ('termo__descritivo', 'termo__busca', 'termo__projeto__nome')
    readonly_fields = ('projeto', 'termo', 'rede', 'status', 'ult_data', 'inicio_pendente', 'topo', 'ult_processo')
    list_select_related = ('termo__projeto', 'rede')

    def projeto(self, obj):
        return obj.termo.projeto
    projeto.short_description = 'Projeto'
    projeto.admin_order_field = 'termo__projeto__nome'


@admin.register(Agendamento)
class AgendamentoAdmin(PowerModelAdmin):
    list_filter = ('tipo', 'status')
    list_display = ('termo', 'tipo', 'status', 'dt_inicial', 'since_id')
    autocomplete_fields = ('termo',)
    
    
class TweetInputAdmin(PowerModelAdmin):
    search_fields = ('tweet__twit_id', )
    list_display = ('tweet', 'termo', 'tweet_text', 'tweet_dt')
    raw_id_fields = ('tweet', 'termo', 'processamento', )

    def lookup_allowed(self, lookup, value):
        if lookup in ('tweet_twit_id', 'processamento__id', 'termo__projeto__id'):
            return True
        return super(TweetInputAdmin, self).lookup_allowed(lookup, value)

    def tweet_text(self, instance):
        return instance.tweet.text[:100]
    tweet_text.short_description = 'Conteúdo'

    def tweet_dt(self, instance):
        return instance.tweet.created_time
    tweet_dt.short_description = 'Dt'

admin.site.register(Retweet, RetweetAdmin)
admin.site.register(TweetInput, TweetInputAdmin)
