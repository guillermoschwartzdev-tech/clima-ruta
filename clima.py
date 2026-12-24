"""Pronóstico para rutas argentinas, listo para un teléfono.

1. Lee la última corrida completa del modelo WRF del SMN (4 km, 72 horas, datos abiertos en AWS).
2. La resume en una grilla de 0,25 grados y la corta en cuadros de 2 x 2 grados, uno por archivo.
3. Suma el pronóstico de MET Norway por localidad, para los días que el SMN no cubre.

Resultado, en la carpeta de salida:
  indice.json          qué corrida es, qué cuadros hay y cuándo se hizo
  smn/<lat>_<lon>.json un cuadro (esquina sudoeste)
  largo.json           hasta 9 días por localidad
"""
import concurrent.futures as cf
import datetime as dt
import io
import json
import os
import pathlib
import re
import sys
import time

import h5py
import numpy as np
import requests
from scipy.spatial import cKDTree

SMN = os.environ.get("SMN_URL", "https://smn-ar-wrf.s3.amazonaws.com/")
MET = os.environ.get("MET_URL", "https://api.met.no/weatherapi/locationforecast/2.0/compact")
QUIEN = os.environ.get("QUIEN", "clima-ruta/1.0 (prueba local)")
HORAS = int(os.environ.get("HORAS", "73"))
PASO, LADO, MARGEN = 0.25, 2, 2  # grados entre puntos, grados por cuadro, celdas a cada lado para promediar
VARS = ("T2", "HR2", "PP", "magViento10", "dirViento10")
UTC = dt.timezone.utc
red = requests.Session()
red.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=12))


def pedir(url, intentos=4, **kw):
    for i in range(intentos):
        try:
            r = red.get(url, timeout=60, **kw)
            if r.status_code < 500 and r.status_code != 429:
                r.raise_for_status()
                return r
        except (requests.ConnectionError, requests.Timeout):
            if i == intentos - 1:
                raise
        time.sleep(2 ** i)
    raise RuntimeError(f"Sin respuesta: {url}")


class Remoto(io.RawIOBase):
    """Archivo remoto que baja solo los pedazos que se leen (cada variable es un bloque de unos 3 MB)."""
    BLOQUE = 1 << 17

    def __init__(self, url):
        self.url, self.pos, self.cache, self.bajado = url, 0, {}, 0
        r = pedir(url, headers={"Range": "bytes=0-0"})
        self.largo = int(r.headers["Content-Range"].split("/")[1])

    def _rango(self, a, b):
        d = pedir(self.url, headers={"Range": f"bytes={a}-{b - 1}"}).content
        self.bajado += len(d)
        return d

    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self.pos

    def seek(self, n, desde=0):
        self.pos = n + (self.pos if desde == 1 else self.largo if desde == 2 else 0)
        return self.pos

    def readinto(self, b):
        n = min(len(b), max(0, self.largo - self.pos))
        if n > self.BLOQUE:
            d = self._rango(self.pos, self.pos + n)
        else:
            d, p = b"", self.pos
            while len(d) < n:
                k = p // self.BLOQUE
                if k not in self.cache:
                    self.cache[k] = self._rango(k * self.BLOQUE, min(self.largo, (k + 1) * self.BLOQUE))
                t = self.cache[k][p - k * self.BLOQUE:][:n - len(d)]
                d += t
                p += len(t)
        b[:n] = d
        self.pos += n
        return n


def nombre(corrida, h):
    return f"DATA/WRF/DET/{corrida:%Y/%m/%d/%H}/WRFDETAR_01H_{corrida:%Y%m%d_%H}_{h:03d}.nc"


def ultima_corrida(ahora):
    """La corrida más nueva que ya tenga todas las horas subidas."""
    c = ahora.replace(minute=0, second=0, microsecond=0)
    c -= dt.timedelta(hours=c.hour % 6)
    for _ in range(8):
        pre = f"DATA/WRF/DET/{c:%Y/%m/%d/%H}/WRFDETAR_01H_"
        claves = set(re.findall(r"<Key>([^<]+)</Key>", pedir(SMN, params={"list-type": 2, "prefix": pre}).text))
        if all(nombre(c, h) in claves for h in range(HORAS)):
            return c
        print(f"Corrida {c:%d/%m %H} UTC incompleta: {len(claves)} archivos")
        c -= dt.timedelta(hours=6)
    raise RuntimeError("No hay corridas completas en los últimos dos días")


