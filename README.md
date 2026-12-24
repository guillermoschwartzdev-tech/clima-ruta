# Clima para rutas

Cuatro veces por día lee el pronóstico del Servicio Meteorológico Nacional (modelo WRF, 4 km, 72 horas), lo resume y lo publica en GitHub Pages en archivos chicos que un teléfono puede bajar antes de salir a la ruta. Después de las 72 horas completa con MET Norway.

## Puesta en marcha

1. Subir estos archivos a un repositorio público.
2. En **Settings → Pages → Source**, elegir **GitHub Actions**.
3. En **Actions → Pronóstico**, tocar **Run workflow**.

El resultado queda en `https://<usuario>.github.io/<repositorio>/indice.json`.

## Archivos publicados

| Archivo | Contenido |
|---|---|
| `indice.json` | Corrida usada, hora de publicación y lista de cuadros |
| `smn/<lat>_<lon>.json` | Cuadro de 2 x 2 grados con un punto cada 0,25. Cada variable es una lista: punto por punto (de sur a norte y de oeste a este) y, para cada punto, hora por hora desde `t0` |
| `largo.json` | Hasta 9 días por localidad, cada 3 y luego cada 6 horas: temperatura, viento, dirección y lluvia |

En los cuadros: `t` temperatura (°C), `h` humedad (%), `p` lluvia de la última hora (décimas de mm), `v` viento (km/h), `d` de dónde viene el viento (decenas de grados), `-99` sin dato. `t0` son horas desde 1970 en UTC. Cada valor promedia una zona de 20 x 20 km. El modelo no publica ráfagas.

## Fuentes

- Servicio Meteorológico Nacional, [WRF-SMN en AWS](https://registry.opendata.aws/smn-ar-wrf-dataset/), licencia [CC BY 2.5 Argentina](https://creativecommons.org/licenses/by/2.5/ar/). Datos resumidos.
- [MET Norway](https://api.met.no/), licencia [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Datos resumidos.

Este proyecto no pertenece ni está avalado por esos organismos.
