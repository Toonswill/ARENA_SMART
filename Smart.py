import html
import io
import re
import textwrap

import altair as alt
import numpy as np
import pandas as pd
import requests
import streamlit as st
from PIL import Image, ImageDraw, ImageFont
from scipy.optimize import linprog

LAT, LON = -1.29, 36.82   # Nairobi: change to your site
TILT, AZIMUTH = 10, 180   # 0 = south, -90 = east, 90 = west, 180 = north
PV_FACTOR = 0.8           # heat, inverter and wiring losses
C_W = 4186.0
T_MIN, T_MAX, T_START = 40.0, 65.0, 50.0
hours = np.arange(24)


def card_png(card_html):
    """Draw a scorecard as a PNG, using the text of its HTML version."""
    items = re.findall(r'<div style="([^"]*)">([^<]*)</div>', card_html)
    img = Image.new("RGB", (1600, 2400), "#0f3d2e")
    d = ImageDraw.Draw(img)
    font = lambda size: ImageFont.load_default(size=size)
    y, col, label = 50, 0, ""
    for style, text in items:
        text = html.unescape(text)
        if "font-size:26px" in style:                      # title
            d.text((60, y), text, font=font(52), fill="white", stroke_width=1)
            y += 80
        elif "#f5b700" in style:                           # section heading
            y += 190 if col else 0
            col = 0
            d.text((60, y + 20), text, font=font(36), fill="#f5b700", stroke_width=1)
            y += 80
        elif "font-size:12px" in style:                    # tile label
            if col == 4:
                y, col = y + 190, 0
            label = text
        elif "font-size:23px" in style:                    # tile value
            x = 60 + col * 375
            d.rounded_rectangle((x, y, x + 355, y + 170), 18, fill="white")
            d.text((x + 20, y + 20), label, font=font(24), fill="#5b6b64")
            size = 40
            while d.textlength(text, font=font(size)) > 315 and size > 18:
                size -= 2
            d.text((x + 20, y + 62), text, font=font(size), fill="#10231c", stroke_width=1)
        elif "color:#5b6b64" in style:                     # tile note
            x = 60 + col * 375
            for i, line in enumerate(textwrap.wrap(text, 32)[:2]):
                d.text((x + 20, y + 115 + 24 * i), line, font=font(20), fill="#5b6b64")
            col += 1
        else:                                              # subtitle or footnote
            y += 190 if col else 0
            col = 0
            for line in textwrap.wrap(text, 115):
                d.text((60, y + 10), line, font=font(26), fill="#cfe0d8")
                y += 36
            y += 10
    out = io.BytesIO()
    img.crop((0, 0, 1600, y + 40)).save(out, "PNG")
    return out.getvalue()


@st.cache_data(ttl=3600)
def get_forecast(lat, lon, tilt, azimuth):
    r = requests.get(
        "https://api.open-meteo.com/v1/forecast",
        params={"latitude": lat, "longitude": lon,
                "hourly": "temperature_2m,global_tilted_irradiance",
                "tilt": tilt, "azimuth": azimuth,
                "timezone": "auto", "forecast_days": 3},
        timeout=20)
    r.raise_for_status()
    return r.json()["hourly"]


try:
    fc = get_forecast(LAT, LON, TILT, AZIMUTH)
except requests.RequestException as e:
    st.error(f"Could not get the forecast: {e}")
    st.stop()

# Tomorrow. Irradiance is the preceding-hour mean, so read one row later.
T_amb = np.array(fc["temperature_2m"][24:48], dtype=float)
I_solar = np.array(fc["global_tilted_irradiance"][25:49], dtype=float)
forecast_date = fc["time"][24][:10]

# --- Sidebar ---
sb = st.sidebar
N = int(sb.number_input("Apartment units", 1, 100, 20, 1))
litres = sb.number_input("Tank per unit (litres)", 50, 1000, 200, 10)
UA = sb.number_input("Heat loss per tank (W/K)", 0.0, 20.0, 2.5, 0.1)
heater = sb.selectbox("Heater type", ["Heat pump", "Electric element"])
P = sb.number_input("Heater rating per unit (kW)", 0.5, 10.0,
                    1.2 if heater == "Heat pump" else 3.0, 0.1,
                    key=f"rating_{heater}")
PV_KWP = sb.number_input("Shared carport PV (kWp)", 0.0, 500.0, 20.0, 0.5)
LIMIT = sb.number_input("Max combined heater load (kW)", 1.0, 1000.0, 30.0, 1.0)

