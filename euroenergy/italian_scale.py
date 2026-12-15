"""Cross-check Terna's year-end generation totals and isolate implausible Italian register snapshots."""

import json
import re
import warnings

import numpy as np
import pandas as pd

from euroenergy.italian_scale_sources import FILES, ROOT
from euroenergy.sources import _sha256
from euroenergy.zone_configuration import capacity_issues, values


RECEIPT = "21d372a7034a642ae71c8c1486370c87dd80df549015d8ca850288e4dcacb035"
FOLDER = ROOT/"capture-01"
VALUE = "Potenza efficiente (MW)"


def reference(folder):
    import pypdf

    path = folder/"receipt.json"
    if _sha256(path) != RECEIPT:
        raise ValueError("Different Terna capacity reference")
    evidence = json.loads(path.read_bytes())
    for name, (url, query, prefix) in FILES.items():
        row = evidence["files"][name]
        if (row["status"] != 200 or row["source"] != url or row["parameters"] != query
                or _sha256(folder/name) != row["sha256"] or (folder/name).stat().st_size != row["bytes"]):
            raise ValueError("Incomplete Terna capacity evidence")
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Workbook contains no default style")
        table = pd.read_excel(folder/"GenerationPlants.xlsx")
    if (list(table) != ["Anno", "Tipo capacità", "Regione", "Provincia", "Fonte", VALUE]
            or table.iloc[-1, 0] != "Applied filters:  Year is 2025;" or table.iloc[-1, 1:].notna().any()):
        raise ValueError("Unexpected Terna capacity workbook")
    table = table.iloc[:-1]
    if (not table.Anno.eq(2025).all() or len(table) != 914 or table.duplicated().any()
            or table.isna().any().any() or table.Regione.nunique() != 20 or table.Fonte.nunique() != 6
            or set(table["Tipo capacità"]) != {"Lorda", "Netta"}
            or not np.isfinite(table[VALUE]).all() or table[VALUE].lt(0.).any()):
        raise ValueError("Missing or repeated Italian annual capacity data")
    gross = table[table["Tipo capacità"].eq("Lorda")].groupby("Regione")[VALUE].sum()
    text = pypdf.PdfReader(folder/"plants.pdf").pages[3].extract_text()
    if "Tabella 9" not in text or "LORDA" not in text or "MW 2024 2025 2024 2025 2024 2025" not in text:
        raise ValueError("Expected the Terna gross capacity table")
    table_text = text.split("LORDA", 1)[1].split("(*)", 1)[0].casefold()
    differences = {}
    for region, mw in list(gross.items())+[("ITALIA", gross.sum())]:
        key = region.replace("-", " ").replace("Abruzzo", "Abruzzi").casefold()
        line, = [line for line in table_text.splitlines() if line.startswith(key+" ") and line[len(key)+1].isdigit()]
        number = line.split()[-1]
        if not re.fullmatch(r"[0-9.]+,[0-9]", number):
            raise ValueError("Unexpected Terna table number")
        differences[region] = abs(mw-float(number.replace(".", "").replace(",", ".")))
    if max(differences.values()) > .050001:
        raise ValueError(f"Different regional totals from Terna {differences}")
    return dict(receipt_sha256=RECEIPT, evidence=evidence, gross_mw=round(float(gross.sum()), 5),
                net_mw=round(float(table.loc[table["Tipo capacità"].eq("Netta"), VALUE].sum()), 5),
                repeated_dimensions=int(table.duplicated(list(table.columns[:-1])).sum()), rows=len(table),
                compared_regions=len(gross), maximum_rounding_difference_mw=round(float(max(differences.values())), 6))


def italian(panel):
    return {k: row for zone, records in panel.items() if zone.startswith("IT-") for k, row in records.items()}


def scale_check(panel, prior, reference_mw):
    """Use a national comparator as a quarantine trigger only, never infer a replacement unit."""
    if not np.isfinite(reference_mw) or reference_mw <= 0:
        raise ValueError("Invalid scale reference")
    country = italian(panel)
    old = italian(prior)
    stats = values(list(country.values()))
    exact = [r for key, r in country.items() if key in old and old[key]["capacity_mw"]
             and r["capacity_mw"] == 1000*old[key]["capacity_mw"]]
    return dict(facilities=len(country), known_parent_mw=stats["known_facility_mw"],
                internally_reconciled_mw=stats["reconciled_mw"],
                exceeding_reference_alone=sum((r["capacity_mw"] or 0.) > reference_mw for r in country.values()),
                exactly_1000_times_march=len(exact), internally_consistent_1000_times_march=sum(
                    not capacity_issues(r) for r in exact),
                quarantine=stats["known_facility_mw"] > reference_mw or stats["reconciled_mw"] > reference_mw)


def eligible(panel, excluded):
    """Keep zone keys. Withheld capacity is unavailable and cannot be interpreted as measured zero."""
    return {zone: {} if zone[:2] in excluded else records for zone, records in panel.items()}
