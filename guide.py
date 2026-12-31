"""Plain-language guide shown at the top of each portal."""
import streamlit as st

COMMON = """
**Start here:** choose inputs in the sidebar and tables; results update as you edit.
Entries save automatically. Figures are estimates, and the starting prices are
placeholders: replace them with quotes.

**Words used**
- **kW** is power at one moment; **kWh** is energy over time (2 kW for 3 h = 6 kWh).
- **kWp** is the rated size of a solar array.
- **CAPEX** is the upfront cost. **OPEX** is the yearly running cost.
- **Working capital** is cash held back for spares and late payments, returned at the end.
"""

GUIDES = {
("Gated apartments", "Engineer"): """
**What to do:** set flats, tanks, heater, shared PV and load limit, then the hot water table.

- **Solar output** (each hour) = PV kWp × irradiance / 1000 × 0.8
- **Water (litres)** = heat kWh × 3600 / (4.186 × (tap temp − cold temp))
- **Tank heat loss (W)** = loss coefficient × (water temp − air temp)
- **Thermostats** heat each flat on its own, below 50 °C.
- **Optimised** schedules all tanks together to buy the least grid power.
- **PV utilisation** = solar used by heaters / solar produced
- **3-tier dispatch:** protections first, then water heaters, pumps, other loads.
  It uses electric elements and is separate from the optimiser and the money figures.
""",
("Gated apartments", "Investor"): """
**What OPEX covers** (edit under *OPEX* in the sidebar): panel cleaning materials,
spare parts, inverter service and replacement reserve, monitoring, metering and
payment fees, insurance and security. **Team and office** (technicians, accountant,
office, manager) is entered separately.

- **Solar price** = grid price × (1 − discount)
- **Tier 2 and 3** (optional) sell only the solar the heaters leave unused, at their own discount.
- **Gross revenue** = solar kWh used per day × solar price × 365 × yearly average %
- **Net profit** = revenue − OPEX − CAPEX / project life − tax
- **ROI** = net profit / (CAPEX + working capital)
- **Payback** = (CAPEX + working capital) / (revenue − OPEX − tax)
- **Break-even solar price** = (OPEX + CAPEX / life) / solar kWh sold
- **The first scorecard** is one block with the phase 1 team. **The rollout scorecard**
  scales that block to all flats and adds the full team.
- **Peak funding need** is the most cash the rollout is short at any point.
- **Hiring plan:** a person is affordable once yearly margin covers team cost × cover factor.

**To improve payback:** lower CAPEX, raise solar actually used, roll out faster,
or hire later. A smaller discount raises revenue but costs residents more.
""",
("Gated estates", "Engineer"): """
**What to do:** 1) choose heater and backup sizes, 2) check the calculated system,
3) enter costs, 4) enter running costs, fees and houses. Solution 3 combines 1 and 2.

- **Water energy a day** = heater kW × heating hours
- **Solar energy needed for backup** = battery × usable % / charging efficiency + daytime use
- **Panels** = energy needed / (sun hours × performance ratio) / panel kW, rounded up
- **Inverter** = smallest size covering the load plus margin
- **Backup hours** = battery × usable % / essential load. The heater is not on backup.
- **CAPEX** = panels, inverter, batteries, smart heater, mounting, cable, protection,
  labour, commissioning, transport, plus contingency
- **Combined optimiser:** fewest panels and smallest inverter for one design day.
  It assumes heater power and charging can be varied, which an on/off switch cannot do.
""",
("Gated estates", "Investor"): """
**What OPEX covers** (one yearly figure per house): intended for servicing, cleaning,
repairs, monitoring, payment fees and insurance. **Team and office** is separate.
**Battery replacement** is added by the risk test, so do not also include it in OPEX.

- **Revenue** = monthly fee × 12 × houses
- **Scorecard net profit** = revenue − OPEX − team − CAPEX / contract term − tax
- **Client net saving a month** = value of solar used at grid price − fee
- **NPV** is the value today of all contract cash at the required return.
  Above zero means the return is met.
- **IRR** is the yearly return the cash flows actually give.
- **Loan cover** = cash available / loan payment. Below 1.0 means a shortfall.
- **Fee change needed** is the rise or cut that brings NPV to zero.
- **Base and downside** differ by non-payment, cost overrun, OPEX and houses achieved.

**To improve returns:** lower CAPEX, raise fees only if clients still benefit,
collect payments reliably and get cheaper finance.
""",
}


def readme():
    parts = ["# ARENA Techno-Economic Simulator", COMMON]
    for (segment, portal), text in GUIDES.items():
        parts += [f"## {segment}: {portal}", text]
    return "\n\n".join(parts)


def render(segment, portal):
    text = GUIDES.get((segment, portal))
    if text:
        with st.expander("📘 New here? How this page works"):
            st.markdown(COMMON + text)
            st.download_button("Download the full README", readme(),
                               "ARENA_README.md", "text/markdown")