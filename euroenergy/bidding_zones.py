"""ENTSO-E bidding-zone identifiers for European price and load archives."""

import re

import pandas as pd


# Area List with Energy Identification Code, revision dated 21 September 2026.
# This follows the price archive footprint and adds source-backed historical identifiers.
# A code identifies a zone. It does not establish coupling, cadence, or historical boundaries.
BIDDING_ZONE_EIC = {
    "AL": "10YAL-KESH-----5",
    "AT": "10YAT-APG------L",
    "BA": "10YBA-JPCC-----D",
    "BE": "10YBE----------2",
    "BG": "10YCA-BULGARIA-R",
    "CH": "10YCH-SWISSGRIDZ",
    "CY": "10YCY-1001A0003J",
    "CZ": "10YCZ-CEPS-----N",
    "DE-AT-LU": "10Y1001A1001A63L",
    "DE-LU": "10Y1001A1001A82H",
    "DK1": "10YDK-1--------W",
    "DK2": "10YDK-2--------M",
    "EE": "10Y1001A1001A39I",
    "ES": "10YES-REE------0",
    "FI": "10YFI-1--------U",
    "FR": "10YFR-RTE------C",
    "GB": "10YGB----------A",
    "GR": "10YGR-HTSO-----Y",
    "HR": "10YHR-HEP------M",
    "HU": "10YHU-MAVIR----U",
    "IE(SEM)": "10Y1001A1001A59C",
    "IT-Calabria": "10Y1001C--00096J",
    "IT-Centre-North": "10Y1001A1001A70O",
    "IT-Centre-South": "10Y1001A1001A71M",
    "IT-North": "10Y1001A1001A73I",
    "IT-Rossano": "10Y1001A1001A77A",
    "IT-SACOAC": "10Y1001A1001A885",
    "IT-SACODC": "10Y1001A1001A893",
    "IT-Sardinia": "10Y1001A1001A74G",
    "IT-Sicily": "10Y1001A1001A75E",
    "IT-South": "10Y1001A1001A788",
    "LT": "10YLT-1001A0008Q",
    "LV": "10YLV-1001A00074",
    "MD": "10Y1001A1001A990",
    "ME": "10YCS-CG-TSO---S",
    "MK": "10YMK-MEPSO----8",
    "MT": "10Y1001A1001A93C",
    "NL": "10YNL----------L",
    "NO1": "10YNO-1--------2",
    "NO2": "10YNO-2--------T",
    "NO2NSL": "50Y0JVU59B4JWQCU",  # ENTSO-E archive and JAO Nordic handbook
    "NO3": "10YNO-3--------J",
    "NO4": "10YNO-4--------9",
    "NO5": "10Y1001A1001A48H",
    "PL": "10YPL-AREA-----S",
    "PT": "10YPT-REN------W",
    "RO": "10YRO-TEL------P",
    "RS": "10YCS-SERBIATSOV",
    "SE1": "10Y1001A1001A44P",
    "SE2": "10Y1001A1001A45N",
    "SE3": "10Y1001A1001A46L",
    "SE4": "10Y1001A1001A47J",
    "SI": "10YSI-ELES-----O",
    "SK": "10YSK-SEPS-----K",
    "TR": "10YTR-TEIAS----W",
    "UA": "10Y1001C--00003F",
    "UA-IPS": "10Y1001C--000182",
    "XK": "10Y1001C--00100H",
}
_ALIASES = {"IT-NORD": "IT-North", "IT-CSUD": "IT-Centre-South", "NO2_NSL": "NO2NSL"}
_COUNTRY_AGGREGATES = {"DE", "DK", "IE", "IT", "LU", "NO", "SE"}
_ZONE_BY_EIC = {code: zone for zone, code in BIDDING_ZONE_EIC.items()}
_DE_AT_SPLIT = pd.Timestamp("2018-09-30T22:00Z")
_ITALY_REZONING = pd.Timestamp("2020-12-31T23:00Z")
# Half-open UTC delivery windows. An omitted bound means the registry makes no assertion there.
_DELIVERY_BOUNDS = {
    "AT": (_DE_AT_SPLIT, None),
    "DE-AT-LU": (None, _DE_AT_SPLIT),
    "DE-LU": (_DE_AT_SPLIT, None),
    "IT-Calabria": (_ITALY_REZONING, None),
    "IT-Rossano": (None, _ITALY_REZONING),
}


def bidding_zone_eic(area, explicit=None):
    """Resolve a market label without borrowing a country or control-area EIC."""
    if area in _COUNTRY_AGGREGATES:
        raise ValueError(f"{area} is a country label here. Supply an actual bidding-zone ID")
    known = BIDDING_ZONE_EIC.get(_ALIASES.get(area, area))
    if known is not None and explicit not in (None, known):
        raise ValueError(f"The ENTSO-E area code for {area} is {known}")
    if known is None and (explicit is None or re.fullmatch(r"[0-9]{2}Y[A-Z0-9-]{13}", explicit) is None):
        raise ValueError(f"Supply a valid ENTSO-E bidding-zone EIC for {area}")
    return known or explicit


def check_zone_delivery_window(code, start, end):
    """Check a nonempty half-open delivery window against established zone transitions."""
    zone = _ZONE_BY_EIC.get(code)
    if zone in _DELIVERY_BOUNDS:
        first, stop = _DELIVERY_BOUNDS[zone]
        if (first is not None and start < first) or (stop is not None and end > stop):
            raise ValueError(f"Delivery window falls outside the documented validity of bidding zone {zone}")
