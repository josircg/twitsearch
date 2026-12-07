from twitsearch.settings import *

import tweepy

DEBUG = True

ADMINS = (
    (u'Admin', 'admin@admin.com'),
)
MANAGERS = ADMINS

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.mysql',
        'NAME': 'twitprod',
        'USER': 'twitsearch',
        'PASSWORD': 'xxxxx',
        'OPTIONS': {'charset': 'utf8mb4'},
    }
}

SECRET_KEY = 'xxxxx'
AWS_PROFILE = 'admin-irdx'
AWS_BUCKET = 'twitsearch-irdx'

# Permissões para acessar a API
AUTH_KEYS = {
    '123': True,
    '234': True
}

# Email settings
EMAIL_HOST = ''
EMAIL_PORT = 587
EMAIL_HOST_USER = ''
EMAIL_HOST_PASSWORD = ''
EMAIL_USE_TLS = True
DEFAULT_FROM_EMAIL = ''
SERVER_EMAIL = DEFAULT_FROM_EMAIL

# Link "Resultado" do painel e botão "Gestão" (abrem o dashboard do projeto no Gestão Minerva).
# Só para projetos com prefixo válido: ?hash=…&idx=<prefixo>. O ambiente de GESTAO_URL precisa do
# DataSource '*' (no Gestão: python manage.py datasource_padrao --de telegram).
# PROJETO_HASH_KEY deve ser igual à do Gestão; para gerar: python -c "import secrets; print(secrets.token_urlsafe())"
# GESTAO_URL = 'https://gestao.exemplo.br'
# PROJETO_HASH_KEY = 'xxxxx'
