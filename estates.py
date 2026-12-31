"""Gated estates (standalone houses): water heating, home backup, or both."""
import math

import numpy as np
import pandas as pd
import streamlit as st

import keep
import optimise

NAMES = ["1. Water heating", "2. Home backup", "3. Combined"]
BATTERY_EFF = 0.9


def tile(label, value, note=""):
    return ('<div style="background:#fff;border-radius:10px;padding:14px;color:#10231c">'
            f'<div style="font-size:12px;color:#5b6b64">{label}</div>'
            f'<div style="font-size:23px;font-weight:700">{value}</div>'
            f'<div style="font-size:11px;color:#5b6b64">{note}</div></div>')


def row(title, tiles):
    return (f'<div style="margin:16px 0 8px;font-weight:700;color:#f5b700">{title}</div>'
            '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px">'
            + "".join(tiles) + "</div>")


def render(irradiance, forecast_date, card_png):
    sb = st.sidebar
    grid_price = keep.w(sb.number_input, "Grid price (KES/kWh)", 0.0, 500.0, 28.5, 0.5)
    life = keep.w(sb.number_input, "Project life (years)", 1, 40, 20, 1)
    tax_rate = keep.w(sb.number_input, "Tax on profit (%)", 0.0, 60.0, 30.0, 1.0) / 100
    wc_pct = keep.w(sb.number_input, "Working capital (% of CAPEX)", 0.0, 50.0, 5.0, 1.0) / 100
    team = keep.w(sb.number_input, "Team and office for estates (KES a year)",
                  0, 100_000_000, 3_300_000, 100_000)

    with st.container(key="engineer_box"):
        st.title("ARENA engineer portal: gated estates")

        # --- Step 1: choose capacities ---
        st.header("1. Choose the system size")
        st.caption("Solution 3 combines the choices made for 1 and 2.")
        c1, c2 = st.columns(2)
        c1.subheader("Water heating")
        heater = keep.w(c1.selectbox, "Heater capacity (kW)", [1.5, 2.0, 3.0], index=1)
        heat_h = keep.w(c1.number_input, "Heating hours a day", 0.5, 8.0, 3.0, 0.5)
        c2.subheader("Home backup")
        backup = keep.w(c2.selectbox, "Backup power (kW)", [3.0, 5.0, 8.0], index=1)
        battery = keep.w(c2.selectbox, "Battery (kWh)", [5, 10, 15, 20], index=1)
        daytime = keep.w(c2.number_input, "Daytime essential use (kWh)", 0.0, 50.0, 6.0, 0.5)

        ess_kw = keep.w(c2.number_input, "Essential load during a power cut (kW)",
                        0.1, 8.0, 1.0, 0.1)
        c2.caption("Lights, fridge, router, TV. The water heater is not on backup.")
        if ess_kw > backup:
            st.error("The essential load is larger than the backup power. "
                     "Remove loads or choose a bigger backup.")

        with st.expander("Design assumptions"):
            d1, d2, d3 = st.columns(3)
            psh = keep.w(d1.number_input, "Design sun hours a day", 2.0, 7.0, 4.5, 0.1)
            d1.caption(f"Forecast for {forecast_date}: {irradiance.sum() / 1000:.1f}. "
                       "Size on a cloudy-season value, not one day.")
            pr = keep.w(d1.number_input, "PV performance ratio", 0.5, 0.95, 0.8, 0.01)
            watt = keep.w(d2.number_input, "Panel size (W)", 100, 800, 625, 5)
            margin = keep.w(d2.number_input, "Inverter margin (%)", 0.0, 100.0, 20.0, 5.0)
            dod = keep.w(d3.number_input, "Usable battery (%)", 50.0, 100.0, 90.0, 1.0) / 100
            charge = keep.w(d3.number_input, "Charging efficiency (%)", 70.0, 100.0, 92.0, 1.0) / 100
            cable_m = keep.w(d3.number_input, "Cable run per house (m)", 5.0, 200.0, 30.0, 5.0)

        # --- Step 2: the engine sizes each solution ---
        water_kwh, backup_kwh = heater * heat_h, battery * dod + daytime
        specs = {                      # heater, inverter load, battery, solar kWh, served
            NAMES[0]: (heater, heater, 0, water_kwh, water_kwh),
            NAMES[1]: (0, backup, battery, battery * dod / charge + daytime, backup_kwh),
            NAMES[2]: (heater, max(backup, heater), battery,
                       water_kwh + battery * dod / charge + daytime,
                       water_kwh + backup_kwh)}

        st.header("2. Calculated system")
        st.caption("Solution 3 follows the optimiser below when that box is ticked.")
        inv_slot = st.container()      # shown after the prices are read below

        # --- Optimiser for the combined system ---
        st.header("Optimise the combined system")
        o1, o2, o3 = st.columns(3)
        use_opt = keep.w(o1.checkbox, "Use optimised design in costs and scorecard", value=True)
        extra = keep.w(o2.number_input, "Spare heat the tank can absorb (kWh)", 0.0, 10.0, 2.0, 0.5)
        rate = keep.w(o3.number_input, "Max battery charge power (kW)", 0.5, 20.0, 5.0, 0.5)
        opt = optimise.solve(
            panel_kw=watt / 1000, psh=psh, pr=pr, heater_kw=heater, water_kwh=water_kwh,
            extra_kwh=extra, charge_kwh=battery * dod / charge, charge_kw=rate,
            daytime_kwh=daytime, backup_kw=backup, margin=margin / 100)
        if opt is None:
            st.error("No design works. Raise the charge power or heater size, "
                     "or lower the daytime use.")
        else:
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Fewest panels", f"{opt['panels']}")
            m2.metric("Inverter needed", f"{opt['inverter_need']:.1f} kW")
            m3.metric("Solar used, design day", f"{100 * opt['utilisation']:.1f}%")
            sunny = opt["pv"] * (irradiance.sum() / 1000) / psh
            load = opt["heat"] + opt["charge"] + opt["essential"]
            used_fc = min(1.0, load.sum() / sunny.sum()) if sunny.sum() else 0
            m4.metric("Solar used, forecast day", f"{100 * used_fc:.1f}%")
            hours_ = pd.Index(optimise.H, name="Hour")
            st.bar_chart(pd.DataFrame({"Water heater": opt["heat"],
                                       "Battery charging": opt["charge"],
                                       "Essential loads": opt["essential"]}, index=hours_))
            st.line_chart(pd.DataFrame({"Solar available (kW)": opt["pv"]}, index=hours_))
            st.caption("Needs a controller that varies heater power and charging. "
                       "Forecast-day figure assumes the same loads.")

        # --- Step 3: costs ---
        st.header("3. Cost variables (KES)")
        st.caption("Placeholder prices: replace them with supplier quotes.")
        prices = keep.w(st.data_editor, pd.DataFrame({"Price (KES)": [
            8500, 90000, 28000, 35000, 45000, 2500, 350, 12000, 1500, 10000, 5000, 3000, 5]},
            index=["Solar panel, each", "Battery, per 5 kWh", "Smart water heater, up to 2 kW",
                   "Smart water heater, 3 kW", "Smart water heater controller and sensors (extra)",
                   "Mounting, per panel", "Cable, per metre", "Protection and accessories",
                   "Installation labour, per panel", "Installation labour, per house",
                   "Commissioning, per house", "Transport, per house", "Contingency (%)"]),
            key="estate_cost")["Price (KES)"].fillna(0)
        st.write("Inverter prices")
        inverters = keep.w(st.data_editor, pd.DataFrame(
            {"kW": [3, 5, 6, 8, 10, 12],
             "Price (KES)": [45000, 75000, 90000, 130000, 170000, 210000]}),
            num_rows="dynamic", hide_index=True, key="estate_inv").dropna().sort_values("kW")

        st.header("4. Running costs, fees and houses")
        biz = keep.w(st.data_editor, pd.DataFrame(
            [[4000, 15000, 18000], [3000, 5000, 8000], [20, 10, 20]],
            index=["OPEX (KES a year per house)", "Monthly fee (KES)", "Number of houses"],
            columns=NAMES, dtype=float), key="estate_biz").fillna(0)

        cfg, breakdown, sizing = {}, {}, {}
        for name, (heat_kw, load_kw, batt, need_kwh, served) in specs.items():
            panels = math.ceil(need_kwh / (psh * pr) / (watt / 1000) - 1e-9)
            need_kw = load_kw * (1 + margin / 100)
            if name == NAMES[2] and use_opt and opt:
                panels, need_kw = opt["panels"], opt["inverter_need"]
            fits = inverters[inverters["kW"] >= need_kw - 1e-9]
            if fits.empty:
                st.error(f"{name}: no inverter covers {need_kw:.1f} kW. Add a larger size.")
                st.stop()
            inv = fits.iloc[0]
            lines = {
                "Solar panels": panels * prices["Solar panel, each"],
                "Inverter": inv["Price (KES)"],
                "Batteries": batt / 5 * prices["Battery, per 5 kWh"],
                "Smart water heater": 0 if not heat_kw else (
                    prices["Smart water heater, 3 kW"] if heat_kw > 2
                    else prices["Smart water heater, up to 2 kW"])
                    + prices["Smart water heater controller and sensors (extra)"],
                "Mounting": panels * prices["Mounting, per panel"],
                "Cable": cable_m * prices["Cable, per metre"],
                "Protection and accessories": prices["Protection and accessories"],
                "Installation labour": panels * prices["Installation labour, per panel"]
                                       + prices["Installation labour, per house"],
                "Commissioning": prices["Commissioning, per house"],
                "Transport": prices["Transport, per house"]}
            lines["Contingency"] = sum(lines.values()) * prices["Contingency (%)"] / 100
            breakdown[name] = lines
            sizing[name] = {
                "Solar panels": f"{panels} x {watt} W ({panels * watt / 1000:.2f} kWp)",
                "Inverter": f"{inv['kW']:g} kW",
                "Battery": f"{batt} kWh" if batt else "None",
                "Water heater": f"{heat_kw:g} kW" if heat_kw else "None",
                "Solar energy needed a day": f"{need_kwh:.1f} kWh",
                "Backup time on essential loads":
                    f"{batt * dod / ess_kw:.1f} h" if batt else "None"}
            cfg[name] = (panels * watt / 1000, batt, served, sum(lines.values()),
                         biz.loc["OPEX (KES a year per house)", name],
                         biz.loc["Monthly fee (KES)", name],
                         biz.loc["Number of houses", name])
        inv_slot.dataframe(pd.DataFrame(sizing))

        st.subheader("CAPEX per house (KES)")
        table = pd.DataFrame(breakdown)
        table.loc["Total CAPEX"] = table.sum()
        st.dataframe(table.style.format("{:,.0f}"))

        res = {}
        for name in NAMES:
            pv, batt, load, capex, opex, fee, houses = cfg[name]
            used = min(pv * psh * pr, load)
            revenue = fee * 12
            dep = capex / life
            invested = capex * (1 + wc_pct)
            tax = max(0.0, revenue - opex - dep) * tax_rate
            profit = revenue - opex - dep - tax
            cash = profit + dep
            res[name] = dict(
                pv=pv, batt=batt, capex=capex, invested=invested, opex=opex,
                revenue=revenue, dep=dep, profit=profit, houses=houses, fee=fee,
                roi=profit / invested if invested else 0,
                payback=invested / cash if cash > 0 else None,
                saving=used * 365 / 12 * grid_price - fee)

        years = lambda v: "Never" if v is None else f"{v:.1f} years"
        st.subheader("Compare the solutions (per house)")
        st.dataframe(pd.DataFrame({n: {
            "CAPEX (KES)": f"{r['capex']:,.0f}",
            "Net profit a year (KES)": f"{r['profit']:,.0f}",
            "ROI": f"{100 * r['roi']:.1f}%",
            "Payback": years(r["payback"]),
            "Client net saving a month (KES)": f"{r['saving']:,.0f}"} for n, r in res.items()}))

    with st.container(key="investor_box"):
        st.title("ARENA investor portal: gated estates")
        choice = keep.w(st.selectbox, "Solution for the investor card", NAMES + ["Estate mix (all three)"])
        picked = NAMES if choice.startswith("Estate") else [choice]
        total = lambda k: sum(res[n][k] * res[n]["houses"] for n in picked)
        houses = sum(res[n]["houses"] for n in picked)
        capex, invested = total("capex"), total("invested")
        revenue, opex, dep = total("revenue"), total("opex") + team, total("dep")
        taxable = revenue - opex - dep
        profit = taxable - max(0.0, taxable) * tax_rate
        cash = profit + dep

        offer = [tile(n, f"KES {res[n]['fee']:,.0f}/month",
                      f"net saving KES {res[n]['saving']:,.0f} a month") for n in picked]
        card = (
            '<div style="background:#0f3d2e;color:#fff;border-radius:16px;padding:24px;'
            'font-family:sans-serif;-webkit-print-color-adjust:exact;print-color-adjust:exact">'
            '<div style="font-size:26px;font-weight:800">ARENA GATED ESTATE SOLUTIONS</div>'
            f'<div style="opacity:.8">{choice} · {houses:,.0f} houses · including team and office</div>'
            + row("Investment", [
                tile("Solar size", f"{total('pv'):,.1f} kWp"),
                tile("Battery", f"{total('batt'):,.0f} kWh",
                 f"about {battery * dod / ess_kw:.0f} h per house at {ess_kw:g} kW"
                 if total("batt") else ""),
                tile("CAPEX", f"KES {capex / 1e6:,.2f} M")])
            + row("Returns (per year)", [
                tile("Revenue", f"KES {revenue / 1e6:,.2f} M"),
                tile("OPEX", f"KES {opex / 1e6:,.2f} M", "incl. team and office"),
                tile("Net profit", f"KES {profit / 1e6:,.2f} M", "after tax"),
                tile("ROI", f"{100 * profit / invested:.1f}%" if invested else "n/a"),
                tile("Payback", years(invested / cash if cash > 0 else None))])
            + row("Client offer", offer)
            + '<div style="font-size:11px;opacity:.75;margin-top:16px">Model estimate. Savings '
            f'use {psh:.1f} design sun hours a day. Assumes every house pays its fee. '
            'Excludes financing costs and price changes.</div></div>')
        st.markdown(card, unsafe_allow_html=True)
        st.download_button("Download estate scorecard (PNG)", card_png(card),
                           "arena_estates.png", "image/png")