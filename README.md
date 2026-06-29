# nexora-trading-framework

#### BUGS:
Para que lightweigth-chart funcione bien, hay que el el codigo fuente modificar la línea 203 del fichero abstract.py  
Substituir ```python df['time'] = df['time'].astype('int64') // 10 ** 9``` por ```python df['time'] = df['time'].apply(lambda x: int(x.timestamp())```