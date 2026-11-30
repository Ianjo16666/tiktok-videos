"""Busca imágenes en internet y solo se queda con las que tienen autor y licencia libre verificados.

Uso:  python3 descargar_imagenes.py "desert dunes" 5 [./temp_images]
Requiere: pip install ddgs requests
"""
import html
import json
import os
import re
import sys
import time
from urllib.parse import unquote, urlparse

import requests

try:
    from ddgs import DDGS
except ImportError:
    from duckduckgo_search import DDGS

UA = {"User-Agent": "EstoEsCineBot/1.0 (https://github.com/Ianjo16666/tiktok-videos)"}

# Licencias aceptadas: permiten uso comercial y modificación.
LICENCIAS_OK = re.compile(r"^(cc0|cc[- ]?by(?![- ]?(sa|nc|nd))[- ]?[\d.]*|public domain|pd[- ].*|pdm)$", re.I)


def _get(url, **kw):
    for intento in range(2):
        try:
            r = requests.get(url, headers=UA, timeout=15, **kw)
            if r.status_code == 429 and intento == 0:
                time.sleep(10)
                continue
            r.raise_for_status()
            return r
        except requests.RequestException:
            if intento == 1:
                return None
    return None


def _limpiar(texto):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", texto or ""))).strip()


def _verificar_commons(pagina):
    """Página de archivo de Wikimedia Commons: lee autor y licencia de la API."""
    titulo = unquote(urlparse(pagina).path.split("/wiki/")[-1])
    if not titulo.startswith("File:"):
        return None
    r = _get("https://commons.wikimedia.org/w/api.php", params={
        "action": "query", "titles": titulo, "prop": "imageinfo",
        "iiprop": "url|extmetadata", "iiurlwidth": 1080, "format": "json"})
    if not r:
        return None
    pagina_api = next(iter(r.json().get("query", {}).get("pages", {}).values()), {})
    info = (pagina_api.get("imageinfo") or [{}])[0]
    meta = info.get("extmetadata", {})
    licencia = _limpiar(meta.get("LicenseShortName", {}).get("value"))
    autor = _limpiar(meta.get("Artist", {}).get("value"))
    url = info.get("thumburl") or info.get("url")
    return {"autor": autor, "licencia": licencia, "url_descarga": url}


def _verificar_flickr(pagina):
    """Foto de Flickr: la licencia aparece como enlace a creativecommons.org en la página."""
    r = _get(pagina)
    if not r:
        return None
    t = r.text
    m = re.search(r'creativecommons\.org/(licenses/(by|by-sa|by-nc|by-nd|by-nc-sa|by-nc-nd)/[\d.]+|publicdomain/(zero|mark)/[\d.]+)', t)
    if not m:
        return None
    if m.group(2):
        licencia = "CC " + m.group(2).upper() + " " + re.search(r"/([\d.]+)", m.group(1)).group(1)
    else:
        licencia = "CC0" if m.group(3) == "zero" else "Public domain"
    autor = re.search(r'"ownerName"\s*:\s*"([^"]+)"', t) or re.search(r'class="owner-name[^"]*"[^>]*>([^<]+)<', t)
    img = re.search(r'<meta property="og:image" content="([^"]+)"', t)
    return {"autor": _limpiar(autor.group(1)) if autor else "",
            "licencia": licencia,
            "url_descarga": img.group(1) if img else None}


VERIFICADORES = {
    "commons.wikimedia.org": _verificar_commons,
    "www.flickr.com": _verificar_flickr,
    "flickr.com": _verificar_flickr,
}


def verificar(pagina):
    """Devuelve {autor, licencia, url_descarga} si la licencia y el autor están claros; si no, None."""
    host = urlparse(pagina or "").netloc.lower()
    fn = VERIFICADORES.get(host)
    if not fn:
        return None  # web sin licencia por imagen verificable: se descarta
    datos = fn(pagina)
    if not datos or not datos.get("autor") or not datos.get("url_descarga"):
        return None
    if not LICENCIAS_OK.match(datos["licencia"].strip()):
        return None
    return datos


