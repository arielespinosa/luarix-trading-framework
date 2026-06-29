# nexora-trading-framework

#### BUGS:
https://github.com/louisnw01/lightweight-charts-python/issues/576  

Para que lightweigth-chart funcione bien, hay que el el codigo fuente modificar la línea 203 del fichero abstract.py  
Substituir ```python df['time'] = df['time'].astype('int64') // 10 ** 9``` por ```python df['time'] = df['time'].apply(lambda x: int(x.timestamp())```