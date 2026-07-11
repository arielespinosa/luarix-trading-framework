from __future__ import absolute_import, unicode_literals
import logging
import os
from dotenv import load_dotenv
from celery import Celery


load_dotenv()


logger = logging.getLogger(__name__)

os.environ.setdefault('DJANGO_SETTINGS_MODULE', f'luarix_rest_api.settings')

app = Celery("luarix_rest_api")

app.config_from_object('django.conf:settings', namespace='CELERY')

app.autodiscover_tasks()