def descargar_imagenes(query: str, limit: int = 5, carpeta: str = "./temp_images") -> list[dict]:
    """Busca `query` en DuckDuckGo (priorizando Commons y Flickr), verifica autor y licencia
    en la página de origen y descarga hasta `limit` imágenes .jpg/.png válidas en `carpeta`.
    Guarda un .json con autor, licencia y enlace junto a cada imagen."""
    os.makedirs(carpeta, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "_", query.lower()).strip("_")[:40] or "img"
    vistos, validas = set(), []

    with DDGS() as ddgs:
        resultados = []
        for extra in ("site:commons.wikimedia.org", "site:flickr.com", ""):
            try:
                resultados += ddgs.images(f"{query} {extra}".strip(), max_results=limit * 6)
            except Exception:
                continue

    for r in resultados:
        if len(validas) >= limit:
            break
        pagina = r.get("url")
        if not pagina or pagina in vistos:
            continue
        vistos.add(pagina)
        datos = verificar(pagina)
        if not datos:
            continue
        img = _get(datos["url_descarga"])
        if not img:
            continue
        tipo = img.headers.get("Content-Type", "").lower()
        ext = ".png" if "png" in tipo else ".jpg" if ("jpeg" in tipo or "jpg" in tipo) else None
        if not ext:
            continue
        ruta = os.path.join(carpeta, f"{slug}_{len(validas) + 1:02d}{ext}")
        with open(ruta, "wb") as f:
            f.write(img.content)
        info = {"archivo": ruta, "autor": datos["autor"], "licencia": datos["licencia"],
                "pagina_origen": pagina, "url_imagen": datos["url_descarga"]}
        with open(os.path.splitext(ruta)[0] + ".json", "w", encoding="utf-8") as f:
            json.dump(info, f, ensure_ascii=False, indent=2)
        validas.append(info)

    return validas


def buscar_candidatos(query: str, limit: int = 10) -> list[dict]:
    """Devuelve candidatos SIN descargar ni verificar (imagen + página de origen),
    para que Claude investigue la página y decida si autor y licencia están claros."""
    vistos, out = set(), []
    with DDGS() as ddgs:
        for extra in ("creative commons", "public domain", ""):
            try:
                res = ddgs.images(f"{query} {extra}".strip(), max_results=limit * 2)
            except Exception:
                continue
            for r in res:
                pagina = r.get("url")
                if not pagina or pagina in vistos or not r.get("image"):
                    continue
                vistos.add(pagina)
                out.append({"url_imagen": r["image"], "pagina_origen": pagina,
                            "titulo": r.get("title"), "web": urlparse(pagina).netloc})
                if len(out) >= limit:
                    return out
    return out


def descargar(url: str, ruta: str) -> bool:
    """Descarga una imagen ya verificada a `ruta`. Devuelve True si es .jpg/.png válido."""
    r = _get(url)
    if not r:
        return False
    tipo = r.headers.get("Content-Type", "").lower()
    if not any(t in tipo for t in ("jpeg", "jpg", "png")):
        return False
    os.makedirs(os.path.dirname(ruta) or ".", exist_ok=True)
    with open(ruta, "wb") as f:
        f.write(r.content)
    return True


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--candidatos":
        print(json.dumps(buscar_candidatos(sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 10),
                         ensure_ascii=False, indent=2))
        sys.exit(0)
    if len(sys.argv) > 1 and sys.argv[1] == "--descargar":
        print("ok" if descargar(sys.argv[2], sys.argv[3]) else "error")
        sys.exit(0)
    q = sys.argv[1] if len(sys.argv) > 1 else "movie theater"
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 5
    out = sys.argv[3] if len(sys.argv) > 3 else "./temp_images"
    print(json.dumps(descargar_imagenes(q, n, out), ensure_ascii=False, indent=2))