sb.subheader("Prices")
GRID_PRICE = sb.number_input("Grid price (KES/kWh)", 0.0, 500.0, 28.5, 0.5)
DISCOUNT = sb.number_input("Solar discount on grid price (%)", 0.0, 100.0, 20.0, 1.0)
SOLAR_PRICE = GRID_PRICE * (1 - DISCOUNT / 100)
sb.caption(f"Solar price: KES {SOLAR_PRICE:.2f}/kWh")

sb.subheader("Investment (placeholders: use real quotes)")
BASIS = sb.selectbox("CAPEX basis", ["Per kWp installed",
                                     "Per kWh of yearly PV output"])
CAPEX_RATE = sb.number_input(
    "CAPEX rate (KES)", 0.0, 1_000_000.0,
    90_000.0 if BASIS == "Per kWp installed" else 60.0, key=f"capex_{BASIS}")
OPEX_PCT = sb.number_input("OPEX (% of CAPEX per year)", 0.0, 50.0, 1.5, 0.1)
OPEX_FIXED = sb.number_input("Other yearly costs (KES)", 0.0, 1e8, 0.0, 1000.0)
YIELD = sb.number_input("Yearly average vs this forecast (%)", 0.0, 150.0, 85.0, 1.0)
LIFE = sb.number_input("Project life (years)", 1, 40, 20, 1)
TAX = sb.number_input("Tax on profit (%)", 0.0, 60.0, 30.0, 1.0)

sb.subheader("Hot water required per unit")
sb.caption("Hours 0-24. 'To' is not included.")
times = sb.data_editor(
    pd.DataFrame({"From": [6, 7, 8, 18, 19, 20],
                  "To": [7, 8, 9, 19, 20, 21],
                  "kW": [1.5, 2.5, 1.0, 1.0, 2.0, 1.5]}),
    num_rows="dynamic", hide_index=True,
    column_config={
        "From": st.column_config.NumberColumn(min_value=0, max_value=23, step=1),
        "To": st.column_config.NumberColumn(min_value=1, max_value=24, step=1),
        "kW": st.column_config.NumberColumn("Heat (kW)", min_value=0.0, step=0.1)})
USE_TEMP = sb.number_input("Water temperature at tap (°C)", 30.0, 65.0, 40.0, 1.0)
COLD_TEMP = sb.number_input("Cold water inlet (°C)", 5.0, 28.0, 20.0, 1.0)

# Litres = heat (kJ) / (4.186 kJ per litre per degC x temperature rise)
valid = times.dropna()
valid = valid[valid["To"] > valid["From"]].copy()
valid["Litres"] = (valid["kW"] * (valid["To"] - valid["From"]) * 3600
                   / (4.186 * (USE_TEMP - COLD_TEMP))).round(0)
total_litres = valid["Litres"].sum()
summary = valid.astype({"From": str, "To": str})
summary = pd.concat([summary, pd.DataFrame([{
    "From": "Total", "To": "", "kW": np.nan, "Litres": total_litres}])],
    ignore_index=True)
sb.dataframe(summary, hide_index=True,
             column_config={"kW": "Heat (kW)", "Litres": "Water (L)"})
sb.caption(f"Per flat: {total_litres:,.0f} L a day")

stagger = sb.checkbox("Stagger units by up to 1 hour", value=True)

base_draw = np.zeros(24)
for start, end, kw in times.dropna().itertuples(index=False):
    if end <= start:
        sb.warning(f"Ignored {int(start)} to {int(end)}: 'To' must be later.")
        continue
    base_draw[int(start):int(end)] += kw

# Each unit gets its own demand: same shape, shifted -1, 0 or +1 hour
shifts = [(i % 3) - 1 if stagger else 0 for i in range(N)]
draw = np.array([np.roll(base_draw, s) for s in shifts])
sb.caption(f"All {N} flats: {N * total_litres:,.0f} L a day")

COP = 2.4 + 0.07 * (T_amb - 15) if heater == "Heat pump" else np.ones(24)
P_pv = PV_KWP * I_solar / 1000 * PV_FACTOR
C = litres * C_W / 3.6e6   # kWh per degC, per tank

