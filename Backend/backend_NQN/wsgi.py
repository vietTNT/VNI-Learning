"""
WSGI config for backend_NQN project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.0/howto/deployment/wsgi/
"""

import os
from pathlib import Path

from django.core.wsgi import get_wsgi_application
from dotenv import load_dotenv

if os.getenv('RENDER') != 'true' and os.getenv('DJANGO_ENV') != 'production':
    load_dotenv(Path(__file__).resolve().parent.parent / '.env')
settings_module = (
    'backend_NQN.settings_production'
    if os.getenv('DJANGO_ENV') == 'production'
    else 'backend_NQN.settings'
)
os.environ['DJANGO_SETTINGS_MODULE'] = settings_module

application = get_wsgi_application()
