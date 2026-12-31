import html
import io
import re
import textwrap

import altair as alt
import numpy as np
import pandas as pd
import requests
import streamlit as st

import keep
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


# --- Landing page ---
st.set_page_config(page_title="ARENA", layout="wide")
keep.begin()
import contracts
contracts.access_gate()

def open_portal(segment, portal):
    st.session_state.segment = segment
    st.session_state.portal = portal

def go_home():
    del st.session_state["segment"]

if "segment" not in st.session_state:
    st.markdown("""
<style>
@keyframes rise {from {opacity:0; transform:translateY(18px)} to {opacity:1; transform:none}}
.hero {background:linear-gradient(135deg,#0f3d2e,#1c6b4a); border-radius:20px;
       padding:48px 24px; text-align:center; color:#fff; animation:rise .9s ease-out;
       margin-bottom:20px}
.hero .top {letter-spacing:3px; font-size:14px; color:#f5b700; font-weight:700}
.hero .name {font-size:clamp(28px,4.5vw,48px); font-weight:800; line-height:1.2; margin:12px 0}
.hero .sub {font-size:17px; opacity:.85}
.stButton button {border:2px solid #1c6b4a; border-radius:10px; font-weight:700}
.stButton button:hover {background:#f5b700; border-color:#f5b700; color:#10231c}
</style>
<div class="hero">
<div class="top">☀ AFRICA RENEWABLES INVESTMENT</div>
<div class="name">Welcome to ARENA<br>Techno-Economic Simulator</div>
<div class="sub">Size the solar. Test the numbers. See the returns.</div>
</div>
""", unsafe_allow_html=True)
    st.subheader("Choose what you would like to see")
    for column, segment, about in zip(
            st.columns(2), ["Gated apartments", "Gated estates"],
            ["Blocks of flats sharing solar for water heating.",
             "Standalone houses: water heating, home backup or both."]):
        with column.container(border=True):
            st.header(("🏢 " if "apartments" in segment else "🏡 ") + segment)
            st.write(about)
            for portal in ["Engineer", "Investor", "Contracts"]:
                st.button(f"{portal} portal", key=f"{segment}_{portal}",
                          on_click=open_portal, args=(segment, portal),
                          use_container_width=True)
    st.stop()

SEGMENT = st.session_state.segment
st.sidebar.button("← Home", on_click=go_home)
PORTAL = st.sidebar.radio("Portal", ["Engineer", "Investor", "Contracts"], key="portal")
import guide
guide.render(SEGMENT, PORTAL)
if PORTAL == "Contracts":
    import contracts
    contracts.render(SEGMENT)
    st.stop()
# Both portals are calculated; the one not chosen is hidden, so inputs are kept
hidden = "investor" if PORTAL == "Engineer" else "engineer"
st.markdown(f"<style>.st-key-{hidden}_box {{display:none}}</style>",
            unsafe_allow_html=True)

try:
    fc = get_forecast(LAT, LON, TILT, AZIMUTH)
except requests.RequestException as e:
    st.error(f"Could not get the forecast: {e}")
    st.stop()

# A locked forecast keeps the figures unchanged until you unlock it
if keep.w(st.sidebar.checkbox, "Lock forecast", value=False):
    fc = keep.get("forecast") or fc
    keep.put("forecast", fc)
st.sidebar.caption("Your entries are saved automatically.")
if keep.FILE.exists():
    st.sidebar.download_button("Back up my settings", keep.FILE.read_bytes(),
                               "arena_settings.json", "application/json")

# Tomorrow. Irradiance is the preceding-hour mean, so read one row later.
T_amb = np.array(fc["temperature_2m"][24:48], dtype=float)
I_solar = np.array(fc["global_tilted_irradiance"][25:49], dtype=float)
forecast_date = fc["time"][24][:10]

if SEGMENT == "Gated estates":
    import estates
    estates.render(I_solar, forecast_date, card_png)
    st.stop()

# --- Sidebar ---
sb = st.sidebar
N = int(keep.w(sb.number_input, "Apartment units", 1, 100, 20, 1))
litres = keep.w(sb.number_input, "Tank per unit (litres)", 50, 1000, 200, 10)
UA = keep.w(sb.number_input, "Heat loss per tank (W/K)", 0.0, 20.0, 2.5, 0.1)
heater = keep.w(sb.selectbox, "Heater type", ["Heat pump", "Electric element"])
P = keep.w(sb.number_input, "Heater rating per unit (kW)", 0.5, 10.0,
                    1.2 if heater == "Heat pump" else 3.0, 0.1,
                    key=f"rating_{heater}")