# --- Thermostats: each unit on its own, 30 days, keep the last ---
T = np.full(N, T_START)
for day in range(30):
    th_load = np.zeros((N, 24))
    for t in range(24):
        on = (T < 50).astype(float)
        th_load[:, t] = on * P
        loss = UA / 1000 * (T - T_amb[t])
        T = np.clip(T + (on * P * COP[t] - draw[:, t] - loss) / C, T_MIN, T_MAX)
th_grid = np.maximum(0, th_load.sum(axis=0) - P_pv)

# --- Joint optimisation of all tanks ---
# Per unit: u[24], dumped heat[24], temp[25]. Then shared grid[24].
B = 73
n = N * B + 24
A, b = np.zeros((N * 25, n)), np.zeros(N * 25)
G, h = np.zeros((48, n)), np.zeros(48)
bounds = []
for i in range(N):
    o, r = i * B, i * 25
    for t in range(24):
        A[r + t, o + 49 + t] = C
        A[r + t, o + 48 + t] = -C + UA / 1000
        A[r + t, o + t] = -P * COP[t]
        A[r + t, o + 24 + t] = 1
        b[r + t] = -draw[i, t] + UA / 1000 * T_amb[t]
        G[t, o + t] = P          # heaters - grid <= PV
        G[24 + t, o + t] = P     # heaters <= site limit
    A[r + 24, o + 48], b[r + 24] = 1, T_START
    bounds += ([(0, 1)] * 24 + [(0, None)] * 24
               + [(T_MIN, T_MAX)] * 24 + [(T_START, T_MAX)])
for t in range(24):
    G[t, N * B + t] = -1
    h[t], h[24 + t] = P_pv[t], LIMIT
bounds += [(0, None)] * 24

cost = np.zeros(n)
cost[N * B:] = 1
for i in range(N):
    cost[i * B:i * B + 24] = 1e-4
    cost[i * B + 24:i * B + 48] = 1e-6

res = linprog(cost, A_ub=G, b_ub=h, A_eq=A, b_eq=b, bounds=bounds)
if not res.success:
    st.error("No schedule meets this demand. Raise the load limit or heater "
             f"rating, or reduce demand. ({res.message})")
    st.stop()

X = res.x[:N * B].reshape(N, B)
load = X[:, :24] * P
temps = X[:, 48:72]
grid = res.x[N * B:]
total = load.sum(axis=0)

# Split each hour's solar between units in proportion to what they use
solar_frac = np.divide(total - grid, total, out=np.zeros(24), where=total > 1e-9)
unit_solar = load @ solar_frac

# --- Dashboard ---
st.title(f"{N} flats sharing carport solar")
st.caption(f"Forecast for {forecast_date}. Weather data by Open-Meteo.com")
c1, c2, c3 = st.columns(3)
c1.metric("Thermostats: grid", f"{th_grid.sum():.1f} kWh")
c2.metric("Optimised: grid", f"{grid.sum():.1f} kWh")
c3.metric("Predicted PV", f"{P_pv.sum():.1f} kWh")
c1.metric("Thermostats: peak load", f"{th_load.sum(axis=0).max():.1f} kW")
c2.metric("Optimised: peak load", f"{total.max():.1f} kW")

# --- PV utilisation: share of predicted PV used by the heaters ---
pv_total = P_pv.sum()
th_used = np.minimum(th_load.sum(axis=0), P_pv).sum()
opt_used = np.minimum(total, P_pv).sum()

def pct(used):
    return f"{100 * used / pv_total:.1f}%" if pv_total > 0 else "n/a"

st.subheader("PV utilisation")
u1, u2, u3 = st.columns(3)
u1.metric("Thermostats", pct(th_used))
u2.metric("Optimised", pct(opt_used))
u3.metric("Unused PV (optimised)", f"{pv_total - opt_used:.1f} kWh")

st.subheader("Irradiance, hot water demand and optimised load")
demand = draw.sum(axis=0)
data = pd.DataFrame({
    "Hour": np.arange(25),
    "Irradiance": np.append(I_solar, I_solar[-1]),
    "Hot water demand (heat)": np.append(demand, demand[-1]),
    "Optimised load (electric)": np.append(total, total[-1])})
names = ["Irradiance", "Hot water demand (heat)", "Optimised load (electric)"]
color = alt.Color("Series:N", title=None,
                  scale=alt.Scale(domain=names, range=["#1f77b4", "red", "green"]),
                  legend=alt.Legend(orient="bottom"))
x = alt.X("Hour:Q", scale=alt.Scale(domain=[0, 24]), title="Hour of day")
shown = st.multiselect("Curves to show", names, default=names)

