"""Gated estates (standalone houses): water heating, home backup, or both."""
import numpy as np
import pandas as pd
import streamlit as st

import keep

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
    yearly = keep.w(sb.number_input, "Yearly average vs this forecast (%)", 0.0, 150.0, 85.0, 1.0) / 100
    life = keep.w(sb.number_input, "Project life (years)", 1, 40, 20, 1)
    tax_rate = keep.w(sb.number_input, "Tax on profit (%)", 0.0, 60.0, 30.0, 1.0) / 100
    wc_pct = keep.w(sb.number_input, "Working capital (% of CAPEX)", 0.0, 50.0, 5.0, 1.0) / 100
    team = keep.w(sb.number_input, "Team and office for estates (KES a year)", 0, 100_000_000,
                           3_300_000, 100_000)

    with st.container(key="engineer_box"):
        st.title("ARENA engineer portal: gated estates")
        st.caption("Per-house values. Starting figures are placeholders except where you "
                   "replace them with quotes. Battery replacement must be inside OPEX.")
        st.subheader("Parts and quantities per house")
        st.caption("Enter a price once, then how many each solution needs. 0 = not included.")
        parts = keep.w(st.data_editor, pd.DataFrame(
            [["Solar panel 625 W", 8500, 0.625, 0, 3, 8, 8],
             ["Battery module 5 kWh", 90000, 0, 5, 0, 2, 2],
             ["Smart water heater", 35000, 0, 0, 1, 0, 1],
             ["Mounting, cabling and protection", 15000, 0, 0, 1, 1, 1],
             ["Installation labour", 10000, 0, 0, 1, 1, 2]],
            columns=["Item", "Unit price (KES)", "kWp each", "kWh each", *NAMES]),
            num_rows="dynamic", hide_index=True, key="estate_parts").fillna(0)

        st.subheader("Inverter sizes and prices")
        inverters = keep.w(st.data_editor, pd.DataFrame(
            {"kW": [3, 5, 6, 8, 10],
             "Price (KES)": [45000, 75000, 90000, 130000, 170000]}),
            num_rows="dynamic", hide_index=True, key="estate_inv").dropna().sort_values("kW")
        margin = keep.w(st.number_input, "Inverter safety margin (%)", 0.0, 100.0, 25.0, 5.0)

        st.subheader("Loads, running costs and fees per house")
        use = keep.w(st.data_editor, pd.DataFrame(
            [[8.0, 8.0, 16.0],                  # kWh/day
             [1.5, 4.5, 6.0],                   # peak kW
             [4000, 15000, 18000],              # OPEX a year
             [4000, 5000, 9000],                # monthly fee
             [20, 10, 20]],                     # houses
            index=["Load it serves (kWh/day)", "Peak load at one time (kW)",
                   "OPEX (KES a year)", "Monthly fee (KES)", "Number of houses"],
            columns=NAMES, dtype=float), key="estate_use").fillna(0)

        cfg, breakdown = {}, {}
        for name in NAMES:
            need = use.loc["Peak load at one time (kW)", name] * (1 + margin / 100)
            fits = inverters[inverters["kW"] >= need]
            if fits.empty:
                st.error(f"{name}: no inverter covers {need:.1f} kW. Add a larger size.")
                st.stop()
            inv = fits.iloc[0]
            cost = parts["Unit price (KES)"] * parts[name]
            lines = {item: c for item, c in zip(parts["Item"], cost) if c}
            lines[f"Inverter ({inv['kW']:g} kW)"] = inv["Price (KES)"]
            breakdown[name] = lines
            cfg[name] = ((parts["kWp each"] * parts[name]).sum(),
                         (parts["kWh each"] * parts[name]).sum(),
                         use.loc["Load it serves (kWh/day)", name],
                         sum(lines.values()),
                         use.loc["OPEX (KES a year)", name],
                         use.loc["Monthly fee (KES)", name],
                         use.loc["Number of houses", name])

        st.subheader("CAPEX breakdown per house (KES)")
        table = pd.DataFrame(breakdown).fillna(0)
        table.loc["Total CAPEX"] = table.sum()
        st.dataframe(table.style.format("{:,.0f}"))

        sun = irradiance.sum() / 1000 * 0.8     # kWh per kWp per day
        res = {}
        for name in NAMES:
            pv, batt, load, capex, opex, fee, houses = cfg[name]
            used = min(pv * sun * (BATTERY_EFF if batt else 1), load)
            revenue = fee * 12
            dep = capex / life
            invested = capex * (1 + wc_pct)
            tax = max(0.0, revenue - opex - dep) * tax_rate
            profit = revenue - opex - dep - tax
            cash = profit + dep
            res[name] = dict(
                pv=pv, batt=batt, capex=capex, invested=invested, opex=opex,
                revenue=revenue, dep=dep, profit=profit, houses=houses, fee=fee,
                used=used, roi=profit / invested if invested else 0,
                payback=invested / cash if cash > 0 else None,
                saving=used * 365 * yearly / 12 * grid_price - fee,
                backup=batt * BATTERY_EFF / (load / 24) if batt and load else 0)

        years = lambda v: "Never" if v is None else f"{v:.1f} years"
        st.subheader("Compare the solutions (per house)")
        st.dataframe(pd.DataFrame({n: {
            "CAPEX (KES)": f"{r['capex']:,.0f}",
            "Revenue a year (KES)": f"{r['revenue']:,.0f}",
            "Net profit a year (KES)": f"{r['profit']:,.0f}",
            "ROI": f"{100 * r['roi']:.1f}%",
            "Payback": years(r["payback"]),
            "Client net saving a month (KES)": f"{r['saving']:,.0f}",
            "Backup at average load (hours)": f"{r['backup']:.0f}"} for n, r in res.items()}))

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
                tile("Battery", f"{total('batt'):,.0f} kWh"),
                tile("CAPEX", f"KES {capex / 1e6:,.2f} M")])
            + row("Returns (per year)", [
                tile("Revenue", f"KES {revenue / 1e6:,.2f} M"),
                tile("OPEX", f"KES {opex / 1e6:,.2f} M", "incl. team and office"),
                tile("Net profit", f"KES {profit / 1e6:,.2f} M", "after tax"),
                tile("ROI", f"{100 * profit / invested:.1f}%" if invested else "n/a"),
                tile("Payback", years(invested / cash if cash > 0 else None))])
            + row("Client offer", offer)
            + '<div style="font-size:11px;opacity:.75;margin-top:16px">Model estimate. Savings '
            f'use the forecast for {forecast_date}. Assumes every house pays its fee. '
            'Excludes financing costs and price changes.</div></div>')
        st.markdown(card, unsafe_allow_html=True)
        st.download_button("Download estate scorecard (PNG)", card_png(card),
                           "arena_estates.png", "image/png")