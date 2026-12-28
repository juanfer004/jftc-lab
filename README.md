# JFTC LAB

App local para analizar smallcaps de EE. UU.: scanner (nocturna, premarket, mercado y after hours), dilución, float estimado, caja, overhead, gaps, noticias y documentos de la SEC.

## Cómo abrirla

1. Instala Python 3.13 en Windows. No hace falta ningún paquete más.
2. Haz doble clic en `iniciar.bat` (o ejecuta `py server.py`). Se abre en http://127.0.0.1:8765.
3. En **Ajustes**, pon un email de contacto: la SEC lo pide para leer sus documentos. Se guarda en `config.json`, que no se sube al repositorio.

## De dónde salen los datos

- **SEC (EDGAR):** acciones, caja, resultados, ofertas, directivos y grandes accionistas (13D y 13G).
- **Yahoo Finance (vía no oficial):** precios, velas y noticias.
- **Nasdaq Trader:** lista de valores.

El float es una estimación y es el dato menos fiable. Compruébalo antes de operar. Nada de esto es asesoramiento financiero.

## Pruebas

```
py pruebas.py          # pruebas sin conexión
py pruebas.py --vivo   # además, valores reales del día
```