def curves(series, axis_title):
    return (alt.Chart(data)
            .transform_fold(series, as_=["Series", "Value"])
            .mark_line(interpolate="step-after")
            .encode(x=x, color=color,
                    y=alt.Y("Value:Q", axis=alt.Axis(title=axis_title))))

layers = []
if names[0] in shown:
    layers.append(curves(names[:1], "Irradiance (W/m²)"))
power = [n for n in names[1:] if n in shown]
if power:
    layers.append(curves(power, "Power (kW)"))

if layers:
    st.altair_chart(alt.layer(*layers).resolve_scale(y="independent"))
else:
    st.info("Choose at least one curve to show the chart.")

index = pd.Index(hours, name="Hour")
st.subheader("Shared PV and total heater load (kWh per hour)")
st.line_chart(pd.DataFrame({"PV": P_pv, "Thermostats": th_load.sum(axis=0),
                            "Optimised": total}, index=index))

st.subheader("Energy per flat, optimised (kWh)")
st.dataframe(pd.DataFrame({
    "Flat": np.arange(1, N + 1),
    "Total": load.sum(axis=1).round(2),
    "From solar": unit_solar.round(2),
    "From grid": (load.sum(axis=1) - unit_solar).round(2)}), hide_index=True)

# --- Money ---
st.subheader("Bills, savings and solar revenue (KES)")
days = st.radio("Period", [1, 30], horizontal=True,
                format_func=lambda d: "Per day" if d == 1 else "30 days")
used = load.sum(axis=1)
grid_charge = (used - unit_solar) * GRID_PRICE * days
solar_charge = unit_solar * SOLAR_PRICE * days
no_solar = used * GRID_PRICE * days              # same schedule, all grid
th_no_solar = th_load.sum(axis=1) * GRID_PRICE * days  # thermostat, all grid
bill = grid_charge + solar_charge

m1, m2, m3 = st.columns(3)
m1.metric("Solar revenue, building", f"{solar_charge.sum():,.0f}")
m2.metric("Resident savings vs no solar", f"{(no_solar - bill).sum():,.0f}")
m3.metric("Savings vs thermostats, no solar", f"{(th_no_solar - bill).sum():,.0f}")

st.dataframe(pd.DataFrame({
    "Flat": np.arange(1, N + 1),
    "Bill without solar": no_solar.round(2),
    "Grid charge": grid_charge.round(2),
    "Solar charge (revenue)": solar_charge.round(2),
    "Total bill": bill.round(2),
    "Saving vs no solar": (no_solar - bill).round(2),
    "Saving vs thermostat": (th_no_solar - bill).round(2)}), hide_index=True)
st.caption("Revenue is before equipment, metering and maintenance costs. "
           "30 days assumes every day matches this forecast.")

# --- Investor information: hidden until the button is pressed ---
if "show_investor" not in st.session_state:
    st.session_state.show_investor = False

def toggle_investor():
    st.session_state.show_investor = not st.session_state.show_investor

st.button("Hide investor information" if st.session_state.show_investor
          else "Show investor information",
          on_click=toggle_investor, type="primary")

