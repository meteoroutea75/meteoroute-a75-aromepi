
import os
import json
import math
import requests
import rasterio
import xml.etree.ElementTree as ET

from rasterio.io import MemoryFile
from rasterio.warp import transform
from datetime import datetime, timezone, timedelta
from pathlib import Path

# ==========================================
# METEO ROUTE A75 - AROME PI V1
# ==========================================

API_KEY = os.environ["METEOFRANCE_AROMEPI"]

BASE_URL = (
    "https://public-api.meteofrance.fr/public/aromepi/1.0"
    "/wcs/MF-NWP-HIGHRES-AROMEPI-001-FRANCE-WCS"
)

HEADERS = {
    "apikey": API_KEY
}

DOSSIER = Path("aromepi")
DOSSIER.mkdir(exist_ok=True)

# ==========================================
# SECTEURS DE L'A75
# Latitude, longitude approximatives
# ==========================================

SECTEURS = {
    "clermont_ferrand": (45.7772, 3.0870),
    "le_crest": (45.6860, 3.1280),
    "coudes": (45.6150, 3.2070),
    "issoire": (45.5440, 3.2490),
    "massiac": (45.2520, 3.1970),
    "col_fageole": (45.1140, 3.1280),
    "saint_flour": (45.0330, 3.0950),
    "aire_lozere": (44.9080, 3.2450),
    "saint_chely": (44.8030, 3.2750),
    "col_issartets": (44.6900, 3.2500),
    "le_buisson": (44.6500, 3.2050),
    "marvejols": (44.5530, 3.2910),
    "la_canourgue": (44.4320, 3.2150),
    "severac": (44.3210, 3.0710),
    "col_engayresque": (44.2200, 3.0650),
    "millau": (44.1000, 3.0780),
    "la_cavalerie": (44.0080, 3.1590),
    "le_caylar": (43.8640, 3.3180),
    "lodeve": (43.7310, 3.3200),
    "clermont_herault": (43.6270, 3.4310),
    "pezenas": (43.4590, 3.4230),
    "beziers": (43.3440, 3.2150)
}

# ==========================================
# PARAMETRES AROME PI
# ==========================================

PARAMETRES = {
    "type_precipitation":
        "PRECIPITATION_TYPE_15_MIN__GROUND_OR_WATER_SURFACE",

    "nebulosite_basse":
        "LOW_CLOUD_COVER__GROUND_OR_WATER_SURFACE",

    "visibilite":
        "VISIBILITY_MINI_15MIN__GROUND_OR_WATER_SURFACE"
}

NS = {
    "wcs": "http://www.opengis.net/wcs/2.0",
    "gml": "http://www.opengis.net/gml/3.2"
}

SESSION = requests.Session()
SESSION.headers.update(HEADERS)

# ==========================================
# REQUETES METEO-FRANCE
# ==========================================

def requete(operation, params):

    response = SESSION.get(
        f"{BASE_URL}/{operation}",
        params=params,
        timeout=120
    )

    response.raise_for_status()

    return response


def lire_date(texte):

    return datetime.fromisoformat(
        texte.replace("Z", "+00:00")
    )


def date_utc(date):

    return date.astimezone(
        timezone.utc
    ).strftime("%Y-%m-%dT%H:%M:%SZ")


# ==========================================
# CATALOGUE DES COUVERTURES
# ==========================================

def catalogue():

    print("Recuperation du catalogue AROME PI")

    response = requete(
        "GetCapabilities",
        {
            "service": "WCS",
            "version": "2.0.1",
            "language": "fre"
        }
    )

    root = ET.fromstring(response.content)

    ids = [
        element.text.strip()
        for element in root.findall(".//wcs:CoverageId", NS)
        if element.text
    ]

    print("Couvertures disponibles :", len(ids))

    return ids


# ==========================================
# SELECTION DES RUNS
# ==========================================

def trouver_runs(ids, parametre):

    resultats = {}

    for identifiant in ids:

        if not identifiant.startswith(parametre + "___"):
            continue

        try:

            texte_run = identifiant.rsplit("___", 1)[1]

            run = datetime.strptime(
                texte_run,
                "%Y-%m-%dT%H.%M.%SZ"
            ).replace(tzinfo=timezone.utc)

            resultats[run] = identifiant

        except ValueError:
            continue

    return resultats


# ==========================================
# ECHEANCES DISPONIBLES
# ==========================================

def periode_disponible(identifiant):

    response = requete(
        "DescribeCoverage",
        {
            "service": "WCS",
            "version": "2.0.1",
            "coverageid": identifiant
        }
    )

    root = ET.fromstring(response.content)

    debut = root.find(".//gml:beginPosition", NS)
    fin = root.find(".//gml:endPosition", NS)

    if debut is None or fin is None:
        raise RuntimeError("Periode temporelle introuvable")

    return lire_date(debut.text), lire_date(fin.text)