PV_KWP = keep.w(sb.number_input, "Shared carport PV (kWp)", 0.0, 500.0, 20.0, 0.5)
LIMIT = keep.w(sb.number_input, "Max combined heater load (kW)", 1.0, 1000.0, 30.0, 1.0)

sb.subheader("Prices")
GRID_PRICE = keep.w(sb.number_input, "Grid price (KES/kWh)", 0.0, 500.0, 28.5, 0.5)
DISCOUNT = keep.w(sb.number_input, "Solar discount on grid price (%)", 0.0, 100.0, 20.0, 1.0)
SOLAR_PRICE = GRID_PRICE * (1 - DISCOUNT / 100)
sb.caption(f"Solar price: KES {SOLAR_PRICE:.2f}/kWh")

sb.subheader("Investment (placeholders: use real quotes)")
BASIS = keep.w(sb.selectbox, "CAPEX basis", ["Per kWp installed",
                                     "Per kWh of yearly PV output"])
CAPEX_RATE = keep.w(sb.number_input, 
    "CAPEX rate (KES)", 0.0, 1_000_000.0,
    90_000.0 if BASIS == "Per kWp installed" else 60.0, key=f"capex_{BASIS}")
with sb.expander("OPEX: yearly costs and what they cover (KES)"):
    st.caption("For the modelled block. Placeholder amounts: edit, add or delete rows.")
    opex_items = keep.w(st.data_editor, 
        pd.DataFrame({
            "Cost": ["Panel cleaning materials", "Spare parts: connectors, cables, breakers",
                     "Inverter service and replacement reserve",
                                          "Monitoring, data and software",
                     "Metering and payment fees", "Insurance and security"],
            "KES per year": [6000, 4000, 8000, 3000, 3000, 6000]}),
        num_rows="dynamic", hide_index=True, key="opex_items")
    st.caption(f"Total OPEX: KES {opex_items['KES per year'].sum():,.0f} a year")

with sb.expander("Team and office (whole company)"):
    st.caption("Placeholder monthly pay. Applies to the rollout, not one block.")
    team = keep.w(st.data_editor, 
        pd.DataFrame({
            "Role": ["Field technicians", "Accountant (invoices, billing)",
                     "Office rent and running costs", "General manager"],
            "Number": [2, 1, 1, 1],
            "KES per month each": [60000, 80000, 50000, 250000],
            "From phase": [1, 1, 1, 2]}),
        num_rows="dynamic", hide_index=True, key="team")
    ON_COSTS = keep.w(st.number_input, "Employer costs on top (%)", 0.0, 60.0, 10.0, 1.0)

with sb.expander("Working capital"):
    WC_BASIS = keep.w(st.selectbox, "Set working capital as",
                            ["Fixed amount (KES)", "Months of OPEX", "% of CAPEX"])
    WC_VALUE = keep.w(st.number_input, 
        "Amount", 0.0, 1e9,
        {"Fixed amount (KES)": 50000.0, "Months of OPEX": 6.0,
         "% of CAPEX": 5.0}[WC_BASIS], key=f"wc_{WC_BASIS}")
    st.caption("Cash held for spares, urgent repairs and late payments. "
               "Returned at the end of the project.")
YIELD = keep.w(sb.number_input, "Yearly average vs this forecast (%)", 0.0, 150.0, 85.0, 1.0)
LIFE = keep.w(sb.number_input, "Project life (years)", 1, 40, 20, 1)
TAX = keep.w(sb.number_input, "Tax on profit (%)", 0.0, 60.0, 30.0, 1.0)

sb.subheader("Hot water required per unit")
sb.caption("Hours 0-24. 'To' is not included.")
times = keep.w(sb.data_editor, 
    pd.DataFrame({"From": [6, 7, 8, 18, 19, 20],
                  "To": [7, 8, 9, 19, 20, 21],
                  "kW": [1.5, 2.5, 1.0, 1.0, 2.0, 1.5]}),
    num_rows="dynamic", hide_index=True, key="times",
    column_config={
        "From": st.column_config.NumberColumn(min_value=0, max_value=23, step=1),
        "To": st.column_config.NumberColumn(min_value=1, max_value=24, step=1),
        "kW": st.column_config.NumberColumn("Heat (kW)", min_value=0.0, step=0.1)})
