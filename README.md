# JFTC LAB

**[Ver la demo](https://juanfer004.github.io/jftc-lab/)** · [English below](#english)

App local para analizar smallcaps de EE. UU. Lee los documentos de la SEC y contesta a lo que importa antes de operar: cuántas acciones hay de verdad, cuántas nuevas pueden salir y cuánta caja queda.

![Escáner con dilución, overhead, caja y resultado de cada empresa](docs/img/escaner.png)

*La demo y las capturas usan documentos reales de la SEC y precios inventados.*

## Qué hace

- **Escáner** de Nasdaq, NYSE y NYSE American: nocturna, premarket, mercado y after hours.
- **Dilución:** acciones en circulación ajustadas por splits, ofertas, warrants, convertibles y líneas de capital.
- **Float estimado:** resta directivos, acciones bloqueadas y grandes accionistas, con enlace al documento de cada cifra.
- **Caja:** gasto mensual y meses que quedan, sumando el dinero captado después del último informe.
- **Gaps:** cuántas veces cierra en rojo o en verde después de abrir con una subida grande.
- **Avisos** cuando un dato es antiguo, dudoso o no cuadra con el volumen.

![Ficha de una empresa](docs/img/ficha.png)

## Un ejemplo

En diciembre de 2026, Jupiter Neurosciences (JUNS) tenía 1,3 millones de acciones. Su 8-K del día 18 describe unas preferentes que, si los accionistas lo aprueban, se convierten en 87,57 acciones cada una: más de 340 millones de acciones nuevas. La app lee el texto, hace la cuenta y enlaza la frase original.

![Acciones que pueden salir al mercado en JUNS](docs/img/dilucion.png)

## Cómo está hecha

- Python 3.13 sin dependencias: solo la biblioteca estándar.
- Interfaz en un único archivo HTML con JavaScript, sin frameworks. Los gráficos son SVG propios, salvo el de TradingView.
- Lee XBRL, tablas HTML, formularios 13D y 13G en XML y texto libre de los folletos.
- Respeta el límite de peticiones de la SEC y guarda en disco lo que ya ha leído.

| Archivo | Qué contiene |
|---|---|
| `server.py` | Servidor local, cálculos de dilución, caja y float |
| `recent.py` | Lectura de acciones, accionistas y ofertas en los documentos |
| `docs.py` | Instrumentos, importes y precios citados en los documentos |
| `market.py` | Precios, escáner, gaps y catalizadores |
| `demo.py` | Crea la demo sin servidor |
| `pruebas.py` | Pruebas |

## Cuánto acierta el float

El float es una estimación y es el dato menos fiable. Lo comparé con StockAnalysis en 38 empresas que no había usado para desarrollar el cálculo:

| Diferencia, en % de las acciones | Restando solo directivos | Restando también grandes accionistas |
|---|---|---|
| Mediana | 8,9 puntos | 7,9 puntos |
| Media | 17,6 puntos | 11,6 puntos |
| Más de 25 puntos | 6 de 30 | 4 de 32 |

En el resto de empresas falta el dato. La regla final se eligió después de ver estos resultados, así que con otras empresas el error puede ser algo mayor. Otras plataformas usan definiciones distintas de float.

## Límites

- No cuenta algunas ventas de acciones muy recientes: avisa, pero no las suma.
- Los precios vienen de una vía no oficial de Yahoo Finance, pensada aquí solo para uso personal.
- No es asesoramiento financiero.

## Cómo abrirla

1. Instala Python 3.13 en Windows.
2. Abre `iniciar.bat` (o ejecuta `py server.py`). La app queda en http://127.0.0.1:8765.
3. En **Ajustes**, pon un email de contacto: la SEC lo pide para leer sus documentos. Se queda en tu ordenador, en `config.json`, y solo se envía a la SEC.

```
py pruebas.py          # pruebas sin conexión
py pruebas.py --vivo   # además, valores reales del día
py demo.py             # vuelve a crear la demo
```

Hecha con ayuda de Claude (Anthropic).

---

## English

**[Live demo](https://juanfer004.github.io/jftc-lab/)** (interface in Spanish)

A local app for researching US small caps. It reads SEC filings and answers what matters before a trade: how many shares really exist, how many new ones could hit the market, and how much cash is left.

- **Scanner** for Nasdaq, NYSE and NYSE American, including overnight, pre-market and after hours.
- **Dilution:** split-adjusted share count, offerings, warrants, convertibles and equity lines.
- **Estimated float:** subtracts insiders, locked shares and large holders, with a link to the filing behind each figure.
- **Cash runway**, including money raised after the last report.
- **Gap history:** how often a stock closes red or green after a large gap up.

**Built with** Python 3.13 (standard library only) and a single HTML file with vanilla JavaScript. It parses XBRL, HTML tables, 13D/13G XML and free text from prospectuses.

**Accuracy:** float is an estimate. Across 38 companies not used while developing the calculation, the median gap against StockAnalysis was 7.9 percentage points of shares outstanding; 4 of the 32 companies with data were off by more than 25. The final rule was chosen after seeing those results, so expect somewhat larger errors elsewhere.

The demo and screenshots use real SEC filings and **made-up prices**. Not financial advice. Built with help from Claude (Anthropic).
