# nexora-trading-framework

#### BUGS:
https://github.com/louisnw01/lightweight-charts-python/issues/576  

Para que lightweigth-chart funcione bien, hay que el el codigo fuente modificar la línea 203 del fichero abstract.py  
Substituir ```python df['time'] = df['time'].astype('int64') // 10 ** 9``` por ```python df['time'] = df['time'].apply(lambda x: int(x.timestamp())```


Primero nos paramos en el proy backend  
cd luarix_rest_api

terminal 1: levantamos celery beat  
celery -A luarix_rest_api beat -l info

terminal 2: abrimos el worker  
celery -A luarix_rest_api worker -l info --pool=solo

terminal 3: backend  
python manage.py runserver

terminal 4: correr estrategias en vivo  
python manage.py run_live_market_feeds

ruta docs /docs
