# AquaMind UAE: AI for Smarter Water

Hackathon prototype: AI leak detection for older UAE buildings, an algae + decalcification
greywater treatment train, smart reuse routing, and the field-operations and go-to-market
plan for rolling it out across all seven emirates. **All data is simulated.**

## Live demo

Open the dashboard in your browser (no install): **https://marriamcodes.github.io/AquaMind-UAE-by-Darakht/**

## Quick start

```bash
chmod +x run.sh
./run.sh            # first start trains the models (~10 s)
```

Open http://127.0.0.1:8000. If you move machines, rebuild the venv:
`python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`.

## Dashboard tabs (light theme)

| Tab | What it shows |
|---|---|
| **UAE Overview** | Map of the 7 emirates: hover for KPIs, click to drill in, with action buttons (work orders, crew plan, treatment, growth). Region filter in the header drives the whole app. |
| **Your Data** | Upload a CSV of real meter readings. AquaMind learns the building's normal pattern from its first week and flags leaks (burst, trickle, slow drift) in plain English. Runs in the browser; the file is never uploaded. A sample CSV is in `static/sample_meter_data.csv`. |
| **Leak Detection** | Live leak injection, 3-model comparison, explainable alerts, honest benchmark. |
| **Treatment** | Process flow, then Stage 1 algae optimiser and Stage 2 decalcification (softening) optimiser. |
| **Water Routing** | Linear-programme allocation of treated water with NTU quality gates. |
| **Field Ops** | Live work orders with AI dispatch queue, crew board, 4-week maintenance plan, workforce planner, quarterly hiring plan. |
| **Go-to-Market** | Segments, building economics calculator, opportunity by emirate, roll-out phases, packages, SLAs, partners. |
| **Impact & Data** | 90-day pilot results, leak events, citizen league table, brine module, raw CSVs. |

## Modules (`aquamind/`)

| File | Role |
|---|---|
| `simulator.py` | 90-day pilot data (5 CSV streams in `data/`). |
| `leak_detector.py` | Night-flow rule vs Isolation Forest vs GBR forecast-residual detector. Now also records per-event detection time. |
| `algae_optimiser.py` | GBR models for turbidity / N / P and a light + mixing energy optimiser. |
| `decalcification.py` | **New.** Softening stage after algae: split-stream ion exchange, electrochemical softening, ECS + IX polish, or bypass, chosen per end-use. Models bio-calcification, sodium limits for irrigation, LSI and cooling-tower cycles of concentration. |
| `water_router.py` | Hourly LP router. Leak savings are now **event-based** (detection time + crew response) instead of a fixed heuristic. |
| `regions.py` | **New.** 7-emirate portfolio, work orders, AI priority dispatch, crews, preventive-maintenance calendar, workforce planner, hiring plan, GTM content. |
| `server.py` | FastAPI API. New endpoints: `/api/regions`, `/api/buildings`, `/api/ops`, `/api/ops/plan`, `/api/gtm`, `/api/treatment/overview`, `/api/treatment/decalc`. |

## Technical honesty

Algae remove nitrogen, phosphorus and turbidity from greywater; they do **not** remove salt
or hardness. Hardness is handled by the decalcification stage. AquaMind reduces demand for
desalinated water; it does not replace desalination. Regional portfolio numbers, staffing
and pricing are planning assumptions scaled from the simulated pilot, not market data.
