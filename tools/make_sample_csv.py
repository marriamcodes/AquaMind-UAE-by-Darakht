"""Write static/sample_meter_data.csv: 42 days of the pilot meter at 15-minute resolution,
with column names like a typical meter export (used by the 'Your Data' tab)."""
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
m = pd.read_csv(ROOT / "data" / "mains_flow.csv", parse_dates=["timestamp"])
m = m[m["timestamp"] < m["timestamp"].min() + pd.Timedelta(days=42)]
w = m.set_index("timestamp")[["flow_litres_per_min", "pressure_bar"]].resample("15min").mean().reset_index()
w.columns = ["Date Time", "Flow (L/min)", "Pressure (bar)"]
w["Date Time"] = w["Date Time"].dt.strftime("%d/%m/%Y %H:%M")
w["Flow (L/min)"] = w["Flow (L/min)"].round(3)
w["Pressure (bar)"] = w["Pressure (bar)"].round(3)
out = ROOT / "static" / "sample_meter_data.csv"
w.to_csv(out, index=False)
print(out, len(w), "rows")
