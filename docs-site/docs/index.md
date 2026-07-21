# Nexora Trading Framework

![Luarix](assets/luarix-wordmark.png){ width="360" }

Documentación técnica interna del sistema completo detrás de **Luarix**: el constructor visual de estrategias de trading (nodos, workflows, backtesting, ejecución en vivo) y todo lo que lo hace funcionar por debajo.

Este sitio está pensado para que un programador nuevo en el equipo pueda entender el sistema de punta a punta — arquitectura, decisiones de diseño, y también qué cosas están bien resueltas hoy y cuáles todavía tienen deuda técnica real (cada sección de referencia incluye una página **Known Issues** con hallazgos verificados, no suposiciones).

## Las 3 partes del sistema

El monorepo `nexora-trading-framework` se organiza en tres capas, cada una con su propia sección en este sitio:

```mermaid
flowchart LR
    subgraph Backend["Backend (Django)"]
        B["luarix_rest_api/<br/>API REST + WebSockets<br/>modelos, workflows, ejecución de nodos"]
    end
    subgraph App["App Framework"]
        A["app/<br/>brokers, órdenes, indicadores clásicos,<br/>port de SMC estilo Pine Script"]
    end
    subgraph Pandas["Pandas Luarix"]
        P["pandas_luarix/<br/>accessors de pandas para<br/>Smart Money Concepts + indicadores"]
    end

    B -->|"reusa para ejecutar nodos"| A
    A -->|"delega el cómputo SMC/indicadores"| P

    click P "pandas-luarix/" "Ir a la documentación de Pandas Luarix"
```

| Sección | Qué documenta | Estado |
|---|---|---|
| **[Pandas Luarix](pandas-luarix/index.md)** | La librería de análisis: accessors de pandas (`.smc`, `.indicators`, `.analysis`) para Smart Money Concepts e indicadores clásicos. Sin dependencias del resto del monorepo (solo pandas/numpy/pandas_ta_classic). | ✅ Disponible |
| **[Backend](backend/index.md)** | El backend Django/DRF/Channels: modelos, la API REST, el motor de ejecución de nodos del constructor visual, WebSockets, diagramas de base de datos (DER/ER). | 🚧 Próximamente |
| **[App Framework](app-framework/index.md)** | `app/`: brokers (Binance/Bitunix/MT5/Paper), modelos de órdenes/posiciones, el port de SMC estilo Pine Script (`app/tradingview/`), y cómo el backend lo usa para ejecutar cada nodo del grafo. | 🚧 Próximamente |

## Por dónde empezar

Si sos nuevo en el equipo, el orden recomendado es: **Pandas Luarix → App Framework → Backend** — de abajo hacia arriba, siguiendo la misma dirección en la que una estrategia real termina ejecutándose (un nodo del backend llama a `app/`, que en varios casos delega el cómputo pesado a `pandas_luarix`).