if st.session_state.show_investor:
    # --- Investor returns on the solar system ---
    year = 365 * YIELD / 100
    pv_year = P_pv.sum() * year
    capex = CAPEX_RATE * (PV_KWP if BASIS == "Per kWp installed" else pv_year)
    revenue = unit_solar.sum() * SOLAR_PRICE * year   # only solar actually used
    opex = capex * OPEX_PCT / 100 + OPEX_FIXED
    depreciation = capex / LIFE                       # straight line
    taxable = revenue - opex - depreciation
    tax = max(0.0, taxable) * TAX / 100
    net_profit = taxable - tax
    cash_flow = revenue - opex - tax

    st.subheader("Solar investment (yearly, KES)")
    r1, r2, r3 = st.columns(3)
    r1.metric("CAPEX", f"{capex:,.0f}")
    r2.metric("Gross revenue", f"{revenue:,.0f}")
    r3.metric("OPEX", f"{opex:,.0f}")
    r1.metric("Net profit", f"{net_profit:,.0f}")
    r2.metric("ROI per year", f"{100 * net_profit / capex:.1f}%" if capex else "n/a")
    r3.metric("Simple payback",
              f"{capex / cash_flow:.1f} years" if cash_flow > 0 else "Never")
    st.caption("Net profit is after OPEX, straight-line depreciation and tax. "
               "Payback uses yearly cash flow (depreciation added back). "
               "Excludes loan interest, panel ageing and price changes.")

    # --- Investor scorecard ---
    sold = unit_solar.sum() * year                    # solar kWh sold per year
    payback = f"{capex / cash_flow:.1f} years" if cash_flow > 0 else "Not reached"
    roi = f"{100 * net_profit / capex:.1f}%" if capex else "n/a"
    floor = f"KES {(opex + depreciation) / sold:.2f}" if sold else "n/a"
    blended = f"KES {bill.sum() / (used.sum() * days):.2f}" if used.sum() else "n/a"

    def tile(label, value, note=""):
        return ('<div style="background:#fff;border-radius:10px;padding:14px;color:#10231c">'
                f'<div style="font-size:12px;color:#5b6b64">{label}</div>'
                f'<div style="font-size:23px;font-weight:700">{value}</div>'
                f'<div style="font-size:11px;color:#5b6b64">{note}</div></div>')

    def row(title, tiles):
        return (f'<div style="margin:16px 0 8px;font-weight:700;color:#f5b700">{title}</div>'
                '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px">'
                + "".join(tiles) + "</div>")

    card = (
        '<div style="background:#0f3d2e;color:#fff;border-radius:16px;padding:24px;'
        'font-family:sans-serif;-webkit-print-color-adjust:exact;print-color-adjust:exact">'
        '<div style="font-size:26px;font-weight:800">ARENA SMART WATER HEATER SYSTEM</div>'
        f'<div style="opacity:.8">Investor scorecard · {N} flats · {heater.lower()} · shared carport solar</div>'
        + row("Investment", [
            tile("Solar size", f"{PV_KWP:,.1f} kWp", f"{pv_year:,.0f} kWh a year"),
            tile("CAPEX", f"KES {capex:,.0f}"),
            tile("OPEX", f"KES {opex:,.0f}", "per year")])
        + row("Returns (per year)", [
            tile("Gross revenue", f"KES {revenue:,.0f}", f"{sold:,.0f} kWh sold"),
            tile("Net profit", f"KES {net_profit:,.0f}", "after depreciation and tax"),
            tile("ROI", roi, "net profit / CAPEX"),
            tile("Break-even point", payback, "simple payback")])
        + row("Customer offer", [
            tile("Solar cost to user", f"KES {SOLAR_PRICE:.2f}/kWh"),
            tile("Discount on grid", f"{DISCOUNT:.0f}%", f"grid KES {GRID_PRICE:.2f}/kWh"),
            tile("Average cost to user", blended, "solar and grid combined, per kWh"),
            tile("Break-even solar price", floor, "covers OPEX and depreciation")])
        + '<div style="font-size:11px;opacity:.75;margin-top:16px">'
        f'Model estimate, not measured performance. Based on the forecast for {forecast_date}, '
        f'scaled to {YIELD:.0f}% across a year, over a {LIFE:.0f}-year life with {TAX:.0f}% tax. '
        'Excludes financing costs, panel ageing and price changes.</div></div>')

    st.subheader("Investor scorecard")
    st.markdown(card, unsafe_allow_html=True)
    page = ('<!doctype html><html><head><meta charset="utf-8">'
            '<title>ARENA Smart Water Heater System</title></head><body>'
            + card + "</body></html>")
    st.download_button("Download scorecard", page, "arena_scorecard.html", "text/html")
    st.download_button("Download scorecard (PNG)", card_png(card),
                       "arena_scorecard.png", "image/png")

    # --- Phased rollout: scales the modelled block's per-flat results ---
    st.header("Rollout plan")
    plan = st.data_editor(
        pd.DataFrame({"Phase": [1, 2, 3, 4, 5],
                      "Flats added": [20, 100, 200, 300, 382],
                      "Build year": [0, 1, 2, 3, 4]}),
        hide_index=True, disabled=["Phase"], key="plan")
    saving_pct = st.number_input("CAPEX reduction per later phase (%)", 0.0, 20.0, 0.0, 1.0)
    plan = plan.fillna(0)
    total_units = int(plan["Flats added"].sum())
    if total_units != 1002:
        st.warning(f"The phases add up to {total_units:,} flats, not 1,002.")

    years = np.arange(int(plan["Build year"].max()) + int(LIFE) + 1)
    units_on = np.zeros(len(years))
    flow = np.zeros(len(years))
    phase_capex = []
    for k, p in enumerate(plan.itertuples(index=False)):
        flats, start = p[1], int(p[2])
        cost_k = capex / N * flats * (1 - saving_pct / 100) ** k
        rev_k, opex_k = revenue / N * flats, opex / N * flats
        tax_k = max(0.0, rev_k - opex_k - cost_k / LIFE) * TAX / 100
        live = slice(start + 1, start + 1 + int(LIFE))   # earns from next year
        flow[start] -= cost_k
        flow[live] += rev_k - opex_k - tax_k
        units_on[live] += flats
        phase_capex.append(cost_k)

    cum = flow.cumsum()
    funding = -min(0.0, cum.min())
    recovered = [int(y) for y in years[1:] if cum[y] >= 0 and cum[y - 1] < 0]
    even = f"Year {recovered[-1]}" if recovered and cum[-1] >= 0 else "Not reached"

    # IRR by bisection
    def npv(rate):
        return (flow / (1 + rate) ** years).sum()

    lo, hi = -0.99, 2.0
    for _ in range(100):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if npv(mid) > 0 else (lo, mid)
    irr = f"{100 * mid:.1f}%" if -0.98 < mid < 1.99 else "n/a"

    phases = plan.assign(**{
        "Total flats": plan["Flats added"].cumsum(),
        "Solar kWp added": (PV_KWP / N * plan["Flats added"]).round(0),
        "CAPEX (KES)": np.round(phase_capex)})
    st.dataframe(phases, hide_index=True)

    yr = pd.Index(years, name="Year")
    st.subheader("Flats in operation")
    st.bar_chart(pd.DataFrame({"Flats": units_on}, index=yr))
    st.subheader("Cumulative investor cash flow (KES million)")
    st.line_chart(pd.DataFrame({"Cumulative cash": cum / 1e6}, index=yr))

    programme = (
        '<div style="background:#0f3d2e;color:#fff;border-radius:16px;padding:24px;'
        'font-family:sans-serif;-webkit-print-color-adjust:exact;print-color-adjust:exact">'
        '<div style="font-size:26px;font-weight:800">ARENA SMART WATER HEATER SYSTEM</div>'
        f'<div style="opacity:.8">Rollout scorecard · {total_units:,} flats in 5 phases</div>'
        + row("Scale and funding", [
            tile("Solar size", f"{PV_KWP / N * total_units / 1000:,.2f} MWp"),
            tile("Total CAPEX", f"KES {sum(phase_capex) / 1e6:,.1f} M"),
            tile("Peak funding need", f"KES {funding / 1e6:,.1f} M", "after reinvesting cash")])
        + row("At full scale", [
            tile("Gross revenue", f"KES {revenue / N * total_units / 1e6:,.1f} M", "per year"),
            tile("OPEX", f"KES {opex / N * total_units / 1e6:,.1f} M", "per year"),
            tile("Net profit", f"KES {net_profit / N * total_units / 1e6:,.1f} M", "per year")])
        + row("Investor returns", [
            tile("ROI", roi, "yearly, per block"),
            tile("Project IRR", irr),
            tile("Break-even", even, "cumulative cash turns positive")])
        + row("Customer offer", [
            tile("Solar cost to user", f"KES {SOLAR_PRICE:.2f}/kWh"),
            tile("Discount on grid", f"{DISCOUNT:.0f}%")])
        + '<div style="font-size:11px;opacity:.75;margin-top:16px">Model estimate. Scales a '
        f'{N}-flat block linearly from one day of forecast. Excludes financing costs, '
        'panel ageing, price changes and site differences.</div></div>')

    st.subheader("Rollout scorecard")
    st.markdown(programme, unsafe_allow_html=True)
    st.download_button(
        "Download rollout scorecard",
        '<!doctype html><meta charset="utf-8"><title>ARENA rollout</title>' + programme,
        "arena_rollout.html", "text/html")
    st.download_button("Download rollout scorecard (PNG)", card_png(programme),
                       "arena_rollout.png", "image/png")

flat = int(st.number_input("Show flat", 1, N, 1))
st.subheader(f"Flat {flat}: tank temperature (°C)")
st.line_chart(pd.DataFrame({"Temperature": temps[flat - 1]}, index=index))
st.subheader(f"Flat {flat}: heater load (kWh per hour)")
st.bar_chart(pd.DataFrame({"Load": load[flat - 1]}, index=index))