def en_tierra(la, lo):
    """Recorte grueso de Argentina y Chile, para no publicar cuadros de mar abierto."""
    este = -53 if la > -34.5 else -56 if la > -39.5 else -61 if la > -42.5 else -63 if la > -49 else -62
    oeste = -72 if la > -36 else -75
    return oeste <= lo + LADO and lo <= este


def cuadros():
    return [(la, lo) for la in range(-56, -20, LADO) for lo in range(-76, -52, LADO) if en_tierra(la, lo)]


def puntos(la0, lo0):
    n = int(LADO / PASO)
    return [(la0 + i * PASO, lo0 + j * PASO) for i in range(n) for j in range(n)]


def leer_hora(corrida, h, iy, ix):
    f = Remoto(SMN + nombre(corrida, h))
    with h5py.File(f, "r") as nc:
        a = {}
        for v in VARS:
            x = nc[v][0].astype("f4")
            x[~np.isfinite(x) | (np.abs(x) > 1e10)] = np.nan
            a[v] = x[iy, ix]
    rad = np.deg2rad(a["dirViento10"])
    u, w = a["magViento10"] * np.sin(rad), a["magViento10"] * np.cos(rad)
    with np.errstate(all="ignore"):
        mu, mw = np.nanmean(u, 1), np.nanmean(w, 1)
        r = dict(t=np.nanmean(a["T2"], 1), h=np.nanmean(a["HR2"], 1), p=np.nanmean(a["PP"], 1) * 10,
                 # la intensidad promedia velocidades; la dirección, el vector
                 v=np.nanmean(a["magViento10"], 1) * 3.6, d=(np.rad2deg(np.arctan2(mu, mw)) % 360) / 10)
    return h, {k: np.where(np.isfinite(x), np.rint(x), -99).astype(int) for k, x in r.items()}, f.bajado