# ==========================================
# TELECHARGEMENT ET EXTRACTION GEOTIFF
# ==========================================

def extraire(identifiant, echeance):

    print("Telechargement :", identifiant)
    print("Echeance :", date_utc(echeance))

    response = requete(
        "GetCoverage",
        {
            "service": "WCS",
            "version": "2.0.1",
            "coverageid": identifiant,
            "subset": f"time({date_utc(echeance)})",
            "format": "image/tiff"
        }
    )

    resultats = {}

    with MemoryFile(response.content) as mem:

        with mem.open() as raster:

            if raster.crs is None:
                raise RuntimeError("GeoTIFF sans projection")

            print("Dimensions :", raster.width, raster.height)
            print("Projection :", raster.crs)
            print("NoData :", raster.nodata)

            for nom, (lat, lon) in SECTEURS.items():

                xs, ys = transform(
                    "EPSG:4326",
                    raster.crs,
                    [lon],
                    [lat]
                )

                x, y = xs[0], ys[0]

                ligne, colonne = raster.index(x, y)

                if not (
                    0 <= ligne < raster.height
                    and 0 <= colonne < raster.width
                ):
                    resultats[nom] = None
                    continue

                echantillon = next(
                    raster.sample(
                        [(x, y)],
                        indexes=1,
                        masked=True
                    )
                )

                valeur = echantillon[0]

                if hasattr(valeur, "mask") and valeur.mask:
                    resultats[nom] = None
                    continue

                valeur = float(valeur)

                if not math.isfinite(valeur) or valeur == 9999:
                    resultats[nom] = None
                else:
                    resultats[nom] = round(valeur, 2)

    return resultats


# ==========================================
# PROGRAMME PRINCIPAL
# ==========================================

def main():

    maintenant = datetime.now(timezone.utc)

    ids = catalogue()

    runs = {
        nom: trouver_runs(ids, parametre)
        for nom, parametre in PARAMETRES.items()
    }

    for nom, disponibles in runs.items():

        print(nom, ":", len(disponibles), "runs")

        if not disponibles:
            raise RuntimeError(
                f"Parametre absent du catalogue : {nom}"
            )

    runs_communs = set.intersection(
        *(set(r.keys()) for r in runs.values())
    )

    if not runs_communs:
        raise RuntimeError("Aucun run commun disponible")

    derniere_erreur = None

    for run in sorted(runs_communs, reverse=True)[:5]:

        try:

            print("Test du run :", date_utc(run))

            couvertures = {
                nom: disponibles[run]
                for nom, disponibles in runs.items()
            }

            periodes = [
                periode_disponible(identifiant)
                for identifiant in couvertures.values()
            ]

            debut = max(p[0] for p in periodes)
            fin = min(p[1] for p in periodes)

            if debut > fin:
                continue

            echeances = []

            date = debut

            while date <= fin:

                echeances.append(date)

                date += timedelta(minutes=15)

            if not echeances:
                continue

            echeance = min(
                echeances,
                key=lambda d: abs(
                    (d - maintenant).total_seconds()
                )
            )

            if abs(
                (echeance - maintenant).total_seconds()
            ) > 1800:

                print("Echeance trop eloignee")
                continue

            donnees = {
                nom: {
                    "latitude": lat,
                    "longitude": lon
                }
                for nom, (lat, lon) in SECTEURS.items()
            }

            for parametre, identifiant in couvertures.items():

                valeurs = extraire(
                    identifiant,
                    echeance
                )

                for secteur, valeur in valeurs.items():

                    donnees[secteur][parametre] = valeur

            resultat = {
                "success": True,
                "source": "Meteo-France AROME PI",
                "nature": "estimation_modele",
                "resolution": "0.01 degre",
                "actualisation": date_utc(
                    datetime.now(timezone.utc)
                ),
                "run": date_utc(run),
                "echeance": date_utc(echeance),
                "nombre_secteurs": len(donnees),
                "secteurs": donnees
            }

            fichier = DOSSIER / "index.json"
            temporaire = DOSSIER / "index.tmp"

            temporaire.write_text(
                json.dumps(
                    resultat,
                    indent=2,
                    ensure_ascii=False,
                    allow_nan=False
                ),
                encoding="utf-8"
            )

            temporaire.replace(fichier)

            print(json.dumps(resultat, indent=2))

            print("================================")
            print("AROME PI A75 : SUCCES")
            print("Secteurs :", len(donnees))
            print("Fichier :", fichier)
            print("================================")

            return

        except Exception as erreur:

            derniere_erreur = erreur

            print("Echec du run :", str(erreur))

    raise RuntimeError(
        f"Aucun run exploitable : {derniere_erreur}"
    )


if __name__ == "__main__":
    main()
