"""Configuration constants, UAE tariffs, compliance thresholds, and building profiles."""

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
ARTIFACTS_DIR = BASE_DIR / "artifacts"

# Simulation window: 90 days ending Dec 9, 2026 (matches concept brief date)
SIM_DAYS = 90
SIM_START = "2026-09-10 00:00:00"
PRIMARY_BUILDING_ID = "BLDG-AL-NOOR"

# UAE realistic utility tariffs & desalination footprints
WATER_TARIFF_AED_PER_M3 = 10.40       # ~AED 0.0104 / L (commercial/high-tier UAE tariff)
ELECTRICITY_TARIFF_AED_PER_KWH = 0.38  # AED / kWh
DESAL_ENERGY_KWH_PER_M3 = 3.6          # Reverse osmosis desalination + distribution energy
DESAL_BRINE_RATIO = 1.35               # ~1.35 L reject brine per 1 L product water (42.5% RO recovery)
CO2_KG_PER_KWH = 0.42                  # UAE grid emission factor kg CO2 / kWh

# Water quality compliance thresholds (NTU) by reuse end-use
QUALITY_THRESHOLDS_NTU = {
    "cooling": 2.0,     # Cooling tower makeup: strictest non-potable threshold
    "flushing": 3.0,    # Toilet flushing: strict clarity & low bio-load
    "irrigation": 8.0,  # Subsurface/landscape irrigation: moderate threshold
}

# Tank capacities (litres) for primary building (120-unit residential/mixed building)
GREYWATER_BUFFER_CAPACITY_L = 18000.0
TREATED_TANK_CAPACITY_L = 24000.0

# Peer buildings in the district for privacy-preserving building-level Citizen View
DISTRICT_BUILDINGS = [
    {
        "building_id": "BLDG-AL-NOOR",
        "name": "Al Noor Residences (Pilot)",
        "district": "Al Reem / Masdar Corridor",
        "units": 120,
        "residents_est": 285,
        "has_aquamind": True,
    },
    {
        "building_id": "BLDG-MARINA-04",
        "name": "Marina Oasis Tower 4",
        "district": "Marina District",
        "units": 140,
        "residents_est": 330,
        "has_aquamind": True,
    },
    {
        "building_id": "BLDG-PALM-07",
        "name": "Palm Courtyard Villas",
        "district": "Palm Sector",
        "units": 85,
        "residents_est": 240,
        "has_aquamind": False,
    },
    {
        "building_id": "BLDG-CREEK-12",
        "name": "Creek View Apartments",
        "district": "Creek South",
        "units": 110,
        "residents_est": 260,
        "has_aquamind": False,
    },
]