def smn(salida, corrida):
    cs = cuadros()
    pts = np.array([p for c in cs for p in puntos(*c)])
    with h5py.File(Remoto(SMN + nombre(corrida, 0)), "r") as nc:
        la, lo = nc["lat"][:], nc["lon"][:]
    c = np.cos(np.deg2rad(35))
    dist, k = cKDTree(np.c_[la.ravel(), lo.ravel() * c]).query(np.c_[pts[:, 0], pts[:, 1] * c])
    if dist.max() * 111 > 8:
        raise RuntimeError(f"La grilla del SMN cambió: hay puntos a {dist.max() * 111:.0f} km")
    y, x = np.unravel_index(k, la.shape)
    o = np.arange(-MARGEN, MARGEN + 1)
    dy, dx = (m.ravel() for m in np.meshgrid(o, o, indexing="ij"))
    iy, ix = np.clip(y[:, None] + dy, 0, la.shape[0] - 1), np.clip(x[:, None] + dx, 0, la.shape[1] - 1)
    todo = {k: np.empty((len(pts), HORAS), int) for k in "thpvd"}
    baj = 0
    with cf.ThreadPoolExecutor(6) as ej:
        for h, r, b in ej.map(lambda h: leer_hora(corrida, h, iy, ix), range(HORAS)):
            baj += b
            for k in r:
                todo[k][:, h] = r[k]
    controlar(todo)
    # El modelo da algo más de 100 % en zonas saturadas y frías
    print(f"Humedad sobre 100 %: {np.mean(todo['h'] > 100):.2%} de los valores")
    todo["h"] = np.minimum(todo["h"], 100)
    todo["d"][todo["d"] == 36] = 0
    n = int(LADO / PASO) ** 2
    (salida / "smn").mkdir(parents=True, exist_ok=True)
    for i, (la0, lo0) in enumerate(cs):
        d = {"la": la0, "lo": lo0, "paso": PASO, "n": int(LADO / PASO), "horas": HORAS, "t0": int(corrida.timestamp() // 3600)}
        d |= {k: todo[k][i * n:(i + 1) * n].ravel().tolist() for k in todo}
        (salida / "smn" / f"{la0}_{lo0}.json").write_text(json.dumps(d, separators=(",", ":")))
    print(f"SMN: {len(cs)} cuadros, {len(pts)} puntos, {baj / 1e6:.0f} MB leídos")
    return [f"{a}_{b}" for a, b in cs]


def controlar(t):
    """Frena la publicación si los números no tienen sentido."""
    for k, a, b in (("t", -45, 52), ("h", 0, 130), ("p", 0, 3000), ("v", 0, 260), ("d", 0, 36)):
        x = t[k][t[k] != -99]
        if x.size < t[k].size * 0.98 or x.min() < a or x.max() > b:
            raise RuntimeError(f"Valores raros en {k}: {x.min()} a {x.max()}, faltan {t[k].size - x.size}")


def largo(salida, lugares, ahora):
    t0 = int(ahora.timestamp() // 3600)
    t0 += -t0 % 3
    ts = list(range(t0, t0 + 60, 3))
    ts += list(range(ts[-1] + 6 - ts[-1] % 6, t0 + 216, 6))
    o, fallas = [], 0
    for n, la, lo in lugares:
        try:
            s = pedir(MET, params={"lat": round(la, 3), "lon": round(lo, 3)}, headers={"User-Agent": QUIEN}).json()
            m = {int(dt.datetime.fromisoformat(x["time"].replace("Z", "+00:00")).timestamp() // 3600): x["data"] for x in s["properties"]["timeseries"]}
        except Exception as e:
            fallas += 1
            print(f"MET Norway, {n}: {e}")
            continue
        f = []
        for h in ts:
            d = m.get(h)
            if not d:
                f.append(None)
                continue
            i = d["instant"]["details"]
            cada = [m.get(h + k, {}).get("next_1_hours") for k in range(3)]
            mm = sum(c["details"]["precipitation_amount"] for c in cada) / 3 if all(cada) else d.get("next_6_hours", {}).get("details", {}).get("precipitation_amount", 0) / 6
            f.append([round(i["air_temperature"]), round(i["wind_speed"] * 3.6), round(i["wind_from_direction"] / 10) % 36, round(mm, 2)])
        o.append([n, la, lo, f])
        time.sleep(0.3)
    if fallas > len(lugares) / 3:
        raise RuntimeError(f"MET Norway falló en {fallas} localidades")
    (salida / "largo.json").write_text(json.dumps({"t0": t0, "ts": [h - t0 for h in ts], "p": o}, ensure_ascii=False, separators=(",", ":")))
    print(f"MET Norway: {len(o)} localidades")


def main():
    salida = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "publico")
    salida.mkdir(parents=True, exist_ok=True)
    ahora = dt.datetime.now(UTC)
    corrida = ultima_corrida(ahora)
    print(f"Corrida del SMN: {corrida:%d/%m/%Y %H} UTC")
    cs = smn(salida, corrida)
    largo(salida, json.loads(pathlib.Path(__file__).with_name("lugares.json").read_text()), ahora)
    (salida / "indice.json").write_text(json.dumps({
        "corrida": f"{corrida:%Y-%m-%dT%H:00Z}", "hecho": f"{ahora:%Y-%m-%dT%H:%MZ}", "lado": LADO, "cuadros": cs,
        "fuentes": ["Servicio Meteorológico Nacional (Argentina), WRF-SMN, CC BY 2.5 AR, resumido", "MET Norway, CC BY 4.0, resumido"]}, ensure_ascii=False))
    (salida / "index.html").write_text('<!doctype html><meta charset="utf-8"><title>Clima para rutas</title><p>Pronóstico resumido para apps de viaje. Datos: Servicio Meteorológico Nacional de Argentina (<a href="https://creativecommons.org/licenses/by/2.5/ar/">CC BY 2.5 AR</a>) y MET Norway (<a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>), resumidos. Este sitio no pertenece a esos organismos.</p>')


if __name__ == "__main__":
    main()
