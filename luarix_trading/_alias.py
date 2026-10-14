"""Puente hacia luarix-exchange-library.

Todo el codigo de brokers (y los modelos de ordenes/velas/posiciones) salio de
este paquete a `luarix_exchange` el 2026-10-14. Para no romper a
`luarix-orchestator` ni a `luarix-web-server`, que todavia importan
`luarix_trading.brokers.*`, cada modulo movido se dejo como un fichero de una
linea que llama a `alias()`.

`alias()` reemplaza la entrada del modulo en `sys.modules` por el modulo real
de `luarix_exchange`. El sistema de imports de CPython relee `sys.modules`
despues de ejecutar el modulo, asi que `import luarix_trading.brokers.paper`
devuelve EL MISMO objeto que `import luarix_exchange.brokers.paper`:

- `luarix_trading.brokers.paper.PaperBroker is luarix_exchange.brokers.paper.PaperBroker`
  -- `isinstance` y los enums (`Side.BUY == Side.BUY`) valen entre paquetes.
- `mock.patch("luarix_trading.brokers.bitunix.requests")` parchea el modulo
  real, no una copia que nadie usa.
- Los nombres privados (`_algo`) siguen accesibles, cosa que un
  `from ... import *` no daria.

Lo que NO se puede hacer es aliasear un PAQUETE (`luarix_trading.brokers`):
sus submodulos se cargarian por segunda vez desde el `__path__` de
`luarix_exchange` con otro nombre, y habria dos `PaperBroker` distintos. Por
eso los `__init__.py` de los paquetes siguen siendo reales y vacios, y el alias
va modulo a modulo.

Cuando los dos consumidores importen `luarix_exchange` directamente, estos
modulos se borran (ver `docs/plans/exchange_library_extraction.md`).
"""

import importlib
import sys


def alias(name: str, target: str) -> None:
    sys.modules[name] = importlib.import_module(target)
