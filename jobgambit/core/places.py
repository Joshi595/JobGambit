"""Where a posting is, and what its text says around it: cities and countries in a location string (GeoNames data,
CC-BY; country names in English and German), the distance between two places, the posting's language, its deadline."""
import math
import re
from datetime import date
from functools import lru_cache

DEADLINE_WORDS = (r"(?:deadline|closing date|apply by|applications? (?:close|by)|bewerbungsfrist|bewerbungsschluss|einsendeschluss|"
                  r"bewerbung\w* (?:\w+ ){0,5}?bis(?: zum| spätestens)?|date limite|fecha l[ií]mite|scadenza|sluitingsdatum)")


@lru_cache
def _city_data():
    """(city name -> (lat, lon, country, population) of the most populous place of that name, name -> its countries
    for the names found in more than one). One read of the GeoNames data (CC-BY)."""
    import geonamescache
    out, several = {}, {}
    for c in geonamescache.GeonamesCache().get_cities().values():
        for name in [c["name"], *(c.get("alternatenames") or [])]:
            key = name.lower()
            if not key:
                continue
            old = out.get(key)
            if old and old[2] != c["countrycode"]:
                several.setdefault(key, {old[2]}).add(c["countrycode"])
            if not old or c["population"] > old[3]:
                out[key] = (c["latitude"], c["longitude"], c["countrycode"], c["population"])
    return out, several


def cities():
    """city name (and alternate names) -> (lat, lon, country, population), the most populous place per name."""
    return _city_data()[0]


def place(text):
    """First known city in a location string: (lat, lon, country) or None."""
    for part in re.split(r"[,/;|()]+| - ", str(text or "")):
        hit = cities().get(part.strip().lower())
        if hit:
            return hit
    return None


@lru_cache(maxsize=1)
def _country_names():
    """(a regex of country names in English and German, name -> code, the two-letter codes)."""
    from babel import Locale
    names = {n.lower(): c for lang in ("en", "de") for c, n in Locale(lang).territories.items()
             if len(c) == 2 and c.isalpha() and c not in NOT_COUNTRIES}
    names.update({"usa": "US", "u.s.": "US", "uk": "GB", "england": "GB", "deutschland": "DE", "turkey": "TR",
                  # the countries' own names, as postings from there write them ("Heerlen, Limburg, Nederland")
                  "nederland": "NL", "belgië": "BE", "belgique": "BE", "suisse": "CH", "svizzera": "CH", "españa": "ES",
                  "italia": "IT", "polska": "PL", "česko": "CZ", "danmark": "DK", "sverige": "SE", "norge": "NO", "suomi": "FI",
                  "magyarország": "HU", "románia": "RO", "românia": "RO"})
    rx = re.compile(r"(?<![a-zäöüß])(" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)) + r")(?![a-zäöüß])")
    return rx, names, set(names.values())


def _city_countries(name: str) -> set:
    """Every country with a city of this name (cities() keeps only the most populous); empty when none."""
    out, several = _city_data()
    return several.get(name) or ({out[name][2]} if name in out else set())


def country_of(location, prefer=()) -> str:
    """The country a location string is in: one of the prefer countries when any place it names is there ("Paris /
    Munich / London", "München, BY": a posting in several places is the person's when one is in their country), else
    the first country it names. Countries count by name ("Brazil", "Schweiz"), by a two-letter code after a comma
    ("Newtown Square, us"), or by a known city ("Toronto"; a prefer country wins a name several countries share, "Cham,
    Oberpfalz"). '' when it names none ("Remote", "2 Locations")."""
    rx, names, codes = _country_names()
    found = []
    for place in re.split(r"[/;|\n]+| - ", str(location or "").lower()):  # one place: "City, Region, Country"
        named = [names[m[1]] for m in rx.finditer(place)]  # a country's name decides ("Heerlen, Limburg, Nederland")
        if named:
            found += named
            continue
        here = []  # else its known cities ("München, BY": Bavaria's code is no country)
        for part in re.split(r"[,()]+", place):
            seen = _city_countries(part.strip())
            mine = next((c for c in prefer if c in seen), None)
            hit = cities().get(part.strip())  # abroad only when it is a real city there: the list lacks towns under 15,000,
            if mine:                          # so "Steinbach (Taunus)" would be Steinbach, Manitoba
                here.append(mine)
            elif hit and hit[3] >= ABROAD_CITY:
                here.append(hit[2])
        m = re.search(r"(?:^|,)\s*([a-z]{2})\s*$", place.strip())  # else a country code ("Newtown Square, us", "US")
        found += here or ([m[1].upper()] if m and m[1].upper() in codes else [])
    return next((c for c in prefer if c in found), found[0] if found else "")


ABROAD_CITY = 50_000  # people: a smaller namesake abroad may be a German town the city list doesn't have
NOT_COUNTRIES = {"EU", "EZ", "UN", "QO", "XA", "XB", "ZZ"}  # in the region list, but no country ("European Union")


def km(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def posting_language(text):
    if len(text) < 200:
        return ""
    from langdetect import DetectorFactory, detect_langs
    DetectorFactory.seed = 0
    try:
        best = detect_langs(text[:3000])[0]
    except Exception:
        return ""
    return best.lang if best.prob >= 0.9 else ""  # unsure is "", never a penalty


def deadline(text):
    import dateparser
    m = re.search(DEADLINE_WORDS + r"\W{0,3}(.{6,40})", text, re.I)
    if not m:
        return ""
    found = re.search(r"\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2}\.? \w+ \d{4}|\w+ \d{1,2},? \d{4}", m.group(1))
    when = dateparser.parse(found.group(0), settings={"PREFER_DAY_OF_MONTH": "first", "DATE_ORDER": "DMY"}) if found else None
    return when.date().isoformat() if when and when.year >= date.today().year - 1 else ""
