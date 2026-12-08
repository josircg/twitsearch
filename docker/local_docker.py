"""
twitsearch/local.py do ambiente Docker de teste do deploy (montado por volume no compose).
Conecta no MySQL do docker compose (serviço mysql) e só sobrescreve o necessário para simular produção.
DEBUG=False para que o deploy realmente reinicie o serviço no supervisor.
"""
import os

from twitsearch.settings import *  # noqa: F401,F403

DEBUG = False
DEBUG_TOOLBAR = False
SECRET_KEY = 'docker-test-only'
ALLOWED_HOSTS = ['*']
WEB_PORT = os.environ.get('WEB_PORT') or '8080'
CSRF_TRUSTED_ORIGINS = [f'http://localhost:{WEB_PORT}', f'http://127.0.0.1:{WEB_PORT}']
# link "Resultado"/botão "Gestão": defina no .env (a chave é a mesma do Gestão)
GESTAO_URL = os.environ.get('GESTAO_URL', '')
PROJETO_HASH_KEY = os.environ.get('PROJETO_HASH_KEY', '')
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.mysql',
        'NAME': 'twitprod',
        'USER': 'twitsearch',
        'PASSWORD': 'teste123',
        'HOST': 'mysql',
        'PORT': '3306',
        'OPTIONS': {'init_command': "SET sql_mode='STRICT_TRANS_TABLES'", 'charset': 'utf8mb4'},
    }
}
BEARED_TOKEN = ''
AUTH_KEYS = {}


def get_api_client():
    return None