USE_TEMP = keep.w(sb.number_input, "Water temperature at tap (°C)", 30.0, 65.0, 40.0, 1.0)
COLD_TEMP = keep.w(sb.number_input, "Cold water inlet (°C)", 5.0, 28.0, 20.0, 1.0)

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

stagger = keep.w(sb.checkbox, "Stagger units by up to 1 hour", value=True)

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
st.title(f"ARENA {PORTAL.lower()} portal: {N} flats sharing carport solar")
st.caption(f"Forecast for {forecast_date}. Weather data by Open-Meteo.com")
engineer = st.container(key="engineer_box")
investor = st.container(key="investor_box")

with engineer:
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
    shown = keep.w(st.multiselect, "Curves to show", names, default=names)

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

with investor:
    # --- Money ---
    days = 1
    used = load.sum(axis=1)
    grid_charge = (used - unit_solar) * GRID_PRICE * days
    solar_charge = unit_solar * SOLAR_PRICE * days
    no_solar = used * GRID_PRICE * days              # same schedule, all grid
    th_no_solar = th_load.sum(axis=1) * GRID_PRICE * days  # thermostat, all grid
    bill = grid_charge + solar_charge


    # --- Investor returns on the solar system ---
    year = 365 * YIELD / 100
    pv_year = P_pv.sum() * year
    capex = CAPEX_RATE * (PV_KWP if BASIS == "Per kWp installed" else pv_year)
    revenue = unit_solar.sum() * SOLAR_PRICE * year   # only solar actually used
    opex = float(opex_items["KES per year"].sum())

    # --- Optional Tier 2 and 3 income: uses only PV the water heaters leave over ---
    st.subheader("Other loads on spare solar (one block)")
    t1, t2 = st.columns(2)
    use_t2 = keep.w(t1.checkbox, "Include Tier 2: pumps", value=False)
    use_t3 = keep.w(t2.checkbox, "Include Tier 3: laundry, EV and others", value=False)
    DISC_23 = keep.w(st.number_input, "Discount on grid price for Tier 2 and 3 (%)",
                     0.0, 100.0, 30.0, 1.0)
    PRICE_23 = GRID_PRICE * (1 - DISC_23 / 100)
    spare = np.maximum(0, P_pv - total)              # kWh in each hour
    tier_kwh = {"Tier 2": 0.0, "Tier 3": 0.0}
    for on, tier, col, label, kw0, hrs0, capex0, opex0 in (
            (use_t2, "Tier 2", t1, "Pump", 2.2, 4.0, 40000, 3000),
            (use_t3, "Tier 3", t2, "Other load", 3.7, 3.0, 150000, 10000)):
        if not on:
            continue
        kw = keep.w(col.number_input, f"{label} power (kW)", 0.0, 200.0, kw0, 0.1)
        hrs = keep.w(col.number_input, f"{label} running hours a day", 0.0, 24.0, hrs0, 0.5)
        add_capex = keep.w(col.number_input, f"{tier} extra CAPEX (KES)",
                           0, 100_000_000, capex0, 5000)
        add_opex = keep.w(col.number_input, f"{tier} extra OPEX a year (KES)",
                          0, 10_000_000, opex0, 500)
        take = np.minimum(spare, kw)
        if take.sum() > kw * hrs > -1:               # no more than the load needs
            take = take * (kw * hrs / take.sum())
        spare = spare - take
        tier_kwh[tier] = take.sum()
        capex += add_capex
        opex += add_opex
    heater_revenue = revenue
    tier_revenue = {k: v * PRICE_23 * year for k, v in tier_kwh.items()}
    revenue += sum(tier_revenue.values())
    extra_sold = sum(tier_kwh.values()) * year
    st.dataframe(pd.DataFrame({
        "Income stream": ["Water heaters", "Tier 2: pumps", "Tier 3: other loads"],
        "Solar kWh a day": [round(unit_solar.sum(), 1), round(tier_kwh["Tier 2"], 1),
                            round(tier_kwh["Tier 3"], 1)],
        "Discount (%)": [DISCOUNT, DISC_23, DISC_23],
        "Revenue a year (KES)": [round(heater_revenue), round(tier_revenue["Tier 2"]),
                                 round(tier_revenue["Tier 3"])]}), hide_index=True)
    st.caption(f"Spare solar still unused: {spare.sum():.1f} kWh a day.")

    if WC_BASIS == "Months of OPEX":
        working_capital = opex * WC_VALUE / 12
    elif WC_BASIS == "% of CAPEX":
        working_capital = capex * WC_VALUE / 100
    else:
        working_capital = WC_VALUE
    invested = capex + working_capital
    depreciation = capex / LIFE                       # straight line
    taxable = revenue - opex - depreciation
    tax = max(0.0, taxable) * TAX / 100
    net_profit = taxable - tax
    cash_flow = revenue - opex - tax

    # Phase 1 also carries the team and office that start in phase 1
    p1_team = sum(n_ * pay * 12 for _, n_, pay, ph in
                  team.dropna().itertuples(index=False) if ph <= 1) * (1 + ON_COSTS / 100)
    p1_opex = opex + p1_team
    p1_taxable = revenue - p1_opex - depreciation
    p1_net = p1_taxable - max(0.0, p1_taxable) * TAX / 100
    p1_cash = p1_net + depreciation

    st.subheader("Solar investment (yearly, KES)")
    r1, r2, r3 = st.columns(3)
    r1.metric("CAPEX", f"{capex:,.0f}")
    r2.metric("Gross revenue", f"{revenue:,.0f}")
    r3.metric("OPEX incl. team", f"{p1_opex:,.0f}")
    r1.metric("Working capital", f"{working_capital:,.0f}")
    r2.metric("Total investment", f"{invested:,.0f}")
    st.write("Equipment OPEX (team and office are in the sidebar)")
    st.dataframe(opex_items, hide_index=True)
    r1.metric("Net profit", f"{p1_net:,.0f}")
    r2.metric("ROI per year", f"{100 * p1_net / invested:.1f}%" if invested else "n/a")
    r3.metric("Simple payback",
              f"{invested / p1_cash:.1f} years" if p1_cash > 0 else "Never")
    st.caption("Net profit is after OPEX, straight-line depreciation and tax. "
               "Payback uses yearly cash flow (depreciation added back). "
               "Excludes loan interest, panel ageing and price changes.")

    # --- Investor scorecard ---
    sold = unit_solar.sum() * year + extra_sold                    # solar kWh sold per year
    payback = f"{invested / p1_cash:.1f} years" if p1_cash > 0 else "Not reached"
    roi = f"{100 * p1_net / invested:.1f}%" if invested else "n/a"
    floor = f"KES {(p1_opex + depreciation) / sold:.2f}" if sold else "n/a"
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
        f'<div style="opacity:.8">Investor scorecard · {N} flats · {heater.lower()} · shared carport solar · phase 1, including team and office</div>'
        + row("Investment", [
            tile("Solar size", f"{PV_KWP:,.1f} kWp", f"{pv_year:,.0f} kWh a year"),
            tile("CAPEX", f"KES {capex:,.0f}"),
            tile("Working capital", f"KES {working_capital:,.0f}", "returned at project end"),
            tile("OPEX", f"KES {p1_opex:,.0f}", f"per year, incl. team KES {p1_team:,.0f}")])
        + row("Returns (per year)", [
            tile("Gross revenue", f"KES {revenue:,.0f}", f"{sold:,.0f} kWh sold"),
            tile("Net profit", f"KES {p1_net:,.0f}", "after depreciation and tax"),
            tile("ROI", roi, "net profit / total investment"),
            tile("Break-even point", payback, "simple payback")])
        + row("Customer offer", [
            tile("Solar cost to user", f"KES {SOLAR_PRICE:.2f}/kWh"),
            tile("Discount on grid", f"{DISCOUNT:.0f}%", f"grid KES {GRID_PRICE:.2f}/kWh"),
            *([tile("Pumps and other loads", f"{DISC_23:.0f}% off",
                    f"KES {PRICE_23:.2f}/kWh")] if use_t2 or use_t3 else []),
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
    plan = keep.w(st.data_editor, 
        pd.DataFrame({"Phase": [1, 2, 3, 4, 5],
                      "Flats added": [20, 100, 200, 300, 382],
                      "Build year": [0, 1, 2, 3, 4]}),
        hide_index=True, disabled=["Phase"], key="plan")
    saving_pct = keep.w(st.number_input, "CAPEX reduction per later phase (%)", 0.0, 20.0, 0.0, 1.0)
    plan = plan.fillna(0)
    total_units = int(plan["Flats added"].sum())
    if total_units != 1002:
        st.warning(f"The phases add up to {total_units:,} flats, not 1,002.")

    years = np.arange(int(plan["Build year"].max()) + int(LIFE) + 1)
    units_on = np.zeros(len(years))
    flow = np.zeros(len(years))
    profit_base = np.zeros(len(years))          # for tax, company level
    phase_capex = []
    for k, p in enumerate(plan.itertuples(index=False)):
        flats, start = p[1], int(p[2])
        cost_k = capex / N * flats * (1 - saving_pct / 100) ** k
        rev_k, opex_k = revenue / N * flats, opex / N * flats
        live = slice(start + 1, start + 1 + int(LIFE))   # earns from next year
        wc_k = working_capital / N * flats
        flow[start] -= cost_k + wc_k
        flow[start + int(LIFE)] += wc_k              # returned at the end
        flow[live] += rev_k - opex_k
        profit_base[live] += rev_k - opex_k - cost_k / LIFE
        units_on[live] += flats
        phase_capex.append(cost_k)

    base_flow, base_profit = flow.copy(), profit_base.copy()  # before team

    # Team and office: paid from the year their start phase is built
    overhead = np.zeros(len(years))
    for role, number, pay, phase in team.dropna().itertuples(index=False):
        idx = min(max(int(phase), 1), len(plan)) - 1
        start = int(plan["Build year"].iloc[idx])
        overhead[start:] += number * pay * 12 * (1 + ON_COSTS / 100)
    flow -= overhead
    profit_base -= overhead
    flow -= np.maximum(0, profit_base) * TAX / 100

    # A full-scale year: every block and every role in place
    team_full = overhead.max()
    opex_full = opex / N * total_units + team_full
    taxable_full = ((revenue - opex) / N * total_units - team_full
                    - sum(phase_capex) / LIFE)
    profit_full = taxable_full - max(0.0, taxable_full) * TAX / 100
    invested_full = sum(phase_capex) + working_capital / N * total_units
    roi_full = f"{100 * profit_full / invested_full:.1f}%" if invested_full else "n/a"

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
    st.write("Team and office")
    st.dataframe(team, hide_index=True)

    programme = (
        '<div style="background:#0f3d2e;color:#fff;border-radius:16px;padding:24px;'
        'font-family:sans-serif;-webkit-print-color-adjust:exact;print-color-adjust:exact">'
        '<div style="font-size:26px;font-weight:800">ARENA SMART WATER HEATER SYSTEM</div>'
        f'<div style="opacity:.8">Rollout scorecard · {total_units:,} flats in 5 phases</div>'
        + row("Scale and funding", [
            tile("Solar size", f"{PV_KWP / N * total_units / 1000:,.2f} MWp"),
            tile("Total CAPEX", f"KES {sum(phase_capex) / 1e6:,.1f} M"),
            tile("Working capital", f"KES {working_capital / N * total_units / 1e6:,.1f} M"),
            tile("Peak funding need", f"KES {funding / 1e6:,.1f} M", "after reinvesting cash")])
        + row("At full scale", [
            tile("Gross revenue", f"KES {revenue / N * total_units / 1e6:,.1f} M", "per year"),
            tile("OPEX", f"KES {opex_full / 1e6:,.1f} M", "per year, incl. team and office"),
            tile("Team and office", f"KES {team_full / 1e6:,.1f} M", "per year, within OPEX"),
            tile("Net profit", f"KES {profit_full / 1e6:,.1f} M", "per year, after tax")])
        + row("Investor returns", [
            tile("ROI", roi_full, "yearly, at full scale"),
            tile("Project IRR", irr),
            tile("Break-even", even, "cumulative cash turns positive")])
        + row("Customer offer", [
            tile("Solar cost to user", f"KES {SOLAR_PRICE:.2f}/kWh"),
            tile("Discount on grid", f"{DISCOUNT:.0f}%"),
            *([tile("Pumps and other loads", f"{DISC_23:.0f}% off")]
              if use_t2 or use_t3 else [])])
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

with engineer:
    flat = int(keep.w(st.number_input, "Show flat", 1, N, 1))


    # --- Heat loss and tank temperature: mixed vs stratified ---
    def simulate_tank(layers, heat_kwh, demand_kw, t_amb):
        """1-minute simulation. Layer 0 is the bottom; 1 layer = fully mixed."""
        cap = C / layers                            # kWh per degC, per layer
        T = np.full(layers, T_START)
        rows, loss_kwh, short_min = [], 0.0, 0
        for m in range(24 * 60):
            hr = m // 60
            # Hot water: cold enters the bottom, hot leaves the top
            tap = demand_kw[hr] / 60 * 3600 / (4.186 * (USE_TEMP - COLD_TEMP))  # litres
            if tap > 0:
                if T[-1] < USE_TEMP - 0.05:
                    short_min += 1
                share = min(1.0, (USE_TEMP - COLD_TEMP) / max(T[-1] - COLD_TEMP, 0.1))
                below = np.r_[COLD_TEMP, T[:-1]]
                T = T + tap * share / (litres / layers) * (below - T)
            T[0] += heat_kwh[hr] / 60 / cap         # heater at the bottom
            loss = UA / layers / 1000 * (T - t_amb[hr]) / 60
            T -= loss / cap
            loss_kwh += loss.sum()
            # Buoyancy: warmer water below cooler water rises and mixes
            blocks = []                             # [mean temperature, layers]
            for value in T:
                blocks.append([value, 1])
                while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
                    v2, n2 = blocks.pop()
                    v1, n1 = blocks.pop()
                    blocks.append([(v1 * n1 + v2 * n2) / (n1 + n2), n1 + n2])
            T = np.minimum(np.concatenate([np.full(k, v) for v, k in blocks]), T_MAX)
            if m % 5 == 0:
                rows.append((m / 60, T[-1], T[0], loss.sum() * 60 * 1000))
        out = pd.DataFrame(rows, columns=["Hour", "top", "bottom", "loss_w"])
        return out, loss_kwh, short_min


    st.header(f"Flat {flat}: heat loss and water temperature")
    heat_in = load[flat - 1] * COP              # optimised heater schedule
    mixed, mixed_loss, mixed_short = simulate_tank(1, heat_in, draw[flat - 1], T_amb)
    strat, strat_loss, strat_short = simulate_tank(20, heat_in, draw[flat - 1], T_amb)

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Heat lost, mixed", f"{mixed_loss:.2f} kWh")
    k2.metric("Heat lost, stratified", f"{strat_loss:.2f} kWh")
    k3.metric("Too cold, mixed", f"{mixed_short} min")
    k4.metric("Too cold, stratified", f"{strat_short} min")

    temp_lines = pd.DataFrame({
        "Hour": mixed["Hour"],
        "Mixed tank (°C)": mixed["top"],
        "Stratified top (°C)": strat["top"],
        "Stratified bottom (°C)": strat["bottom"],
        "Shower baseline (°C)": USE_TEMP}).melt("Hour", var_name="Series", value_name="Value")
    loss_lines = pd.DataFrame({
        "Hour": mixed["Hour"],
        "Heat loss, mixed (W)": mixed["loss_w"],
        "Heat loss, stratified (W)": strat["loss_w"]}).melt(
            "Hour", var_name="Series", value_name="Value")

    series = ["Mixed tank (°C)", "Stratified top (°C)", "Stratified bottom (°C)",
              "Shower baseline (°C)", "Heat loss, mixed (W)", "Heat loss, stratified (W)"]
    colors = ["#1f77b4", "#d62728", "#17becf", "#2ca02c", "#9467bd", "#ff7f0e"]
    picked = keep.w(st.multiselect, "Lines to show", series, default=series)
    shade = alt.Color("Series:N", title=None,
                      scale=alt.Scale(domain=series, range=colors),
                      legend=alt.Legend(orient="bottom", columns=2, labelLimit=250))
    hour_x = alt.X("Hour:Q", scale=alt.Scale(domain=[0, 24]), title="Hour of day")

    # Grey bands mark when hot water is being used
    use = pd.DataFrame({"start": hours[draw[flat - 1] > 0]})
    use["end"] = use["start"] + 1
    bands = alt.Chart(use).mark_rect(color="gray", opacity=0.15).encode(
        x=alt.X("start:Q", scale=alt.Scale(domain=[0, 24]), title="Hour of day"),
        x2="end:Q")

    axes = []
    for frame, title in ((temp_lines, "Temperature (°C)"), (loss_lines, "Heat loss (W)")):
        part = frame[frame["Series"].isin(picked)]
        if len(part):
            axes.append(alt.Chart(part).mark_line().encode(
                x=hour_x, color=shade,
                y=alt.Y("Value:Q", scale=alt.Scale(zero=False), title=title)))
    if axes:
        axes[0] = alt.layer(bands, axes[0])
        st.altair_chart(alt.layer(*axes).resolve_scale(y="independent"))
    st.caption("Grey bands: hot water in use. Both tanks get the same heat, from the "
               "optimised schedule. Simplified model, not validated against a real tank.")


    # --- ARENA 3-tier dispatch (virtual storage) ---
    from arena_dispatch import DT_MIN, STEPS, dispatch

    st.header("ARENA 3-tier dispatch")
    st.caption("Rule-based, reacts to available PV every 5 minutes. Uses electric "
               "element water heaters, whatever heater type is chosen above.")
    with st.expander("Dispatch settings"):
        a1, a2, a3 = st.columns(3)
        breaker = keep.w(a1.number_input, "Breaker safety limit (kW)", 1.0, 1000.0, 30.0, 1.0)
        relay_kw = keep.w(a1.number_input, "Heater element per flat (kW)", 0.5, 6.0, 1.5, 0.1)
        hygiene = keep.w(a1.checkbox, "Anti-legionella cycle today (60 °C)")
        pump_kw = keep.w(a2.number_input, "Pump power (kW)", 0.1, 50.0, 2.2, 0.1)
        pump_flow = keep.w(a2.number_input, "Pump flow (m³/h)", 0.5, 100.0, 8.0, 0.5)
        tank_m3 = keep.w(a2.number_input, "Overhead tank (m³)", 1.0, 1000.0, 20.0, 1.0)
        demand_m3 = keep.w(a3.number_input, "Estate water use (m³/day)", 0.0, 1000.0, 0.5 * N, 0.5)
        clouds = keep.w(a3.checkbox, "Add passing clouds")
        st.write("Tier 3 loads, in priority order")
        jobs = keep.w(st.data_editor, pd.DataFrame(
            {"name": ["Washing machines", "EV charger"], "kW": [2.0, 3.7],
             "run_min": [45, 30], "cool_min": [15, 15], "kWh": [6.0, 15.0]}),
            num_rows="dynamic", hide_index=True, key="tier3").dropna()

    mins = np.arange(STEPS) * DT_MIN / 60
    pv5 = np.interp(mins, hours + 0.5, P_pv)
    if clouds:
        rng = np.random.default_rng(1)
        dim = np.repeat(rng.random(STEPS // 2) < 0.35, 2)   # 10-minute clouds
        pv5 = np.where(dim & (mins >= 9) & (mins < 16), 0.3 * pv5, pv5)

    settings = dict(breaker_kw=breaker, heater_kw=relay_kw, litres=litres, ua=UA,
                    hygiene=hygiene, pump_kw=pump_kw, pump_m3h=pump_flow,
                    tank_m3=tank_m3, demand_m3=demand_m3)
    full = dispatch(pv5, draw, T_amb, tier3=jobs.to_dict("records"), **settings)
    pv_kwh = pv5.sum() * DT_MIN / 60

    def kwh(key):
        return full[key].sum() * DT_MIN / 60

    d1, d2, d3, d4 = st.columns(4)
    d1.metric("PV utilisation",
              f"{100 * (1 - kwh('unused') / pv_kwh):.1f}%" if pv_kwh else "n/a")
    d2.metric("Unused PV", f"{kwh('unused'):.1f} kWh")
    d3.metric("Grid import", f"{kwh('grid'):.1f} kWh")
    d4.metric("Lowest water tank level", f"{full['level'].min():.0f}%")

    st.dataframe(pd.DataFrame({
        "Load": ["Tier 1: heaters on PV", "Heaters forced (comfort, hygiene)",
                 "Tier 2: pump", "Tier 3: opportunistic"],
        "kWh": [round(kwh(k), 1) for k in ("tier1", "forced", "tier2", "tier3")]}),
        hide_index=True)
    if full["hygiene_missed"]:
        st.warning(f"{full['hygiene_missed']} tanks did not reach 60 °C.")
    if full["t_min"].min() < 38:
        st.warning("A tank fell below 38 °C. Check the breaker limit and element size.")

    time = pd.Index(mins, name="Hour")
    st.subheader("Load stack and available PV (kW)")
    area = pd.DataFrame({"Hour": mins, "Forced heating": full["forced"],
                         "Tier 1": full["tier1"], "Tier 2": full["tier2"],
                         "Tier 3": full["tier3"]}).melt("Hour", var_name="Load", value_name="kW")
    stack = alt.Chart(area).mark_area(interpolate="step-after").encode(
        x="Hour:Q", y="kW:Q", color="Load:N")
    sun = alt.Chart(pd.DataFrame({"Hour": mins, "kW": pv5})).mark_line(
        color="black").encode(x="Hour:Q", y="kW:Q")
    st.altair_chart(stack + sun)



with investor:
    st.header("Hiring plan: when can we afford each person?")
    h1, h2, h3 = st.columns(3)
    TARGET = keep.w(h1.number_input, "Break-even target (years)", 1.0, 20.0, 4.0, 0.5)
    COVER = keep.w(h2.number_input, "Hire when margin covers team cost by (x)", 1.0, 5.0, 1.5, 0.1)
    CALLOUT = keep.w(h3.number_input, "Call-out cover before first technician (KES per flat a year)",
                              0.0, 20000.0, 500.0, 100.0)

    rev_flat, margin_flat = revenue / N, (revenue - opex) / N
    initials = {"technician": "T", "account": "A", "office": "O", "general": "GM"}
    people = []
    for row_no, (role, number, pay, _) in enumerate(
            team.dropna().itertuples(index=False)):
        tag = next((v for k_, v in initials.items() if k_ in role.lower()), role[:2])
        for i in range(int(number)):
            people.append((i, row_no, f"{tag}{i + 1}" if number > 1 else tag,
                           role, pay * 12 * (1 + ON_COSTS / 100)))

    hires, running, overhead2, tech_year = [], 0.0, np.zeros(len(years)), None
    for _, _, tag, role, cost in sorted(people):     # one of each role first
        running += cost
        flats_needed = (int(np.ceil(COVER * running / margin_flat))
                        if margin_flat > 0 else None)
        ready = (np.flatnonzero(units_on >= flats_needed)
                 if flats_needed is not None else [])
        year_in = int(ready[0]) if len(ready) else None
        if year_in is not None:
            overhead2[year_in:] += cost
            if tag.startswith("T") and tech_year is None:
                tech_year = year_in
        hires.append({"Who": tag, "Role": role, "Flats needed": flats_needed,
                      "Yearly revenue needed (KES)":
                          None if flats_needed is None else round(flats_needed * rev_flat),
                      "Hire in year": year_in})
    cover = CALLOUT * units_on
    cover[len(years) if tech_year is None else tech_year:] = 0
    overhead2 += cover

    def break_even(cost):
        cash = base_flow - cost - np.maximum(0, base_profit - cost) * TAX / 100
        total = cash.cumsum()
        if total[-1] < 0:
            return None
        negative = np.flatnonzero(total < 0)
        return int(negative[-1]) + 1 if len(negative) else 0

    planned, no_team = break_even(overhead2), break_even(np.zeros(len(years)))
    show = lambda v: "Not reached" if v is None else f"Year {v}"
    k1, k2, k3 = st.columns(3)
    k1.metric("Break-even with this hiring plan", show(planned))
    k2.metric("Break-even with no team at all", show(no_team))
    k3.metric("Target", f"{TARGET:g} years")
    if planned is not None and planned <= TARGET:
        st.success("This plan meets the target.")
    elif no_team is None or no_team > TARGET:
        st.error("The target is out of reach even with no team. Change the CAPEX, "
                 "solar price, PV size or rollout speed first.")
    else:
        st.warning("Hiring pushes break-even past the target. Raise the cover "
                   "factor or add flats faster.")

    timeline = pd.DataFrame({"Year": years, "Revenue": units_on * rev_flat / 1e6})
    base = alt.Chart(timeline).mark_line().encode(
        x=alt.X("Year:Q", title="Year"),
        y=alt.Y("Revenue:Q", title="Yearly revenue (KES million)"))
    marks = pd.DataFrame([{"Year": h["Hire in year"], "Who": h["Who"]}
                          for h in hires if h["Hire in year"] is not None])
    chart = base
    if len(marks):
        marks = marks.groupby("Year", as_index=False)["Who"].agg(", ".join)
        marks = marks.merge(timeline, on="Year")
        dots = alt.Chart(marks).encode(x="Year:Q", y="Revenue:Q")
        chart = (base + dots.mark_point(size=120, filled=True, color="red")
                 + dots.mark_text(dy=-16, fontSize=15, fontWeight="bold",
                                  color="red").encode(text="Who:N"))
    st.altair_chart(chart)
    st.caption("T technician, A accountant, O office, GM general manager. This plan "
               "is separate from the 'From phase' values used in the scorecards.")
    st.dataframe(pd.DataFrame(hires), hide_index=True)